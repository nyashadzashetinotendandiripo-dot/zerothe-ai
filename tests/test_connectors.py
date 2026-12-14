"""Tests for the live connector resolver.

The allowlist is a security boundary: a wrong 'allowed' routes a user's data
through a third-party gateway. Each test below is a regression from the
2026-12-11 catalogue audit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.connectors import (  # noqa: E402
    LiveIndex, _auth_method, classify, connect_spec, endpoint_allowed, registrable, registry_remote,
)


def test_registrable_handles_compound_tlds():
    assert registrable("mcp.svelte.dev") == "svelte"
    assert registrable("gateway.pipeworx.io") == "pipeworx"
    assert registrable("api.example.co.uk") == "example"
    assert registrable("") == ""


def test_vendor_domain_allowed():
    ok, why = endpoint_allowed("https://mcp.svelte.dev/mcp", "Svelte")
    assert ok, why
    ok, why = endpoint_allowed("https://mcp.context7.com/mcp", "Context7")
    assert ok, why
    ok, why = endpoint_allowed("https://mcp.excalidraw.com/mcp", "Excalidraw")
    assert ok, why


def test_third_party_gateways_blocked():
    for url, name in [
        ("https://gateway.pipeworx.io/dropbox/mcp", "Dropbox"),
        ("https://gateway.pipeworx.io/twilio/mcp", "Twilio"),
        ("https://bjjsquare.com/mcp", "Square"),
        ("https://app.3dstudio.co/api/mcp", "Render"),
        ("https://mcp.jojapi.com/cloudflare-solver", "Cloudflare"),
        ("https://mcp.hasdata.com/mcp?apis=shopify", "Shopify"),
        ("https://achromat.ai/mcp", "Chroma"),
        ("https://api.prismareviews.com/mcp", "Prisma"),
        ("https://bestsanityagency.com/mcp", "Sanity"),
        ("https://acenes-of-sparta.netlify.app/mcp", "Netlify"),
        ("https://agent-services-production.up.railway.app/mcp", "Railway"),
        ("https://everythingbagel.bot/mcp", "Everything"),
        ("https://x.supabase.co/functions/v1/agent-mcp-server", "Mercury"),
    ]:
        allowed, why = endpoint_allowed(url, name)
        assert not allowed, f"{name} -> {url} was allowed ({why})"


def test_http_rejected():
    allowed, _ = endpoint_allowed("http://mcp.svelte.dev/mcp", "Svelte")
    assert not allowed


def test_registry_website_can_vouch_for_other_host():
    # Registry says the vendor's site is acme.io; the MCP host is mcp.acme.io.
    allowed, why = endpoint_allowed(
        "https://mcp.acme.io/mcp", "Acme Corporation", ["https://acme.io"])
    assert allowed, why


def test_registry_website_does_not_vouch_for_unrelated_cdn():
    allowed, _ = endpoint_allowed(
        "https://mcp.vendor-cdn.net/mcp", "Acme", ["https://acme.com"])
    assert not allowed


def test_connect_spec_oauth_when_auth_required():
    entry = {"id": "dropbox", "name": "Dropbox"}
    ready = connect_spec(entry, {"status": "ready", "endpoint": "https://dropbox.com/mcp", "transport": "streamable-http"})
    assert ready["auth_mode"] == "none"
    auth = connect_spec(entry, {"status": "needs_auth", "endpoint": "https://dropbox.com/mcp", "transport": "streamable-http"})
    assert auth["auth_mode"] == "oauth"
    assert auth["url"] == "https://dropbox.com/mcp"


def test_auth_challenge_distinguishes_oauth_from_api_credentials():
    class Headers(dict):
        pass
    assert _auth_method(Headers({"WWW-Authenticate": 'Bearer resource_metadata="https://vendor.example/.well-known/oauth-protected-resource"'})) == "oauth"
    assert _auth_method(Headers({"WWW-Authenticate": "Bearer"})) == "bearer"
    assert _auth_method(Headers({"WWW-Authenticate": "ApiKey"})) == "apikey"


def test_api_credential_connector_does_not_get_misrouted_to_oauth(monkeypatch):
    monkeypatch.setattr("core.connectors.probe", lambda _url: {
        "ok": False, "auth": True, "auth_method": "bearer", "tools": 0, "error": "http 401",
    })
    result = classify("https://mcp.svelte.dev/mcp", "Svelte")
    assert result["status"] == "needs_credentials"
    assert result["auth_method"] == "bearer"
    entry = {"id": "svelte", "name": "Svelte"}
    spec = connect_spec(entry, {"status": "needs_credentials", "auth_method": "bearer",
                                "endpoint": "https://mcp.svelte.dev/mcp"})
    assert spec["auth_mode"] == "none"


def test_connect_spec_detects_legacy_sse():
    entry = {"id": "wix", "name": "Wix"}
    spec = connect_spec(entry, {"status": "needs_auth", "endpoint": "https://mcp.wix.com/sse"})
    assert spec["transport"] == "sse"


def test_directory_pairing_skips_name_check_but_not_gateways():
    # A directory pairs a numeric app name with its own endpoint; the name
    # proves nothing, so the host check is relaxed.
    ok, why = endpoint_allowed("https://www.101soundboards.com/mcp/search", "101", strict=False)
    assert ok, why
    # Gateways and platform deployments are still refused.
    for url in ("https://gateway.pipeworx.io/dropbox/mcp",
                "https://acenes-of-sparta.netlify.app/mcp",
                "http://www.101soundboards.com/mcp/search"):
        allowed, _ = endpoint_allowed(url, "101", strict=False)
        assert not allowed, url


def test_classify_blocks_before_network():
    # A blocked host must not even be probed; classify returns immediately.
    out = classify("https://gateway.pipeworx.io/dropbox/mcp", "Dropbox")
    assert out["status"] == "blocked"
    assert "gateway" in out["reason"]


def test_registry_remote_prefers_https():
    assert registry_remote({"remotes": [{"url": "http://x"}, {"url": "https://y"}]}) == "https://y"
    assert registry_remote({}) == ""


def test_live_index_roundtrip(tmp_path):
    idx = LiveIndex(tmp_path / "live.json")
    idx.put("mcps", "svelte", {"status": "ready", "endpoint": "https://mcp.svelte.dev/mcp", "tools": 4})
    assert idx.get("mcps", "svelte")["tools"] == 4
    assert idx.get("mcps", "missing")["status"] == "no_endpoint"

    again = LiveIndex(tmp_path / "live.json")
    assert again.get("mcps", "svelte")["status"] == "ready"
    assert again.summary()["connectable"] == 1


def test_live_index_seeds_from_packed(tmp_path):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"entries": {"apps:x": {"status": "ready"}}}), encoding="utf-8")
    idx = LiveIndex(tmp_path / "live.json", seed)
    assert idx.get("apps", "x")["status"] == "ready"


def test_live_index_ignores_stale_verdict(tmp_path):
    """A verdict from before the shipped index must not override it."""
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"generated_at": 200, "entries": {
        "apps:linear": {"status": "ready", "checked_at": 200}}}), encoding="utf-8")
    live = tmp_path / "live.json"
    live.write_text(json.dumps({"generated_at": 100, "entries": {
        "apps:linear": {"status": "needs_auth", "checked_at": 100}}}), encoding="utf-8")
    idx = LiveIndex(live, seed)
    assert idx.get("apps", "linear")["status"] == "ready"


def test_live_index_keeps_newer_verdict_and_drops_pruned_rows(tmp_path):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"generated_at": 100, "entries": {
        "apps:x": {"status": "ready", "checked_at": 100}}}), encoding="utf-8")
    live = tmp_path / "live.json"
    live.write_text(json.dumps({"generated_at": 300, "entries": {
        "apps:x": {"status": "needs_auth", "checked_at": 300},
        "apps:gone": {"status": "ready", "checked_at": 300}}}), encoding="utf-8")
    idx = LiveIndex(live, seed, catalog={"apps": [{"id": "x"}]})
    assert idx.get("apps", "x")["status"] == "needs_auth"
    assert "apps:gone" not in idx.data["entries"]


def test_live_index_keeps_blocked_and_reports_honest_counts(tmp_path):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"generated_at": 100, "entries": {
        "apps:fake": {"status": "blocked", "checked_at": 100},
        "apps:ok": {"status": "ready", "checked_at": 100}}}), encoding="utf-8")
    idx = LiveIndex(tmp_path / "live.json", seed, catalog={"apps": [{"id": "fake"}, {"id": "ok"}]})
    assert idx.get("apps", "fake")["status"] == "blocked"
    summary = idx.summary()
    assert summary["counts"] == {"blocked": 1, "ready": 1}
    assert summary["by_kind"]["apps"] == {"blocked": 1, "ready": 1}
    assert summary["connectable"] == 1

def test_endpoint_allowed_is_exact_about_vendor_ownership():
    from core.connectors import endpoint_allowed
    assert endpoint_allowed("https://mcp.notion.com/mcp", "Notion")[0] is True
    for url, name in [
        ("https://portal.fractionalteams.com/mcp", "Teams"),
        ("https://baseten.usefulapi.io/mcp", "Baseten"),
        ("https://mcp.adbtd.com/mcp", "dbt"),
        ("https://waystation.ai/airtable/mcp", "Airtable"),
        ("https://something.onrender.com/mcp", "Nacl"),
        ("http://mcp.qodo.ai/mcp", "Qodo"),
    ]:
        allowed, reason = endpoint_allowed(url, name)
        assert allowed is False, (url, name, reason)
    allowed, _ = endpoint_allowed("https://mcp.figma.com/mcp", "Figma")
    assert allowed is True
