"""X/Teams trigger entry points + approval expiry sweep (DB-level, no FastAPI).

Run directly: python tests/test_entrypoints_safety.py
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.approvals import ApprovalManager  # noqa: E402
from core.db import Database, new_id, now  # noqa: E402
from core.events import EventBus  # noqa: E402
from core.settings import Admin, Settings  # noqa: E402
from core.triggers import Triggers  # noqa: E402


class _Bots:
    def get(self, bot_id, owner=None):
        return {"id": bot_id, "name": "T", "owner": "owner@example.test"}


class _Engine:
    def __init__(self, db):
        self.db = db
        self.bots = _Bots()
        self.events = EventBus()
        self.log = None


class EntrypointsSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="zt-entry-")
        os.environ["ZEROTHEBOT_HOME"] = cls.tmp
        cls.db = Database(Path(cls.tmp) / "bot.db")
        cls.settings = Settings(cls.db)
        cls.admin = Admin(cls.settings)
        cls.events = EventBus()
        cls.eng = _Engine(cls.db)
        cls.triggers = Triggers(cls.eng)
        # A bot row the triggers reference.
        cls.db.insert("bots", {"id": "b1", "name": "T", "owner": "owner@example.test",
                               "created_at": now(), "updated_at": now()})
        cls.approvals = ApprovalManager(cls.db, cls.events, cls.settings, cls.admin)

    def test_x_crc_response(self):
        t = self.triggers.create("b1", "X mentions", provider="x", signing_secret="consumer-secret")
        got = self.triggers.crc_response(t["token"], "abc123")
        expected = base64.b64encode(hmac.new(b"consumer-secret", b"abc123", hashlib.sha256).digest()).decode()
        self.assertEqual(got, expected)

    def test_teams_clientstate_verification(self):
        t = self.triggers.create("b1", "Teams notes", provider="teams", signing_secret="graph-state")
        row = self.db.one("SELECT * FROM triggers WHERE id=?", (t["id"],))
        good = json.dumps({"clientState": "graph-state", "value": []}).encode()
        bad = json.dumps({"clientState": "wrong", "value": []}).encode()
        self.assertTrue(self.triggers.verify_signature(row, good, {}))
        self.assertFalse(self.triggers.verify_signature(row, bad, {}))

    def test_approval_expire_stale(self):
        old = new_id()
        fresh = new_id()
        ts = now()
        for aid, created in ((old, ts - 50 * 3600), (fresh, ts)):
            self.db.insert("approvals", {"id": aid, "bot_id": "b1", "thread_id": "", "turn_id": "",
                                         "category": "write", "tool": "t", "summary": "s", "details": "{}",
                                         "status": "pending", "created_at": created})
        self.settings.set("approval.timeout_min", 24)
        n = self.approvals.expire_stale()
        self.assertGreaterEqual(n, 1)
        self.assertEqual(self.db.one("SELECT status FROM approvals WHERE id=?", (old,))["status"], "expired")
        self.assertEqual(self.db.one("SELECT status FROM approvals WHERE id=?", (fresh,))["status"], "pending")

    def test_new_columns_exist(self):
        cols = {r[1] for r in self.db.conn.execute("PRAGMA table_info(routines)")}
        self.assertIn("needs_retest", cols)
        cols_p = {r[1] for r in self.db.conn.execute("PRAGMA table_info(pages)")}
        self.assertIn("share_token_hash", cols_p)
        self.assertIn("version", cols_p)
        names = {r["name"] for r in self.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("wallet_payments", "bot_email_aliases", "page_presence"):
            self.assertIn(t, names)
        cols_m = {r[1] for r in self.db.conn.execute("PRAGMA table_info(meetings)")}
        self.assertIn("consent_recorded", cols_m)
        self.assertIn("mode", cols_m)


if __name__ == "__main__":
    unittest.main(verbosity=2)
