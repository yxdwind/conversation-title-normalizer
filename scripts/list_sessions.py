#!/usr/bin/env python3
"""Read-only discovery of WorkBuddy sessions for title normalization.

Only reads WorkBuddy local data (SQLite mode=ro + transcript jsonl). Never writes.
Output: JSON to stdout.

Transcript source: ~/.workbuddy/projects/<encoded-cwd>/<session-id>.jsonl
The first message with role="user" is exposed as `first_user_message`, which is
essential when the auto-generated title is too vague (e.g. "重试请求").
"""

import argparse
import glob
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".workbuddy", "workbuddy.db")
PROJECTS_DIR = os.path.join(os.path.expanduser("~"), ".workbuddy", "projects")
CONFORMING = re.compile(r"^\d{4}｜[^｜]+｜[^｜]+$")
MAX_PREVIEW = 400


def parse_args():
    p = argparse.ArgumentParser(description="List WorkBuddy sessions (read-only)")
    p.add_argument("--db", default=DEFAULT_DB, help="Path to workbuddy.db")
    p.add_argument("--days", type=int, default=0, help="Only sessions within the last N days (0 = all)")
    p.add_argument("--limit", type=int, default=0, help="Max sessions to return (0 = all)")
    p.add_argument("--keyword", default="", help="Filter by title / custom_title / cwd / first user message")
    p.add_argument("--ids", default="", help="Comma-separated exact session ids")
    p.add_argument("--date-source", choices=["created_at", "last_activity_at"], default="created_at")
    p.add_argument("--tz-offset", type=int, default=8,
                   help="UTC offset hours for MMDD (default 8 = Asia/Shanghai)")
    p.add_argument("--year", action="store_true",
                   help="Add `year` and `date_code` (YYMMDD) fields to disambiguate across years")
    p.add_argument("--include-conforming", action="store_true", help="Also return already-normalized titles")
    p.add_argument("--exclude-playground", action="store_true",
                   help="Exclude sessions flagged as playground (included by default)")
    p.add_argument("--include-automation", action="store_true")
    p.add_argument("--no-transcript", action="store_true", help="Skip first-user-message extraction (faster)")
    return p.parse_args()


def transcript_index():
    """Map session id -> jsonl path, built with one glob instead of per-session scans."""
    index = {}
    for path in glob.glob(os.path.join(PROJECTS_DIR, "*", "*.jsonl")):
        stem = os.path.splitext(os.path.basename(path))[0]
        # skip subagent logs and other non-session ids
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", stem):
            index[stem] = path
    return index


def clean_user_text(text):
    """Strip system-reminder wrappers and collapse whitespace."""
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
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_PREVIEW]


def first_user_message(path):
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if record.get("type") != "message" or record.get("role") != "user":
                    continue
                parts = record.get("content") or []
                text = " ".join(
                    part.get("text", "") for part in parts
                    if isinstance(part, dict) and part.get("type") in ("input_text", "text")
                )
                if text.strip():
                    return clean_user_text(text)
    except (OSError, UnicodeError):
        return ""
    return ""


def main():
    args = parse_args()
    if not os.path.isfile(args.db):
        print(json.dumps({"error": "db_not_found", "path": args.db}, ensure_ascii=False))
        return 2

    uri = Path(args.db).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row

    where = ["deleted_at IS NULL"]
    params = []
    if args.exclude_playground:
        where.append("COALESCE(is_playground, 0) = 0")
    if not args.include_automation:
        where.append("COALESCE(is_background_automation, 0) = 0")
    if args.ids:
        ids = [x.strip() for x in args.ids.split(",") if x.strip()]
        where.append("id IN (%s)" % ",".join("?" for _ in ids))
        params.extend(ids)
    if args.days > 0:
        cutoff_ms = int((datetime.now().timestamp() - args.days * 86400) * 1000)
        where.append(args.date_source + " >= ?")
        params.append(cutoff_ms)

    if args.keyword or not args.no_transcript:
        transcripts = transcript_index()
    else:
        transcripts = {}

    sql = (
        "SELECT id, title, custom_title, created_at, last_activity_at, cwd "
        "FROM sessions WHERE " + " AND ".join(where)
        + " ORDER BY " + args.date_source + " DESC"
    )
    if args.limit > 0:
        sql += " LIMIT ?"
        params.append(args.limit)
    rows = con.execute(sql, params).fetchall()
    con.close()

    tz = timezone(timedelta(hours=args.tz_offset))
    sessions = []
    for row in rows:
        ts = row[args.date_source]
        dt = datetime.fromtimestamp(ts / 1000, tz=tz) if ts else None
        effective = row["custom_title"] or row["title"] or ""
        preview = "" if args.no_transcript else first_user_message(transcripts.get(row["id"]))
        item = {
            "id": row["id"],
            "title": row["title"],
            "custom_title": row["custom_title"],
            "effective_title": effective,
            "date": dt.strftime("%Y-%m-%d") if dt else "",
            "mmdd": dt.strftime("%m%d") if dt else "",
            "conforms": bool(CONFORMING.match(effective)),
            "cwd": row["cwd"],
            "first_user_message": preview,
        }
        if args.year and dt:
            item["year"] = dt.year
            item["date_code"] = dt.strftime("%y%m%d")
        if args.keyword:
            haystack = effective + " " + (row["cwd"] or "") + " " + preview
            if args.keyword.lower() not in haystack.lower():
                continue
        sessions.append(item)

    if not args.include_conforming:
        sessions = [s for s in sessions if not s["conforms"]]

    result = {
        "db": args.db,
        "count": len(sessions),
        "limit": args.limit,
        "truncated": bool(args.limit and len(rows) >= args.limit),
        "tz_offset_hours": args.tz_offset,
        "sessions": sessions,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
