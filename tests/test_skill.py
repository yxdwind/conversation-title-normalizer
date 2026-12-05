"""Tests for conversation-title-normalizer.

All fixtures are synthetic — no real conversation data is used.
Run with: python -m unittest discover -s tests -v
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from propose_titles import classify, clean_topic  # noqa: E402


def run_script(name, *args, stdin=None):
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        input=stdin, capture_output=True, text=True, encoding="utf-8",
    )
    return proc


def synthetic_sessions():
    return {
        "db": ":memory:",
        "count": 4,
        "limit": 0,
        "truncated": False,
        "tz_offset_hours": 8,
        "sessions": [
            {
                "id": "aaaaaaaa-0000-0000-0000-000000000001",
                "title": "分析值得终身持有的十家公司是否合理",
                "custom_title": None,
                "effective_title": "分析值得终身持有的十家公司是否合理",
                "date": "2026-11-23",
                "mmdd": "1123",
                "date_code": "20261123",
                "conforms": False,
                "cwd": "/workspace/a",
                "first_user_message": "十家公司 股息股 护城河",
            },
            {
                "id": "aaaaaaaa-0000-0000-0000-000000000002",
                "title": "分析 nanobot 主代理与子代理区别",
                "custom_title": None,
                "effective_title": "分析 nanobot 主代理与子代理区别",
                "date": "2026-11-09",
                "mmdd": "1109",
                "date_code": "20261109",
                "conforms": False,
                "cwd": "/workspace/b",
                "first_user_message": "深度分析 Main Agent 和 Subagent 区别",
            },
            {
                "id": "aaaaaaaa-0000-0000-0000-000000000003",
                "title": "重试请求",
                "custom_title": None,
                "effective_title": "重试请求",
                "date": "2025-11-28",
                "mmdd": "1128",
                "date_code": "20251128",
                "conforms": False,
                "cwd": "/workspace/c",
                "first_user_message": "帮我分析这个 skill 并给出客户评价",
            },
            {
                "id": "aaaaaaaa-0000-0000-0000-000000000004",
                "title": "成都旅游行程规划",
                "custom_title": None,
                "effective_title": "成都旅游行程规划",
                "date": "2026-07-25",
                "mmdd": "0725",
                "date_code": "20260725",
                "conforms": False,
                "cwd": "/workspace/d",
                "first_user_message": "规划一下成都之旅",
            },
        ],
    }


class ClassifyTests(unittest.TestCase):
    def test_financial_exception(self):
        label, _ = classify("分析值得终身持有的十家公司是否合理")
        self.assertEqual(label, "财务")

    def test_research_not_financial(self):
        label, _ = classify("分析 nanobot 主代理与子代理区别")
        self.assertEqual(label, "研究")

    def test_repair_priority(self):
        label, _ = classify("修复订单支付超时异常")
        self.assertEqual(label, "修复")

    def test_life_type(self):
        label, _ = classify("成都旅游行程规划")
        self.assertEqual(label, "生活")

    def test_fallback(self):
        label, _ = classify("随便写点什么")
        self.assertEqual(label, "其他")


class CleanTopicTests(unittest.TestCase):
    def test_strips_existing_prefix(self):
        self.assertEqual(clean_topic("1128｜功能｜ECC 仓库安装评估", 20), "ECC 仓库安装评估")

    def test_strips_skill_prefix_and_url(self):
        text = '@skill:"AI HOT" https://example.com/a 生成日报'
        self.assertNotIn("https", clean_topic(text, 20))
        self.assertNotIn("@skill", clean_topic(text, 20))

    def test_strips_filler(self):
        self.assertEqual(clean_topic("帮我分析一下这个 skill", 20), "分析一下这个 skill")

    def test_truncates(self):
        self.assertEqual(len(clean_topic("一二三四五六七八九十一二三四五六七八九", 8)), 8)


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sessions_path = Path(self.tmp.name) / "sessions.json"
        self.sessions_path.write_text(
            json.dumps(synthetic_sessions(), ensure_ascii=False), encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def proposals(self, *extra):
        proc = run_script("propose_titles.py", "--input", str(self.sessions_path), *extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_default_date_is_yyyymmdd(self):
        result = self.proposals()
        self.assertEqual(result["date_format"], "YYYYMMDD")
        for proposal in result["proposals"]:
            self.assertNotIn("format_invalid", proposal["review_notes"])
        self.assertTrue(result["proposals"][0]["suggested_title"].startswith("20261123｜"))

    def test_use_year_flag_is_noop(self):
        result = self.proposals("--use-year")
        for proposal in result["proposals"]:
            self.assertNotIn("format_invalid", proposal["review_notes"])
        self.assertTrue(result["proposals"][0]["suggested_title"].startswith("20261123｜"))

    def test_prefix_not_stacked_on_rerun(self):
        data = synthetic_sessions()
        for session in data["sessions"]:
            session["effective_title"] = "20261128｜功能｜" + session["title"]
        self.sessions_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = self.proposals()
        for proposal in result["proposals"]:
            self.assertEqual(proposal["suggested_title"].count("｜"), 2)

    def test_duplicate_detection(self):
        data = synthetic_sessions()
        data["sessions"][1]["effective_title"] = data["sessions"][0]["effective_title"]
        self.sessions_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = self.proposals()
        flagged = [p for p in result["proposals"] if "duplicate_title_same_day" in p["review_notes"]]
        self.assertEqual(len(flagged), 0)


class SessionStartHookTests(unittest.TestCase):
    def invoke(self, payload):
        proc = run_script(
            "session_start_hook.py", stdin=json.dumps(payload, ensure_ascii=False)
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_wrong_event_passes_through(self):
        result = self.invoke({"session_id": "x", "hook_event_name": "Stop"})
        self.assertEqual(result, {"continue": True})

    def test_missing_transcript_passes_through(self):
        result = self.invoke({
            "session_id": "x", "hook_event_name": "SessionStart", "source": "startup"
        })
        self.assertEqual(result, {"continue": True})

    def test_injects_rename_instruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            lines = [
                {"type": "message", "role": "user", "timestamp": 1764307200000,
                 "content": [{"type": "input_text",
                              "text": "<user_query>帮我分析这个 skill 并给出评价</user_query>"}]},
            ]
            transcript.write_text(
                "\n".join(json.dumps(line, ensure_ascii=False) for line in lines),
                encoding="utf-8",
            )
            result = self.invoke({
                "session_id": "abc-123",
                "transcript_path": str(transcript),
                "hook_event_name": "SessionStart",
                "source": "startup",
            })
        self.assertTrue(result["continue"])
        context = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("workbuddy_app_set_conversation_title", context)
        self.assertIn('"abc-123"', context)
        self.assertIn("YYYYMMDD｜类型｜主题", context)
        self.assertIn("20251128", context)

    def test_does_not_hardcode_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text(json.dumps({
                "type": "message", "role": "user", "timestamp": 1764307200000,
                "content": [{"type": "input_text", "text": "比较 A 和 B"}],
            }, ensure_ascii=False), encoding="utf-8")
            result = self.invoke({
                "session_id": "abc-123",
                "transcript_path": str(transcript),
                "hook_event_name": "SessionStart",
                "source": "startup",
            })
        context = result["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn('title: "20', context)


class UniversalAdapterTests(unittest.TestCase):
    def test_claude_style_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proj"
            path.mkdir()
            transcript = path / "11111111-1111-1111-1111-111111111111.jsonl"
            lines = [
                {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-07-15T09:00:00.000Z"},
                {"type": "user", "message": {"role": "user", "content": "帮我分析 RAG 系统评估方案"},
                 "timestamp": "2026-07-15T09:16:36.744Z", "cwd": "D:\\proj"},
            ]
            transcript.write_text(
                "\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8"
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "list_sessions_universal.py"),
                 "--projects-dir", tmp],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["count"], 1)
            session = data["sessions"][0]
            self.assertEqual(session["date_code"], "20260715")
            self.assertIn("RAG", session["first_user_message"])
            self.assertTrue(session["title_is_heuristic"])

    def test_rename_plan_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "11111111-1111-1111-1111-111111111111.jsonl"
            path.write_text(
                json.dumps({"type": "user", "role": "user",
                            "content": [{"type": "input_text", "text": "hi"}],
                            "cwd": "D:\\proj", "timestamp": 1764307200000}, ensure_ascii=False),
                encoding="utf-8",
            )
            payload = {"id": "11111111-1111-1111-1111-111111111111",
                       "title": "20261128｜研究｜测试标题", "transcript_path": str(path)}
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "rename_session.py"), "--input", "-",
                 "--apply", "--source", "claude"],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)["results"][0]
            self.assertEqual(result["status"], "ok")
            self.assertTrue(Path(result["backup"]).is_file())
            text = path.read_text(encoding="utf-8")
            self.assertIn('"type": "custom-title"', text)
            self.assertIn('"type": "agent-name"', text)

    def test_rename_plan_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "22222222-2222-2222-2222-222222222222.jsonl"
            original = json.dumps({"type": "message", "role": "user",
                                   "content": [{"type": "input_text", "text": "hi"}]})
            path.write_text(original, encoding="utf-8")
            payload = {"id": "22222222-2222-2222-2222-222222222222",
                       "title": "20261128｜学习｜测试", "transcript_path": str(path)}
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "rename_session.py"), "--input", "-"],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), original)


class VerifyHookTests(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "verify_hook.py"), *args],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_checkpoint_and_verdict(self):
        state = ROOT / "hook_checkpoint.json"
        backup = state.read_text(encoding="utf-8") if state.is_file() else None
        try:
            proc = self.invoke("--checkpoint")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Checkpoint saved", proc.stdout)
            cp = json.loads(state.read_text(encoding="utf-8"))
            self.assertIn("marked_at", cp)
            result = self.invoke("--json")
            report = json.loads(result.stdout)
            self.assertIn(report["verdict"], ("OK", "NOT_FIRING"))
            self.assertIsNotNone(report["since"])
            self.assertIn("codebuddy", report["configs"])
        finally:
            if backup is None:
                state.unlink(missing_ok=True)
            else:
                state.write_text(backup, encoding="utf-8")

    def test_hook_logs_heartbeat(self):
        log = ROOT / "hook_runs.jsonl"
        backup = log.read_text(encoding="utf-8") if log.is_file() else None
        try:
            proc = run_script(
                "session_start_hook.py",
                stdin=json.dumps({"session_id": "hb-test", "hook_event_name": "SessionStart",
                                  "cwd": "C:/t"}),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = log.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[-1])
            self.assertEqual(record["session_id"], "hb-test")
            self.assertFalse(record["injected"])
            self.assertEqual(record["reason"], "no_first_message")
        finally:
            if backup is None:
                log.unlink(missing_ok=True)
            else:
                log.write_text(backup, encoding="utf-8")


class AutoNormalizeTests(unittest.TestCase):
    def build_projects(self, tmp):
        root = Path(tmp) / "claude" / "proj"
        root.mkdir(parents=True)
        path = root / "33333333-3333-3333-3333-333333333333.jsonl"
        lines = [
            {"type": "user", "role": "user",
             "content": [{"type": "input_text", "text": "帮我修复订单支付超时异常"}],
             "cwd": "D:\\proj", "timestamp": 1764307200000},
        ]
        path.write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8"
        )
        return path

    def invoke(self, projects_root, log_path, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "auto_normalize.py"),
             "--source", "claude", "--projects-root", str(projects_root),
             "--log", str(log_path), *extra],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.build_projects(tmp)
            old = datetime.now().timestamp() - 300
            os.utime(path, (old, old))
            original = path.read_text(encoding="utf-8")
            proc = self.invoke(tmp, Path(tmp) / "log.json", "--dry-run")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            log = json.loads((Path(tmp) / "log.json").read_text(encoding="utf-8"))
            self.assertEqual(log["results"][0]["status"], "would_rename")

    def test_apply_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.build_projects(tmp)
            old = datetime.now().timestamp() - 300
            os.utime(path, (old, old))
            proc = self.invoke(tmp, Path(tmp) / "log1.json", "--apply")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log1 = json.loads((Path(tmp) / "log1.json").read_text(encoding="utf-8"))
            self.assertEqual(log1["results"][0]["status"], "renamed")

            proc = self.invoke(tmp, Path(tmp) / "log2.json", "--apply")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log2 = json.loads((Path(tmp) / "log2.json").read_text(encoding="utf-8"))
            self.assertEqual(log2["summary"]["noncompliant"], 0)
            self.assertEqual(path.read_text(encoding="utf-8").count('"custom-title"'), 1)

    def test_skips_recently_modified_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.build_projects(tmp)
            proc = self.invoke(tmp, Path(tmp) / "log.json", "--apply")
            log = json.loads((Path(tmp) / "log.json").read_text(encoding="utf-8"))
            self.assertEqual(log["results"][0]["status"], "skipped_active")
            self.assertEqual(log["summary"]["skipped_active"], 1)
            self.assertNotIn('"custom-title"', path.read_text(encoding="utf-8"))

    def test_apply_after_quiet_period(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            path = self.build_projects(tmp)
            old = datetime.now().timestamp() - 300
            os.utime(path, (old, old))
            proc = self.invoke(tmp, Path(tmp) / "log.json", "--apply")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log = json.loads((Path(tmp) / "log.json").read_text(encoding="utf-8"))
            self.assertEqual(log["results"][0]["status"], "renamed")

    def test_active_heartbeat_skips(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            path = self.build_projects(tmp)
            old = datetime.now().timestamp() - 300
            os.utime(path, (old, old))
            meta_dir = Path(tmp) / "meta"
            meta_dir.mkdir()
            (meta_dir / "pid.json").write_text(json.dumps({
                "sessionId": "33333333-3333-3333-3333-333333333333",
                "lastHeartbeat": int(datetime.now().timestamp() * 1000),
            }), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "auto_normalize.py"),
                 "--source", "claude", "--projects-root", str(tmp),
                 "--sessions-dir", str(meta_dir),
                 "--log", str(Path(tmp) / "log.json"), "--apply"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log = json.loads((Path(tmp) / "log.json").read_text(encoding="utf-8"))
            self.assertEqual(log["results"][0]["status"], "skipped_active")

    def test_install_hook_multi_product(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            settings = home / ".claude" / "settings.json"
            settings.parent.mkdir()
            settings.write_text(json.dumps({"permissions": {"allow": []}}), encoding="utf-8")
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["USERPROFILE"] = str(home)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "install_hook.py"),
                 "--install", "--product", "claude"],
                capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(settings.read_text(encoding="utf-8"))
            self.assertIn("permissions", data)
            self.assertIn("hooks", data)


class InstallHookTests(unittest.TestCase):
    def invoke(self, *args, project_dir=None):
        env = os.environ.copy()
        if project_dir:
            env["CODEBUDDY_PROJECT_DIR"] = str(project_dir)
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "install_hook.py"), *args],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        return proc

    def test_check_and_install_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            check = self.invoke("--check", "--scope", "project", project_dir=project)
            self.assertEqual(check.returncode, 1)
            self.assertFalse(json.loads(check.stdout)["installed"])

            for _ in range(2):
                install = self.invoke("--install", "--scope", "project", project_dir=project)
                self.assertEqual(install.returncode, 0, install.stderr)

            settings = project / ".codebuddy" / "settings.json"
            data = json.loads(settings.read_text(encoding="utf-8"))
            entries = data["hooks"]["SessionStart"]
            self.assertEqual(len(entries), 1)
            self.assertIn("session_start_hook.py", entries[0]["hooks"][0]["command"])

            check = self.invoke("--check", "--scope", "project", project_dir=project)
            self.assertEqual(check.returncode, 0)

            uninstall = self.invoke("--uninstall", "--scope", "project", project_dir=project)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr)
            data = json.loads(settings.read_text(encoding="utf-8"))
            self.assertNotIn("hooks", data)

    def test_uninstall_preserves_other_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            settings_dir = project / ".codebuddy"
            settings_dir.mkdir()
            settings_file = settings_dir / "settings.json"
            settings_file.write_text(json.dumps({
                "hooks": {"SessionStart": [
                    {"hooks": [{"type": "command", "command": "echo other"}]}
                ]}
            }), encoding="utf-8")
            self.invoke("--install", "--scope", "project", project_dir=project)
            self.invoke("--uninstall", "--scope", "project", project_dir=project)
            data = json.loads(settings_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data["hooks"]["SessionStart"]), 1)
            self.assertIn("echo other", data["hooks"]["SessionStart"][0]["hooks"][0]["command"])


class ExecutionLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "log.json"
        self.results = Path(self.tmp.name) / "results.json"
        self.db = Path(self.tmp.name) / "fake.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, custom_title TEXT)")
        con.execute(
            "INSERT INTO sessions VALUES (?, ?, ?)",
            ("test-id-1", "old title", "new title"),
        )
        con.commit()
        con.close()
        self.results.write_text(json.dumps([
            {"id": "test-id-1", "original": "old title", "new": "new title", "status": "success"}
        ]), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def record(self):
        proc = run_script(
            "record_execution.py", "--log", str(self.log), "--batch", "1",
            "--results", str(self.results),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_record_and_verify(self):
        self.record()
        proc = run_script("record_execution.py", "--log", str(self.log), "--db", str(self.db), "--verify")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["ok"], 1)
        self.assertEqual(result["mismatch"], 0)

    def test_pending(self):
        self.record()
        proc = run_script("record_execution.py", "--log", str(self.log), "--pending")
        result = json.loads(proc.stdout)
        self.assertEqual(result["pending"], 0)

    def test_rollback_payload(self):
        self.record()
        proc = run_script("rollback.py", "--log", str(self.log), "--all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["payloads"][0]["conversationId"], "test-id-1")
        self.assertEqual(result["payloads"][0]["title"], "old title")


if __name__ == "__main__":
    unittest.main()
