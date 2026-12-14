"""Full Access approval mode: auto-approve everything except money, logins and tainted turns."""
from __future__ import annotations

import os
import json
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.approvals import Decision  # noqa: E402
from core.engine import Engine  # noqa: E402
from core.tooling import Risk, ToolContext  # noqa: E402


class FakeRun:
    def __init__(self, tainted: bool = False, stopped: bool = False):
        self.dry_run = False
        self.tainted = tainted
        self.trigger = "user"
        self.stop = threading.Event()
        if stopped:
            self.stop.set()
        self.status = ""

    def set_status(self, s: str) -> None:
        self.status = s


def risk(category: str, **kw) -> Risk:
    return Risk(category=category, summary=f"test {category}", details={}, **kw)


class FullAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZEROTHEBOT_HOME"] = tempfile.mkdtemp(prefix="ztapprove-")
        cls.eng = Engine()
        cls.eng.settings.set("notifications.toast", False)
        cls.eng.settings.set("memory.auto_reflect", False)
        cls.eng.start()

    @classmethod
    def tearDownClass(cls):
        cls.eng.stop()

    def new_bot(self, **kw):
        kw.setdefault("job", "Test job")
        return self.eng.bots.create(f"Fa{uuid.uuid4().hex[:6]}", **kw)

    def ctx_for(self, bot: dict, **run_kw) -> ToolContext:
        th = self.eng.threads.main_thread(bot["id"])
        return ToolContext(engine=self.eng, bot=bot, thread_id=th["id"], turn_id="t1", run=FakeRun(**run_kw))  # type: ignore[arg-type]

    def test_full_access_auto_approves_send(self):
        bot = self.new_bot(approval_mode="full_access")
        d = self.eng.approvals.request(self.ctx_for(bot), risk("send"), "tool", {})
        self.assertTrue(d.approved)
        self.assertEqual(d.decided_by, "full_access")
        rows = self.eng.approvals.list(status="auto_approved", bot_id=bot["id"])
        self.assertTrue(any(r["decided_by"] == "full_access" for r in rows))

    def test_money_logins_tainted_never_auto_still_ask(self):
        bot = self.new_bot(approval_mode="full_access")
        cases = [risk("purchase"), risk("login"), risk("send", never_auto=True)]
        for r in cases:
            d = self.eng.approvals.request(self.ctx_for(bot, stopped=True), r, "tool", {})
            self.assertFalse(d.approved, r.category)
            self.assertNotEqual(d.decided_by, "full_access")
        d = self.eng.approvals.request(self.ctx_for(bot, tainted=True, stopped=True), risk("send"), "tool", {})
        self.assertFalse(d.approved)
        self.assertNotEqual(d.decided_by, "full_access")

    def test_deployment_never_uses_full_access_or_remembered_allow(self):
        bot = self.new_bot(approval_mode="full_access")
        self.eng.approvals.create_rule(bot["id"], "deploy", "*")
        d = self.eng.approvals.request(self.ctx_for(bot, stopped=True), risk("deploy"), "engineering_deploy", {})
        self.assertFalse(d.approved)
        self.assertNotIn(d.decided_by, ("full_access", "rule", "auto_review"))

    def test_ask_mode_unchanged(self):
        bot = self.new_bot(approval_mode="ask")
        d = self.eng.approvals.request(self.ctx_for(bot, stopped=True), risk("send"), "tool", {})
        self.assertFalse(d.approved)

    def test_decide_full_access_flips_mode(self):
        bot = self.new_bot()
        ctx = self.ctx_for(bot)
        box: list = []
        t = threading.Thread(target=lambda: box.append(self.eng.approvals.request(ctx, risk("send"), "tool", {})), daemon=True)
        t.start()
        aid = ""
        deadline = time.time() + 15
        while time.time() < deadline and not aid:
            pend = self.eng.approvals.list(status="pending", bot_id=bot["id"])
            if pend:
                aid = pend[0]["id"]
            else:
                time.sleep(0.2)
        self.assertTrue(aid, "approval never reached pending")
        out = self.eng.approvals.decide(aid, True, full_access=True)
        self.assertEqual(out["status"], "approved")
        t.join(15)
        self.assertTrue(box and box[0].approved)
        self.assertEqual(self.eng.bots.get(bot["id"])["approval_mode"], "full_access")

    def test_connector_access_approval_cannot_enable_full_access(self):
        bot = self.new_bot(approval_mode="ask")
        thread = self.eng.threads.main_thread(bot["id"])
        aid = "access-" + uuid.uuid4().hex[:10]
        self.eng.db.insert("approvals", {
            "id": aid, "bot_id": bot["id"], "thread_id": thread["id"], "turn_id": "t-access",
            "category": "access", "tool": "request_access", "summary": "Grant connector access",
            "details": "{}", "status": "pending", "created_at": time.time(), "tainted": 0,
        })
        self.eng.approvals.decide(aid, True, full_access=True)
        self.assertEqual(self.eng.bots.get(bot["id"])["approval_mode"], "ask")

    def test_multi_connector_request_grants_only_selected_resources(self):
        bot = self.new_bot(approval_mode="ask")
        ctx = self.ctx_for(bot)
        tool = next(spec for spec in self.eng.builtin if spec.name == "request_access")
        with patch.object(self.eng.approvals, "request", return_value=Decision(True, answer=json.dumps(["plugin:gmail"]))) as ask:
            result = tool.handler(ctx, {"resources": ["gmail", "slack"], "reason": "Read new support messages."})
        details = ask.call_args.args[1].details
        self.assertEqual([r["resource"] for r in details["resources"]], ["plugin:gmail", "plugin:slack"])
        grants = self.eng.bots.get(bot["id"])["grants"]
        self.assertIn("plugin:gmail", grants)
        self.assertNotIn("plugin:slack", grants)
        self.assertIn("Skipped: Slack", result.text)

    def test_mode_validation(self):
        from core.bots import BotError  # noqa: E402

        bot = self.new_bot()
        self.eng.bots.update(bot["id"], approval_mode="full_access")
        self.assertEqual(self.eng.bots.get(bot["id"])["approval_mode"], "full_access")
        with self.assertRaises(BotError):
            self.eng.bots.update(bot["id"], approval_mode="nope")


if __name__ == "__main__":
    unittest.main()
