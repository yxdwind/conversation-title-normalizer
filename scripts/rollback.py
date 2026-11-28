#!/usr/bin/env python3
"""Generate a rollback plan from an execution log, then verify it.

Important: this script never calls the rename tool and never writes the DB.
It emits the exact {conversationId, title} payloads for the agent to send via
workbuddy_app_set_conversation_title, preserving the skill's safety model.

Usage:
  python rollback.py --log rename_log.json --dry-run
  python rollback.py --log rename_log.json --ids id1,id2 --out rollback_payloads.json
  python rollback.py --log rename_log.json --all --out rollback_payloads.json
"""

import argparse
import json
import os

from record_execution import load_log


def parse_args():
    p = argparse.ArgumentParser(description="Generate title rollback payloads")
    p.add_argument("--log", required=True, help="Execution log JSON")
    p.add_argument("--ids", default="", help="Comma-separated conversation ids to roll back")
    p.add_argument("--all", action="store_true", help="Roll back every successful entry")
    p.add_argument("--out", default="-", help="Output JSON path ('-' for stdout)")
    p.add_argument("--dry-run", action="store_true", help="Print a summary without payloads")
    return p.parse_args()


def main():
    args = parse_args()
    log = load_log(args.log)
    entries = [e for e in log["entries"] if e["status"] == "success"]

    if args.all:
        selected = entries
    elif args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        selected = [e for e in entries if e["id"] in wanted]
    elif args.dry_run:
        selected = entries
    else:
        raise SystemExit("Specify --all or --ids (or use --dry-run for a summary).")

    payloads = [
        {
            "conversationId": entry["id"],
            "title": entry["original"],
            "current_title": entry["new"],
        }
        for entry in selected
    ]

    if args.dry_run:
        print(json.dumps({
            "rollback_count": len(payloads),
            "sample": payloads[:5],
            "note": "Payloads are ready; pass --all or --ids --out to export full list.",
        }, ensure_ascii=False, indent=2))
        return

    output = {
        "count": len(payloads),
        "payloads": payloads,
        "instruction": "Call workbuddy_app_set_conversation_title once per payload, then re-run record_execution/verify.",
    }
    payload = json.dumps(output, ensure_ascii=False, indent=2)
    if args.out == "-":
        print(payload)
    else:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
        print(f"wrote {args.out}: {len(payloads)} rollback payloads")


if __name__ == "__main__":
    main()
