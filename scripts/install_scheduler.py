#!/usr/bin/env python3
"""Install / check / remove a scheduled task that runs auto_normalize.py.

Windows: uses schtasks.exe with /SC MINUTE /MO <interval>.
Unix: prints a crontab line (does not install automatically).

Usage:
    python install_scheduler.py --install --interval 10
    python install_scheduler.py --status
    python install_scheduler.py --uninstall
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TASK_NAME = "AutoNormalizeConversationTitles"
SCRIPT_NAME = "auto_normalize.py"
BAT_NAME = "auto_normalize.bat"


def parse_args():
    p = argparse.ArgumentParser(description="Manage the auto-normalize scheduled task")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--install", action="store_true")
    group.add_argument("--uninstall", action="store_true")
    group.add_argument("--status", action="store_true")
    p.add_argument("--interval", type=int, default=10, help="Minutes between runs (default 10)")
    p.add_argument("--dry-run", action="store_true", help="Print commands without executing")
    return p.parse_args()


def command_parts():
    script = Path(__file__).resolve().parent / SCRIPT_NAME
    python = sys.executable
    return python, script


def run(cmd):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (OSError, PermissionError) as exc:
        return 126, (
            f"Cannot run {cmd[0]}: {exc}\n"
            "If schtasks.exe is blocked by a security policy, run this installer "
            "from a normal terminal, or register the task manually with the "
            "--dry-run command printed by --install --dry-run."
        )


def windows_install(interval, dry_run):
    bat = Path(__file__).resolve().parent / BAT_NAME
    # /TR points only at the bat wrapper: avoids schtasks quote-nesting issues
    # and keeps the python + script paths in one editable place.
    if bat.is_file():
        tr = f'"{bat}"'
    else:
        python, script = command_parts()
        tr = f'"{python}" "{script}" --apply'
    cmd = [
        "schtasks", "/Create", "/TN", TASK_NAME,
        "/SC", "MINUTE", "/MO", str(interval),
        "/TR", tr, "/F",
    ]
    if dry_run:
        print(" ".join(cmd))
        return 0
    code, output = run(cmd)
    print(output.strip())
    return code


def windows_status():
    code, output = run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "JSON"])
    if code != 0:
        print(json.dumps({"installed": False, "task": TASK_NAME}, ensure_ascii=False))
        return 1
    try:
        data = json.loads(output.strip())[0]
        print(json.dumps({
            "installed": True,
            "task": data.get("TaskName"),
            "status": data.get("Status"),
            "next_run": data.get("Next Run Time"),
        }, ensure_ascii=False, indent=2))
    except (ValueError, IndexError, TypeError):
        print(output.strip())
    return 0


def windows_uninstall(dry_run):
    cmd = ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    if dry_run:
        print(" ".join(cmd))
        return 0
    code, output = run(cmd)
    print(output.strip())
    return code


def unix_cronline(interval):
    python, script = command_parts()
    return f"*/{interval} * * * * {python} {script} --apply"


def main():
    args = parse_args()
    is_windows = os.name == "nt" and shutil.which("schtasks")

    if not is_windows:
        python, script = command_parts()
        if args.install:
            print("Unix: add this line to your crontab (not installed automatically):")
            print(unix_cronline(args.interval))
        elif args.status:
            print(json.dumps({"installed": None, "note": "Use 'crontab -l' on Unix"}, ensure_ascii=False))
        else:
            print(f"Unix: remove the line containing {script} from 'crontab -e'")
        return 0

    if args.install:
        return windows_install(args.interval, args.dry_run)
    if args.status:
        return windows_status()
    return windows_uninstall(args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
