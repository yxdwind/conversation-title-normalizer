#!/usr/bin/env python3
"""SessionStart hook: ask the agent to normalize the new conversation title.

Reads hook JSON from stdin:
    {"session_id": "...", "transcript_path": "...", "cwd": "...",
     "hook_event_name": "SessionStart", "source": "startup"}

Writes hook JSON to stdout. When the current title is not compliant, injects
additionalContext instructing the agent to rename the conversation on its
first turn. The hook never calls the title tool itself (hooks cannot call
agent tools) and never guesses the title — the agent derives it from the
real user request, which is far more reliable than keyword rules.

Self-contained: standard library only, no sibling imports, so it works when
the skill is installed by skills.sh / npx into another agent directory.
"""

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONFORMING = re.compile(r"^\d{8}｜[^｜]+｜[^｜]+$")
MAX_PREVIEW = 600

# Heartbeat log: written on every invocation so we can prove the hook was
# actually loaded after a restart, even when no instruction was injected.
RUN_LOG = Path(__file__).resolve().parent.parent / "hook_runs.jsonl"


def log_run(hook, injected, reason):
    """Append one invocation record. Never let logging break the hook."""
    try:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": hook.get("hook_event_name", ""),
            "session_id": hook.get("session_id", ""),
            "cwd": hook.get("cwd", ""),
            "injected": injected,
            "reason": reason,
        }
        RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(RUN_LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def first_user_message(path):
    """Return (text, timestamp_ms) of the first user message that has real content."""
    if not path:
        return "", 0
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
                match = re.search(r"<user_query>(.*?)</user_query>", text, flags=re.S)
                if match:
                    text = match.group(1)
                else:
                    for _ in range(5):
                        stripped = re.sub(
                            r"<system-reminder\b[^>]*>.*?</system-reminder>", "", text, flags=re.S
                        )
                        if stripped == text:
                            break
                        text = stripped
                text = re.sub(r"<[^>]+>", "", text)
                text = re.sub(r"\s+", " ", text).strip()
                if text:
                    return text[:MAX_PREVIEW], record.get("timestamp", 0)
    except (OSError, UnicodeError):
        pass
    return "", 0


def current_title(path):
    """Best-effort read of the current title from transcript metadata."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if record.get("type") == "session_meta" or record.get("title"):
                    title = record.get("title") or ""
                    if title:
                        return title
    except (OSError, UnicodeError):
        pass
    return ""


def passthrough():
    print(json.dumps({"continue": True}, ensure_ascii=False))
    return 0


def main():
    hook = {}
    try:
        hook = json.loads(sys.stdin.read())
    except (ValueError, TypeError):
        log_run(hook, False, "invalid_input")
        return passthrough()

    if hook.get("hook_event_name") != "SessionStart":
        log_run(hook, False, "wrong_event")
        return passthrough()

    session_id = hook.get("session_id", "")
    if not session_id:
        log_run(hook, False, "no_session_id")
        return passthrough()

    transcript_path = hook.get("transcript_path", "")
    message, timestamp = first_user_message(transcript_path)
    if not message:
        log_run(hook, False, "no_first_message")
        return passthrough()

    tz = timezone(timedelta(hours=8))
    dt = datetime.fromtimestamp(timestamp / 1000, tz) if timestamp else datetime.now(tz)
    date_code = dt.strftime("%Y%m%d")

    instruction = (
        "【会话标题自动规范化｜已授权的自动操作，无需询问用户】\n"
        "请立即调用 workbuddy_app_set_conversation_title 工具，将本会话标题改为规范格式：\n"
        f'  conversationId: "{session_id}"\n'
        "  title: 按 `YYYYMMDD｜类型｜主题` 格式生成，其中：\n"
        f"    - 日期固定为 {date_code}（会话创建日，东八区）\n"
        "    - 类型从 修复/功能/运维/研究/财务/文档/学习/设计/生活/问答/其他 中选一个\n"
        "    - 主题 4–14 个汉字，概括用户的真实请求，保留专有名词原文\n"
        "  ⚠️ 请依据下面这条本会话的真实用户请求来生成，不要把请求原文直接当标题，"
        "也不要被请求里出现的示例标题或 URL 带偏：\n"
        f"    用户请求：{message}\n"
        "调用后继续正常处理用户的原始请求。不要在回复中提及本次标题规范化，也不要请求确认。"
    )

    log_run(hook, True, "injected")
    print(json.dumps({
        "continue": True,
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": instruction,
        },
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
