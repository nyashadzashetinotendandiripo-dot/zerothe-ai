"""Local-computer, team sharing, proxy and governance surfaces (no FastAPI needed).

Run directly: python tests/test_local_team_governance.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.bots import BotError, Bots  # noqa: E402
from core.db import Database, new_id  # noqa: E402
from core.events import EventBus  # noqa: E402
from core.settings import Admin, Settings  # noqa: E402


class LocalTeamGovernanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="zt-localteam-")
        os.environ["ZEROTHEBOT_HOME"] = cls.tmp
        cls.db = Database(Path(cls.tmp) / "bot.db")
        cls.settings = Settings(cls.db)
        cls.admin = Admin(cls.settings)
        cls.bots = Bots(cls.db, cls.settings, cls.admin, EventBus())
        cls.owner = "owner@example.test"
        cls.member = "teammate@example.test"
        cls.bot = cls.bots.create("Shared Bot", owner=cls.owner)
        ts = time.time()
        cls.db.insert("teammate_members", {"id": new_id(), "owner": cls.owner, "member": cls.member,
                                           "role": "collaborator", "status": "active",
                                           "created_at": ts, "updated_at": ts})
        cls.db.insert("local_computers", {"id": "lc-1", "owner": cls.owner, "name": "Laptop",
                                          "platform": "Windows", "token_hash": "x", "permission": "ask",
                                          "status": "active", "last_seen": ts, "created_at": ts, "updated_at": ts})

    def test_new_tables_exist(self):
        names = {r["name"] for r in self.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("local_computers", "local_pair_codes", "local_computer_commands",
                  "teammate_members", "teammate_threads", "teammate_messages", "bot_shares"):
            self.assertIn(t, names)

    def test_bot_visible_only_after_share(self):
        self.assertIsNone(self.bots.get(self.bot["id"], owner=self.member))
        self.bots.share(self.bot["id"], self.owner, self.member, "collaborator")
        seen = self.bots.get(self.bot["id"], owner=self.member)
        self.assertIsNotNone(seen)
        self.assertEqual(self.bots.role_for(self.bot["id"], self.member), "collaborator")
        self.assertEqual(self.bots.role_for(self.bot["id"], self.owner), "owner")
        intruder = self.bots.get(self.bot["id"], owner="stranger@example.test")
        self.assertIsNone(intruder)

    def test_proxy_validation(self):
        self.settings.set("admin.policy_override", {})
        self.admin.reload()
        ok = self.bots.update(self.bot["id"], owner=self.owner, net_proxy="socks5://127.0.0.1:1080")
        self.assertEqual(ok["net_proxy"], "socks5://127.0.0.1:1080")
        with self.assertRaises(BotError):
            self.bots.update(self.bot["id"], owner=self.owner, net_proxy="ftp://127.0.0.1:21")
        with self.assertRaises(BotError):
            self.bots.update(self.bot["id"], owner=self.owner, net_proxy="not a url")

    def test_governance_override_tightens_only(self):
        self.settings.set("admin.policy_override", {
            "team_policy": {"sharing_enabled": False, "max_members": 3},
            "local_policy": {"enabled": False, "max_timeout_seconds": 120},
            "meeting_policy": {"join_enabled": False},
            "network_policy": {"mode": "open", "allow": [], "deny": [], "proxy_enabled": False},
        })
        self.admin.reload()
        self.assertFalse(self.admin.team_sharing_enabled())
        self.assertEqual(self.admin.team_max_members(), 3)
        self.assertFalse(self.admin.local_computers_enabled())
        self.assertEqual(self.admin.local_max_timeout(), 120)
        self.assertFalse(self.admin.meeting_join_enabled())
        self.assertFalse(self.admin.proxy_enabled())
        with self.assertRaises(BotError):
            self.bots.update(self.bot["id"], owner=self.owner, net_proxy="http://127.0.0.1:8080")


if __name__ == "__main__":
    unittest.main(verbosity=2)
