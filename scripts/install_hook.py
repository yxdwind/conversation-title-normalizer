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
                   help="user = home settings; project = <cwd>/<product dir>/settings.json")
    p.add_argument("--product", choices=["codebuddy", "claude", "both"], default="codebuddy",
                   help="Which agent's settings to modify (claude = ~/.claude/settings.json)")
    return p.parse_args()


def settings_paths(scope, product):
    """Return list of settings paths to operate on."""
    products = ["codebuddy", "claude"] if product == "both" else [product]
    dir_name = {"codebuddy": ".codebuddy", "claude": ".claude"}
    paths = []
    for name in products:
        if scope == "project":
            cwd = (os.environ.get("CODEBUDDY_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
                   or os.getcwd())
            paths.append(Path(cwd) / dir_name[name] / "settings.json")
        else:
            paths.append(Path.home() / dir_name[name] / "settings.json")
    return paths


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
    paths = settings_paths(args.scope, args.product)
    hook_script = Path(__file__).resolve().parent / HOOK_SCRIPT_NAME

    if args.check:
        results = []
        for path in paths:
            data = load_settings(path)
            entries = data.get("hooks", {}).get(HOOK_EVENT, [])
            results.append({
                "installed": any(is_ours(e, hook_script) for e in entries),
                "settings_path": str(path),
            })
        all_installed = all(r["installed"] for r in results)
        print(json.dumps({
            "installed": all_installed,
            "scope": args.scope,
            "product": args.product,
            "hook_script": str(hook_script),
            "hook_script_exists": hook_script.is_file(),
            "products": results,
        }, ensure_ascii=False, indent=2))
        return 0 if all_installed else 1

    if args.uninstall:
        for path in paths:
            data = load_settings(path)
            hooks = data.get("hooks", {})
            entries = hooks.get(HOOK_EVENT, [])
            remaining = [e for e in entries if not is_ours(e, hook_script)]
            removed = len(entries) - len(remaining)
            if remaining:
                hooks[HOOK_EVENT] = remaining
            else:
                hooks.pop(HOOK_EVENT, None)
            if hooks:
                data["hooks"] = hooks
            else:
                data.pop("hooks", None)
            save_settings(path, data)
            print(f"removed {removed} hook entry/entries from {path}")
        return 0

    if not hook_script.is_file():
        print(f"error: hook script not found: {hook_script}", file=sys.stderr)
        return 2

    for path in paths:
        data = load_settings(path)
        hooks = data.get("hooks", {})
        entries = hooks.get(HOOK_EVENT, [])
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
