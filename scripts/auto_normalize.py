#!/usr/bin/env python3
"""Background auto-normalizer: scan all agent transcripts and rename non-compliant sessions.

This is the "C" half of the A+C design: a standalone script meant to be run by
a scheduler (Windows Task Scheduler / cron), independent of any agent session.

Behaviour:
    - Discover sessions from every installed product's transcript jsonl.
    - Keep only sessions whose title is missing, heuristic, or non-compliant.
    - Generate a compliant YYYYMMDD｜Type｜Topic title from the first user message.
    - Claude Code / CodeBuddy: append custom-title + agent-name entries (with
      dedup + backup) directly to the jsonl.
    - WorkBuddy: never writes the db; emits a pending action for the agent tool.
    - Every run writes a structured JSON log; --dry-run (default) writes nothing.

Usage:
    python auto_normalize.py --dry-run
    python auto_normalize.py --apply
    python auto_normalize.py --apply --source claude --days 7
    python auto_normalize.py --apply --max-per-run 20 --log auto_normalize_log.json
"""

import argparse
import json
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from list_sessions_universal import SOURCES, read_transcript, decode_timestamp  # noqa: E402
from propose_titles import classify, clean_topic  # noqa: E402

CONFORMING = re.compile(r"^\d{8}｜[^｜]+｜[^｜]+$")
DEFAULT_LOG = os.path.join(os.path.expanduser("~"), ".agents", "skills",
                           "conversation-title-normalizer", "auto_normalize_log.json")

# A session is "active" if its heartbeat is fresh or its transcript was
# written to recently. Writing a custom-title entry to an active transcript
# can be overwritten by the app on its next flush, so we skip those sessions.
DEFAULT_ACTIVE_SECONDS = 120
SESSION_DIRS = [
    os.path.join(os.path.expanduser("~"), ".codebuddy", "sessions"),
    os.path.join(os.path.expanduser("~"), ".workbuddy", "sessions"),
]


