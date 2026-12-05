#!/usr/bin/env python3
"""Auto-verify that the SessionStart hook is installed and firing after restart.

Reads two sources:
  1. Hook config in ~/.codebuddy/settings.json and ~/.claude/settings.json
  2. Heartbeat log written by session_start_hook.py on every invocation

Verdict logic:
  - config OK + heartbeat newer than --since  -> OK (hook is firing)
  - config OK + no recent heartbeat           -> NOT_FIRING (restart / open a new session)
  - config missing                            -> NOT_INSTALLED

Usage:
    python verify_hook.py
    python verify_hook.py --since 2026-12-05T06:00:00
    python verify_hook.py --since-minutes 30
    python verify_hook.py --json
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOOK_SCRIPT = "session_start_hook.py"
STATE_DIR = Path(__file__).resolve().parent.parent
RUN_LOG = STATE_DIR / "hook_runs.jsonl"
CHECKPOINT = STATE_DIR / "hook_checkpoint.json"
REPORT = STATE_DIR / "hook_verification.json"
SETTINGS = {
    "codebuddy": Path.home() / ".codebuddy" / "settings.json",
    "claude": Path.home() / ".claude" / "settings.json",
}


def parse_args():
    p = argparse.ArgumentParser(description="Verify SessionStart hook is installed and firing")
    p.add_argument("--since", default="", help="ISO timestamp; count heartbeats after it")
    p.add_argument("--since-minutes", type=int, default=0,
                   help="Count heartbeats within the last N minutes")
    p.add_argument("--checkpoint", action="store_true",
                   help="Mark 'before restart' now; later verification only counts heartbeats after it")
    p.add_argument("--write-report", action="store_true",
                   help="Write verdict to hook_verification.json")
    p.add_argument("--json", action="store_true", help="Output raw JSON")
    return p.parse_args()


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}


def config_status():
    result = {}
    for product, path in SETTINGS.items():
        data = load_json(path)
        entries = data.get("hooks", {}).get("SessionStart", [])
        installed = any(HOOK_SCRIPT in json.dumps(e, ensure_ascii=False) for e in entries)
        result[product] = {"installed": installed, "path": str(path)}
    return result


def heartbeat_status(since_dt):
    records = []
    if RUN_LOG.is_file():
        for line in RUN_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                records.append(json.loads(line))
            except (ValueError, TypeError):
                continue
    recent = [r for r in records if since_dt is None or
              datetime.fromisoformat(r["ts"].replace("Z", "+00:00")) >= since_dt]
    return {
        "total": len(records),
        "recent": len(recent),
        "last": records[-1] if records else None,
        "last_recent": recent[-1] if recent else None,
    }


def main():
    args = parse_args()

    if args.checkpoint:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        CHECKPOINT.parent.mkdir(parents=True, exist_ok=True)
        CHECKPOINT.write_text(json.dumps({"marked_at": now}, ensure_ascii=False), encoding="utf-8")
        print(f"Checkpoint saved: {now}")
        print("Restart the agent now. After reopening a new session, run verify_hook.py again.")
        return 0

    since_dt = None
    if args.since:
        try:
            since_dt = datetime.fromisoformat(args.since.replace("Z", "+00:00"))
            if since_dt.tzinfo is None:
                since_dt = since_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            since_dt = None
    elif args.since_minutes > 0:
        since_dt = datetime.now(timezone.utc) - timedelta(minutes=args.since_minutes)
    elif CHECKPOINT.is_file():
        cp = load_json(CHECKPOINT).get("marked_at", "")
        if cp:
            try:
                since_dt = datetime.fromisoformat(cp.replace("Z", "+00:00"))
            except ValueError:
                since_dt = None

    configs = config_status()
    beats = heartbeat_status(since_dt)
    any_installed = any(v["installed"] for v in configs.values())
    firing = beats["recent"] > 0

    if not any_installed:
        verdict, hint = "NOT_INSTALLED", "Run: python scripts/install_hook.py --install --product both"
    elif firing:
        verdict, hint = "OK", "Hook is installed and fired after the checkpoint."
    else:
        verdict, hint = "NOT_FIRING", "Config present but no recent heartbeat. Restart the agent and open a new session."

    report = {
        "verdict": verdict,
        "hint": hint,
        "configs": configs,
        "heartbeats": beats,
        "since": since_dt.isoformat() if since_dt else None,
        "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if args.write_report:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if verdict == "OK" else 1

    print(f"Verdict: {verdict}")
    print(f"Hint:    {hint}")
    for product, info in configs.items():
        print(f"  {product:10s} config: {'installed' if info['installed'] else 'MISSING'}  ({info['path']})")
    print(f"  heartbeats: total={beats['total']} recent={beats['recent']}")
    if beats["last"]:
        print(f"  last fired: {beats['last']['ts']}  injected={beats['last']['injected']}  reason={beats['last']['reason']}")
    return 0 if verdict == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
