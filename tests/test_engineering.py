"""Isolation and ownership checks for the Admin Engineering Bot."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.db import Database
from core.engineering import Engineering, EngineeringError


class FakeEngine:
    def __init__(self, db):
        self.db = db
        self.settings = FakeSettings()
        # create_task gates on the admin cloud-agent policy (default on).
        self.admin = type("FakeAdmin", (), {"cloud_agent_enabled": staticmethod(lambda: True)})()


class FakeSettings:
    def get(self, key, default=None):
        return ""

    def set(self, key, value):
        return None


class EngineeringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        (self.root / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (self.root / "service").mkdir()
        (self.root / "service" / "server.py").write_text("# service\n", encoding="utf-8")
        (self.root / "core").mkdir()
        (self.root / "core" / "sample.py").write_text("value = 1\n", encoding="utf-8")
        (self.root / "rn-app").mkdir()
        (self.root / "rn-app" / "build.sh").write_text("#!/bin/sh\n# https://8765-build123456789abc.instabox.tech\n", encoding="utf-8")
        with mock.patch.dict("os.environ", {"ZEROTHEBOT_SOURCE_ROOT": str(self.root)}):
            import subprocess
            git_env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("GIT_CONFIG_")}
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, env=git_env)
            subprocess.run(["git", "config", "user.name", "test"], cwd=self.root, check=True, env=git_env)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=self.root, check=True, env=git_env)
            subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, env=git_env)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=self.root, check=True, env=git_env)
        self.env_patch = mock.patch.dict("os.environ", {
            "ZEROTHEBOT_SOURCE_ROOT": str(self.root),
            "ZEROTHEBOT_HOME": str(Path(self.temp.name) / "data"),
        })
        self.env_patch.start()
        self.db = Database(Path(self.temp.name) / "test.sqlite3")
        self.engine = Engineering(FakeEngine(self.db))
        self.owner = "admin@example.invalid"
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            self.db.insert("engineering_bots", {"bot_id": "eng1", "owner": self.owner, "created_at": 1})
            self.task = self.engine.create_task(self.owner, "eng1", "Fix sample")

    def tearDown(self):
        self.db.close()
        self.env_patch.stop()
        self.temp.cleanup()

    def test_workspace_is_a_private_copy_and_diff_shows_edits(self):
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            root = Path(self.db.one("SELECT workspace FROM engineering_tasks WHERE id=?", (self.task["id"],))["workspace"])
            self.assertNotEqual(root.resolve(), self.root.resolve())
            self.engine.write_file(self.task["id"], self.owner, "core/sample.py", "value = 2\n")
            diff = self.engine.diff(self.task["id"], self.owner)
            self.assertIn("value = 2", diff)
            self.assertEqual((self.root / "core" / "sample.py").read_text(encoding="utf-8"), "value = 1\n")

    def test_path_escape_and_secret_reads_are_blocked(self):
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            for path in ("../outside.txt", ".env", "settings/client_secret.json", ".git/config"):
                with self.subTest(path=path), self.assertRaises(EngineeringError):
                    self.engine.read_file(self.task["id"], self.owner, path)

    def test_read_file_returns_requested_line_range(self):
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            result = self.engine.read_file(self.task["id"], self.owner, "core/sample.py", start_line=1, line_count=1)
        self.assertIn("Lines 1-1", result)
        self.assertTrue(result.endswith("value = 1"))

    def test_engineering_task_is_scoped_to_its_chat(self):
        from types import SimpleNamespace
        self.db.execute("UPDATE engineering_tasks SET thread_id='thread-a' WHERE id=?", (self.task["id"],))
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            self.assertIn("core/sample.py", self.engine.list_files(self.task["id"], self.owner, thread_id="thread-a"))
            with self.assertRaises(EngineeringError):
                self.engine.read_file(self.task["id"], self.owner, "core/sample.py", thread_id="thread-b")
            tools = self.engine.tool_specs({"id": "eng1", "owner": self.owner})
            list_tool = next(t for t in tools if t.name == "engineering_list_tasks")
            same_chat = list_tool.handler(SimpleNamespace(thread_id="thread-a"), {})
            other_chat = list_tool.handler(SimpleNamespace(thread_id="thread-b"), {})
        self.assertIn(self.task["id"], same_chat.text)
        self.assertEqual(other_chat.text, "[]")

    def test_other_owner_cannot_read_or_write_task(self):
        with self.assertRaises(EngineeringError):
            self.engine.read_file(self.task["id"], "other@example.invalid", "core/sample.py")

    def test_workspace_creation_requires_registered_admin_bot(self):
        with self.assertRaises(EngineeringError):
            self.engine.create_task("admin@example.invalid", "ordinary-bot", "Nope")

    def test_workspace_quota_does_not_leak_across_chats(self):
        for n in range(3):
            self.db.insert("engineering_tasks", {
                "id": f"other{n}", "owner": self.owner, "bot_id": "eng1", "thread_id": "other-chat",
                "title": "Other chat task", "workspace": str(self.root), "status": "active",
                "created_at": 1, "updated_at": 1,
            })
        with mock.patch("core.engineering.auth.is_admin", return_value=True), \
             mock.patch.object(self.engine, "_git", return_value=""):
            task = self.engine.create_task(self.owner, "eng1", "Current chat task", thread_id="current-chat")
        row = self.db.one("SELECT thread_id FROM engineering_tasks WHERE id=?", (task["id"],))
        self.assertEqual(row["thread_id"], "current-chat")

    def test_workspace_quota_still_applies_inside_one_chat(self):
        for n in range(3):
            self.db.insert("engineering_tasks", {
                "id": f"current{n}", "owner": self.owner, "bot_id": "eng1", "thread_id": "current-chat",
                "title": "Current chat task", "workspace": str(self.root), "status": "active",
                "created_at": 1, "updated_at": 1,
            })
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            with self.assertRaisesRegex(EngineeringError, "three active engineering workspaces"):
                self.engine.create_task(self.owner, "eng1", "Over limit", thread_id="current-chat")

    def test_checks_fail_closed_when_isolation_is_unavailable(self):
        with mock.patch("core.engineering.auth.is_admin", return_value=True), \
             mock.patch.object(self.engine, "_sandbox_status", return_value=(False, "sandbox missing")):
            result = self.engine.run_check(self.task["id"], self.owner, "python_compile")
        self.assertEqual(result["status"], "failed")
        self.assertIn("sandbox missing", result["output"])

    def test_focused_command_runs_in_workspace_with_network_disabled(self):
        from types import SimpleNamespace
        row, root = self.engine._task(self.task["id"], self.owner)
        with mock.patch.object(self.engine, "_task", return_value=(row, root)), \
             mock.patch("core.engineering.os.name", "posix"), \
             mock.patch("core.sandbox_bwrap.wrap", return_value=["bwrap-test"]) as wrap, \
             mock.patch("core.engineering.subprocess.run",
                        return_value=SimpleNamespace(returncode=0, stdout="2 passed\n", stderr="")) as run:
            result = self.engine.run_command(self.task["id"], self.owner, "python -m pytest -q tests/test_sample.py", timeout=30)
        self.assertEqual(result["status"], "passed")
        self.assertIn("2 passed", result["output"])
        self.assertEqual(wrap.call_args.kwargs["workspace"], root)
        self.assertEqual(wrap.call_args.kwargs["network"], "none")
        self.assertEqual(run.call_args.kwargs["timeout"], 30)

    def test_focused_command_rejects_paths_outside_task(self):
        with self.assertRaises(EngineeringError):
            self.engine.run_command(self.task["id"], self.owner, "python -m pytest", cwd="../outside")

    def test_focused_command_is_unavailable_on_windows_host(self):
        result = self.engine.run_command(self.task["id"], self.owner, "python -m pytest")
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("Linux service sandbox", result["summary"])

    def test_engineering_bot_receives_focused_command_tool(self):
        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            specs = self.engine.tool_specs({"id": "eng1", "owner": self.owner})
        command = next(tool for tool in specs if tool.name == "engineering_run_command")
        self.assertIn("command", command.input_schema["properties"])
        self.assertIn("bubblewrap", command.description)

    def test_deploy_builds_and_publishes_only_after_check_is_current(self):
        import io
        from core import sandbox_cloud

        with mock.patch("core.engineering.auth.is_admin", return_value=True):
            self.engine.write_file(self.task["id"], self.owner, "core/sample.py", "value = 3\n")
            with self.assertRaises(EngineeringError):
                self.engine._changed_files(self.task["id"], self.owner)
            self.db.execute("UPDATE engineering_tasks SET last_check_status='passed' WHERE id=?", (self.task["id"],))

        calls = []

        class Client:
            base = "https://api.instabox.sh"
            def __init__(self, key, timeout):
                self.key, self.timeout = key, timeout
            def _headers(self, extra=None):
                return extra or {}
            def call(self, method, path, body=None, headers=None):
                calls.append((method, path, body))
                if "rn-app/build.sh" in str((body or {}).get("cmd", "")):
                    return {"exitCode": 0, "stdout": "sha256test  /tmp/apkserve/ZerotheBot.apk\n"}
                return {"exitCode": 0, "stdout": "ok\n"}

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False

        with mock.patch.object(sandbox_cloud, "api_key", return_value="test-key"), \
             mock.patch.object(sandbox_cloud, "Client", Client), \
             mock.patch("core.engineering.urllib.request.urlopen", return_value=Response()), \
             mock.patch("core.engineering.auth.is_admin", return_value=True):
            release = self.engine.deploy(self.task["id"], self.owner)

        self.assertEqual(release["sha256"], "sha256test")
        self.assertTrue(release["url"].endswith("/ZerotheBot.apk"))
        commands = [str((body or {}).get("cmd", "")) for _, _, body in calls]
        self.assertTrue(any("backup ready" in command for command in commands))
        self.assertTrue(any("rn-app/build.sh" in command for command in commands))
        self.assertTrue(any("BACKEND_RESTART_QUEUED" in command for command in commands))

    def test_release_tool_uses_non_skippable_deploy_approval_category(self):
        from core import sandbox_cloud
        from types import SimpleNamespace
        with mock.patch("core.engineering.auth.is_admin", return_value=True), \
             mock.patch.object(sandbox_cloud, "api_key", return_value="test-key"):
            self.db.execute("UPDATE engineering_tasks SET thread_id='thread-a' WHERE id=?", (self.task["id"],))
            self.engine.write_file(self.task["id"], self.owner, "core/sample.py", "value = 4\n")
            self.db.execute("UPDATE engineering_tasks SET last_check_status='passed' WHERE id=?", (self.task["id"],))
            tools = self.engine.tool_specs({"id": "eng1", "owner": self.owner})
            release = next(tool for tool in tools if tool.name == "engineering_deploy")
            risk = release.risk(SimpleNamespace(thread_id="thread-a"), {"task_id": self.task["id"]})
        self.assertEqual(risk.category, "deploy")
        self.assertTrue(risk.never_auto)


if __name__ == "__main__":
    unittest.main()