def parse_args():
    p = argparse.ArgumentParser(description="Background session title auto-normalizer")
    p.add_argument("--source", default="auto", choices=list(SOURCES) + ["auto"])
    p.add_argument("--days", type=int, default=0, help="Only scan sessions within last N days (0 = all)")
    p.add_argument("--max-per-run", type=int, default=50, help="Cap renames per run (default 50)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    mode.add_argument("--apply", action="store_true", help="Actually write renames")
    p.add_argument("--log", default=DEFAULT_LOG, help="Execution log JSON path")
    p.add_argument("--tz-offset", type=int, default=8)
    p.add_argument("--projects-root", default="",
                   help="Override projects root (parent of <product>/ dirs), for testing/custom layouts")
    p.add_argument("--active-seconds", type=int, default=DEFAULT_ACTIVE_SECONDS,
                   help="Skip sessions active within N seconds (default 120; 0 disables)")
    p.add_argument("--sessions-dir", default="",
                   help="Override session metadata dirs (comma-separated), for testing")
    return p.parse_args()


def is_noncompliant(session):
    title = session.get("effective_title") or ""
    return (not CONFORMING.match(title)) or session.get("title_is_heuristic", False)


def generate_title(session, tz):
    text = session.get("first_user_message") or ""
    topic = clean_topic(text, 20)
    if not text or len(topic) < 4:
        return ""
    date_code = session.get("date_code")
    if not date_code and session.get("transcript_path"):
        _, ts, _, _ = read_transcript(session["transcript_path"])
        if ts:
            dt = datetime.fromtimestamp(ts / 1000, tz=tz)
            date_code = dt.strftime("%Y%m%d")
    date_code = date_code or datetime.now(tz).strftime("%Y%m%d")
    label, _pattern = classify(text)
    title = f"{date_code}｜{label}｜{topic}"
    return title if CONFORMING.match(title) else ""


def active_session_ids(session_dirs, window_seconds):
    """Collect session ids with a fresh heartbeat from session metadata files."""
    ids = set()
    now_ms = datetime.now().timestamp() * 1000
    for directory in session_dirs:
        for path in Path(directory).glob("*.json") if Path(directory).is_dir() else []:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                sid = data.get("sessionId") or ""
                hb = data.get("lastHeartbeat")
                if sid and hb and (now_ms - float(hb)) <= window_seconds * 1000:
                    ids.add(sid)
            except (ValueError, TypeError, OSError, UnicodeError):
                continue
    return ids


def is_active(path, sid, active_ids, window_seconds):
    """Two signals: fresh heartbeat, or transcript modified within the window."""
    if window_seconds <= 0:
        return False
    if sid in active_ids:
        return True
    try:
        age = datetime.now().timestamp() - os.path.getmtime(path)
        return 0 <= age <= window_seconds
    except OSError:
        return False


def has_custom_title(path):
    """Return the last custom-title value in the transcript, or ''."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in reversed(handle.readlines()):
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if record.get("type") == "custom-title":
                    return record.get("title", "")
    except (OSError, UnicodeError):
        pass
    return ""


def write_custom_title(path, sid, title, cwd):
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    backup = path + ".bak-" + datetime.now().strftime("%Y%m%d%H%M%S")
    shutil.copy2(path, backup)
    entries = [
        {"type": "custom-title", "title": title, "sessionId": sid,
         "cwd": cwd, "timestamp": now, "uuid": str(uuid.uuid4())},
        {"type": "agent-name", "name": title, "sessionId": sid,
         "cwd": cwd, "timestamp": now, "uuid": str(uuid.uuid4())},
    ]
    with open(path, "a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return backup


def scan_sessions(args, tz):
    """Reuse list_sessions_universal as a module to avoid duplicating parsing."""
    import glob
    sessions = []
    cutoff = (datetime.now().timestamp() - args.days * 86400) * 1000 if args.days > 0 else 0
    names = list(SOURCES) if args.source == "auto" else [args.source]
    for name in names:
        root = (Path(args.projects_root) / name) if args.projects_root else Path(SOURCES[name])
        if not root.is_dir():
            continue
        for path in glob.glob(str(root / "*" / "*.jsonl")):
            sid_match = re.search(
                r"(?:session-)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                Path(path).stem,
            )
            if not sid_match:
                continue
            sid = sid_match.group(1)
            text, ts, stored_title, cwd = read_transcript(path)
            if cutoff and ts and ts < cutoff:
                continue
            dt = datetime.fromtimestamp(ts / 1000, tz=tz) if ts else None
            effective = stored_title or ""
            sessions.append({
                "id": sid,
                "source": name,
                "transcript_path": path,
                "cwd": cwd,
                "effective_title": effective,
                "title_is_heuristic": not bool(stored_title),
                "date_code": dt.strftime("%Y%m%d") if dt else "",
                "first_user_message": text,
            })
    return sessions


def main():
    args = parse_args()
    tz = timezone(timedelta(hours=args.tz_offset))
    apply = bool(args.apply)

    sessions = scan_sessions(args, tz)
    candidates = [s for s in sessions if is_noncompliant(s) and s["first_user_message"]]
    session_dirs = ([d.strip() for d in args.sessions_dir.split(",") if d.strip()]
                    if args.sessions_dir else SESSION_DIRS)
    active_ids = active_session_ids(session_dirs, args.active_seconds)
    results = []
    renamed = 0
    skipped_active = 0

    for session in candidates:
        # Skip sessions being written right now — a rename entry could be
        # overwritten by the app's next flush.
        if is_active(session["transcript_path"], session["id"], active_ids, args.active_seconds):
            skipped_active += 1
            results.append({"id": session["id"], "source": session["source"],
                            "status": "skipped_active"})
            continue

        new_title = generate_title(session, tz)
        if not new_title:
            results.append({"id": session["id"], "status": "no_title_generated",
                            "source": session["source"]})
            continue

        if session["effective_title"] and CONFORMING.match(session["effective_title"]):
            results.append({"id": session["id"], "status": "already_compliant",
                            "source": session["source"]})
            continue

        if not apply:
            results.append({"id": session["id"], "source": session["source"],
                            "status": "would_rename", "old": session["effective_title"],
                            "new": new_title})
            continue

        if session["source"] in ("claude", "codebuddy"):
            existing = has_custom_title(session["transcript_path"])
            if existing:
                results.append({"id": session["id"], "status": "already_has_custom_title",
                                "source": session["source"], "existing": existing})
                continue
            if renamed >= args.max_per_run:
                results.append({"id": session["id"], "status": "deferred_limit",
                                "source": session["source"]})
                continue
            try:
                backup = write_custom_title(
                    session["transcript_path"], session["id"], new_title, session["cwd"]
                )
                renamed += 1
                results.append({"id": session["id"], "status": "renamed",
                                "source": session["source"], "new": new_title,
                                "backup": backup})
            except (OSError, UnicodeError) as exc:
                results.append({"id": session["id"], "status": "error",
                                "source": session["source"], "error": str(exc)})
        else:
            results.append({"id": session["id"], "status": "pending_agent_tool",
                            "source": session["source"], "new": new_title,
                            "hint": "Call workbuddy_app_set_conversation_title"})

    summary = {
        "scanned": len(sessions),
        "noncompliant": len(candidates),
        "renamed": renamed,
        "skipped_active": skipped_active,
        "dry_run": not apply,
        "max_per_run": args.max_per_run,
    }
    log = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "results": results,
    }
    log_path = Path(args.log).expanduser()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": summary, "log": str(log_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
