#!/usr/bin/env python3
"""Install / check / remove the SessionStart hook for automatic title normalization.

Hooks live in ~/.codebuddy/settings.json (or the workspace-level
<workspace>/.codebuddy/settings.json) — they are NOT part of the skill package,
so a fresh install of this skill does not enable auto-normalization by itself.

Usage:
    python install_hook.py --check
    python install_hook.py --install
    python install_hook.py --install --scope project
    python install_hook.py --uninstall

The script is idempotent: repeated --install does not create duplicate entries,
and --uninstall removes only this skill's hook (other hooks are preserved).
"""

import argparse
import json
import os
import sys
from pathlib import Path

HOOK_SCRIPT_NAME = "session_start_hook.py"
HOOK_EVENT = "SessionStart"


def parse_args():
    p = argparse.ArgumentParser(description="Manage the auto-normalize SessionStart hook")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Report whether the hook is installed")
    group.add_argument("--install", action="store_true", help="Install the hook")
    group.add_argument("--uninstall", action="store_true", help="Remove only this skill's hook")
    p.add_argument("--scope", choices=["user", "project"], default="user",
                   help="user = ~/.codebuddy/settings.json; project = <cwd>/.codebuddy/settings.json")
    return p.parse_args()


def settings_path(scope):
    if scope == "project":
        cwd = os.environ.get("CODEBUDDY_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        return Path(cwd) / ".codebuddy" / "settings.json"
    return Path.home() / ".codebuddy" / "settings.json"


def load_settings(path):
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError):
        return {}


def save_settings(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def is_ours(entry, hook_script):
    return HOOK_SCRIPT_NAME in json.dumps(entry, ensure_ascii=False)


def main():
    args = parse_args()
    path = settings_path(args.scope)
    data = load_settings(path)
    hooks = data.get("hooks", {})
    entries = hooks.get(HOOK_EVENT, [])

    # The hook script sits next to this installer.
    hook_script = Path(__file__).resolve().parent / HOOK_SCRIPT_NAME
    ours = [e for e in entries if is_ours(e, hook_script)]

    if args.check:
        installed = bool(ours)
        print(json.dumps({
            "installed": installed,
            "scope": args.scope,
            "settings_path": str(path),
            "hook_script": str(hook_script),
            "hook_script_exists": hook_script.is_file(),
        }, ensure_ascii=False, indent=2))
        return 0 if installed else 1

    if args.uninstall:
        remaining = [e for e in entries if not is_ours(e, hook_script)]
        if remaining:
            hooks[HOOK_EVENT] = remaining
        else:
            hooks.pop(HOOK_EVENT, None)
        if hooks:
            data["hooks"] = hooks
        else:
            data.pop("hooks", None)
        save_settings(path, data)
        print(f"removed {len(ours)} hook entry/entries from {path}")
        return 0

    if not hook_script.is_file():
        print(f"error: hook script not found: {hook_script}", file=sys.stderr)
        return 2

    # Idempotent install: drop our old entries, then append one clean entry.
    remaining = [e for e in entries if not is_ours(e, hook_script)]
    entry = {
        "matcher": "startup",
        "hooks": [{
            "type": "command",
            "command": f'python "{hook_script}"',
            "timeout": 30,
        }],
    }
    remaining.append(entry)
    hooks[HOOK_EVENT] = remaining
    data["hooks"] = hooks
    save_settings(path, data)
    print(f"installed {HOOK_EVENT} hook into {path}")
    print(f"command: python \"{hook_script}\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
