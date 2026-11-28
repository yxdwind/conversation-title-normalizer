#!/usr/bin/env python3
"""Append rename results to a structured JSON execution log.

The log is the single source of truth for verification and rollback. Each entry
records original/new title, conversation id, batch number, UTC timestamp and
result status. Supports resuming: already-successful ids are reported so the
agent can skip them.

Usage:
  python record_execution.py --log rename_log.json --batch 1 --results results.json
  python record_execution.py --log rename_log.json --pending
  python record_execution.py --log rename_log.json --verify
"""

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def parse_args():
    p = argparse.ArgumentParser(description="Record and inspect title rename execution")
    p.add_argument("--log", required=True, help="Path to execution log JSON")
    p.add_argument("--db", default=os.path.join(os.path.expanduser("~"), ".workbuddy", "workbuddy.db"))
    p.add_argument("--batch", type=int, default=0, help="Batch number for --results entries")
    p.add_argument("--results", help="JSON list of {id, original, new, status, error?}")
    p.add_argument("--pending", action="store_true", help="Print ids still needing rename")
    p.add_argument("--verify", action="store_true", help="Re-read DB and report mismatches")
    return p.parse_args()


def load_log(path):
    if os.path.isfile(path):
        return json.loads(open(path, encoding="utf-8").read())
    return {"version": 1, "created_at": datetime.now(timezone.utc).isoformat(), "entries": []}


def save_log(path, log):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(log, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main():
    args = parse_args()
    log = load_log(args.log)

    if args.results:
        results = json.loads(open(args.results, encoding="utf-8").read())
        if isinstance(results, dict):
            results = results.get("results", [])
        known = {entry["id"] for entry in log["entries"] if entry["status"] == "success"}
        added = 0
        for result in results:
            if result.get("id") in known and result.get("status") == "success":
                continue
            log["entries"].append({
                "id": result["id"],
                "original": result.get("original", ""),
                "new": result.get("new", ""),
                "status": result.get("status", "success"),
                "error": result.get("error", ""),
                "batch": args.batch,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            added += 1
        save_log(args.log, log)
        print(f"recorded {added} entries (total {len(log['entries'])}) in {args.log}")
        return

    if args.pending:
        pending = [e for e in log["entries"] if e["status"] != "success"]
        print(json.dumps({"pending": len(pending), "entries": pending}, ensure_ascii=False, indent=2))
        return

    if args.verify:
        uri = Path(args.db).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        ok, bad, missing = [], [], []
        for entry in log["entries"]:
            if entry["status"] != "success":
                continue
            row = con.execute("SELECT title, custom_title FROM sessions WHERE id=?", (entry["id"],)).fetchone()
            if not row:
                missing.append(entry["id"])
                continue
            effective = row[1] or row[0] or ""
            (ok if effective == entry["new"] else bad).append({
                "id": entry["id"], "expected": entry["new"], "actual": effective
            })
        con.close()
        print(json.dumps({
            "checked": len(ok) + len(bad) + len(missing),
            "ok": len(ok), "mismatch": len(bad), "missing": len(missing),
            "failures": bad + [{"id": i, "error": "not_found"} for i in missing],
        }, ensure_ascii=False, indent=2))
        return

    print(json.dumps(log, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
