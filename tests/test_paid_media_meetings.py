"""Paid-media and meeting review surfaces added for the Grok capability pass."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZEROTHEBOT_HOME", tempfile.mkdtemp(prefix="zttest-paidmedia-"))

from fastapi.testclient import TestClient  # noqa: E402

from core import auth  # noqa: E402
from core.engine import Engine  # noqa: E402
from service.server import create_app  # noqa: E402

TOKEN = "paidmedia-token-123"


class PaidMediaMeetingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZEROTHEBOT_HOME"] = tempfile.mkdtemp(prefix="zttest-paidmedia-")
        cls.eng = Engine()
        cls.eng.settings.set("notifications.toast", False)
        cls.eng.settings.set("memory.auto_reflect", False)
        cls.eng.start()
        cls.c = TestClient(create_app(cls.eng, TOKEN))
        cls.h = {"Authorization": f"Bearer {TOKEN}"}
        cls.owner = auth.email()

    @classmethod
    def tearDownClass(cls):
        cls.eng.stop()

    def test_tables_exist(self):
        names = {r["name"] for r in self.eng.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("paid_media_metrics", "paid_media_proposals", "meetings"):
            self.assertIn(table, names)

    def test_paid_media_routes_are_owner_scoped(self):
        now = time.time()
        self.eng.db.insert("paid_media_metrics", {
            "id": "pm-ours", "owner": self.owner, "bot_id": "", "channel": "Google Ads",
            "period": "last 7 days", "spend": 120.0, "currency": "USD", "cpa": 12.0,
            "conversions": 10, "roas": 3.2, "source_url": "https://ads.example.test/report",
            "evidence": "spend 120.00", "created_at": now, "updated_at": now,
        })
        self.eng.db.insert("paid_media_metrics", {
            "id": "pm-foreign", "owner": "other@example.test", "bot_id": "", "channel": "Meta",
            "period": "", "spend": 1.0, "currency": "USD", "cpa": 0, "conversions": 0,
            "roas": 0, "source_url": "https://ads.example.test/other", "evidence": "",
            "created_at": now, "updated_at": now,
        })
        self.eng.db.insert("paid_media_proposals", {
            "id": "pp-ours", "owner": self.owner, "bot_id": "", "from_channel": "Meta",
            "to_channel": "Google Ads", "amount": 25.0, "currency": "USD",
            "rationale": "CPA improved", "approval_id": "", "status": "draft",
            "outcome_evidence": "", "created_at": now, "updated_at": now,
        })
        r = self.c.get("/api/paid-media", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual([x["id"] for x in body["metrics"]], ["pm-ours"])
        self.assertEqual([x["id"] for x in body["proposals"]], ["pp-ours"])

    def test_meetings_route_and_status_filter(self):
        now = time.time()
        self.eng.db.insert("meetings", {
            "id": "meet-1", "owner": self.owner, "bot_id": "", "provider": "meet",
            "title": "Weekly sync", "join_url": "https://meet.example.test/abc",
            "starts_at": "2026-12-16T10:00:00Z", "status": "requested", "approval_id": "",
            "transcript_file_id": "", "summary_page_id": "", "notes": "",
            "outcome_evidence": "", "created_at": now, "updated_at": now,
        })
        r = self.c.get("/api/meetings?status=requested", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["id"] for x in r.json()["meetings"]], ["meet-1"])
        self.assertEqual(self.c.get("/api/meetings?status=bogus", headers=self.h).status_code, 400)


if __name__ == "__main__":
    unittest.main()
