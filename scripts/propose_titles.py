#!/usr/bin/env python3
"""Deterministic first-pass title proposals from list_sessions.py JSON.

Does NOT call the rename tool. Outputs a structured JSON proposal for the agent
to review and refine. The agent owns semantic corrections (topic wording,
ambiguous classification); this script owns the mechanical parts:

  - MMDD / YYMMDD generation from an explicit timezone
  - type classification with ordered keyword rules + financial exception
  - topic seed cleaning (prefixes, URLs, fillers, punctuation)
  - length / format / duplicate detection
  - needs_review flagging when context is insufficient

Usage:
  python list_sessions.py | python propose_titles.py --out proposals.json
  python propose_titles.py --input sessions.json --use-year
"""

import argparse
import json
import re
import sys
from collections import Counter

SEP = "｜"
CONFORMING = re.compile(r"^\d{4}｜[^｜]+｜[^｜]+$")

# Ordered rules: first match wins. The financial-analysis rule is placed BEFORE
# the generic 研究 rule so "分析X公司是否合理" is not mislabeled as 研究.
RULES = [
    ("修复", r"修复|报错|异常|超时|失败|排查|兼容|bug|crash|error|fix|脑裂|中断|崩溃"),
    ("功能", r"功能|开发|实现|新增|生成|改造|自动|build|develop|implement|generate|app|仪表盘|workspace"),
    ("运维", r"安装|配置|部署|环境|迁移|skill|cli|插件|依赖|install|setup|configure|download|压缩|上传|登录|授权|换新|复制"),
    (
        "财务",
        r"(公司|股票|估值|持仓|投资|财报|基金|金价|概念股|储能|财务|覆盖报告|dcf|wacc)"
        r".*(分析|研究|评估|value|report|规划|是否合理)"
        r"|(分析|研究|评估|value|report|规划|是否合理).*(公司|股票|估值|持仓|投资|财报|基金|金价|概念股|储能|财务|覆盖报告|dcf|wacc)",
    ),
    ("研究", r"调研|研究|选型|对比|评估|是否有必要|分析|竞品|recommend|research|study|横评|梳理|趋势|策略|区别|原因"),
    ("财务", r"dcf|估值|财报|投资|基金|持仓|财务规划|wacc|概念股|金价|覆盖报告|投资跟踪|萧条|经济"),
    ("文档", r"报告|文档|总结|复盘|翻译|提取|文案|post|presentation|slides|致辞|文章|简报|写作|write"),
    ("学习", r"学习|复习|备考|练习|英语|新概念|面试|读书法|真题|study|cet|typescript|langchain|context manager"),
    ("设计", r"设计|原型|ui|首页|脑图|架构图|design|mechanics|系统架构"),
    ("生活", r"旅游|行程|优惠券|用药|症状|外卖|团购|餐厅|coupon|tour|food"),
    ("问答", r"查询|查找|是什么|谁|标准|政策|咨询|书单|find|get|help me"),
]
DEFAULT_TYPE = "其他"

FILLER_PATTERNS = [
    r'@skill\s*:\s*"[^"]*"\s*',
    r'@scene\s*#\d+\s*:\s*"[^"]*"\s*',
    r"@command\s*:\s*//\S+\s*",
    r"https?://\S+",
    r"^\s*(请帮我|帮我|请|我想|我需要|我想要|如何|在windows上)\s*",
    r"[。！？!?]+$",
]


def parse_args():
    p = argparse.ArgumentParser(description="Deterministic title proposal generator")
    p.add_argument("--input", default="-", help="JSON from list_sessions.py ('-' for stdin)")
    p.add_argument("--out", default="-", help="Output JSON path ('-' for stdout)")
    p.add_argument("--use-year", action="store_true", help="Use YYMMDD instead of MMDD")
    p.add_argument("--min-topic", type=int, default=4, help="Minimum topic length for review flag")
    p.add_argument("--max-topic", type=int, default=20, help="Maximum topic length for review flag")
    return p.parse_args()


def classify(text):
    lowered = text.lower()
    for label, pattern in RULES:
        if re.search(pattern, lowered):
            return label, pattern
    return DEFAULT_TYPE, ""


def clean_topic(text, max_len):
    cleaned = text or ""
    # Strip an existing MMDD｜类型｜ prefix so re-running never stacks prefixes.
    cleaned = re.sub(r"^\d{4,6}｜[^｜]+｜", "", cleaned)
    cleaned = cleaned.replace(SEP, " ")
    for pattern in FILLER_PATTERNS:
        cleaned = re.sub(pattern, "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,，、;；:：-—")
    if cleaned and max_len and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def main():
    args = parse_args()
    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    data = json.loads(raw)
    sessions = data.get("sessions", [])

    # Format validation must follow the selected date width.
    date_width = 6 if args.use_year else 4
    conforming = re.compile(r"^\d{" + str(date_width) + r"}｜[^｜]+｜[^｜]+$")

    proposals = []
    for session in sessions:
        source = session.get("effective_title") or ""
        context = session.get("first_user_message") or ""
        basis = source if source.strip() else context
        label, rule = classify(basis + " " + context)

        date_code = session.get("date_code") if args.use_year and session.get("date_code") else session.get("mmdd", "")
        topic_seed = clean_topic(source, args.max_topic)
        if len(topic_seed) < args.min_topic and context:
            topic_seed = clean_topic(context, args.max_topic)

        title = f"{date_code}{SEP}{label}{SEP}{topic_seed}" if topic_seed else ""

        notes = []
        if not topic_seed:
            notes.append("no_topic_seed")
        if len(topic_seed) < args.min_topic:
            notes.append("topic_too_short")
        if len(topic_seed) > args.max_topic:
            notes.append("topic_too_long")
        if not context:
            notes.append("no_transcript_context")
        if label == DEFAULT_TYPE:
            notes.append("type_fallback")
        if title and not conforming.match(title):
            notes.append("format_invalid")

        proposals.append({
            "id": session["id"],
            "original": source,
            "original_custom": session.get("custom_title"),
            "date": session.get("date", ""),
            "date_code": date_code,
            "type": label,
            "type_rule": rule,
            "topic_seed": topic_seed,
            "suggested_title": title,
            "first_user_message": context,
            "cwd": session.get("cwd", ""),
            "needs_review": bool(notes),
            "review_notes": notes,
        })

    seen = Counter(
        (p["date_code"], p["type"], p["topic_seed"]) for p in proposals if p["topic_seed"]
    )
    for proposal in proposals:
        key = (proposal["date_code"], proposal["type"], proposal["topic_seed"])
        if seen[key] > 1:
            proposal["needs_review"] = True
            proposal["review_notes"].append("duplicate_title_same_day")
            proposal["duplicate_count"] = seen[key]

    result = {
        "count": len(proposals),
        "needs_review": sum(1 for p in proposals if p["needs_review"]),
        "use_year": args.use_year,
        "proposals": proposals,
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out == "-":
        print(payload)
    else:
        open(args.out, "w", encoding="utf-8").write(payload + "\n")
        print(f"wrote {args.out}: {result['count']} proposals, {result['needs_review']} need review")


if __name__ == "__main__":
    main()
