"""Focused regression tests for JobHunt public-source reliability helpers."""
from __future__ import annotations

import tempfile
import unittest
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "jobhunt"))
from plugins.jobhunt import zbjh_common as common
from plugins.jobhunt import zbjh_search as search
from core import connector_runtime as runtime


class _Api:
    def __init__(self):
        self.calls = 0
        self.fail = False

    def http(self, ctx, method, url, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider unavailable")
        return {"jobs": [{"title": "Example role"}]}


class JobHuntReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="zttest-jobhunt-cache-"))
        self.ctx = SimpleNamespace(engine=SimpleNamespace(computer=SimpleNamespace(workspace=str(self.root))))
        self.api = _Api()
        common.set_api(self.api)

    def test_public_json_is_cached_per_workspace(self):
        first = common.fetch_json_cached(self.ctx, "https://example.test/jobs", params={"q": "python"})
        second = common.fetch_json_cached(self.ctx, "https://example.test/jobs", params={"q": "python"})
        self.assertEqual(first, second)
        self.assertEqual(self.api.calls, 1)
        self.assertTrue((self.root / common.CACHE_DIR / "source-health.json").parent.is_dir())

    def test_stale_cache_is_used_when_provider_fails(self):
        url = "https://example.test/jobs"
        common.fetch_json_cached(self.ctx, url)
        self.api.fail = True
        cache = next((self.root / common.CACHE_DIR).glob("*.json"))
        payload = common.load_json(cache, {})
        payload["fetched_at"] = 0
        common.save_json(cache, payload)
        stale = common.fetch_json_cached(self.ctx, url, ttl=1)
        self.assertTrue(stale.get("_stale"))
        self.assertEqual(stale["jobs"][0]["title"], "Example role")

    def test_source_is_cooled_after_three_failures(self):
        for _ in range(3):
            common.record_source_health(self.ctx, "flaky", False, "429")
        self.assertFalse(common.source_available(self.ctx, "flaky"))
        common.record_source_health(self.ctx, "flaky", True, method="api")
        self.assertTrue(common.source_available(self.ctx, "flaky"))

    def test_ats_adapter_accepts_provider_urls(self):
        self.assertEqual(search._provider_token("lever:shopify", "lever"), "shopify")
        self.assertEqual(search._provider_token("https://boards.greenhouse.io/stripe/jobs", "greenhouse"), "stripe")
        self.assertEqual(search._provider_token("https://jobs.ashbyhq.com/acme", "ashby"), "acme")

    def test_runtime_operation_and_webhook_deduplicate(self):
        claimed, _ = runtime.claim_operation(self.root, "demo", "one")
        self.assertTrue(claimed)
        claimed, previous = runtime.claim_operation(self.root, "demo", "one")
        self.assertFalse(claimed)
        self.assertEqual(previous["status"], "in_progress")
        runtime.finish_operation(self.root, "demo", "one", "completed", {"ok": True})
        self.assertFalse(runtime.claim_operation(self.root, "demo", "one")[0])
        self.assertTrue(runtime.record_event(self.root, "whatsapp", "evt-1", {"type": "message"}))
        self.assertFalse(runtime.record_event(self.root, "whatsapp", "evt-1", {"type": "message"}))


if __name__ == "__main__":
    unittest.main()
