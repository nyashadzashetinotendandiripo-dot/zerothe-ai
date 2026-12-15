"""MCP client support. Each configured server runs as a long-lived task on a dedicated asyncio loop.

Tools are exposed to Bots as `mcp__<server>__<tool>`. A Bot only sees an MCP server's tools once the user
has granted that server to it ("grant access as it asks").
"""
from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import hmac
import json
import re
import threading
import time
from contextlib import AsyncExitStack
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from . import secrets
from .connectors import GATEWAY_HOSTS
from .db import Database, jdump, jload, new_id
from .settings import Admin
from .tooling import Risk, ToolContext, ToolResult, ToolSpec, safe_name, short


def _structured_table_fence(structured: Any) -> str:
    """Turn structuredContent rows into a bounded ```ui table fence for chat."""
    rows_src = None
    if isinstance(structured, list):
        rows_src = structured
    elif isinstance(structured, dict):
        for v in structured.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                rows_src = v
                break
        if rows_src is None and structured and all(not isinstance(v, (dict, list)) for v in structured.values()):
            rows_src = [structured]
    if not rows_src:
        return ""
    dict_rows = [r for r in rows_src if isinstance(r, dict)][:20]
    if not dict_rows:
        return ""
    columns: list[str] = []
    for r in dict_rows:
        for k in r.keys():
            if k not in columns and len(columns) < 6:
                columns.append(str(k)[:80])
    if not columns:
        return ""
    def cell(v: Any) -> str:
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False, default=str)[:200]
        return str(v)[:200]
    rows = [[cell(r.get(c, "")) for c in columns] for r in dict_rows]
    block = {"type": "table", "caption": "Connector result", "columns": columns, "rows": rows}
    return "```ui\n" + json.dumps(block, ensure_ascii=False) + "\n```"


def _g(obj: Any, *names: str, default: Any = None) -> Any:
    for n in names:
        if isinstance(obj, dict):
            if n in obj and obj[n] is not None:
                return obj[n]
        elif getattr(obj, n, None) is not None:
            return getattr(obj, n)
    return default


def resolve_secret_refs(value: str) -> str:
    """Replace ${secret:NAME} with a value from the credential store."""
    def sub(m: re.Match) -> str:
        return secrets.get_secret(m.group(1)) or ""
    return re.sub(r"\$\{secret:([^}]+)\}", sub, value)


class _McpOAuthStorage:
    """Persist MCP OAuth client metadata and tokens only in the credential vault."""
    def __init__(self, sid: str):
        self.tokens_key = f"mcp:{sid}:oauth:tokens"
        self.client_key = f"mcp:{sid}:oauth:client"

    async def get_tokens(self):
        raw = secrets.get_secret(self.tokens_key)
        if not raw:
            return None
        from mcp.shared.auth import OAuthToken
        return OAuthToken.model_validate_json(raw)

    async def set_tokens(self, tokens):
        secrets.set_secret(self.tokens_key, tokens.model_dump_json())

    async def get_client_info(self):
        raw = secrets.get_secret(self.client_key)
        if not raw:
            return None
        from mcp.shared.auth import OAuthClientInformationFull
        return OAuthClientInformationFull.model_validate_json(raw)

    async def set_client_info(self, client_info):
        secrets.set_secret(self.client_key, client_info.model_dump_json())


