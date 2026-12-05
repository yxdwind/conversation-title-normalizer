#!/usr/bin/env python3
"""Cross-platform session rename helper.

WorkBuddy has a built-in title tool; most other agents do not expose one as an
agent-callable tool. This script provides two modes:

  --plan     (default, safe)  Print the exact per-product rename commands for
                              the user/agent to execute. No file writes.
  --apply    Write the rename directly where the product supports it:
                 - claude / codebuddy: append `custom-title` + `agent-name`
                   entries to the session jsonl (with timestamp), after a
                   timestamped backup.
                 - workbuddy: prints guidance to use the agent title tool
                   (this script never writes workbuddy.db).

Input is a JSON list of {id, title, transcript_path?} records, or the JSON
output of list_sessions_universal.py / propose_titles.py.

Usage:
    python rename_session.py --input proposals.json --plan
    python rename_session.py --input proposals.json --apply
    python rename_session.py --ids abc... --title "20261128｜研究｜标题" --apply
"""

import argparse
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

SOURCES = {
    "workbuddy": os.path.join(os.path.expanduser("~"), ".workbuddy", "projects"),
    "codebuddy": os.path.join(os.path.expanduser("~"), ".codebuddy", "projects"),
    "claude": os.path.join(os.path.expanduser("~"), ".claude", "projects"),
    "iflow": os.path.join(os.path.expanduser("~"), ".iflow", "projects"),
}


def parse_args():
    p = argparse.ArgumentParser(description="Cross-platform session rename helper")
    p.add_argument("--input", default="-", help="JSON file or '-' for stdin")
    p.add_argument("--ids", default="", help="Comma-separated session ids (single-title mode)")
    p.add_argument("--title", default="", help="New title (single-title mode)")
    p.add_argument("--source", default="auto", choices=list(SOURCES) + ["auto"])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Print rename commands only (default)")
    mode.add_argument("--apply", action="store_true", help="Apply rename where supported")
    return p.parse_args()


def load_records(args):
    if args.ids and args.title:
        return [{"id": sid.strip(), "title": args.title} for sid in args.ids.split(",") if sid.strip()]
    raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
    data = json.loads(raw)
    if isinstance(data, dict):
        if data.get("id") and data.get("title"):
            data = [data]
        else:
            data = data.get("proposals") or data.get("sessions") or []
    return [r for r in data if r.get("id") and r.get("title")]


def find_transcript(sid, source="auto"):
    names = list(SOURCES) if source == "auto" else [source]
    for name in names:
        root = Path(SOURCES[name])
        for path in root.glob("*/*.jsonl"):
            if sid in path.stem:
                return str(path)
    return ""


def detect_source(path):
    p = str(path).replace("\\", "/").lower()
    for name in SOURCES:
        if f"/.{name}/" in p:
            return name
    return "unknown"


def claude_entries(sid, title, cwd, path):
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    base = {
        "type": "custom-title",
        "title": title,
        "sessionId": sid,
        "cwd": cwd,
        "timestamp": now,
        "uuid": str(uuid.uuid4()),
    }
    agent_name = {
        "type": "agent-name",
        "name": title,
        "sessionId": sid,
        "cwd": cwd,
        "timestamp": now,
        "uuid": str(uuid.uuid4()),
    }
    return [base, agent_name]


def apply_record(record, source):
    sid = record["id"]
    title = record["title"]
    path = record.get("transcript_path") or find_transcript(sid, source)
    if not path or not os.path.isfile(path):
        return {"id": sid, "status": "transcript_not_found", "title": title}
    product = source if source != "auto" else detect_source(path)
    if product == "workbuddy":
        return {
            "id": sid, "status": "use_agent_tool", "title": title,
            "hint": "Call workbuddy_app_set_conversation_title with this exact id and title.",
        }
    if product not in ("claude", "codebuddy"):
        return {
            "id": sid, "status": "unsupported", "title": title, "source": product,
            "hint": "No documented local rename format; use the product's UI / slash command.",
        }

    backup = path + ".bak-" + datetime.now().strftime("%Y%m%d%H%M%S")
    try:
        shutil.copy2(path, backup)
        last_line = ""
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.strip():
                    last_line = line
        cwd = ""
        if last_line:
            try:
                cwd = json.loads(last_line).get("cwd", "")
            except (ValueError, TypeError):
                pass
        entries = claude_entries(sid, title, cwd, path)
        with open(path, "a", encoding="utf-8") as handle:
            for entry in entries:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return {
            "id": sid, "status": "ok", "title": title, "source": product,
            "transcript_path": path, "backup": backup,
        }
    except (OSError, UnicodeError) as exc:
        return {"id": sid, "status": "error", "title": title, "error": str(exc)}


def plan_record(record, source):
    sid = record["id"]
    title = record["title"]
    path = record.get("transcript_path") or find_transcript(sid, source)
    product = (source if source != "auto" else detect_source(path)) if path else "unknown"
    if product == "workbuddy":
        command = f'workbuddy_app_set_conversation_title("{sid}", "{title}")'
    elif product in ("claude", "codebuddy"):
        command = f"Run in that session: /rename {title}   (or press Ctrl+R in the session picker)"
    else:
        command = "Use the product's UI rename; no documented agent tool or local format"
    return {
        "id": sid, "source": product, "title": title,
        "transcript_path": path, "command": command,
    }


def main():
    args = parse_args()
    records = load_records(args)
    apply = bool(args.apply)
    results = [apply_record(r, args.source) if apply else plan_record(r, args.source) for r in records]
    print(json.dumps({
        "mode": "apply" if apply else "plan",
        "count": len(results),
        "results": results,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
