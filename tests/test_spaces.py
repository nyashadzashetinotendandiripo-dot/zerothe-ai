"""Saved native Spaces: CRUD, owner scoping, and rejection of executable UI."""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from core.engine import Engine  # noqa: E402
from service.server import create_app  # noqa: E402


class SpaceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZEROTHEBOT_HOME"] = tempfile.mkdtemp(prefix="zb-spaces-")
        cls.token = "spaces-api-test-token"
        cls.eng = Engine()
        cls.eng.settings.set("notifications.toast", False)
        cls.eng.settings.set("memory.auto_reflect", False)
        cls.eng.start()
        cls.client = TestClient(create_app(cls.eng, cls.token))
        cls.headers = {"Authorization": f"Bearer {cls.token}"}

    @classmethod
    def tearDownClass(cls):
        cls.eng.stop()

    def setUp(self):
        response = self.client.post("/api/bots", headers=self.headers, json={"name": "Space Bot " + uuid.uuid4().hex[:8]})
        self.assertEqual(response.status_code, 200, response.text)
        self.bot = response.json()
        self.thread = self.eng.threads.main_thread(self.bot["id"])["id"]

    def test_save_list_pin_and_delete_space(self):
        payload = {
            "title": "Study Planner",
            "description": "Track this week's study plan.",
            "bot_id": self.bot["id"],
            "thread_id": self.thread,
            "components": [{"type": "steps", "items": [{"label": "Review notes", "status": "pending"}]}],
            "pinned": True,
        }
        created = self.client.post("/api/spaces", headers=self.headers, json=payload)
        self.assertEqual(created.status_code, 200, created.text)
        space = created.json()
        self.assertEqual(space["components"][0]["type"], "steps")
        self.assertTrue(space["pinned"])

        rows = self.client.get("/api/spaces", headers=self.headers).json()["spaces"]
        self.assertTrue(any(row["id"] == space["id"] for row in rows))

        changed = self.client.put(f"/api/spaces/{space['id']}", headers=self.headers, json={"pinned": False})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertFalse(changed.json()["pinned"])

        deleted = self.client.delete(f"/api/spaces/{space['id']}", headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertFalse(any(row["id"] == space["id"] for row in self.client.get("/api/spaces", headers=self.headers).json()["spaces"]))

    def test_rejects_unknown_or_executable_component_types(self):
        for bad in ({"type": "html", "body": "<script>alert(1)</script>"}, {"type": "app", "components": []}):
            response = self.client.post("/api/spaces", headers=self.headers, json={"title": "Unsafe", "components": [bad]})
            self.assertEqual(response.status_code, 400, response.text)

    def test_requires_title_and_caps_components(self):
        self.assertEqual(self.client.post("/api/spaces", headers=self.headers, json={"title": " "}).status_code, 400)
        too_many = [{"type": "stats", "items": []} for _ in range(13)]
        self.assertEqual(self.client.post("/api/spaces", headers=self.headers, json={"title": "Too big", "components": too_many}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
