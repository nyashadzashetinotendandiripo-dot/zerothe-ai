"""Live connector resolution for the 4,722-entry catalogue.

The catalogue is a directory: names, publishers and (sometimes) endpoints. This
module turns a directory entry into something the app can actually connect:

  * ``probe(url)``       — real MCP handshake (initialize + tools/list)
  * ``classify(entry)``  — ready / needs_auth / needs_credentials / blocked / dead
  * ``resolve(name)``    — look the vendor up in the official MCP Registry
  * ``endpoint_allowed`` — refuse lookalike third-party proxies

Status meanings
---------------
ready        handshake succeeded without credentials; one-tap connect works
needs_auth   server sent an OAuth 401 challenge with protected-resource metadata
needs_credentials server requires a static authorization header or API token
unverified   endpoint exists but could not be proven to belong to the vendor
blocked      endpoint host is not the vendor's (impersonation / gateway risk)
dead         host gone, timeout, 404/405
no_endpoint  directory-only entry: nothing to connect to
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse, urlunparse

UA = "ZerotheBot-connectors/1.0"
REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"

# Hosts that front other vendors' APIs. Connecting through them hands data to a
# third party, so they never count as a vendor endpoint.
GATEWAY_HOSTS = {
    "pipeworx.io", "achromat.ai", "hasdata.com", "jojapi.com", "3dstudio.co",
    "bjjsquare.com", "mcp.close.city", "silent-sky-6573.workers.dev",
    "nolimit-observatory.workers.dev", "mcp.fetch.ai", "agent-observatory-sensor.nolimit-observatory.workers.dev",
    "waystation.ai", "insightfulmcp.com", "kipper.com",
}

# Hosting platforms: a subdomain here is somebody's deployment, not the
# platform vendor's own MCP server.
PLATFORM_SUFFIXES = {
    "netlify.app", "vercel.app", "railway.app", "workers.dev", "fly.dev",
    "onrender.com", "supabase.co", "herokuapp.com", "web.app", "pages.dev",
    "github.io", "azurewebsites.net", "run.app", "glitch.me", "replit.app",
    "deno.dev", "ngrok.io", "ngrok-free.app", "lovable.app", "bolt.host",
}

COMPOUND_TLDS = {"co.uk", "co.za", "com.au", "co.jp", "com.br", "co.in", "com.mx"}


def registrable(host: str) -> str:
    """Return the registrable label(s) without the public suffix."""
    host = (host or "").lower().strip(".")
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in COMPOUND_TLDS:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else parts[0]


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def endpoint_allowed(url: str, name: str = "", vendor_urls: list[str] | None = None,
                     strict: bool = True) -> tuple[bool, str]:
    """Is ``url`` plausibly owned by the vendor called ``name``?

    Returns (allowed, reason). Errs on the side of blocking: an endpoint only
    passes when its registrable domain matches the vendor name, or when the
    official registry says the vendor's website host matches. ``strict=False``
    still refuses gateways and platform deployments but accepts an endpoint
    that was paired with the vendor by the source directory itself.
    """
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False, "no host"
    if any(host == g or host.endswith("." + g) for g in GATEWAY_HOSTS):
        return False, f"third-party gateway host {host}"
    if any(host == p or host.endswith("." + p) for p in PLATFORM_SUFFIXES):
        return False, f"platform deployment host {host}"
    if not url.startswith("https://"):
        return False, "not https"
    if not strict:
        return True, "directory-paired endpoint"

    expected = registrable(host)
    s = slug(name)
    if not s:
        return True, "no name to compare"
    if expected == s or expected.startswith(s + "-") or expected == s + "app":
        return True, "vendor domain"
    for vendor in vendor_urls or []:
        vhost = (urlparse(vendor).hostname or "").lower()
        if vhost and (host == vhost or host.endswith("." + vhost)):
            return True, f"registry website {vhost}"
    return False, f"host {host} does not belong to {name}"


def _post(url: str, payload: dict, session: str = "", timeout: float = 12.0):
    body = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": UA,
    }
    if session:
        headers["Mcp-Session-Id"] = session
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(200_000).decode("utf-8", "replace")
        return r.status, dict(r.headers), raw


def _json_from(raw: str) -> dict | None:
    """Parse a JSON body or the last JSON object in an SSE stream."""
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except ValueError:
            pass
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except ValueError:
                    continue
    return None


def _auth_method(headers) -> str:
    """Classify auth only when a server gives us a usable HTTP challenge.

    MCP OAuth discovery starts from the protected-resource metadata URL in the
    RFC 9728 Bearer challenge. Other schemes require credentials supplied by
    the account owner; treating every 401 as OAuth sends API-key servers into a
    sign-in flow that cannot work.
    """
    challenge = ""
    if headers is not None:
        try:
            challenge = str(headers.get("WWW-Authenticate") or headers.get("www-authenticate") or "")
        except Exception:  # noqa: BLE001
            pass
    if re.search(r"\bresource_metadata\s*=", challenge, re.I):
        return "oauth"
    for scheme, method in (("Bearer", "bearer"), ("Basic", "basic"), ("ApiKey", "apikey"), ("Token", "token")):
        if re.search(r"\b" + scheme + r"\b", challenge, re.I):
            return method
    return "unknown"


def _oauth_metadata(url: str, timeout: float = 8.0) -> dict | None:
    """Discover OAuth endpoints for an MCP resource before the user connects.

    MCP servers publish RFC 9728 protected-resource metadata. Some older
    servers omit the ``resource_metadata`` parameter from their 401 challenge,
    so we also try the two standard well-known locations. Only a document
    containing an authorization endpoint is accepted; API-key pages and HTML
    login pages are ignored.
    """
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    origin = urlunparse((parsed.scheme, parsed.netloc, "", "", "", ""))
    base_path = parsed.path.rstrip("/")
    candidates = [
        origin + "/.well-known/oauth-protected-resource" + (base_path or ""),
        origin + "/.well-known/oauth-protected-resource",
        origin + "/.well-known/oauth-authorization-server" + (base_path or ""),
        origin + "/.well-known/oauth-authorization-server",
    ]
    seen = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            req = urllib.request.Request(candidate, headers={"Accept": "application/json", "User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                if int(getattr(response, "status", 200) or 200) >= 400:
                    continue
                doc = json.loads(response.read(80_000).decode("utf-8", "replace"))
            if not isinstance(doc, dict):
                continue
            auth = str(doc.get("authorization_endpoint") or "").strip()
            token = str(doc.get("token_endpoint") or "").strip()
            if auth.startswith("https://"):
                return {"authorization_endpoint": auth, "token_endpoint": token,
                        "registration_endpoint": str(doc.get("registration_endpoint") or ""),
                        "scopes_supported": doc.get("scopes_supported") or [], "source": candidate}
        except Exception:  # noqa: BLE001 - discovery is best effort
            continue
    return None


def probe(url: str, timeout: float = 12.0) -> dict:
    """Perform a real MCP handshake. Never raises."""
    out = {"ok": False, "auth": None, "auth_method": "", "tools": 0, "error": ""}
    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "ZerotheBot", "version": "1.0"},
        },
    }
    try:
        status, headers, raw = _post(url, init, timeout=timeout)
    except urllib.error.HTTPError as e:
        out["auth"] = e.code in (401, 403)
        if out["auth"]:
            out["auth_method"] = _auth_method(e.headers)
            if out["auth_method"] in ("oauth", "bearer", "unknown"):
                out["oauth_metadata"] = _oauth_metadata(url)
                if out["oauth_metadata"]:
                    out["auth_method"] = "oauth"
        out["error"] = f"http {e.code}"
        return out
    except Exception as e:  # noqa: BLE001
        out["error"] = type(e).__name__
        return out

    doc = _json_from(raw)
    if status >= 400:
        out["auth"] = status in (401, 403)
        if out["auth"]:
            out["auth_method"] = _auth_method(headers)
            if out["auth_method"] in ("oauth", "bearer", "unknown"):
                out["oauth_metadata"] = _oauth_metadata(url)
                if out["oauth_metadata"]:
                    out["auth_method"] = "oauth"
        out["error"] = f"http {status}"
        return out
    if not doc or ("result" not in doc and "error" not in doc):
        out["error"] = "not an MCP response"
        return out
    if "error" in doc:
        out["error"] = str(doc["error"].get("message", "rpc error"))[:120]
        return out

    out["ok"] = True
    session = headers.get("Mcp-Session-Id") or headers.get("mcp-session-id") or ""
    try:
        _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session, timeout=timeout)
    except Exception:  # noqa: BLE001
        pass
    try:
        _, _, raw2 = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, session, timeout=timeout)
        doc2 = _json_from(raw2) or {}
        tools = ((doc2.get("result") or {}).get("tools")) or []
        if isinstance(tools, list):
            out["tools"] = len(tools)
    except Exception:  # noqa: BLE001
        pass
    return out


def classify(url: str, name: str, vendor_urls: list[str] | None = None) -> dict:
    allowed, why = endpoint_allowed(url, name, vendor_urls)
    if not allowed:
        return {"status": "blocked", "reason": why, "tools": 0}
    res = probe(url)
    if res["ok"]:
        return {"status": "ready", "reason": why, "tools": res["tools"]}
    if res["auth"]:
        if res.get("auth_method") == "oauth":
            return {"status": "needs_auth", "auth_method": "oauth", "oauth_metadata": res.get("oauth_metadata") or {}, "reason": why, "tools": 0}
        return {"status": "needs_credentials", "auth_method": res.get("auth_method") or "unknown",
                "reason": "The endpoint is live and requires credentials.", "tools": 0}
    return {"status": "dead", "reason": res["error"] or "unreachable", "tools": 0}


# --------------------------------------------------------------------- registry

def load_registry(path: Path | None = None) -> list[dict]:
    if path and path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return []
    return []


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def index_registry(servers: list[dict]) -> dict[str, dict]:
    """Map normalised titles and vendor domains to registry records."""
    idx: dict[str, dict] = {}
    for s in servers:
        for key in {_norm(s.get("title", "")), _norm((s.get("name") or "").split("/")[0])}:
            if key:
                idx.setdefault(key, s)
        host = urlparse(s.get("website") or "").hostname or ""
        if host:
            idx.setdefault("host:" + host.lower(), s)
    return idx


def resolve(name: str, idx: dict[str, dict]) -> dict | None:
    s = _norm(name)
    if not s:
        return None
    for key in (s, s.replace(" ", "")):
        hit = idx.get(key)
        if hit and hit.get("remotes"):
            return hit
    # fall back to a distinctive-domain match
    sq = slug(name)
    if len(sq) >= 5:
        hit = idx.get("host:" + sq + ".com") or idx.get("host:" + sq + ".io")
        if hit and hit.get("remotes"):
            return hit
    return None


def registry_remote(server: dict) -> str:
    for r in server.get("remotes") or []:
        url = str(r.get("url") or "")
        if url.startswith("https://"):
            return url
    return ""


def search_registry(name: str, limit: int = 6, timeout: float = 10.0) -> list[dict]:
    """Query the official registry for one vendor name."""
    import urllib.parse
    q = urllib.parse.urlencode({"search": str(name)[:100], "limit": max(1, min(limit, 12))})
    req = urllib.request.Request(REGISTRY + "?" + q, headers={"Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for item in payload.get("servers", []) or []:
        srv = item.get("server") or {}
        if srv.get("remotes"):
            out.append(srv)
    return out


def score_match(name: str, server: dict) -> float:
    """How confidently does a registry record represent this vendor?"""
    n = _norm(name)
    t = _norm(server.get("title", ""))
    if not n:
        return 0.0
    if t == n:
        return 1.0
    if t.startswith(n + " ") or t.startswith(n + ":"):
        return 0.8
    if n in t:
        return 0.6
    host = urlparse(server.get("website") or "").hostname or ""
    if host and registrable(host) == slug(name):
        return 0.9
    return 0.0


def best_match(name: str, servers: list[dict], minimum: float = 0.6) -> dict | None:
    best, top = None, 0.0
    for s in servers:
        sc = score_match(name, s)
        if sc > top and registry_remote(s):
            best, top = s, sc
    return best if top >= minimum else None


# ----------------------------------------------------------------------- catalog

LIVE_FILE = Path("rn-app/src/connectorLive.json")


class LiveIndex:
    """Persisted per-entry connection status, shared by API routes and the UI."""

    def __init__(self, path: Path, seed: Path | None = None,
                 catalog: dict | None = None):
        self.path = path
        self.catalog = catalog or {}
        self.data: dict = {"generated_at": 0, "counts": {}, "entries": {}}

        def _load(src: Path | None) -> dict:
            if not src or not src.is_file():
                return {}
            try:
                return json.loads(src.read_text(encoding="utf-8"))
            except ValueError:
                return {}

        seed_doc = _load(seed)
        seed_at = int(seed_doc.get("generated_at") or 0)
        live_doc = _load(path)

        # The shipped seed describes the catalogue as it is now.  The
        # persistent index accumulates verdicts over time, including ones for
        # rows that have since been pruned and impersonating endpoints that
        # were later blocked.  Keep a stored verdict only when it is genuinely
        # newer than the seed; otherwise the stale one silently overrides a
        # fresh, verified answer.
        merged: dict[str, dict] = {}
        for key, value in (seed_doc.get("entries") or {}).items():
            if isinstance(value, dict):
                merged[key] = value
        for key, value in (live_doc.get("entries") or {}).items():
            if not isinstance(value, dict):
                continue
            if key in merged:
                if int(value.get("checked_at") or 0) < seed_at:
                    continue
            elif int(value.get("checked_at") or 0) < seed_at:
                # Unknown to the seed and old: a leftover from a previous
                # catalogue, not something we verified today.
                continue
            merged[key] = value

        known = self._known_keys()
        for key, value in merged.items():
            if known is not None and key not in known:
                continue  # row was pruned from the shipped catalogue
            self.data["entries"][key] = value
        self.data["generated_at"] = max(seed_at, int(live_doc.get("generated_at") or 0))
        self.data["registry_servers"] = seed_doc.get(
            "registry_servers", live_doc.get("registry_servers", 0))

    def get(self, kind: str, cid: str) -> dict:
        return self.data["entries"].get(f"{kind}:{cid}") or {"status": "no_endpoint"}

    def _known_keys(self) -> set[str] | None:
        """Ids that still exist in the shipped catalogue, or None if unknown."""
        if not self.catalog:
            return None
        keys: set[str] = set()
        for kind in ("apps", "plugins", "mcps"):
            for e in self.catalog.get(kind) or []:
                cid = str(e.get("id") or "")
                if cid:
                    keys.add(f"{kind}:{cid}")
        return keys

    def put(self, kind: str, cid: str, value: dict) -> dict:
        self.data["entries"][f"{kind}:{cid}"] = value
        self.save()
        return value

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        by_kind: dict[str, dict[str, int]] = {}
        for key, v in self.data["entries"].items():
            status = str(v.get("status") or "no_endpoint")
            kind = key.split(":", 1)[0]
            counts[status] = counts.get(status, 0) + 1
            bucket = by_kind.setdefault(kind, {})
            bucket[status] = bucket.get(status, 0) + 1
        return {
            "generated_at": self.data.get("generated_at", 0),
            "registry_servers": self.data.get("registry_servers", 0),
            "counts": counts,
            # Report what is actually loaded, never a stale stored census.
            "by_kind": by_kind,
            "connectable": counts.get("ready", 0) + counts.get("needs_auth", 0) + counts.get("needs_credentials", 0),
        }

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, separators=(",", ":")), encoding="utf-8")
        except OSError:
            pass


def load_catalog(root: Path) -> dict:
    p = root / "rn-app" / "src" / "connectorCatalog.json"
    return json.loads(p.read_text(encoding="utf-8"))


def build_live(root: Path, registry_path: Path, out_path: Path | None = None,
               limit: int = 0, only: str = "") -> dict:
    """Resolve every catalogue entry to a live status. Returns the report."""
    cat = load_catalog(root)
    idx = index_registry(load_registry(registry_path))
    out: dict[str, dict] = {}
    counts: dict[str, int] = {}
    done = 0

    for kind in ("mcps", "plugins", "apps"):
        if only and only != kind:
            continue
        for e in cat.get(kind, []):
            done += 1
            if limit and done > limit:
                break
            name = e.get("name") or e.get("id") or ""
            reg = e.get("registry") or {}
            url = str(reg.get("endpoint") or "")
            vendor_urls = [str(e.get("sourceUrl") or "")]
            source = "catalog"

            if url:
                result = classify(url, name, vendor_urls)
            else:
                result = {"status": "no_endpoint", "reason": "directory entry", "tools": 0}

            # Directory-only or unusable endpoint: try the official registry.
            if result["status"] in ("no_endpoint", "dead", "blocked"):
                hit = resolve(name, idx)
                remote = registry_remote(hit) if hit else ""
                if remote:
                    r2 = classify(remote, name, [str(hit.get("website") or "")])
                    if r2["status"] in ("ready", "needs_auth"):
                        result, url, source = r2, remote, "registry"

            key = f"{kind}:{e.get('id')}"
            out[key] = {
                "status": result["status"],
                "endpoint": url,
                "transport": "streamable-http",
                "tools": result.get("tools", 0),
                "reason": result.get("reason", ""),
                "source": source,
                "checked_at": int(time.time()),
            }
            counts[result["status"]] = counts.get(result["status"], 0) + 1

    report = {
        "generated_at": int(time.time()),
        "registry_servers": len(idx),
        "counts": counts,
        "entries": out,
    }
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
        # Ship only entries that can do something; the rest stay "directory
        # only" by default, which keeps the phone bundle small.
        slim = {k: v for k, v in out.items() if v["status"] != "no_endpoint"}
        packed = {**report, "entries": slim, "packed": True}
        out_path.with_name("connectorLive.packed.json").write_text(
            json.dumps(packed, separators=(",", ":")), encoding="utf-8")
    return report


def find_entry(catalog: dict, kind: str, cid: str) -> dict | None:
    for e in catalog.get(kind, []):
        if str(e.get("id")) == str(cid):
            return e
    return None


def connect_spec(entry: dict, live: dict) -> dict:
    """The arguments ``McpManager.save`` needs to turn a listing into a server."""
    name = entry.get("name") or entry.get("id")
    endpoint = live.get("endpoint", "")
    transport = live.get("transport") or "streamable-http"
    if endpoint.rstrip("/").endswith("/sse"):
        transport = "sse"
    return {
        "name": name,
        "transport": transport,
        "url": endpoint,
        "enabled": True,
        "auth_mode": "oauth" if live.get("status") == "needs_auth" or live.get("auth_method") == "oauth" else "none",
        "oauth_metadata": live.get("oauth_metadata") or {},
    }
