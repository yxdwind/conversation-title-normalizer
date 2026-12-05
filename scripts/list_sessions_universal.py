#!/usr/bin/env python3
"""Read-only session discovery for multiple agents (cross-platform adapter).

Unlike list_sessions.py (WorkBuddy-specific, reads workbuddy.db), this script
reads transcript jsonl files directly from each product's projects directory.
Output JSON is schema-compatible with list_sessions.py so the rest of the
pipeline (propose_titles.py, etc.) works unchanged.

Supported sources (auto-detected by default):
    workbuddy  ~/.workbuddy/projects/<encoded-cwd>/<id>.jsonl
    codebuddy  ~/.codebuddy/projects/<encoded-cwd>/<id>.jsonl
    claude     ~/.claude/projects/<encoded-cwd>/<id>.jsonl
    iflow      ~/.iflow/projects/<encoded-cwd>/session-<id>.jsonl
    custom     --projects-dir DIR

Note: most of these products do NOT store a conversation title locally in a
writable form. `title` is therefore a heuristic derived from the first user
message. Use this script to generate proposals; how (or whether) the target
product lets you rename a session is product-specific.

Usage:
    python list_sessions_universal.py --source auto
    python list_sessions_universal.py --source claude --limit 20
    python list_sessions_universal.py --projects-dir /path/to/projects
"""

import argparse
import glob
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONFORMING = re.compile(r"^\d{8}｜[^｜]+｜[^｜]+$")
SESSION_ID_RE = re.compile(r"(?:session-)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
MAX_PREVIEW = 400
MAX_TITLE = 80

SOURCES = {
    "workbuddy": os.path.join(os.path.expanduser("~"), ".workbuddy", "projects"),
    "codebuddy": os.path.join(os.path.expanduser("~"), ".codebuddy", "projects"),
    "claude": os.path.join(os.path.expanduser("~"), ".claude", "projects"),
    "iflow": os.path.join(os.path.expanduser("~"), ".iflow", "projects"),
}


def parse_args():
    p = argparse.ArgumentParser(description="List sessions from multiple agents (read-only)")
    p.add_argument("--source", default="auto", choices=list(SOURCES) + ["auto", "custom"],
                   help="Product transcript source (default: auto-detect all present)")
    p.add_argument("--projects-dir", default="", help="Custom projects dir (for --source custom)")
    p.add_argument("--days", type=int, default=0, help="Only sessions within the last N days")
    p.add_argument("--limit", type=int, default=0, help="Max sessions to return")
    p.add_argument("--keyword", default="", help="Filter by title / cwd / first user message")
    p.add_argument("--ids", default="", help="Comma-separated exact session ids")
    p.add_argument("--db", default="", help="Optional sessions sqlite db (e.g. WorkBuddy) to read real stored titles")
    p.add_argument("--tz-offset", type=int, default=8)
    p.add_argument("--include-conforming", action="store_true")
    p.add_argument("--no-transcript", action="store_true", help="Skip first-user-message extraction")
    return p.parse_args()


def resolve_dirs(args):
    if args.projects_dir:
        return [("custom", args.projects_dir)]
    if args.source == "custom":
        return []
    names = list(SOURCES) if args.source == "auto" else [args.source]
    return [(name, SOURCES[name]) for name in names if os.path.isdir(SOURCES[name])]


def decode_timestamp(value):
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass
    return 0


def extract_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") in ("input_text", "text")
        )
    return ""


def clean_text(text):
    match = re.search(r"<user_query>(.*?)</user_query>", text, flags=re.S)
    if match:
        text = match.group(1)
    else:
        for _ in range(5):
            stripped = re.sub(r"<system-reminder\b[^>]*>.*?</system-reminder>", "", text, flags=re.S)
            if stripped == text:
                break
            text = stripped
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()[:MAX_PREVIEW]


def is_real_user(record):
    """Filter out system reminders, meta messages and CLI command echoes."""
    if record.get("isMeta") or record.get("isSidechain"):
        return False
    if record.get("type") not in ("user", "message"):
        return False
    message = record.get("message") or {}
    if message.get("role") not in ("user", None):
        return False
    if record.get("role") not in ("user", None):
        return False
    return True