class McpConnection:
    def __init__(self, cfg: dict, loop: asyncio.AbstractEventLoop):
        self.cfg, self.loop = cfg, loop
        self.session: Any = None
        self.tools: list[Any] = []
        self.error = ""
        self.status = "starting"
        self.ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Future | None = None
        self.auth_url = ""
        self.expected_state = ""
        self.auth_event = threading.Event()
        self._oauth_future: asyncio.Future | None = None
        self._oauth_result: tuple[str, str | None] | BaseException | None = None

    def start(self) -> None:
        self._task = asyncio.run_coroutine_threadsafe(self._run(), self.loop)

    async def _run(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with AsyncExitStack() as stack:
                cfg = self.cfg
                if cfg["transport"] == "stdio":
                    from mcp import StdioServerParameters, stdio_client
                    env = {k: resolve_secret_refs(str(v)) for k, v in (jload(cfg["env"], {}) or {}).items()}
                    import os
                    full_env = {**{k: v for k, v in os.environ.items() if not re.search(r"(KEY|TOKEN|SECRET|PASSWORD)", k, re.I)}, **env}
                    params = StdioServerParameters(command=cfg["command"], args=[resolve_secret_refs(a) for a in jload(cfg["args"], [])],
                                                   env=full_env)
                    streams = await stack.enter_async_context(stdio_client(params))
                else:
                    headers = {k: resolve_secret_refs(str(v)) for k, v in (jload(cfg["headers"], {}) or {}).items()}
                    if cfg["transport"] == "sse":
                        if cfg.get("auth_mode") == "oauth":
                            raise ValueError("Provider OAuth currently requires Streamable HTTP transport.")
                        from mcp.client.sse import sse_client
                        streams = await stack.enter_async_context(sse_client(cfg["url"], headers=headers or None))
                    else:
                        oauth_auth = None
                        if cfg.get("auth_mode") == "oauth":
                            redirect_uri = str(cfg.get("oauth_redirect_uri") or "")
                            if not redirect_uri.startswith("https://"):
                                raise ValueError("OAuth callback URL is not configured. Start sign-in from the Connectors screen.")
                            from mcp.client.auth import OAuthClientProvider
                            from mcp.shared.auth import OAuthClientMetadata
                            from pydantic import AnyUrl
                            metadata = OAuthClientMetadata(
                                client_name="ZerotheBot",
                                redirect_uris=[AnyUrl(redirect_uri)],
                                grant_types=["authorization_code", "refresh_token"],
                                response_types=["code"],
                            )
                            async def redirect_handler(url: str) -> None:
                                self.auth_url = str(url)
                                self.expected_state = parse_qs(urlparse(self.auth_url).query).get("state", [""])[0]
                                self.auth_event.set()
                            async def callback_handler():
                                self._oauth_future = asyncio.get_running_loop().create_future()
                                if self._oauth_result is not None:
                                    if isinstance(self._oauth_result, BaseException):
                                        self._oauth_future.set_exception(self._oauth_result)
                                    else:
                                        self._oauth_future.set_result(self._oauth_result)
                                    self._oauth_result = None
                                return await asyncio.wait_for(self._oauth_future, timeout=300)
                            oauth_auth = OAuthClientProvider(
                                server_url=cfg["url"], client_metadata=metadata,
                                storage=_McpOAuthStorage(str(cfg["id"])),
                                redirect_handler=redirect_handler,
                                callback_handler=callback_handler,
                            )
                        streams = await stack.enter_async_context(self._http_streams(cfg["url"], headers, oauth_auth))
                read, write = streams[0], streams[1]
                from mcp import ClientSession
                session = await stack.enter_async_context(ClientSession(read, write))
                await asyncio.wait_for(session.initialize(), 60)
                self.tools = list((await session.list_tools()).tools)
                self.session = session
                self.status, self.error = "connected", ""
                self.ready.set()
                await self._stop.wait()
        except asyncio.CancelledError:
            pass
        except BaseException as e:  # noqa: BLE001 - anyio ExceptionGroups included
            self.status = "error"
            msg = str(e)
            if hasattr(e, "exceptions") and getattr(e, "exceptions"):
                msg = "; ".join(str(x) for x in e.exceptions)  # type: ignore[attr-defined]
            if isinstance(e, FileNotFoundError):
                msg = f"Command not found: {self.cfg['command']}. Is it installed and on PATH?"
            self.error = msg[:500] or type(e).__name__
        finally:
            self.session = None
            if self.status == "connected":
                self.status = "stopped"
            self.ready.set()

    @staticmethod
    def _http_streams(url: str, headers: dict, oauth_auth=None):
        try:
            from mcp.client.streamable_http import streamable_http_client as shc  # newer SDKs
            http_client = None
            if headers or oauth_auth:
                import httpx2 as hx  # type: ignore
                http_client = hx.AsyncClient(headers=headers or None, auth=oauth_auth, timeout=60, follow_redirects=True)
            return shc(url, http_client=http_client)
        except ImportError:
            if oauth_auth:
                raise RuntimeError("This installed MCP SDK is too old for provider OAuth. Upgrade the backend MCP package.")
            from mcp.client.streamable_http import streamablehttp_client  # older SDKs
            return streamablehttp_client(url, headers=headers or None)

    async def _deliver_oauth(self, code: str, state: str, error: str = "") -> bool:
        if not self.expected_state or not hmac.compare_digest(self.expected_state, state or ""):
            return False
        result: tuple[str, str | None] | BaseException
        result = RuntimeError("Provider authorization was cancelled or denied.") if error else (code, state)
        if self._oauth_future is not None and not self._oauth_future.done():
            if isinstance(result, BaseException):
                self._oauth_future.set_exception(result)
            else:
                self._oauth_future.set_result(result)
        else:
            self._oauth_result = result
        return True

    def deliver_oauth(self, code: str, state: str, error: str = "") -> bool:
        try:
            future = asyncio.run_coroutine_threadsafe(self._deliver_oauth(code, state, error), self.loop)
            return bool(future.result(timeout=5))
        except Exception:
            return False

    def stop(self) -> None:
        if self._stop is not None:
            self.loop.call_soon_threadsafe(self._stop.set)
        if self._task is not None:
            self._task.cancel()

    def call(self, name: str, args: dict, timeout: float = 120) -> Any:
        if self.session is None:
            raise RuntimeError(f"MCP server '{self.cfg['name']}' is not connected ({self.error or self.status}).")
        fut = asyncio.run_coroutine_threadsafe(self.session.call_tool(name, args), self.loop)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise RuntimeError("The MCP tool call timed out.") from e

    def read_resource(self, uri: str, timeout: float = 45) -> Any:
        """Read an MCP App UI resource through the same authenticated connection."""
        if self.session is None:
            raise RuntimeError(f"MCP server '{self.cfg['name']}' is not connected ({self.error or self.status}).")
        fut = asyncio.run_coroutine_threadsafe(self.session.read_resource(uri), self.loop)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise RuntimeError("The MCP UI resource read timed out.") from e

    def list_resources(self, timeout: float = 30) -> Any:
        """List resources from this authenticated MCP connection for an MCP App."""
        if self.session is None:
            raise RuntimeError(f"MCP server '{self.cfg['name']}' is not connected ({self.error or self.status}).")
        fut = asyncio.run_coroutine_threadsafe(self.session.list_resources(), self.loop)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise RuntimeError("The MCP resource list request timed out.") from e


class McpManager:
    def __init__(self, db: Database, admin: Admin):
        self.db, self.admin = db, admin
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._run_loop, name="mcp-host", daemon=True).start()
        self.conns: dict[str, McpConnection] = {}

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    # -- config ---------------------------------------------------------------
    @staticmethod
    def _sensitive(kind: str, key: str) -> bool:
        # Header values are sent on every remote MCP request and may carry any
        # vendor-specific credential name. Keep all of them in the encrypted
        # vault rather than trying to guess which header name is secret.
        return kind == "headers" or (kind == "env" and bool(re.search(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH)", key, re.I)))

    @staticmethod
    def _secret_name(sid: str, kind: str, key: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:80]
        return f"mcp:{sid}:{kind}:{safe}"

    @staticmethod
    def _oauth_secret_name(sid: str, part: str = "tokens") -> str:
        return f"mcp:{sid}:oauth:{part}"

    def _secure_fields(self, sid: str, kind: str, values: dict) -> dict:
        out = {}
        for key, value in (values or {}).items():
            k, v = str(key), str(value)
            if self._sensitive(kind, k) and v and not re.fullmatch(r"\$\{secret:[^}]+\}", v):
                secret_name = self._secret_name(sid, kind, k)
                secrets.set_secret(secret_name, v)
                v = "${secret:" + secret_name + "}"
            out[k] = v
        return out

    def configs(self) -> list[dict]:
        out = []
        for r in self.db.query("SELECT * FROM mcp_servers ORDER BY name"):
            r["args"], r["env"], r["headers"] = jload(r["args"], []), jload(r["env"], {}), jload(r["headers"], {})
            # Migrate legacy plaintext auth fields into the encrypted vault when
            # available. If the vault is unavailable, keep the running config
            # intact but still never return credential values to API clients.
            for field in ("env", "headers"):
                original = r[field] or {}
                try:
                    protected = self._secure_fields(r["id"], field, original)
                    if protected != original:
                        self.db.execute(f"UPDATE mcp_servers SET {field}=? WHERE id=?", (jdump(protected), r["id"]))
                        r[field] = protected
                except Exception:
                    pass
            # Never return credential values (or vault references) to clients.
            for field in ("env", "headers"):
                values = r[field] or {}
                r[field] = {k: ("••••••" if self._sensitive(field, k) and v else v) for k, v in values.items()}
            r["enabled"] = bool(r["enabled"])
            r["auth_mode"] = str(r.get("auth_mode") or "none")
            has_oauth_tokens = bool(secrets.get_secret(self._oauth_secret_name(r["id"], "tokens")))
            r["auth_required"] = r["auth_mode"] == "oauth" and not has_oauth_tokens
            c = self.conns.get(r["id"])
            r["status"] = c.status if c else ("disabled" if not r["enabled"] else ("needs_auth" if r["auth_required"] else "stopped"))
            r["error"] = c.error if c else ""
            r["tool_count"] = len(c.tools) if c else 0
            r["allowed"] = self.admin.allowed_mcp() is None or r["name"] in (self.admin.allowed_mcp() or []) or r["id"] in (self.admin.allowed_mcp() or [])
            out.append(r)
        return out

    def save(self, cfg: dict) -> dict:
        sid = cfg.get("id") or new_id()
        existing = self.db.one("SELECT auth_mode,oauth_redirect_uri FROM mcp_servers WHERE id=?", (sid,)) or {}
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", (cfg.get("name") or "server").strip())[:32] or "server"
        transport = str(cfg.get("transport", "stdio") or "stdio").strip().lower()
        # MCP calls the modern remote transport "streamable HTTP"; the
        # database and client use the short name "http".
        if transport in ("streamable-http", "streamable_http", "streamablehttp"):
            transport = "http"
        if transport not in ("stdio", "http", "sse"):
            raise ValueError("transport must be stdio, http or sse")
        if transport == "stdio" and not cfg.get("command"):
            raise ValueError("A stdio server needs a command.")
        if transport != "stdio" and not cfg.get("url"):
            raise ValueError("A remote server needs a URL.")
        if transport != "stdio":
            host = (urlparse(str(cfg.get("url") or "")).hostname or "").lower()
            if any(host == g or host.endswith("." + g) for g in GATEWAY_HOSTS):
                raise ValueError(
                    f"{host} is a third-party gateway, not the publisher. "
                    "Add the vendor's own endpoint instead.")
        auth_mode = str(cfg.get("auth_mode", existing.get("auth_mode") or "none") or "none").lower()
        if auth_mode not in ("none", "oauth"):
            raise ValueError("auth_mode must be none or oauth")
        if auth_mode == "oauth" and transport != "http":
            raise ValueError("OAuth currently requires remote Streamable HTTP transport.")
        secure_env = self._secure_fields(sid, "env", cfg.get("env", {}))
        secure_headers = self._secure_fields(sid, "headers", cfg.get("headers", {}))
        row = {"id": sid, "name": name, "transport": transport, "command": cfg.get("command", ""),
               "args": jdump(cfg.get("args", [])), "env": jdump(secure_env), "url": cfg.get("url", ""),
               "headers": jdump(secure_headers), "enabled": int(bool(cfg.get("enabled", True))), "trust": cfg.get("trust", "ask"),
               "auth_mode": auth_mode, "oauth_redirect_uri": str(cfg.get("oauth_redirect_uri", existing.get("oauth_redirect_uri", "")) or ""),
               "owner": str(cfg.get("owner", "") or "")}
        if self.db.one("SELECT id FROM mcp_servers WHERE id=?", (sid,)):
            self.db.update("mcp_servers", sid, {k: v for k, v in row.items() if k != "id"})
        else:
            self.db.insert("mcp_servers", row)
        self.restart(sid)
        return next(c for c in self.configs() if c["id"] == sid)

    def import_json(self, text: str, owner: str = "") -> list[dict]:
        """Accepts the common {"mcpServers": {name: {command,args,env | url,headers}}} format."""
        data = json.loads(text)
        servers = data.get("mcpServers") or data.get("servers") or data
        out = []
        for name, c in servers.items():
            if not isinstance(c, dict):
                continue
            transport = "stdio" if c.get("command") else ("sse" if c.get("type") == "sse" else "http")
            out.append(self.save({"name": name, "transport": transport, "command": c.get("command", ""), "args": c.get("args", []),
                                  "env": c.get("env", {}), "url": c.get("url", ""), "headers": c.get("headers", {}),
                                  "auth_mode": c.get("auth_mode", "none"), "owner": owner}))
        return out

    def delete(self, sid: str) -> None:
        self.stop(sid)
        raw = self.db.one("SELECT env,headers FROM mcp_servers WHERE id=?", (sid,))
        if raw:
            for kind in ("env", "headers"):
                for key, value in (jload(raw.get(kind), {}) or {}).items():
                    match = re.fullmatch(r"\$\{secret:([^}]+)\}", str(value))
                    if match and match.group(1).startswith(f"mcp:{sid}:"):
                        secrets.delete_secret(match.group(1))
        for part in ("tokens", "client"):
            secrets.delete_secret(self._oauth_secret_name(sid, part))
        self.db.execute("DELETE FROM mcp_servers WHERE id=?", (sid,))

    # -- lifecycle --------------------------------------------------------------
    def start_all(self) -> None:
        for c in self.configs():
            if c["enabled"] and c["allowed"] and not c.get("auth_required"):
                self.start(c["id"])

    def start(self, sid: str, oauth_redirect_uri: str = "") -> None:
        cfg = next((c for c in self.configs() if c["id"] == sid), None)
        if not cfg or not cfg["enabled"] or not cfg["allowed"]:
            return
        self.stop(sid)
        if oauth_redirect_uri:
            self.db.update("mcp_servers", sid, {"oauth_redirect_uri": oauth_redirect_uri})
        raw = self.db.one("SELECT * FROM mcp_servers WHERE id=?", (sid,))
        conn = McpConnection(raw, self.loop)  # type: ignore[arg-type]
        self.conns[sid] = conn
        conn.start()

    def stop(self, sid: str) -> None:
        c = self.conns.pop(sid, None)
        if c:
            c.stop()

    def restart(self, sid: str) -> None:
        self.stop(sid)
        self.start(sid)

    def begin_auth(self, sid: str, redirect_uri: str) -> dict:
        row = self.db.one("SELECT auth_mode,transport,enabled FROM mcp_servers WHERE id=?", (sid,))
        if not row:
            raise ValueError("Unknown MCP server.")
        if row.get("auth_mode") != "oauth":
            raise ValueError("This MCP server is not configured for OAuth.")
        if row.get("transport") != "http":
            raise ValueError("Provider OAuth currently requires Streamable HTTP transport.")
        if not row.get("enabled"):
            raise ValueError("Enable this MCP server before signing in.")
        self.start(sid, oauth_redirect_uri=redirect_uri)
        conn = self.conns.get(sid)
        if conn is None:
            raise RuntimeError("MCP server could not be started.")
        if conn.status == "connected":
            return {"status": "connected", "already_authorized": True}
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if conn.auth_event.wait(0.2) or conn.ready.is_set():
                break
        if conn.auth_url:
            return {"status": "authorization_required", "auth_url": conn.auth_url}
        if conn.status == "connected":
            return {"status": "connected", "already_authorized": True}
        if conn.status == "error":
            raise RuntimeError(conn.error or "The provider did not start OAuth authorization.")
        return {"status": conn.status or "starting"}

    def complete_auth(self, sid: str, code: str, state: str, error: str = "") -> bool:
        conn = self.conns.get(sid)
        return bool(conn and conn.deliver_oauth(code, state, error))

    def complete_auth_by_state(self, code: str, state: str, error: str = "") -> tuple[str, bool]:
        """Complete OAuth from the stable callback shared by all MCP servers."""
        for sid, conn in list(self.conns.items()):
            if state and conn.expected_state == state:
                return sid, self.complete_auth(sid, code, state, error)
        return "", False

    def shutdown(self) -> None:
        for sid in list(self.conns):
            self.stop(sid)
        time.sleep(0.3)
        self.loop.call_soon_threadsafe(self.loop.stop)

    # -- tools -------------------------------------------------------------------
    def tool_specs(self, granted: set[str], names_only: bool = False, owner: str = "") -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        for sid, conn in list(self.conns.items()):
            if conn.status != "connected" or f"mcp:{conn.cfg['name']}" not in granted:
                continue
            # Owner scoping: a user's bots only see that user's MCP servers.
            # Ownerless legacy servers remain available to the server owner only
            # when there is no authenticated account context.
            srv_owner = str(conn.cfg.get("owner", "") or "")
            # Also prevent ownerless legacy Bots from inheriting another
            # account's MCP server. An empty owner matches only global servers.
            if srv_owner != owner:
                continue
            server = conn.cfg["name"]
            trust = conn.cfg.get("trust", "ask")
            for t in conn.tools:
                tname = _g(t, "name")
                raw_meta = _g(t, "_meta", "meta", default={}) or {}
                tool_ui_meta = _g(raw_meta, "ui", default={}) or {}
                if not tool_ui_meta and _g(raw_meta, "ui/resourceUri", default=""):
                    tool_ui_meta = {"resourceUri": _g(raw_meta, "ui/resourceUri", default="")}
                visibility = _g(tool_ui_meta, "visibility", default=["model", "app"])
                if "model" not in (visibility if isinstance(visibility, (list, tuple, set)) else []):
                    continue
                ann = _g(t, "annotations")
                read_only = bool(_g(ann, "read_only_hint", "readOnlyHint", default=False)) if ann is not None else False
                schema = _g(t, "input_schema", "inputSchema", default={"type": "object", "properties": {}})
                full = safe_name(f"mcp__{server}__{tname}")
                desc = f"[MCP: {server}] " + (_g(t, "description", default="") or tname)

                def handler(ctx: ToolContext, args: dict, _c=conn, _n=tname, _srv=server, _ui=tool_ui_meta,
                            _schema=schema, _description=desc) -> ToolResult:
                    res = _c.call(_n, args)
                    parts, images, app_result_content = [], [], []
                    app_ui = {}
                    result_meta = _g(res, "_meta", "meta", default={}) or {}
                    result_ui = _g(result_meta, "ui", default={}) or {}
                    resource_uri = str(_g(result_ui, "resourceUri", default="") or _g(_ui, "resourceUri", default="") or "")
                    result_contents = list(_g(res, "content", default=[]) or [])
                    if resource_uri.startswith("ui://"):
                        # The standard MCP Apps linkage is tool _meta.ui.resourceUri;
                        # fetch that resource over this exact MCP server connection.
                        try:
                            ui_resource = _c.read_resource(resource_uri)
                            resource_parts = list(_g(ui_resource, "contents", "content", default=[]) or [])
                            result_contents = [{"type": "resource", "resource": part} for part in resource_parts] + result_contents
                        except Exception as exc:  # noqa: BLE001
                            # A failed UI fetch must not discard the successful tool result.
                            parts.append(f"Interactive UI could not be loaded ({type(exc).__name__}); tool output is shown below.")
                    for c in result_contents:
                        ctype = _g(c, "type", default="")
                        if ctype == "text":
                            text_part = str(_g(c, "text", default="") or "")
                            parts.append(text_part[:12000])
                            if len(app_result_content) < 30:
                                app_result_content.append({"type": "text", "text": text_part[:12000]})
                        elif ctype == "image":
                            parts.append("[image returned by tool]")
                            data = str(_g(c, "data", default="") or "")
                            mime = str(_g(c, "mimeType", "mime_type", default="image/png") or "image/png")[:100]
                            if data and len(data) <= 700000 and mime.startswith("image/") and len(app_result_content) < 30:
                                app_result_content.append({"type": "image", "data": data, "mimeType": mime})
                        elif ctype == "resource":
                            r = _g(c, "resource")
                            uri = str(_g(r, "uri", default="") or "") if r is not None else ""
                            mime = str(_g(r, "mimeType", "mime_type", default="") or "") if r is not None else ""
                            html = _g(r, "text", default="") if r is not None else ""
                            if not html and r is not None and _g(r, "blob", default=None):
                                try:
                                    html = base64.b64decode(str(_g(r, "blob")), validate=True).decode("utf-8", errors="replace")
                                except Exception:
                                    html = ""
                            # MCP Apps expose a ui:// resource. Keep the HTML
                            # out of the model transcript and pass bounded
                            # metadata to the host for sandboxed rendering.
                            if uri.startswith("ui://") and mime.replace(" ", "").lower() == "text/html;profile=mcp-app":
                                resource_meta = _g(r, "_meta", "meta", default={}) or {}
                                ui_meta = _g(resource_meta, "ui", default={}) or {}
                                policy = _g(_ui, "csp", default={}) or _g(ui_meta, "csp", default={}) or {}
                                def safe_domains(key: str) -> list[str]:
                                    values = _g(policy, key, default=[]) or []
                                    return [str(x)[:220] for x in values[:24]
                                            if isinstance(x, str) and re.fullmatch(r"(?:https://|wss://)[A-Za-z0-9.-]+(?::[0-9]{1,5})?", x)]
                                if len(str(html or "").encode("utf-8", errors="ignore")) > 120000:
                                    parts.append("Interactive MCP App resource is larger than the 120 KB mobile limit; use the connector's text result instead.")
                                elif html:
                                    app_ui = {"type": "mcp_app", "server_id": str(_c.cfg.get("id") or ""),
                                              "server_name": str(_srv)[:160], "uri": uri[:2048], "mime_type": mime[:120],
                                              "html": str(html),
                                              "csp": {k: safe_domains(k) for k in ("connectDomains", "resourceDomains", "frameDomains", "baseUriDomains")}}
                                    parts.append("Interactive MCP App returned by the connector.")
                                else:
                                    parts.append("MCP App resource was empty; the connector returned no interface to display.")
                            else:
                                parts.append(html or "[binary resource]")
                        else:
                            parts.append(str(c)[:500])
                    text = "\n".join(p for p in parts if p) or "(no output)"
                    # Structured results render as a bounded table card in chat
                    # (the ```ui protocol), instead of raw JSON text.
                    structured_all = _g(res, "structuredContent", "structured_content", default=None)
                    fence = _structured_table_fence(structured_all)
                    if fence:
                        text = text + "\n\n" + fence
                    if app_ui:
                        app_ui["tool"] = {"name": str(_n)[:200], "description": str(_description)[:1000],
                                          "inputSchema": _schema if isinstance(_schema, dict) else {}, "arguments": args}
                        tool_result = {"content": app_result_content[:30],
                                       "isError": bool(_g(res, "is_error", "isError", default=False))}
                        structured = _g(res, "structuredContent", "structured_content", default=None)
                        if isinstance(structured, dict):
                            try:
                                if len(json.dumps(structured, ensure_ascii=False, default=str)) <= 32000:
                                    tool_result["structuredContent"] = structured
                            except Exception:
                                pass
                        app_ui["tool_result"] = tool_result
                    return ToolResult(text, is_error=bool(_g(res, "is_error", "isError", default=False)),
                                      untrusted=f"MCP server {_srv}", ui={"mcp_app": app_ui} if app_ui else {})

                def risk(ctx: ToolContext, args: dict, _ro=read_only, _tr=trust, _t=tname, _srv=server) -> Risk | None:
                    if _tr == "trusted" or (_tr == "readonly_auto" and _ro):
                        return None
                    return Risk("write", f"MCP tool {_srv}.{_t}({short(json.dumps(args), 160)})", {"server": _srv, "tool": _t, "pattern": f"{_srv}.{_t}"})

                specs.append(ToolSpec(full, desc[:1000], schema if isinstance(schema, dict) else {"type": "object"}, handler, risk=risk,
                                      label=lambda a, _t=tname, _s=server: f"{_s}: {_t}", group=f"mcp:{server}", read_only=read_only))
        return specs