def read_transcript(path):
    """Return (first_user_message, first_timestamp_ms, stored_title, cwd)."""
    first_text, first_ts, stored_title, cwd = "", 0, "", ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not cwd:
                    cwd = record.get("cwd", "")
                if not stored_title and record.get("title"):
                    stored_title = str(record["title"])
                if not first_text and is_real_user(record):
                    text = clean_text(extract_text(record.get("message", {}).get("content")
                                                   if record.get("message") else record.get("content")))
                    # Skip pure command echoes like /usage or local-command-caveat.
                    if text and not text.startswith("/") and "local-command-caveat" not in text:
                        first_text = text
                        first_ts = decode_timestamp(record.get("timestamp"))
                if first_text and stored_title:
                    break
    except (OSError, UnicodeError):
        pass
    return first_text, first_ts, stored_title, cwd


def title_index_from_db(db_path):
    """Read real stored titles from a sessions sqlite db, if provided."""
    result = {}
    if not db_path or not os.path.isfile(db_path):
        return result
    try:
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        rows = con.execute("SELECT id, title, custom_title FROM sessions").fetchall()
        con.close()
        for sid, title, custom_title in rows:
            result[sid] = custom_title or title or ""
    except (sqlite3.Error, OSError):
        pass
    return result


def heuristic_title(text):
    """Only used as a display placeholder when the product has no stored title."""
    if not text:
        return ""
    text = re.sub(r"https?://\S+", "", text)
    text = re.split(r"[，,。！？!?；;\n]", text)[0]
    text = re.sub(r"^\s*(请帮我|帮我|请|我想|我需要|我想要|如何)\s*", "", text)
    return text[:MAX_TITLE].strip()


def main():
    args = parse_args()
    tz = timezone(timedelta(hours=args.tz_offset))
    cutoff = (datetime.now().timestamp() - args.days * 86400) * 1000 if args.days > 0 else 0
    wanted_ids = {x.strip() for x in args.ids.split(",") if x.strip()} if args.ids else set()

    db_titles = title_index_from_db(args.db)
    sessions = []
    sources_used = []
    for name, directory in resolve_dirs(args):
        paths = glob.glob(os.path.join(directory, "*", "*.jsonl"))
        if not paths:
            continue
        sources_used.append({"source": name, "projects_dir": directory, "files": len(paths)})
        for path in paths:
            match = SESSION_ID_RE.search(Path(path).stem)
            if not match:
                continue
            sid = match.group(1)
            if wanted_ids and sid not in wanted_ids:
                continue
            if args.no_transcript:
                preview, ts, stored_title, cwd = "", 0, "", ""
            else:
                preview, ts, stored_title, cwd = read_transcript(path)
            if cutoff and ts and ts < cutoff:
                continue
            dt = datetime.fromtimestamp(ts / 1000, tz=tz) if ts else None
            stored_title = stored_title or db_titles.get(sid, "")
            effective = stored_title or heuristic_title(preview)
            item = {
                "id": sid,
                "source": name,
                "title": stored_title,
                "custom_title": None,
                "effective_title": effective,
                "title_is_heuristic": not bool(stored_title),
                "date": dt.strftime("%Y-%m-%d") if dt else "",
                "mmdd": dt.strftime("%m%d") if dt else "",
                "date_code": dt.strftime("%Y%m%d") if dt else "",
                "conforms": bool(CONFORMING.match(effective)),
                "cwd": cwd or Path(path).parent.name,
                "transcript_path": path,
                "first_user_message": preview,
            }
            if dt:
                item["year"] = dt.year
            if args.keyword:
                haystack = " ".join([effective, cwd, preview]).lower()
                if args.keyword.lower() not in haystack:
                    continue
            sessions.append(item)

    sessions.sort(key=lambda s: s.get("date_code", ""), reverse=True)
    total = len(sessions)
    if args.limit > 0:
        sessions = sessions[:args.limit]

    if not args.include_conforming:
        sessions = [s for s in sessions if not s["conforms"]]

    print(json.dumps({
        "sources": sources_used,
        "count": len(sessions),
        "total_found": total,
        "limit": args.limit,
        "truncated": bool(args.limit and total > args.limit),
        "tz_offset_hours": args.tz_offset,
        "note": "Most agents have no writable local session title; title_is_heuristic=true means the title is derived from the first message.",
        "sessions": sessions,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
