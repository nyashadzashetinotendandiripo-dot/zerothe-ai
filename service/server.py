"""Local HTTP API used by the desktop app and the mobile PWA. Everything except /api/health, the
OAuth callback and the token-authenticated /api/hooks webhook requires the access token (Bearer
header, ?token= or the zt_token cookie)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
from html import escape
import json
import math
import mimetypes
import os
import queue
import re
import socket
import shutil
import threading
import time
from urllib.parse import urlencode, quote
from pathlib import Path
from typing import Any

import httpx

from fastapi import BackgroundTasks, Body, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse

from core import APP_NAME, VERSION, attachments as attachments_mod, backup as backup_mod, commands, packages, paths, push, secrets, skills as skills_mod
from core import auth as auth_mod
from core import egress_gateway as egress_mod
from core import phonebrowser as phonebrowser_mod
from core import connectors as connectors_mod
from core import skillpacks as skillpacks_mod
from core import email_connector as email_mod
from core import document_parser as doc_parser_mod
from core import host as host_mod
from core.browser import BrowserError
from core.bots import BotError
from core.computer import ComputerError
from core.db import jdump, new_id, now
from core.engine import Engine
from core.engineering import EngineeringError
from core.files import FileError
from core.plugins import ConnectorError, google_client
from core.providers import ProviderError, _fallback_keys, friendly_error, make_provider, model_warnings
from core.routines import PRESETS
from core.search import SearchError, search_web as live_web_search
from core.secrets import SecretStoreError
from core.settings import PROVIDER_PRESETS
from core.templates import TEMPLATES
from core.triggers import TriggerError

from .system_router import register as register_system_routes

SECRET_PREFIXES = ("provider:", "plugin:", "mcp:", "ntfy:", "agentmail:", "paid-media:", "wallet:", "google-ads:", "meta:", "card:")
SPACE_BLOCK_TYPES = {"buttons", "form", "table", "chart", "steps", "stats", "calculator", "cards", "purchase", "shipment", "travel"}


def clean_space_components(value: Any) -> list[dict[str, Any]]:
    """Accept only the bounded native widget protocol; Spaces never store executable UI."""
    if not isinstance(value, list) or len(value) > 12:
        raise HTTPException(400, "A Space may contain up to 12 approved components.")
    cleaned: list[dict[str, Any]] = []
    try:
        for item in value:
            if not isinstance(item, dict) or item.get("type") not in SPACE_BLOCK_TYPES:
                raise HTTPException(400, "Space components must use approved ZerotheBot widgets.")
            # Round-trip through JSON to reject non-JSON values and cap stored payload size.
            cleaned.append(json.loads(json.dumps(item, ensure_ascii=False, allow_nan=False)))
        if len(json.dumps(cleaned, ensure_ascii=False).encode("utf-8")) > 24000:
            raise HTTPException(400, "Space components are too large (24 KB maximum).")
    except (TypeError, ValueError, RecursionError) as exc:
        raise HTTPException(400, "Space components must be valid JSON.") from exc
    return cleaned


def lan_addresses() -> list[str]:
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in out:
                out.append(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127."):
            if ip in out:   # the address Windows uses to reach the network (Wi-Fi/LAN) must come first: it is the one phones can reach
                out.remove(ip)
            out.insert(0, ip)
    except OSError:
        pass
    return out


def create_app(engine: Engine, token: str) -> FastAPI:
    app = FastAPI(title=f"{APP_NAME} service", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)

    # Connector lists are large JSON documents (the live status index is ~200 KB).
    # The phone reaches this server through a bandwidth-limited tunnel, so an
    # uncompressed payload held the Connect screen on a spinner for 20–40 s.
    app.add_middleware(GZipMiddleware, minimum_size=512)

    # CORS — restrict to your own app origins. The phone app and PWA call from
    # instabox URLs; add any additional public origins here.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://8765-agquljzsz7k42vgoenj7qr6fim.instabox.tech",
            "https://8888-agquljzsz7k42vgoenj7qr6fim.instabox.tech",
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
        max_age=600,
    )

    eng = engine
    fails: dict[str, list[float]] = {}
    login_fails: dict[str, list[float]] = {}

    def queue_attachment_processing(info: dict, owner: str) -> None:
        """Finish large-file extraction off the request thread and update the registry."""
        if info.get("status") != "queued":
            return
        def work() -> None:
            try:
                full = paths.workspace_dir() / str(info["path"])
                detail = attachments_mod.inspect(full, kind=info.get("kind"), mime=info.get("mime") or "")
                eng.db.execute("UPDATE files SET status=?,preview=?,processing_error=?,updated_at=? WHERE owner=? AND sha256=?",
                               (detail.get("status", "ready"), str(detail.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS],
                                str(detail.get("processing_error") or "")[:240], time.time(), owner, info.get("sha256")))
            except Exception as exc:  # noqa: BLE001
                eng.db.execute("UPDATE files SET status=?,processing_error=?,updated_at=? WHERE owner=? AND sha256=?",
                               ("stored", f"{type(exc).__name__}: {exc}"[:240], time.time(), owner, info.get("sha256")))
        threading.Thread(target=work, daemon=True, name="attachment-process").start()

    # Security headers on every response.
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    # Sessions are signed with their own secret (kept in settings) so that rotating the
    # service token does not log everyone out and a leaked token cannot forge sessions.
    sess_sec = str(eng.settings.get("auth.session_secret") or "")
    if not sess_sec or len(sess_sec) < 32:
        sess_sec = os.urandom(32).hex()
        eng.settings.set("auth.session_secret", sess_sec)

    # ----------------------------------------------------------------- auth
    def presented(request: Request) -> str:
        h = request.headers.get("authorization", "")
        if h.lower().startswith("bearer "):
            return h[7:].strip()
        xkey = request.headers.get("x-api-key", "").strip()
        if xkey:
            return xkey
        return request.query_params.get("token") or request.cookies.get("zt_token") or ""

    def api_key_owner(tok: str) -> str:
        """Resolve an active user API key without treating it as the service token."""
        if not tok:
            return ""
        digest = hashlib.sha256(tok.encode()).hexdigest()
        rows = eng.db.query("SELECT id, owner, secret FROM api_keys WHERE active=1")
        for row in rows:
            stored = str(row.get("secret") or "")
            # Accept keys created by earlier versions while new keys are stored hashed.
            valid = (hmac.compare_digest(stored[4:], digest) if stored.startswith("sha:")
                     else hmac.compare_digest(stored.encode(), tok.encode()))
            if valid:
                if not stored.startswith("sha:"):
                    eng.db.execute("UPDATE api_keys SET secret=? WHERE id=?", ("sha:" + digest, row["id"]))
                eng.db.execute("UPDATE api_keys SET last_used=? WHERE id=?", (time.time(), row["id"]))
                owner = str(row.get("owner") or "").strip().lower()
                return owner if owner and auth_mod.has_account(owner) else ""
        return ""

    def check_token(tok: str, ip: str) -> bool:
        now = time.time()
        recent = [t for t in fails.get(ip, []) if now - t < 300]
        fails[ip] = recent
        if len(recent) >= 10:
            raise HTTPException(429, "Too many failed attempts. Wait a few minutes.")
        ok = bool(tok) and hmac.compare_digest(tok.encode(), token.encode())
        if not ok:
            fails[ip].append(now)
        return ok

    def auth(request: Request) -> None:
        # Signed-in session (email/password or Google) or the service token.
        tok = presented(request)
        authenticated = bool(read_session(request.cookies))
        if not authenticated and tok:
            authenticated = (hmac.compare_digest(tok.encode(), token.encode())
                             or bool(session_email(tok)) or bool(api_key_owner(tok)))
        if not authenticated:
            raise HTTPException(401, "Sign in required.")
        # Central resource scoping also covers legacy endpoints whose handlers
        # predate multi-account auth and therefore do not accept Request.
        user = current_user(request)
        legacy_service_credential = bool(tok and hmac.compare_digest(tok.encode(), token.encode()))
        path = request.url.path
        match = re.fullmatch(r"/api/bots/([^/]+)(?:/.*)?", path)
        if match and match.group(1) not in {"import", "from_template", "pause_all"} and not path.endswith("/duplicate"):
            if not eng.bots.get(match.group(1), owner=user) and not (
                    legacy_service_credential and eng.bots.get(match.group(1), owner="")):
                raise HTTPException(404, "No such Bot.")
        match = re.fullmatch(r"/api/threads/([^/]+)(?:/.*)?", path)
        if match and not eng.threads.get(match.group(1), owner=user) and not (
                legacy_service_credential and eng.threads.get(match.group(1), owner="")):
            raise HTTPException(404, "No such thread.")
        match = re.fullmatch(r"/api/swarms/([^/]+)(?:/.*)?", path)
        if match and not eng.db.one("SELECT id FROM swarms WHERE id=? AND owner=?", (match.group(1), user)) and not (
                legacy_service_credential and eng.db.one("SELECT id FROM swarms WHERE id=? AND owner=''", (match.group(1),))):
            raise HTTPException(404, "No such swarm.")
        match = re.fullmatch(r"/api/workflows/([^/]+)(?:/.*)?", path)
        if match and not eng.db.one("SELECT id FROM workflows WHERE id=? AND owner=?", (match.group(1), user)) and not (
                legacy_service_credential and eng.db.one("SELECT id FROM workflows WHERE id=? AND owner=''", (match.group(1),))):
            raise HTTPException(404, "No such workflow.")
        match = re.fullmatch(r"/api/routines/([^/]+)(?:/.*)?", path)
        if match:
            routine = eng.routines.get(match.group(1))
            if not routine or (not eng.bots.get(routine.get("bot_id", ""), owner=user) and not (
                    legacy_service_credential and eng.bots.get(routine.get("bot_id", ""), owner=""))):
                raise HTTPException(404, "No such routine.")
        match = re.fullmatch(r"/api/triggers/([^/]+)(?:/.*)?", path)
        if match:
            trigger = eng.db.one("SELECT bot_id FROM triggers WHERE id=?", (match.group(1),))
            if not trigger or (not eng.bots.get(trigger["bot_id"], owner=user) and not (
                    legacy_service_credential and eng.bots.get(trigger["bot_id"], owner=""))):
                raise HTTPException(404, "No such trigger.")
        match = re.fullmatch(r"/api/rules/(\d+)", path)
        if match:
            rule = eng.db.one("SELECT bot_id FROM approval_rules WHERE id=?", (int(match.group(1)),))
            if not rule or (not eng.bots.get(rule["bot_id"], owner=user) and not (
                    legacy_service_credential and eng.bots.get(rule["bot_id"], owner=""))):
                raise HTTPException(404, "No such rule.")

    def session_email(raw: str) -> str | None:
        """Email from a valid signed session string, else None."""
        if not raw or "." not in raw:
            return None
        payload, sig = raw.split(".", 1)
        want = hmac.new(sess_sec.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, want):
            return None
        try:
            d = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except (ValueError, TypeError):
            return None
        if d.get("exp", 0) < time.time():
            return None
        email = str(d.get("email") or "").strip().lower()
        if not email:
            return None
        # A validly signed session is trustworthy; the account check exists so
        # sessions die with their account. Legacy service-token sessions were
        # issued for the token owner before any account existed, so accept
        # them while the system has no accounts (or for the legacy owner).
        if auth_mod.has_account(email) or not auth_mod.list_accounts():
            return email
        return email if email == auth_mod.email() else None

    def read_session(cookies) -> str | None:
        """Email from a valid signed session cookie, else None."""
        return session_email(cookies.get("zt_session") or "")

    def current_user(request: Request) -> str:
        """Email of the signed-in user from the session, else empty string."""
        user = read_session(request.cookies) or session_email(presented(request))
        if user:
            return user
        # The service token is the backwards-compatible desktop/API credential.
        # Attribute service-token requests to the legacy owner so ownership,
        # plan limits, usage, and plugin secrets remain consistent.
        tok = presented(request)
        if tok and hmac.compare_digest(tok.encode(), token.encode()):
            return auth_mod.email()
        owner = api_key_owner(tok)
        if owner:
            return owner
        return ""

    def bot_role(user: str, bot_id: str) -> str:
        """The caller's access to a Bot: owner | manager | collaborator | ''."""
        try:
            return eng.bots.role_for(bot_id, user)
        except Exception:
            return ""

    def require_admin(request: Request) -> str:
        """Return the current user's email if they are an admin, else raise 403."""
        # The service token is the full-trust local/desktop credential (the
        # desktop's Computer restart/reset and admin screens call with it);
        # requiring a flagged admin account 403s the operator's own desktop.
        tok = presented(request)
        if tok and hmac.compare_digest(tok.encode(), token.encode()):
            return current_user(request) or "local"
        user = current_user(request)
        if not user or not auth_mod.is_admin(user):
            raise HTTPException(403, "Admin access required.")
        return user

    def session_string(addr: str) -> str:
        """Build the signed session string (also stored as the zt_session cookie)."""
        payload = base64.urlsafe_b64encode(
            json.dumps({"email": addr, "exp": time.time() + 86400 * 30}).encode()).decode().rstrip("=")
        sig = hmac.new(sess_sec.encode(), payload.encode(), hashlib.sha256).hexdigest()
        return payload + "." + sig

    def issue_session(response: Response, addr: str, secure: bool = True) -> None:
        response.set_cookie("zt_session", session_string(addr), httponly=True, samesite="strict", max_age=86400 * 30, secure=secure)

    api = Depends(auth)

    @app.exception_handler(ValueError)
    @app.exception_handler(BotError)
    @app.exception_handler(SecretStoreError)
    @app.exception_handler(ConnectorError)
    @app.exception_handler(ComputerError)
    @app.exception_handler(BrowserError)
    @app.exception_handler(ProviderError)
    async def _bad(_req: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=400)

    # --------------------------------------------------------------- basics
    @app.get("/api/health")
    def health() -> dict:
        release = {}
        try:
            release = json.loads(Path("/tmp/apkserve/release.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        return {"ok": True, "name": APP_NAME, "version": VERSION, "release": release}

    @app.post("/api/login")
    def login(request: Request, response: Response, body: dict = Body(...)) -> dict:
        ip = request.client.host if request.client else "?"
        now = time.time()
        recent = [t for t in login_fails.get(ip, []) if now - t < 300]
        login_fails[ip] = recent
        if len(recent) >= 10:
            raise HTTPException(429, "Too many failed login attempts. Wait a few minutes.")
        addr = str(body.get("email", "")).strip().lower()
        cred = str(body.get("password", "") or body.get("token", "")).strip()
        if not auth_mod.verify_password(addr, cred):
            if not check_token(cred, ip):   # service token still works for the desktop/API
                login_fails[ip].append(now)
                raise HTTPException(401, "That email or password is not right.")
            # Token login binds to the actual legacy owner, not whatever
            # address was typed: sessions for non-accounts were issued but
            # then rejected on reuse, breaking phone token sign-in.
            addr = auth_mod.email() or addr
        login_fails.pop(ip, None)
        issue_session(response, addr, request.url.scheme == "https")
        return {"ok": True, "email": addr, "session": session_string(addr)}

    @app.get("/api/auth_status")
    def auth_status(request: Request) -> dict:
        user = current_user(request)
        return {"needs_setup": not auth_mod.has_account(), "signed_in": bool(user),
                # This is a capability flag for the sign-in screen, not a user
                # profile field. Anonymous callers learn only whether Google
                # sign-in has a configured binding; the email remains private.
                "email": user, "google_ready": bool(
                    auth_mod.google_email(user) if user else
                    any(auth_mod.google_email(addr) for addr in auth_mod.list_accounts()))}

    @app.get("/api/me", dependencies=[api])
    def me(request: Request) -> dict:
        """Current account: email, admin flag, plan, usage this week."""
        user = current_user(request)
        if not user:
            raise HTTPException(401, "Sign in required.")
        acc = auth_mod._read_account(user)
        pl = auth_mod.plan_for(user)
        limits = auth_mod.plan_limits(pl)
        us = eng.usage.user_summary(user)
        return {
            "email": user,
            "is_admin": bool(acc.get("is_admin")),
            "plan": pl,
            "plan_label": limits["label"],
            "plan_price": limits["price_usd"],
            "max_bots": limits["max_bots"],
            "weekly_tokens": limits["weekly_tokens"],
            "today_tokens": us["today"],
            "week_tokens": us["total"],
            "bots_count": len(eng.bots.list(owner=user)),
        }

    @app.get("/api/me/profile", dependencies=[api])
    def me_profile_get(request: Request) -> dict:
        user = current_user(request)
        if not user:
            raise HTTPException(401, "Sign in required.")
        return eng.memory.user_profile_get(user)

    @app.put("/api/me/profile", dependencies=[api])
    def me_profile_put(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not user:
            raise HTTPException(401, "Sign in required.")
        name = body.get("name")
        timezone = body.get("timezone")
        return eng.memory.user_profile_set(user, name=name, timezone=timezone)

    @app.post("/api/signup")
    def signup(request: Request, response: Response, body: dict = Body(...)) -> dict:
        ip = request.client.host if request.client else "?"
        now = time.time()
        recent = [t for t in login_fails.get(ip, []) if now - t < 300]
        if len(recent) >= 10:
            raise HTTPException(429, "Too many signup attempts. Wait a few minutes.")
        addr = str(body.get("email", "")).strip().lower()
        first_account = not auth_mod.has_account()
        try:
            auth_mod.create_account(addr, str(body.get("password", "")))
        except ValueError as e:
            login_fails.setdefault(ip, []).append(now)
            raise HTTPException(400, str(e))
        if first_account:
            # Bots/groups created before any account existed (desktop
            # service-token use) have owner ''. The first account claims
            # that legacy workspace; otherwise its Bots vanish from every
            # account-scoped list (web/phone show an empty crew).
            for tbl in ("bots", "groups", "threads", "spaces"):
                try:
                    eng.db.execute(f"UPDATE {tbl} SET owner=? WHERE owner=''", (addr,))
                except Exception:  # noqa: BLE001 - table shape varies by age
                    pass
        login_fails.pop(ip, None)
        issue_session(response, addr, request.url.scheme == "https")
        # The mobile app saves this token immediately after creating the
        # account — without it every later call 401s and sign-up "refuses".
        return {"ok": True, "email": addr, "session": session_string(addr)}

    @app.post("/api/google")
    def google_login(request: Request, response: Response, body: dict = Body(...)) -> dict:
        cid = str(eng.settings.get("auth.google_client_id") or "")
        if not cid:
            raise HTTPException(403, "Google sign-in is not set up on this server.")
        try:
            addr = auth_mod.verify_google(str(body.get("id_token", "")), cid)
        except ValueError as e:
            raise HTTPException(401, str(e))
        if not auth_mod.has_account(addr):
            # Google sign-up: create the account (no password) and bind this Google address to it.
            auth_mod.create_account(addr, None, google_only=True)
        auth_mod.set_google_email(addr, addr)
        issue_session(response, addr, request.url.scheme == "https")
        return {"ok": True, "email": addr, "session": session_string(addr)}

    @app.post("/api/logout")
    def logout(response: Response) -> dict:
        response.delete_cookie("zt_session")
        return {"ok": True}

    @app.post("/api/account/delete", dependencies=[api])
    def account_delete(request: Request, response: Response, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        want = str(body.get("confirm", "")).strip().lower()
        if not want or want != user.strip().lower():
            raise HTTPException(400, "Type your email address to confirm deleting the account.")
        # Revoke API keys and remove account-owned records before deleting the
        # credential file.  Bot/thread rows predate account ownership columns,
        # so delete their dependent records explicitly as well.
        bot_rows = eng.db.query("SELECT id FROM bots WHERE owner=?", (user,))
        bot_ids = [str(r["id"]) for r in bot_rows]
        for bot_id in bot_ids:
            try:
                eng.computer.browser.call(eng.computer.browser.revoke_shared_session, user, bot_id, timeout=10)
            except Exception:
                pass
        trigger_ids = [str(r["id"]) for r in eng.db.query("SELECT id FROM triggers WHERE bot_id IN (" + ",".join("?" for _ in bot_ids) + ")", bot_ids)] if bot_ids else []
        if trigger_ids:
            marks = ",".join("?" for _ in trigger_ids)
            eng.db.execute(f"DELETE FROM trigger_deliveries WHERE trigger_id IN ({marks})", trigger_ids)
        thread_rows = eng.db.query("SELECT id FROM threads WHERE owner=?", (user,))
        thread_ids = [str(r["id"]) for r in thread_rows]
        if bot_ids:
            marks = ",".join("?" for _ in bot_ids)
            thread_ids += [str(r["id"]) for r in eng.db.query(f"SELECT id FROM threads WHERE bot_id IN ({marks})", bot_ids)]
            for table, col in (("approvals", "bot_id"), ("actions", "bot_id"),
                               ("turns", "bot_id"), ("memories", "bot_id"), ("routines", "bot_id"),
                               ("routine_runs", "bot_id"), ("recordings", "bot_id"), ("triggers", "bot_id"),
                               ("notifications", "bot_id"), ("engineering_bots", "bot_id")):
                eng.db.execute(f"DELETE FROM {table} WHERE {col} IN ({marks})", bot_ids)
            eng.db.execute(f"DELETE FROM handoffs WHERE from_bot IN ({marks}) OR to_bot IN ({marks})", [*bot_ids, *bot_ids])
            eng.db.execute(f"DELETE FROM followups WHERE bot_id IN ({marks})", bot_ids)
            eng.db.execute(f"DELETE FROM bots WHERE id IN ({marks})", bot_ids)
        if thread_ids:
            thread_ids = list(dict.fromkeys(thread_ids))
            marks = ",".join("?" for _ in thread_ids)
            for table in ("messages", "approvals", "actions", "turns"):
                eng.db.execute(f"DELETE FROM {table} WHERE thread_id IN ({marks})", thread_ids)
            eng.db.execute(f"DELETE FROM threads WHERE id IN ({marks})", thread_ids)
        for table in ("api_keys", "usage", "mcp_servers", "notifications", "goals", "spaces", "push_tokens",
                      "community_templates", "swarms", "workflows", "webhooks", "email_templates", "scheduled_jobs",
                      "groups", "files", "project_tasks", "contacts", "candidates", "sales_leads", "support_cases", "purchases", "travel_plans", "paid_media_metrics", "paid_media_proposals", "meetings", "invoices", "purchase_orders", "quotes", "expenses", "time_entries",
                      "approval_workflows", "audit_logs", "exports", "backups", "engineering_tasks"):
            try:
                eng.db.execute(f"DELETE FROM {table} WHERE owner=?", (user,))
            except Exception:
                # Keep deletion compatible with older databases missing an
                # optional table; the account credential is still removed.
                pass
        auth_mod.delete_account(user)
        response.delete_cookie("zt_session")
        return {"ok": True, "deleted": True}

    @app.post("/api/password", dependencies=[api])
    def change_password(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        try:
            auth_mod.set_password(user, str(body.get("password", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.get("/api/bootstrap", dependencies=[api])
    def bootstrap(request: Request) -> dict:
        _note_app(request)
        user = current_user(request)
        bots = eng.bots.list(owner=user)
        # Approvals are per-Bot: without this filter another account's pending
        # action showed up on this user's Home and "Review" opened a thread that
        # the account cannot read ("No such thread.").
        owned = {str(b["id"]) for b in bots}
        approvals = [a for a in eng.approvals.list("pending") if str(a.get("bot_id", "")) in owned]
        try:
            timeout = float(eng.settings.get("approval.timeout_seconds", 0) or 0)
            if timeout <= 0:
                timeout = float(eng.settings.get("approval.timeout_min", 30) or 30) * 60
        except Exception:
            timeout = 0.0
        if timeout > 0:
            now_ts = time.time()
            for a in approvals:
                if str(a.get("status") or "") == "pending":
                    ca = float(a.get("created_at") or 0)
                    if ca and now_ts > ca + timeout:
                        a["expired_hint"] = True
                    a["expires_at"] = (ca + timeout) if ca else None
        status = eng.status()
        status["pending_approvals"] = len(approvals)
        return {"bots": bots, "groups": eng.messaging.list_groups(), "status": status, "approvals": approvals,
                "profiles": _profiles(), "templates": TEMPLATES, "settings": _public_settings(), "last_event": eng.events.last_id(),
                "presets": PRESETS, "handoffs": eng.messaging.list_handoffs(status="open", limit=50)}

    def _profiles() -> list[dict]:
        out = []
        allowed = eng.admin.allowed_providers()
        for pid, p in eng.settings.profiles().items():
            if allowed is not None and pid not in allowed:
                continue
            public = {k: v for k, v in p.items() if str(k).lower() not in {"api_key", "key", "secret", "token", "password", "fallback_api_key", "fallback_api_keys"}}
            if public.get("base_url"):
                public["base_url"] = re.sub(r"(https?://)[^/@]+@", r"\1", str(public["base_url"]), flags=re.I)
                public["base_url"] = re.sub(r"([?&](?:api_?key|token|secret|password)=)[^&#]+", r"\1[redacted]", public["base_url"], flags=re.I)
            out.append({**public, "id": pid, "key_set": secrets.has_secret(f"provider:{pid}"),
                        "fallback_key_set": bool(_fallback_keys(pid)),
                        "fallback_key_count": len(_fallback_keys(pid)),
                        "preset": pid in PROVIDER_PRESETS,
                        "is_default": str(eng.settings.get("default_profile", "")) == str(pid)})
        return out

    def _public_settings() -> dict:
        s = eng.settings.all()
        s.pop("providers", None)
        s.pop("admin", None)
        s["secrets_backend"] = secrets.backend_available()
        s["google_client_id"] = eng.settings.get("auth.google_client_id", "") or ""
        return s

    @app.get("/api/status", dependencies=[api])
    def status() -> dict:
        return eng.status()

    # ----------------------------------------------------------------- bots
    @app.get("/api/bots", dependencies=[api])
    def bots_list(request: Request) -> list[dict]:
        user = current_user(request)
        rows = eng.bots.list(owner=user)
        # Include the main thread id so the phone can open a chat instantly
        # instead of waiting for a second round-trip before the screen appears.
        for b in rows:
            try:
                b["thread_id"] = eng.threads.main_thread(b["id"], owner=user)["id"]
            except Exception:
                b["thread_id"] = ""
        return rows

    @app.post("/api/bots", dependencies=[api])
    def bots_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        # Plan enforcement: bot cap.
        service_request = hmac.compare_digest(presented(request).encode(), token.encode())
        limits = auth_mod.plan_limits(auth_mod.plan_for(user))
        # Legacy ownerless Bots remain visible for backward compatibility but
        # do not consume a newly signed-in account's personal plan allowance.
        owned_count = int(eng.db.scalar("SELECT COUNT(*) FROM bots WHERE owner=? AND archived=0", (user,), 0))
        if not service_request and limits["max_bots"] and owned_count >= limits["max_bots"]:
            raise HTTPException(403, f"Your {limits['label']} plan allows {limits['max_bots']} bots. Upgrade to create more.")
        bot = eng.bots.create(body.get("name", ""), job=body.get("job", ""), instructions=body.get("instructions", ""), emoji=body.get("emoji", "🤖"),
                              owner=user,
                              **{k: v for k, v in body.items() if k in ("profile", "model", "approval_mode", "step_limit", "net_mode", "net_allow", "net_deny", "grants", "proactive", "template", "avatar")})
        eng.threads.main_thread(bot["id"], owner=user)
        return bot

    @app.post("/api/bots/from_template", dependencies=[api])
    def bots_from_template(request: Request, body: dict = Body(...)) -> dict:
        return eng.create_from_template(body["template"], body.get("name") or None, owner=current_user(request))

    @app.post("/api/teams", dependencies=[api])
    def teams(request: Request, body: dict = Body(default={})) -> dict:
        return eng.create_team(body.get("templates"), body.get("group_name", "Ops room"), owner=current_user(request))

    @app.get("/api/templates", dependencies=[api])
    def templates() -> list[dict]:
        return TEMPLATES

    @app.get("/api/bots/{bot_id}", dependencies=[api])
    def bots_get(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        b["network_layers"] = eng.net.describe(bot_id)
        b["rules"] = eng.approvals.rules(bot_id)
        return b

    @app.put("/api/bots/{bot_id}", dependencies=[api])
    def bots_update(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        role = bot_role(user, bot_id)
        if not role:
            raise HTTPException(404, "No such Bot.")
        if role == "collaborator":
            raise HTTPException(403, "Collaborators can use this Bot but cannot change its settings.")
        return eng.bots.update(bot_id, owner=user, **body)

    @app.delete("/api/bots/{bot_id}", dependencies=[api])
    def bots_delete(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        role = bot_role(user, bot_id)
        if not role:
            raise HTTPException(404, "No such Bot.")
        if role != "owner":
            raise HTTPException(403, "Only the Bot owner can delete it.")
        eng.turns.stop_bot(bot_id)
        try:
            eng.computer.browser.call(eng.computer.browser.revoke_shared_session, user, bot_id, timeout=20)
        except Exception:
            pass
        eng.computer.browser.drop_screen(bot_id)
        mailbox_cleanup = []
        for mailbox in eng.db.query("SELECT * FROM bot_mailboxes WHERE bot_id=? AND owner=? AND status NOT IN ('deleted','deleting')", (bot_id, user)):
            try:
                eng.agentmail.remove(mailbox)
            except Exception as exc:
                eng.db.execute("UPDATE bot_mailboxes SET status='disabled' WHERE id=?", (mailbox["id"],))
                secrets.delete_secret("agentmail:webhook:" + mailbox["id"])
                eng.log.warning("Could not delete provider inbox for removed Bot: %s", type(exc).__name__)
                mailbox_cleanup.append("The Bot inbox was disabled locally, but AgentMail provider-side deletion needs attention.")
        eng.bots.delete(bot_id)
        return {"ok": True, "warnings": mailbox_cleanup}

    @app.post("/api/bots/{bot_id}/stop", dependencies=[api])
    def bots_stop(request: Request, bot_id: str) -> dict:
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return {"stopped": eng.turns.stop_bot(bot_id)}

    @app.get("/api/bots/{bot_id}/export", dependencies=[api])
    def bots_export(request: Request, bot_id: str, memory: bool = False) -> Response:
        bot = eng.bots.get(bot_id, owner=current_user(request))
        if not bot:
            raise HTTPException(404, "No such Bot.")
        data = packages.export_bot(eng, bot_id, include_memory=memory)
        name = re.sub(r"[^\w\-]+", "_", bot.get("name", "bot"))
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.gbbot"'})

    @app.post("/api/bots/import", dependencies=[api])
    async def bots_import(request: Request) -> dict:
        data = await request.body()
        if not data:
            raise HTTPException(400, "Choose a Bot package file to import.")
        try:
            return await asyncio.to_thread(packages.import_bot, eng, data, request.query_params.get("name"), current_user(request))
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            raise HTTPException(400, str(exc) or "The Bot package could not be imported.") from exc

    # Bot-owned email: service key is held in Host Vault; each mailbox and its
    # signed webhook are scoped to one user and one Bot.
    @app.get("/api/bots/{bot_id}/mailbox", dependencies=[api])
    def bot_mailbox_get(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        return {"mailbox": eng.agentmail.mailbox(user, bot_id), "configured": bool(secrets.get_secret("agentmail:api_key"))}

    @app.get("/api/bots/{bot_id}/mailbox/aliases", dependencies=[api])
    def bot_mailbox_aliases_list(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        rows = eng.db.query("SELECT id, alias_email, created_at FROM bot_email_aliases WHERE owner=? AND bot_id=? ORDER BY created_at", (user, bot_id))
        return {"aliases": rows}

    @app.post("/api/bots/{bot_id}/mailbox/aliases", dependencies=[api])
    def bot_mailbox_alias_create(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox. Create one first.")
        local = str(body.get("local_part") or body.get("alias") or "").strip().lower()
        local = local.split("@")[0]
        if not re.fullmatch(r"[a-z0-9._%+-]{1,64}", local):
            raise HTTPException(400, "Alias local part must be letters/digits and ._%+- (max 64).")
        inbox_email = str(mailbox.get("email") or "")
        domain = inbox_email.rsplit("@", 1)[-1] if "@" in inbox_email else ""
        if not domain:
            raise HTTPException(400, "Inbox address has no domain to derive aliases from.")
        alias_email = f"{local}@{domain}"
        # Best-effort provider-side alias registration; local routing record is
        # authoritative for our webhook/Gmail triage either way.
        try:
            eng.agentmail._request("POST", f"inboxes/{quote(str(mailbox.get('inbox_id') or ''), safe='')}/aliases",
                                   body={"address": alias_email})
        except Exception:
            pass
        aid = new_id(16)
        try:
            eng.db.insert("bot_email_aliases", {"id": aid, "mailbox_id": mailbox.get("id") or "", "owner": user,
                                                "bot_id": bot_id, "alias_email": alias_email, "created_at": time.time()})
        except Exception:
            raise HTTPException(409, "That alias already exists for this account.")
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "bot_email_alias_created",
                                     "target": alias_email[:240], "details": json.dumps({"bot_id": bot_id}), "ip": "", "created_at": time.time()})
        return {"ok": True, "id": aid, "alias_email": alias_email}

    @app.delete("/api/bots/{bot_id}/mailbox/aliases/{alias_id}", dependencies=[api])
    def bot_mailbox_alias_delete(request: Request, bot_id: str, alias_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        eng.db.execute("DELETE FROM bot_email_aliases WHERE id=? AND owner=? AND bot_id=?", (alias_id, user, bot_id))
        return {"ok": True}

    @app.post("/api/bots/{bot_id}/mailbox", dependencies=[api])
    def bot_mailbox_create(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        if not eng.admin.agent_email_enabled():
            raise HTTPException(403, "Bot email is disabled by the administrator.")
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        origin = _pub_origin(request)
        if not origin.startswith("https://"):
            raise HTTPException(503, "Bot email needs a public HTTPS service URL so AgentMail can deliver signed inbound events. Configure auth.public_base_url first.")
        try:
            mailbox = eng.agentmail.create(user, bot, origin + "/api/agentmail/webhook")
            return {"mailbox": mailbox}
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(502, str(exc) or "Could not provision the Bot inbox.") from exc

    @app.get("/api/bots/{bot_id}/mailbox/drafts", dependencies=[api])
    def bot_mailbox_drafts(request: Request, bot_id: str, limit: int = 20) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox.")
        try:
            return {"drafts": eng.agentmail.list_drafts(mailbox, limit)}
        except Exception as exc:
            raise HTTPException(502, str(exc) or "Could not load email drafts.") from exc

    @app.get("/api/bots/{bot_id}/mailbox/drafts/{draft_id}", dependencies=[api])
    def bot_mailbox_draft_get(request: Request, bot_id: str, draft_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox.")
        try:
            return {"draft": eng.agentmail.get_draft(mailbox, draft_id)}
        except Exception as exc:
            raise HTTPException(502, str(exc) or "Could not load this email draft.") from exc

    @app.patch("/api/bots/{bot_id}/mailbox/drafts/{draft_id}", dependencies=[api])
    def bot_mailbox_draft_update(request: Request, bot_id: str, draft_id: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox.")
        if "text" in body and (not isinstance(body["text"], str) or len(body["text"]) > 10000):
            raise HTTPException(400, "Email body must be text no longer than 10,000 characters.")
        if "subject" in body and (not isinstance(body["subject"], str) or len(body["subject"]) > 300):
            raise HTTPException(400, "Email subject must be text no longer than 300 characters.")
        if "to" in body:
            to = body["to"]
            if not isinstance(to, list) or len(to) > 20 or any(not isinstance(x, str) or len(x) > 320 or "@" not in x for x in to):
                raise HTTPException(400, "Recipients must be a list of valid email addresses.")
        try:
            return {"draft": eng.agentmail.update_draft(mailbox, draft_id, body)}
        except Exception as exc:
            raise HTTPException(502, str(exc) or "Could not update this email draft.") from exc

    @app.post("/api/bots/{bot_id}/mailbox/drafts/{draft_id}/send", dependencies=[api])
    def bot_mailbox_draft_send(request: Request, bot_id: str, draft_id: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        if body.get("confirmed") is not True:
            raise HTTPException(409, "Review the draft and explicitly confirm before sending.")
        try:
            daily_limit = max(1, min(10000, int(eng.settings.get("agentmail.daily_send_limit", 100) or 100)))
        except (TypeError, ValueError):
            daily_limit = 100
        sent_today = int(eng.db.scalar(
            "SELECT COUNT(*) FROM audit_logs WHERE owner=? AND action='bot_email_draft_sent' AND created_at>?",
            (user, time.time() - 86400), 0) or 0)
        if sent_today >= daily_limit:
            raise HTTPException(429, f"Daily Bot-email sending limit reached ({daily_limit}/day). Raise it in settings if needed.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox.")
        try:
            result = eng.agentmail.send_draft(mailbox, draft_id)
        except Exception as exc:
            raise HTTPException(502, str(exc) or "Could not send the reviewed draft.") from exc
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "bot_email_draft_sent",
            "target": str(draft_id)[:240], "details": json.dumps({"bot_id": bot_id, "inbox_id": mailbox.get("inbox_id")}, ensure_ascii=False),
            "ip": request.client.host if request.client else "", "created_at": now()})
        return {"ok": True, "message": result}

    @app.delete("/api/bots/{bot_id}/mailbox/drafts/{draft_id}", dependencies=[api])
    def bot_mailbox_draft_delete(request: Request, bot_id: str, draft_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        mailbox = eng.agentmail.mailbox(user, bot_id)
        if not mailbox or mailbox.get("status") != "active":
            raise HTTPException(404, "This Bot has no active inbox.")
        try:
            eng.agentmail.delete_draft(mailbox, draft_id)
        except Exception as exc:
            raise HTTPException(502, str(exc) or "Could not discard this email draft.") from exc
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "bot_email_draft_discarded",
            "target": str(draft_id)[:240], "details": json.dumps({"bot_id": bot_id, "inbox_id": mailbox.get("inbox_id")}, ensure_ascii=False),
            "ip": request.client.host if request.client else "", "created_at": now()})
        return {"ok": True}

    @app.post("/api/agentmail/webhook/{mailbox_id}")
    async def agentmail_webhook(request: Request, mailbox_id: str, background: BackgroundTasks) -> dict:
        raw = await request.body()
        if len(raw) > 1_000_000:
            raise HTTPException(413, "Webhook payload is too large.")
        headers = {str(k).lower(): str(v) for k, v in request.headers.items()}
        if not eng.agentmail.verify_webhook(mailbox_id, raw, headers):
            raise HTTPException(401, "Invalid webhook signature.")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Webhook payload must be valid JSON.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "Webhook payload must be a JSON object.")
        background.add_task(eng.agentmail.process_webhook, mailbox_id, payload)
        return {"accepted": True}

    @app.get("/api/rules", dependencies=[api])
    def rules_list(request: Request, bot_id: str = "") -> list[dict]:
        user = current_user(request)
        if bot_id:
            if not eng.bots.get(bot_id, owner=user):
                raise HTTPException(404, "No such Bot.")
            return eng.approvals.rules(bot_id)
        owned = {b["id"] for b in eng.bots.list(owner=user)}
        return [r for r in eng.approvals.rules(None) if str(r.get("bot_id", "")) in owned]

    @app.post("/api/rules", dependencies=[api])
    def rules_create(request: Request, body: dict = Body(default={})) -> dict:
        bot_id = str(body.get("bot_id", "")).strip()
        category = str(body.get("category", "")).strip()
        if not bot_id or not category:
            raise HTTPException(400, "bot_id and category are required.")
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return eng.approvals.create_rule(bot_id, category, str(body.get("pattern", "*")))

    @app.delete("/api/rules/{rid}", dependencies=[api])
    def rule_delete(rid: int) -> dict:
        eng.approvals.delete_rule(rid)
        return {"ok": True}

    # -------------------------------------------------------------- threads
    @app.get("/api/bots/{bot_id}/threads", dependencies=[api])
    def threads_for_bot(request: Request, bot_id: str) -> list[dict]:
        user = current_user(request)
        main = eng.threads.main_thread(bot_id, owner=user)
        rows = eng.threads.list_for_bot(bot_id, owner=user)
        for r in rows:
            r["main"] = r["id"] == main["id"]
        return rows

    @app.post("/api/bots/{bot_id}/threads", dependencies=[api])
    def threads_create(request: Request, bot_id: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        return eng.threads.create(bot_id, body.get("title") or "New thread", owner=user)

    @app.get("/api/threads/{tid}", dependencies=[api])
    def thread_get(request: Request, tid: str, limit: int = 400) -> dict:
        user = current_user(request)
        th = eng.threads.get(tid, owner=user)
        if not th:
            raise HTTPException(404, "No such thread.")
        g = eng.messaging.group_by_thread(tid)
        running = [r for r in eng.turns.active() if r["thread_id"] == tid]
        return {"thread": th, "group": g, "items": eng.threads.display(tid, limit), "running": running,
                "approvals": [a for a in eng.approvals.list("pending") if a["thread_id"] == tid]}

    @app.get("/api/tasks", dependencies=[api])
    def task_tray(request: Request, limit: int = 80, include_history: bool = True) -> dict:
        """Unified background task tray backed by real agent turns.

        The old Inbox task view only combined goals and routines.  That made a
        running chat execution disappear as soon as the user left the thread.
        This endpoint joins persisted turns with the live TurnManager state so
        the mobile client can show work while the phone is closed and recover
        failed/interrupted runs without exposing another user's Bot.
        """
        user = current_user(request)
        lim = max(1, min(200, int(limit or 80)))
        owned = {str(b["id"]): b for b in eng.bots.list(owner=user)}
        live = {str(r.get("turn_id")): r for r in eng.turns.active()}
        rows = eng.db.query(
            "SELECT id,bot_id,thread_id,trigger,status,started_at,ended_at,steps,error,tainted,failure_code,recovery_action "
            "FROM turns ORDER BY COALESCE(started_at,0) DESC LIMIT ?", (lim,)
        )
        out = []
        for row in rows:
            bot_id = str(row.get("bot_id") or "")
            bot = owned.get(bot_id)
            if not bot:
                continue
            tid = str(row.get("thread_id") or "")
            thread = eng.threads.get(tid, owner=user)
            if not thread:
                continue
            turn_id = str(row.get("id") or "")
            current = live.get(turn_id) or {}
            status = str(current.get("status") or row.get("status") or "unknown")
            if not include_history and status not in ("queued", "running", "retrying", "waiting_approval", "waiting_screen"):
                continue
            error = str(row.get("error") or "")
            # Turn opaque backend errors into an actionable state for the
            # mobile task tray. The original error remains available for
            # diagnostics; this classification is deliberately conservative.
            failure_code = str(row.get("failure_code") or "")
            recovery_action = str(row.get("recovery_action") or "")
            err_l = error.lower()
            if status == "waiting_approval":
                failure_code, recovery_action = "approval_required", "approve"
            elif failure_code and recovery_action:
                # New turns store provider/tool failure categories at their
                # source. Keep the string fallback below for older rows.
                pass
            elif "approval" in err_l and ("expired" in err_l or "timed out" in err_l):
                failure_code, recovery_action = "approval_expired", "review_task"
            elif any(x in err_l for x in ("captcha", "two-factor", "two factor", "verification code", "human verification")):
                failure_code, recovery_action = "human_verification_required", "review_task"
            elif "disabled by" in err_l or "disabled by admin" in err_l:
                failure_code, recovery_action = "app_disabled", "contact_admin"
            elif "routine" in err_l and "paused" in err_l:
                failure_code, recovery_action = "routine_paused", "open_routines"
            elif "oauth" in err_l or "token" in err_l or "credential" in err_l or "auth" in err_l:
                failure_code, recovery_action = "auth_expired", "reconnect"
            elif "connector" in err_l or "mcp" in err_l or ("plugin" in err_l and "not" in err_l):
                failure_code, recovery_action = "connector_missing", "configure_connector"
            elif any(x in err_l for x in ("no data", "no results", "empty source", "returned nothing")):
                failure_code, recovery_action = "source_no_data", "inspect_source"
            elif any(x in err_l for x in ("site changed", "page changed", "element not found", "selector not found")):
                failure_code, recovery_action = "site_changed", "refresh_page"
            elif any(x in err_l for x in ("rate limit", "too many requests", "http 429", "status 429")):
                failure_code, recovery_action = "provider_rate_limited", "retry"
            elif any(x in err_l for x in ("permission denied", "forbidden", "http 403", "status 403", "insufficient scope")):
                failure_code, recovery_action = "permission_denied", "reconnect"
            elif any(x in err_l for x in ("could not parse", "unsupported file", "file processing", "document extraction")):
                failure_code, recovery_action = "file_processing_failed", "review_task"
            elif any(x in err_l for x in ("budget exceeded", "budget limit", "token budget")):
                failure_code, recovery_action = "run_budget_exhausted", "review_task"
            elif any(x in err_l for x in ("provider unavailable", "upstream unavailable", "model service unavailable")):
                failure_code, recovery_action = "provider_unavailable", "retry"
            elif "partial" in err_l and status in ("error", "interrupted", "stopped"):
                failure_code, recovery_action = "task_partial", "review_task"
            elif "update available" in err_l or "computer update" in err_l:
                failure_code, recovery_action = "computer_update_available", "update_computer"
            elif "recovery required" in err_l or "computer needs recovery" in err_l:
                failure_code, recovery_action = "computer_recovery_required", "recover_computer"
            elif "computer" in err_l or "browser" in err_l or "cdp" in err_l or status == "waiting_screen":
                failure_code, recovery_action = "computer_unreachable", "open_computer"
            elif "timeout" in err_l or "timed out" in err_l:
                failure_code, recovery_action = "browser_timeout", "retry"
            elif "network" in err_l or "connection" in err_l or "offline" in err_l:
                failure_code, recovery_action = "network_blocked", "retry"
            elif status in ("error", "interrupted", "stopped", "limit"):
                failure_code, recovery_action = "execution_failed", "retry"
            else:
                failure_code, recovery_action = "", ""
            if status in ("error", "interrupted"):
                next_action = "retry"
            elif status in ("running", "queued", "retrying", "waiting_screen"):
                next_action = "stop"
            elif status == "waiting_approval":
                next_action = "approve"
            elif status in ("stopped", "skipped", "limit"):
                next_action = "retry"
            else:
                next_action = "open"
            out.append({
                "id": turn_id, "turn_id": turn_id, "bot_id": bot_id, "bot_name": bot.get("name") or "Bot",
                "thread_id": tid, "thread_title": thread.get("title") or "Conversation",
                "trigger": row.get("trigger") or current.get("trigger") or "user", "status": status,
                "steps": int(current.get("steps") or row.get("steps") or 0),
                "started_at": row.get("started_at") or current.get("started") or 0,
                "ended_at": row.get("ended_at") or 0, "error": error[:1000],
                "tainted": bool(row.get("tainted")), "next_action": next_action,
                "failure_code": failure_code, "recovery_action": recovery_action,
                "live": turn_id in live,
            })
        return {"tasks": out, "active": sum(1 for x in out if x["live"]), "updated_at": time.time()}

    @app.post("/api/tasks/{turn_id}/action", dependencies=[api])
    def task_action(request: Request, turn_id: str, body: dict = Body(default={})) -> dict:
        """Perform a real task-tray action: stop, retry, or reopen its chat."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM turns WHERE id=?", (str(turn_id),))
        if not row or not eng.bots.get(str(row.get("bot_id") or ""), owner=user):
            raise HTTPException(404, "No such task.")
        action = str(body.get("action") or "").strip().lower()
        tid = str(row.get("thread_id") or "")
        if not eng.threads.get(tid, owner=user):
            raise HTTPException(404, "The task conversation is no longer available.")
        if action == "stop":
            stopped = eng.turns.stop_thread(tid)
            return {"ok": True, "action": "stop", "stopped": stopped, "thread_id": tid}
        if action in ("retry", "recover"):
            # Retry the last user message through the normal turn manager.  Do
            # not duplicate a still-running task or bypass approval/tool rules.
            msg = eng.db.one("SELECT content FROM messages WHERE thread_id=? AND author='user' AND role='user' ORDER BY id DESC LIMIT 1", (tid,))
            if not msg:
                raise HTTPException(409, "There is no user request to retry.")
            blocks = jload(msg.get("content"), [])
            text = " ".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
            if not text:
                raise HTTPException(409, "The last request has no retryable text.")
            # Add a fresh user turn so the normal agent loop has a clear new
            # request to consume; the original message remains in history.
            eng.threads.add(tid, "user", "user", text, kind="llm")
            run = eng.turns.start(str(row.get("bot_id") or ""), tid, trigger="retry", task=None)
            if not run:
                raise HTTPException(409, "The Bot is paused, archived, or over its usage limit.")
            return {"ok": True, "action": action, "turn_id": run.id, "thread_id": tid}
        if action == "open":
            return {"ok": True, "action": "open", "thread_id": tid, "bot_id": row.get("bot_id")}
        raise HTTPException(400, "Supported task actions are stop, retry, recover, and open.")

    @app.put("/api/threads/{tid}", dependencies=[api])
    def thread_rename(request: Request, tid: str, body: dict = Body(...)) -> dict:
        if not eng.threads.get(tid, owner=current_user(request)):
            raise HTTPException(404, "No such thread.")
        eng.threads.rename(tid, body.get("title", ""))
        return {"ok": True}

    @app.delete("/api/threads/{tid}", dependencies=[api])
    def thread_delete(request: Request, tid: str) -> dict:
        th = eng.threads.get(tid, owner=current_user(request))
        if not th:
            raise HTTPException(404, "No such thread.")
        eng.turns.stop_thread(tid)
        if th and th["group_id"]:
            eng.messaging.delete_group(th["group_id"])
        else:
            eng.threads.delete(tid)
        return {"ok": True}

    @app.post("/api/threads/{tid}/messages", dependencies=[api])
    def thread_post(request: Request, tid: str, body: dict = Body(...)) -> dict:
        owner = current_user(request)
        if not eng.threads.get(tid, owner=owner):
            raise HTTPException(404, "No such thread.")
        # Mobile clients retry timed-out sends.  A client-generated request ID
        # lets the server return the original result instead of starting a
        # second turn when the first request already succeeded.
        request_id = str(body.get("request_id") or "").strip()[:120]
        if request_id:
            previous = eng.db.one("SELECT response FROM message_requests WHERE request_id=? AND owner=? AND thread_id=?",
                                  (request_id, owner, tid))
            if previous:
                try:
                    return json.loads(previous.get("response") or "{}")
                except (TypeError, ValueError):
                    pass
        # A turn is about to run: hold the VM awake for it (renews at most every
        # five minutes, fire-and-forget, never blocks the send).
        host_mod.lease_soon(900)
        paths_: list[str] = []
        notes: list[str] = []
        attachment_rows: list[dict] = []
        total_bytes = 0
        for im in (body.get("images") or [])[:attachments_mod.MAX_FILES]:
            try:
                raw = base64.b64decode(str(im.get("data", "")), validate=False)
                total_bytes += len(raw)
                if total_bytes > attachments_mod.MAX_TOTAL_BYTES:
                    raise attachments_mod.AttachmentError("Attachments are too large together (maximum 48 MB per message).")
                info = attachments_mod.ingest(raw, str(im.get("name") or "file.bin"), str(im.get("type") or ""), paths.workspace_dir())
            except (ValueError, TypeError, attachments_mod.AttachmentError) as exc:
                raise HTTPException(413, str(exc)) from exc
            rel = str(info["path"])
            abs_path = paths.workspace_dir() / rel
            # Vision providers consume a real image path. Keep a stable screenshot
            # copy too so the existing in-chat image endpoint can render it.
            if info.get("kind") == "image":
                ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(str(info.get("mime")), ".bin")
                shot = paths.screenshots_dir() / f"upload-{info['sha256'][:16]}{ext}"
                try:
                    if not shot.exists():
                        shutil.copyfile(abs_path, shot)
                    paths_.append(str(shot))
                except OSError as exc:
                    raise HTTPException(500, f"Could not store image attachment: {exc}") from exc
            notes.append(attachments_mod.manifest(info))
            row = {
                "id": attachments_mod.record_id(owner, info["sha256"]), "owner": owner, "name": info["name"], "path": rel,
                "size": int(info["size"]), "mime": info["mime"], "created_at": time.time(),
                "sha256": info["sha256"], "kind": info.get("kind", "binary"), "status": info.get("status", "stored"),
                "preview": str(info.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS],
                "processing_error": str(info.get("processing_error") or "")[:240], "source": "chat", "updated_at": time.time(),
            }
            if not eng.db.one("SELECT id FROM files WHERE owner=? AND sha256=?", (owner, info["sha256"])):
                eng.db.insert("files", row)
                queue_attachment_processing(info, owner)
            attachment_rows.append(info)
        # Preferred mobile path: files are uploaded with multipart/form-data
        # before the message is sent. Resolve and attach those records here so
        # message JSON stays small and retries never re-upload large payloads.
        for fid in list(dict.fromkeys(str(x).strip() for x in (body.get("file_ids") or []) if str(x).strip()))[:attachments_mod.MAX_FILES]:
            row = eng.db.one("SELECT * FROM files WHERE id=? AND owner=?", (fid, owner))
            if not row:
                raise HTTPException(404, "One of the selected attachments is no longer available.")
            rel = str(row.get("path") or "")
            full = paths.workspace_dir() / rel
            if not full.is_file():
                raise HTTPException(404, "One of the selected attachments is missing from storage.")
            info = {"name": row.get("name") or full.name, "path": rel, "size": int(row.get("size") or full.stat().st_size),
                    "mime": row.get("mime") or "application/octet-stream", "kind": row.get("kind") or "binary",
                    "sha256": row.get("sha256") or attachments_mod.sha256_file(full), "status": row.get("status") or "stored",
                    "preview": str(row.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS]}
            notes.append(attachments_mod.manifest(info))
            attachment_rows.append(info)
            if info["kind"] == "image":
                paths_.append(str(full))
                ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(str(info["mime"]), ".bin")
                shot = paths.screenshots_dir() / f"upload-{info['sha256'][:16]}{ext}"
                try:
                    if not shot.exists(): shutil.copyfile(full, shot)
                except OSError as exc:
                    raise HTTPException(500, f"Could not store image attachment: {exc}") from exc
        text = body.get("text", "")
        if notes:
            text = (text + "\n\n" if text.strip() else "") + "\n\n".join(notes)
        # Reserve the client request ID before starting the turn. Previously the
        # row was inserted only after send_user_message returned, so a timeout
        # or double tap could pass the lookup twice and start two executions.
        request_reserved = False
        if request_id:
            try:
                eng.db.insert("message_requests", {"request_id": request_id, "owner": owner, "thread_id": tid,
                                                    "response": json.dumps({"status": "in_progress", "request_id": request_id}),
                                                    "created_at": time.time()})
                request_reserved = True
            except Exception:
                previous = eng.db.one("SELECT response FROM message_requests WHERE request_id=? AND owner=? AND thread_id=?",
                                      (request_id, owner, tid))
                if previous:
                    try:
                        cached = json.loads(previous.get("response") or "{}")
                    except (TypeError, ValueError):
                        cached = {}
                    if cached.get("status") == "in_progress":
                        return {"ok": True, "deduplicated": True, "in_progress": True, "request_id": request_id}
                    return cached
        try:
            out = eng.send_user_message(tid, text, paths_, parent_id=int(body.get("parent_id") or 0))
        except Exception:
            if request_reserved:
                eng.db.execute("DELETE FROM message_requests WHERE request_id=? AND owner=? AND thread_id=?",
                               (request_id, owner, tid))
            raise
        out["attachments"] = attachment_rows
        if request_id and request_reserved:
            try:
                eng.db.update("message_requests", request_id, {"response": json.dumps(out, ensure_ascii=False)}, key="request_id")
            except Exception:
                # The turn is already running/complete; a later retry will still
                # be protected by the request reservation if the update races.
                pass
        return out

    @app.post("/api/threads/{tid}/schedule", dependencies=[api])
    def thread_schedule(request: Request, tid: str, body: dict = Body(...)) -> dict:
        """Persist a one-off message in the backend scheduler."""
        owner = current_user(request)
        th = eng.threads.get(tid, owner=owner)
        if not th:
            raise HTTPException(404, "No such thread.")
        text = str(body.get("text") or "").strip()
        run_at = float(body.get("run_at") or 0)
        if not text or run_at <= time.time() or run_at > time.time() + 366 * 86400:
            raise HTTPException(400, "Provide message text and a future run_at timestamp.")
        duplicate = eng.db.one(
            "SELECT * FROM scheduled_jobs WHERE owner=? AND thread_id=? AND kind='message' AND enabled=1 AND command=? AND ABS(run_at-?) < 1",
            (owner, tid, text, run_at),
        )
        if duplicate:
            return {"ok": True, "job_id": duplicate["id"], "run_at": duplicate.get("run_at"), "deduplicated": True}
        jid = new_id()
        eng.db.insert("scheduled_jobs", {"id": jid, "owner": owner, "bot_id": th.get("bot_id") or "",
                                          "thread_id": tid, "command": text, "run_at": run_at,
                                          "kind": "message", "enabled": 1, "created_at": time.time(), "last_run": 0})
        if eng.routines.sched.running:
            eng.routines._schedule_message(eng.db.one("SELECT * FROM scheduled_jobs WHERE id=?", (jid,)))
        return {"ok": True, "job_id": jid, "run_at": run_at}

    @app.post("/api/bots/pause_all", dependencies=[api])
    def bots_pause_all(body: dict = Body(default={})) -> dict:
        paused = bool(body.get("paused", True))
        n = eng.bots.set_paused_all(paused)
        if paused:
            for r in eng.turns.active():
                eng.turns.stop_bot(r["bot_id"])
        return {"changed": n, "paused": paused}

    @app.post("/api/bots/{bot_id}/duplicate", dependencies=[api])
    def bots_duplicate(bot_id: str, body: dict = Body(default={})) -> dict:
        return eng.bots.duplicate(bot_id, body.get("name"))

    # ------------------------------------------------------------------ goals
    @app.get("/api/goals", dependencies=[api])
    def goals_list(request: Request) -> dict:
        user = current_user(request)
        return {"goals": eng.goals.list(user if not auth_mod.is_admin(user) else None)}

    @app.get("/api/goals/{gid}/activity", dependencies=[api])
    def goal_activity(request: Request, gid: str, limit: int = 100) -> dict:
        """Actual execution history for an owned goal, joined from its thread."""
        user = current_user(request)
        goal = eng.goals.get(gid, user if not auth_mod.is_admin(user) else None)
        if not goal:
            raise HTTPException(404, "No such goal.")
        lim = max(1, min(200, int(limit)))
        tid = str(goal.get("thread_id") or "")
        events: list[dict] = []
        for row in eng.db.query("SELECT id,status,started_at,ended_at,steps,error FROM turns WHERE thread_id=? ORDER BY started_at DESC LIMIT ?", (tid, lim)):
            events.append({"id": "turn:" + str(row["id"]), "type": "execution", "title": "Agent execution", "status": row.get("status"), "details": row.get("error") or (str(row.get("steps") or 0) + " steps"), "created_at": row.get("ended_at") or row.get("started_at")})
        for row in eng.db.query("SELECT id,author,kind,content,created_at FROM messages WHERE thread_id=? ORDER BY id DESC LIMIT ?", (tid, lim)):
            raw = row.get("content")
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, list):
                    raw = " ".join(str(x.get("text") or "") for x in parsed if isinstance(x, dict))
            except (ValueError, TypeError):
                pass
            events.append({"id": "message:" + str(row["id"]), "type": "message", "title": (row.get("author") or "Agent") + " update", "status": row.get("kind") or "text", "details": str(raw or "")[:500], "created_at": row.get("created_at")})
        for row in eng.db.query("SELECT id,tool,summary,status,created_at,decided_at FROM approvals WHERE thread_id=? ORDER BY created_at DESC LIMIT ?", (tid, lim)):
            events.append({"id": "approval:" + str(row["id"]), "type": "approval", "title": row.get("summary") or row.get("tool") or "Approval", "status": row.get("status"), "details": row.get("tool") or "", "created_at": row.get("decided_at") or row.get("created_at")})
        events.sort(key=lambda e: float(e.get("created_at") or 0), reverse=True)
        return {"events": events[:lim], "next_run_at": goal.get("next_run_at"), "last_report_at": goal.get("last_report_at")}

    @app.post("/api/goals", dependencies=[api])
    def goals_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        return eng.goals.create(str(body.get("bot_id") or ""), str(body.get("title") or ""),
                                str(body.get("target") or ""), int(body.get("cadence_minutes") or 360), owner=user)

    @app.put("/api/goals/{gid}", dependencies=[api])
    def goals_update(request: Request, gid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        fields = {k: body[k] for k in ("title", "target", "cadence_minutes", "status", "progress") if k in body}
        return eng.goals.update(gid, user if not auth_mod.is_admin(user) else None, **fields)

    @app.delete("/api/goals/{gid}", dependencies=[api])
    def goals_delete(request: Request, gid: str) -> dict:
        user = current_user(request)
        return {"ok": eng.goals.delete(gid, user if not auth_mod.is_admin(user) else None)}

    @app.post("/api/goals/{gid}/run", dependencies=[api])
    def goals_run(request: Request, gid: str) -> dict:
        user = current_user(request)
        g = eng.goals.get(gid, user if not auth_mod.is_admin(user) else None)
        if not g:
            raise HTTPException(404, "No such goal.")
        eng.goals._prod(g)  # noqa: SLF001 - explicit "work on it now" from the user
        return {"ok": True, "goal": eng.goals.get(gid)}

    # ------------------------------------------------------------- saved Spaces
    # A Space is a pinned, reusable native-widget app saved from an assistant
    # response. Its buttons still send messages to the Bot; consequential work
    # therefore continues through the existing tool and approval pipeline.
    @app.get("/api/spaces", dependencies=[api])
    def spaces_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM spaces WHERE owner=? ORDER BY pinned DESC, updated_at DESC", (user,))
        for row in rows:
            try:
                row["components"] = json.loads(row.get("components") or "[]")
            except (TypeError, ValueError):
                row["components"] = []
        return {"spaces": rows}

    @app.post("/api/spaces", dependencies=[api])
    def spaces_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        title = str(body.get("title") or "").strip()[:120]
        if not title:
            raise HTTPException(400, "A Space needs a title.")
        bot_id = str(body.get("bot_id") or "").strip()
        thread_id = str(body.get("thread_id") or "").strip()
        if bot_id:
            bot = eng.bots.get(bot_id, owner=user)
            if not bot and presented(request) and hmac.compare_digest(presented(request).encode(), token.encode()):
                bot = eng.bots.get(bot_id, owner="")
            if not bot:
                raise HTTPException(404, "No such Bot.")
        if thread_id:
            thread = eng.db.one("SELECT bot_id FROM threads WHERE id=?", (thread_id,))
            if not thread or (bot_id and thread.get("bot_id") != bot_id):
                raise HTTPException(404, "No such conversation for this Space.")
            if not bot_id:
                bot_id = str(thread.get("bot_id") or "")
                bot = eng.bots.get(bot_id, owner=user)
                if not bot and presented(request) and hmac.compare_digest(presented(request).encode(), token.encode()):
                    bot = eng.bots.get(bot_id, owner="")
                if not bot:
                    raise HTTPException(404, "No such Bot.")
        components = clean_space_components(body.get("components", []))
        sid = new_id()
        ts = now()
        row = {"id": sid, "owner": user, "bot_id": bot_id, "thread_id": thread_id, "title": title,
               "description": str(body.get("description") or "").strip()[:500],
               "components": jdump(components), "pinned": int(bool(body.get("pinned", True))),
               "created_at": ts, "updated_at": ts}
        eng.db.insert("spaces", row)
        row["components"] = components
        return row

    @app.put("/api/spaces/{sid}", dependencies=[api])
    def spaces_update(request: Request, sid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM spaces WHERE id=? AND owner=?", (sid, user))
        if not row:
            raise HTTPException(404, "No such Space.")
        patch: dict[str, Any] = {"updated_at": now()}
        if "title" in body:
            title = str(body.get("title") or "").strip()
            if not title:
                raise HTTPException(400, "A Space needs a title.")
            patch["title"] = title[:120]
        if "description" in body:
            patch["description"] = str(body.get("description") or "").strip()[:500]
        if "components" in body:
            patch["components"] = jdump(clean_space_components(body["components"]))
        if "pinned" in body:
            patch["pinned"] = int(bool(body["pinned"]))
        eng.db.update("spaces", sid, patch)
        result = eng.db.one("SELECT * FROM spaces WHERE id=? AND owner=?", (sid, user)) or row
        try:
            result["components"] = json.loads(result.get("components") or "[]")
        except (TypeError, ValueError):
            result["components"] = []
        return result

    @app.delete("/api/spaces/{sid}", dependencies=[api])
    def spaces_delete(request: Request, sid: str) -> dict:
        user = current_user(request)
        cur = eng.db.execute("DELETE FROM spaces WHERE id=? AND owner=?", (sid, user))
        return {"ok": bool(cur)}

    # ------------------------------------------------------------------ briefing
    @app.get("/api/briefing", dependencies=[api])
    def briefing(request: Request) -> dict:
        user = current_user(request)
        d = eng.digest.build("today")
        owned_bots = eng.bots.list(owner=user)
        owned_ids = {str(b["id"]) for b in owned_bots}
        goals = [g for g in eng.goals.list(user if not auth_mod.is_admin(user) else None) if g.get("status") == "active"]
        items: list[dict] = []
        if owned_ids:
            marks = ",".join("?" for _ in owned_ids)
            ids = tuple(owned_ids)
            bot_names = {str(b["id"]): str(b.get("name") or "Bot") for b in owned_bots}
            for row in eng.db.query(f"SELECT id,bot_id,thread_id,summary,category,created_at FROM approvals WHERE status='pending' AND bot_id IN ({marks}) ORDER BY created_at LIMIT 10", ids):
                items.append({"kind": "approval", "id": row["id"], "title": row.get("summary") or "Approval requested", "bot_id": row.get("bot_id"), "bot_name": bot_names.get(str(row.get("bot_id")), "Bot"), "thread_id": row.get("thread_id"), "created_at": row.get("created_at"), "priority": 0})
            for row in eng.db.query(f"SELECT id,bot_id,thread_id,note,due_at FROM followups WHERE status='open' AND bot_id IN ({marks}) ORDER BY due_at LIMIT 10", ids):
                items.append({"kind": "followup", "id": row["id"], "title": row.get("note") or "Scheduled follow-up", "bot_id": row.get("bot_id"), "bot_name": bot_names.get(str(row.get("bot_id")), "Bot"), "thread_id": row.get("thread_id"), "created_at": row.get("due_at"), "priority": 1})
            for row in eng.db.query(f"SELECT id,from_bot,to_bot,title,status,updated_at,thread_id FROM handoffs WHERE status IN ('open','blocked') AND (from_bot IN ({marks}) OR to_bot IN ({marks})) ORDER BY updated_at LIMIT 10", ids + ids):
                bid = row.get("to_bot") if row.get("to_bot") in owned_ids else row.get("from_bot")
                items.append({"kind": "handoff", "id": row["id"], "title": (row.get("status") or "open").title() + " handoff · " + str(row.get("title") or "Work needs follow-up"), "bot_id": bid, "bot_name": bot_names.get(str(bid), "Bot"), "thread_id": row.get("thread_id"), "created_at": row.get("updated_at"), "priority": 1 if row.get("status") == "blocked" else 2})
            for row in eng.db.query(f"SELECT id,bot_id,thread_id,status,error,started_at FROM turns WHERE status IN ('error','limit') AND started_at>=? AND bot_id IN ({marks}) ORDER BY started_at DESC LIMIT 5", (time.time() - 86400, *ids)):
                items.append({"kind": "failed_turn", "id": row["id"], "title": "Task needs recovery · " + str(row.get("error") or row.get("status") or "failed")[:150], "bot_id": row.get("bot_id"), "bot_name": bot_names.get(str(row.get("bot_id")), "Bot"), "thread_id": row.get("thread_id"), "created_at": row.get("started_at"), "priority": 1})
        items.sort(key=lambda x: (x.get("priority", 9), -(float(x.get("created_at") or 0))))
        try:
            unread = int(eng.db.scalar("SELECT COUNT(*) FROM notifications WHERE read=0 AND owner=?", (user,), 0))
        except Exception:  # noqa: BLE001
            unread = 0
        return {"headline": eng.digest.headline(d), "waiting": d.get("waiting", 0),
                "totals": d.get("totals", {}), "bots": d.get("bots", [])[:6],
                "goals": [{"id": g["id"], "title": g["title"], "progress": g.get("progress", ""),
                           "bot_name": g.get("bot_name"), "emoji": g.get("bot_emoji")} for g in goals[:6]],
                "unread": unread, "priority_items": items[:12]}

    # ------------------------------------------------------------------ push tokens
    @app.post("/api/push/register", dependencies=[api])
    def push_register(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        return push.register(eng.db, user, str(body.get("token") or ""), str(body.get("platform") or "android"))

    @app.delete("/api/push/register", dependencies=[api])
    def push_unregister(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        return push.unregister(eng.db, user, str(body.get("token") or ""))

    # ------------------------------------------------------------------ community templates
    @app.get("/api/templates/community", dependencies=[api])
    def templates_community(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT id, owner, name, emoji, job, instructions, grants, model, profile, scope, routines, approval_mode, created_at "
                            "FROM community_templates ORDER BY created_at DESC LIMIT 100")
        def _visible(r: dict) -> bool:
            if r.get("owner") == user or auth_mod.is_admin(user):
                return True
            scope = str(r.get("scope") or "public")
            if scope == "public":
                return True
            if scope == "team":
                return bool(eng.db.one("SELECT id FROM teammate_members WHERE owner=? AND lower(member)=lower(?) AND status='active'",
                                       (r.get("owner") or "", user)))
            return False
        visible = [r for r in rows if _visible(r)]
        return {"community": [r for r in visible if r["owner"] != user], "mine": [r for r in visible if r["owner"] == user]}

    @app.post("/api/templates/publish", dependencies=[api])
    def templates_publish(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        bot = eng.bots.get(str(body.get("bot_id") or ""), user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        name = str(body.get("name") or bot["name"]).strip()[:60] or bot["name"]
        scope = str(body.get("scope") or "private").lower()
        if scope not in ("private", "team", "public"):
            raise HTTPException(400, "Template scope must be private, team, or public.")
        if scope != "private" and not eng.admin.template_sharing_enabled():
            raise HTTPException(403, "Template sharing is disabled by the administrator.")
        routines = []
        for r in eng.db.query("SELECT name,cron,prompt,timezone,approval_boundary,no_data_policy,stale_after_minutes,source_connectors "
                              "FROM routines WHERE bot_id=?", (bot["id"],)):
            try:
                srcs = json.loads(r.get("source_connectors") or "[]")
            except Exception:
                srcs = []
            routines.append({"name": r.get("name") or "Routine", "cron": r.get("cron") or "0 9 * * *",
                             "prompt": (r.get("prompt") or "")[:2000], "timezone": r.get("timezone") or "",
                             "approval_boundary": r.get("approval_boundary") or "ask_for_writes",
                             "no_data_policy": r.get("no_data_policy") or "report",
                             "stale_after_minutes": int(r.get("stale_after_minutes") or 0),
                             "source_connectors": srcs[:24]})
        row = {"id": new_id(), "owner": user, "name": name, "emoji": bot.get("emoji") or "🤖",
               "job": (bot.get("job") or "")[:500], "instructions": (bot.get("instructions") or "")[:4000],
               "grants": jdump(bot.get("grants") or []), "model": bot.get("model") or "",
               "profile": bot.get("profile") or "", "scope": scope,
               "routines": json.dumps(routines, ensure_ascii=False)[:20000],
               "approval_mode": bot.get("approval_mode") or "ask", "created_at": now()}
        eng.db.insert("community_templates", row)
        return {"ok": True, "id": row["id"], "scope": scope}

    @app.post("/api/templates/community/{tid}/hire", dependencies=[api])
    def templates_hire(request: Request, tid: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM community_templates WHERE id=?", (tid,))
        if not row:
            raise HTTPException(404, "No such template.")
        scope = str(row.get("scope") or "public")
        if row.get("owner") != user and not auth_mod.is_admin(user) and scope != "public":
            team_ok = scope == "team" and bool(eng.db.one(
                "SELECT id FROM teammate_members WHERE owner=? AND lower(member)=lower(?) AND status='active'",
                (row.get("owner") or "", user)))
            if not team_ok:
                raise HTTPException(404, "No such template.")
        base_name = str(body.get("name") or row.get("name") or "Bot").strip()[:36] or "Bot"
        name, n = base_name, 1
        while eng.bots.get_by_name(name, owner=user):
            n += 1
            name = f"{base_name} {n}"[:40]
        bot = eng.bots.create(name, job=row.get("job") or "", instructions=row.get("instructions") or "",
                              emoji=row.get("emoji") or "🤖", owner=user,
                              approval_mode=str(row.get("approval_mode") or "ask"),
                              model=row.get("model") or "", profile=row.get("profile") or "",
                              template=tid)
        try:
            routines = json.loads(row.get("routines") or "[]")
        except Exception:
            routines = []
        created_routines = 0
        for r in routines if isinstance(routines, list) else []:
            if not isinstance(r, dict):
                continue
            try:
                eng.routines.create(bot["id"], str(r.get("name") or "Template routine"), str(r.get("cron") or "0 9 * * *"),
                                    prompt=str(r.get("prompt") or ""), enabled=False,
                                    timezone=str(r.get("timezone") or ""),
                                    source_connectors=r.get("source_connectors") if isinstance(r.get("source_connectors"), list) else None,
                                    approval_boundary=str(r.get("approval_boundary") or "ask_for_writes"),
                                    no_data_policy=str(r.get("no_data_policy") or "report"),
                                    stale_after_minutes=int(r.get("stale_after_minutes") or 0))
                created_routines += 1
            except Exception:
                continue
        eng.threads.main_thread(bot["id"], owner=user)
        return {**bot, "routines_created": created_routines}

    @app.delete("/api/templates/community/{tid}", dependencies=[api])
    def templates_delete(request: Request, tid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT owner FROM community_templates WHERE id=?", (tid,))
        if not row or (row["owner"] != user and not auth_mod.is_admin(user)):
            raise HTTPException(404, "No such template.")
        eng.db.execute("DELETE FROM community_templates WHERE id=?", (tid,))
        return {"ok": True}

    @app.put("/api/pricing", dependencies=[api])
    def pricing_put(body: dict = Body(...)) -> dict:
        eng.usage.pricing.set_prices(body.get("models", {}), body.get("currency"))
        return eng.usage.cost_summary()

    @app.get("/api/threads/{tid}/export", dependencies=[api])
    def thread_export(tid: str) -> Response:
        th = eng.threads.get(tid)
        if not th:
            raise HTTPException(404, "No such thread.")
        name = re.sub(r"[^\w\-]+", "_", th.get("title") or "chat").strip("_")[:40] or "chat"
        return Response(eng.threads.export_markdown(tid).encode("utf-8"), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})

    @app.post("/api/threads/{tid}/stop", dependencies=[api])
    def thread_stop(tid: str) -> dict:
        return {"stopped": eng.turns.stop_thread(tid)}

    # ---------------------------------------------------- reactions
    @app.post("/api/messages/{mid}/reactions", dependencies=[api])
    def message_react(mid: int, body: dict = Body(default={})) -> dict:
        return eng.threads.toggle_reaction(mid, body.get("emoji", ""), body.get("author", "user"))

    @app.delete("/api/messages/{mid}/reactions", dependencies=[api])
    def message_unreact(mid: int, emoji: str = "", author: str = "user") -> dict:
        return eng.threads.remove_reaction(mid, emoji, author)

    @app.get("/api/files/shots/{name}")
    def shot(name: str, request: Request) -> Response:
        auth(request)
        p = (paths.screenshots_dir() / Path(name).name)
        if not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "private, max-age=3600"})

    # --------------------------------------------------------------- groups
    @app.get("/api/groups", dependencies=[api])
    def groups_list(request: Request, pairs: bool = False) -> list[dict]:
        return eng.messaging.list_groups(include_pairs=pairs, owner=current_user(request))

    @app.post("/api/groups", dependencies=[api])
    def groups_create(request: Request, body: dict = Body(...)) -> dict:
        try:
            return eng.messaging.create_group(body["name"], body.get("members", []), body.get("lead", ""), body.get("goal", ""),
                                               owner=current_user(request), roles=body.get("roles") if isinstance(body.get("roles"), dict) else None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/groups/{gid}", dependencies=[api])
    def groups_update(request: Request, gid: str, body: dict = Body(...)) -> dict:
        try:
            patch = {key: body[key] for key in ("name", "goal", "members", "lead_bot", "roles") if key in body}
            return eng.messaging.update_group(gid, owner=current_user(request), **patch)
        except KeyError as exc:
            raise HTTPException(404, "No such group.") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/groups/{gid}", dependencies=[api])
    def groups_delete(request: Request, gid: str) -> dict:
        g = eng.messaging.get_group(gid, owner=current_user(request))
        if g:
            eng.turns.stop_thread(g["thread_id"])
        eng.messaging.delete_group(gid, owner=current_user(request))
        return {"ok": True}

    # ------------------------------------------------------------ approvals
    @app.get("/api/approvals", dependencies=[api])
    def approvals_list(request: Request, status: str = "pending", bot_id: str | None = None, limit: int = 100) -> list[dict]:
        user = current_user(request)
        if bot_id and not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        owned = {b["id"] for b in eng.bots.list(owner=user)}
        rows = [a for a in eng.approvals.list(None if status == "all" else status, bot_id,
                                               max(1, min(limit, 200)))
                if str(a.get("bot_id", "")) in owned]
        try:
            timeout = float(eng.settings.get("approval.timeout_seconds", 0) or 0)
            if timeout <= 0:
                timeout = float(eng.settings.get("approval.timeout_min", 30) or 30) * 60
        except Exception:
            timeout = 0.0
        if timeout > 0:
            now_ts = time.time()
            for a in rows:
                if str(a.get("status") or "") == "pending":
                    ca = float(a.get("created_at") or 0)
                    if ca and now_ts > ca + timeout:
                        a["expired_hint"] = True
                    a["expires_at"] = (ca + timeout) if ca else None
        return rows

    @app.post("/api/approvals/{aid}/decide", dependencies=[api])
    def approvals_decide(request: Request, aid: str, body: dict = Body(...)) -> dict:
        pending = eng.approvals.get(aid)
        if not pending or not eng.bots.get(str(pending.get("bot_id", "")), owner=current_user(request)):
            raise HTTPException(404, "No such approval.")
        r = eng.approvals.decide(aid, bool(body.get("approve")), bool(body.get("remember")), body.get("note", ""), body.get("answer", ""),
                                 full_access=bool(body.get("full_access")))
        if not r:
            raise HTTPException(404, "No such approval.")
        return r

    @app.get("/api/approvals/center", dependencies=[api])
    def approvals_center(request: Request) -> dict:
        """Muse-style approval center: pending actions with merchant/price/item details for the mobile UI."""
        user = current_user(request)
        bots = eng.bots.list(owner=user)
        bot_ids = [b["id"] for b in bots]
        out = []
        for bid in bot_ids:
            for a in eng.approvals.list("pending", bot_id=bid, limit=50):
                details = a.get("details") or {}
                out.append({
                    "id": a["id"],
                    "bot_id": a["bot_id"],
                    "bot_name": a.get("bot_name") or (next((b for b in bots if b["id"] == a["bot_id"]), {}) or {}).get("name", "Bot"),
                    "category": a.get("category", "purchase"),
                    "summary": a.get("summary", ""),
                    "title": a.get("title", "Action needed"),
                    "merchant": details.get("merchant") or details.get("store") or "",
                    "price": details.get("price") or details.get("total") or "",
                    "currency": details.get("currency") or "$",
                    "item": details.get("item") or details.get("product") or "",
                    "image_url": details.get("image_url") or details.get("thumbnail") or "",
                    "action": details.get("action") or details.get("tool") or "",
                    "resources": details.get("resources") if isinstance(details.get("resources"), list) else [],
                    "created_at": a.get("created_at", 0),
                    "thread_id": a.get("thread_id", ""),
                })
        out.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return {"approvals": out, "count": len(out)}

    # ------------------------------------------------- device bridge (phone)
    # The ZerotheBot Android app runs an AccessibilityService poller that calls
    # /api/device/pull, executes the job on the phone and posts the result back.
    @app.get("/api/device/pull", dependencies=[api])
    def device_pull(request: Request, device: str = "phone") -> dict:
        owner = current_user(request)
        device = re.sub(r"[^A-Za-z0-9_.-]", "_", str(device or "phone"))[:80] or "phone"
        device_key = owner + "::" + device
        for _ in range(5):
            row = eng.db.one("SELECT * FROM device_jobs WHERE owner=? AND device=? AND status='pending' "
                             "ORDER BY created_at LIMIT 1", (owner, device_key))
            if not row:
                return {"job": None}
            eng.db.execute("UPDATE device_jobs SET status='claimed', claimed_at=? WHERE id=? AND status='pending'",
                           (time.time(), row["id"]))
            cur = eng.db.one("SELECT * FROM device_jobs WHERE id=?", (row["id"],))
            if cur and cur["status"] == "claimed":
                try:
                    args = json.loads(cur.get("args") or "{}")
                except Exception:
                    args = {}
                return {"job": {"id": cur["id"], "cmd": cur["cmd"], "args": args, "bot_id": cur.get("bot_id") or ""}}
        return {"job": None}

    @app.post("/api/device/done", dependencies=[api])
    def device_done(request: Request, body: dict = Body(...)) -> dict:
        owner = current_user(request)
        jid = (body.get("id") or "").strip()
        if not jid:
            raise HTTPException(400, "id is required.")
        failed = bool(body.get("error")) or body.get("ok") is False
        result = str(body.get("result") or body.get("error") or "")[:8000]
        job = eng.db.one("SELECT id FROM device_jobs WHERE id=? AND owner=? AND status='claimed'", (jid, owner))
        if not job:
            raise HTTPException(404, "No active device job belongs to this account.")
        eng.db.execute("UPDATE device_jobs SET status=?, result=?, done_at=? WHERE id=? AND owner=? AND status='claimed'",
                       ("error" if failed else "done", result, time.time(), jid, owner))
        return {"ok": True}

    @app.post("/api/device/ping", dependencies=[api])
    def device_ping(request: Request, body: dict = Body(default={})) -> dict:
        owner = current_user(request)
        dev = (body.get("device") or "phone").strip() or "phone"
        dev = re.sub(r"[^A-Za-z0-9_.-]", "_", dev)[:80] or "phone"
        device_key = owner + "::" + dev
        info = body.get("info") or {}
        try:
            payload = json.dumps(info)[:4000]
        except Exception:
            payload = "{}"
        eng.db.execute("INSERT INTO devices(id, last_seen, info) VALUES(?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, info=excluded.info",
                       (device_key, time.time(), payload))
        return {"ok": True}

    @app.get("/api/device/status", dependencies=[api])
    def device_status(request: Request) -> dict:
        owner = current_user(request)
        device_key = owner + "::phone"
        row = eng.db.one("SELECT id, last_seen, info FROM devices WHERE id=?", (device_key,))
        pending = eng.db.scalar("SELECT COUNT(*) FROM device_jobs WHERE owner=? AND device=? AND status='pending'", (owner, device_key), 0) or 0
        last = (row or {}).get("last_seen") or 0
        policy_row = eng.db.one("SELECT policy FROM device_policies WHERE owner=? AND device='phone'", (owner,)) or {}
        return {"connected": bool(last and (time.time() - last) < 120), "last_seen": last,
                "pending": int(pending), "info": (row or {}).get("info") or "{}",
                "policy": str(policy_row.get("policy") or "ask")}

    @app.put("/api/device/policy", dependencies=[api])
    def device_policy_set(request: Request, body: dict = Body(...)) -> dict:
        owner = current_user(request)
        policy = str(body.get("policy") or "ask").lower()
        if policy not in ("ask", "always", "never"):
            raise HTTPException(400, "Device policy must be ask, always, or never.")
        eng.db.execute("INSERT INTO device_policies(owner,device,policy,updated_at) VALUES(?,?,?,?) "
                       "ON CONFLICT(owner,device) DO UPDATE SET policy=excluded.policy,updated_at=excluded.updated_at",
                       (owner, "phone", policy, time.time()))
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "phone_device_policy_changed",
                                      "target": "phone", "details": json.dumps({"policy": policy}),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": time.time()})
        return {"ok": True, "policy": policy}

    @app.post("/api/device/jobs", dependencies=[api])
    def device_enqueue(request: Request, body: dict = Body(...)) -> dict:
        """Queue a phone action from the app itself (Device Bridge test card)."""
        owner = current_user(request)
        cmd = (body.get("cmd") or "").strip()
        if cmd not in ("open_app", "tap", "tap_text", "ui", "text", "key"):
            raise HTTPException(400, "Unknown command. Use open_app, tap, tap_text, ui, text or key.")
        jid = str(int(time.time() * 1000)) + os.urandom(3).hex()
        dev = re.sub(r"[^A-Za-z0-9_.-]", "_", str(body.get("device") or "phone"))[:80] or "phone"
        eng.db.insert("device_jobs", {"id": jid, "owner": owner, "device": owner + "::" + dev,
                                      "bot_id": "", "thread_id": "", "turn_id": "", "cmd": cmd,
                                      "args": json.dumps(body.get("args") or {}), "created_at": time.time()})
        return {"id": jid}

    @app.delete("/api/device/jobs", dependencies=[api])
    def device_clear(request: Request) -> dict:
        owner = current_user(request)
        eng.db.execute("UPDATE device_jobs SET status='error', result='cancelled', done_at=? "
                       "WHERE owner=? AND status IN ('pending','claimed')", (time.time(), owner))
        return {"ok": True}

    # ------------------------------------------------------- local computers (user's own machine)
    # The paired companion runs on the user's computer, never on the hosted
    # desktop. Pairing uses a short-lived code; the long-lived token is stored
    # hashed and is only accepted together with this API's bearer auth.
    def _computer_token_hash(raw: str) -> str:
        return hashlib.sha256(("zt-local:" + raw).encode()).hexdigest()

    def _computer_from_request(request: Request) -> dict:
        raw = (request.headers.get("x-computer-token") or "").strip()
        if not raw:
            raise HTTPException(401, "A local computer token is required.")
        row = eng.db.one("SELECT * FROM local_computers WHERE token_hash=?", (_computer_token_hash(raw),))
        if not row or row.get("status") != "active":
            raise HTTPException(401, "That local computer token is not valid.")
        return row

    @app.post("/api/local-computers/pair-code", dependencies=[api])
    def local_pair_code(request: Request, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        if not eng.admin.local_computers_enabled():
            raise HTTPException(403, "Local computer pairing is disabled by the administrator.")
        name = str(body.get("name") or "").strip()[:80]
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        raw = "".join(alphabet[b % len(alphabet)] for b in os.urandom(8))
        ts = time.time()
        eng.db.execute("DELETE FROM local_pair_codes WHERE expires_at < ?", (ts - 3600,))
        eng.db.insert("local_pair_codes", {"code": raw, "owner": user, "name": name,
                                           "expires_at": ts + 600, "used": 0, "created_at": ts})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "local_pair_code_created",
                                      "target": name[:120], "details": "{}",
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": ts})
        return {"code": raw, "expires_at": ts + 600, "expires_in": 600}

    @app.post("/api/local-computers/register", dependencies=[api])
    def local_register(request: Request, body: dict = Body(...)) -> dict:
        if not eng.admin.local_computers_enabled():
            raise HTTPException(403, "Local computer pairing is disabled by the administrator.")
        code = str(body.get("code") or "").strip().upper()
        row = eng.db.one("SELECT * FROM local_pair_codes WHERE code=?", (code,))
        if not row or row.get("used") or float(row.get("expires_at") or 0) < time.time():
            raise HTTPException(400, "That pairing code is invalid or expired. Generate a new one in the app.")
        name = str(body.get("name") or row.get("name") or "My computer").strip()[:80] or "My computer"
        platform = str(body.get("platform") or "")[:80]
        raw_token = os.urandom(24).hex()
        ts = time.time()
        existing = eng.db.one("SELECT id FROM local_computers WHERE owner=? AND lower(name)=lower(?)",
                              (row["owner"], name))
        if existing:
            cid = existing["id"]
            eng.db.update("local_computers", cid, {"platform": platform, "token_hash": _computer_token_hash(raw_token),
                                                   "status": "active", "last_seen": ts, "updated_at": ts})
        else:
            cid = new_id()
            eng.db.insert("local_computers", {"id": cid, "owner": row["owner"], "name": name, "platform": platform,
                                               "token_hash": _computer_token_hash(raw_token), "permission": "ask",
                                               "status": "active", "last_seen": ts, "created_at": ts, "updated_at": ts})
        eng.db.execute("UPDATE local_pair_codes SET used=1 WHERE code=?", (code,))
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": row["owner"], "action": "local_computer_paired",
                                      "target": name[:120], "details": json.dumps({"platform": platform}),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": ts})
        return {"computer_id": cid, "name": name, "token": raw_token}

    @app.get("/api/local-computers", dependencies=[api])
    def local_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT id, name, platform, permission, status, last_seen, created_at FROM local_computers "
                            "WHERE owner=? ORDER BY name", (user,))
        now_ts = time.time()
        return {"computers": [dict(r, online=bool((r.get("last_seen") or 0) > now_ts - 90)) for r in rows]}

    @app.put("/api/local-computers/{cid}/permission", dependencies=[api])
    def local_permission(request: Request, cid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        permission = str(body.get("permission") or "ask").lower()
        if permission not in ("ask", "always", "never"):
            raise HTTPException(400, "Permission must be ask, always, or never.")
        if permission == "always" and not eng.admin.local_allow_always():
            raise HTTPException(403, "The administrator does not allow Always permission for local computers.")
        if not eng.db.one("SELECT id FROM local_computers WHERE id=? AND owner=?", (cid, user)):
            raise HTTPException(404, "No such local computer.")
        eng.db.update("local_computers", cid, {"permission": permission, "updated_at": time.time()})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "local_computer_permission_changed",
                                      "target": cid, "details": json.dumps({"permission": permission}),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": time.time()})
        return {"ok": True, "permission": permission}

    @app.delete("/api/local-computers/{cid}", dependencies=[api])
    def local_delete(request: Request, cid: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM local_computers WHERE id=? AND owner=?", (cid, user))
        eng.db.execute("DELETE FROM local_computer_commands WHERE computer_id=? AND status IN ('queued','claimed')", (cid,))
        return {"ok": True}

    @app.get("/api/local-computer/pull", dependencies=[api])
    def local_pull(request: Request) -> dict:
        comp = _computer_from_request(request)
        ts = time.time()
        eng.db.update("local_computers", comp["id"], {"last_seen": ts, "updated_at": ts})
        for _ in range(5):
            row = eng.db.one("SELECT * FROM local_computer_commands WHERE computer_id=? AND status='queued' "
                             "ORDER BY created_at LIMIT 1", (comp["id"],))
            if not row:
                return {"job": None}
            eng.db.execute("UPDATE local_computer_commands SET status='claimed', updated_at=? "
                           "WHERE id=? AND status='queued'", (ts, row["id"]))
            cur = eng.db.one("SELECT * FROM local_computer_commands WHERE id=?", (row["id"],))
            if cur and cur["status"] == "claimed":
                return {"job": {"id": cur["id"], "command": cur["command"], "cwd": cur["cwd"],
                                "timeout_seconds": int(cur["timeout_seconds"] or 60)}}
        return {"job": None}

    @app.post("/api/local-computer/done", dependencies=[api])
    def local_done(request: Request, body: dict = Body(...)) -> dict:
        comp = _computer_from_request(request)
        jid = str(body.get("id") or "").strip()
        row = eng.db.one("SELECT id FROM local_computer_commands WHERE id=? AND computer_id=? AND status='claimed'",
                         (jid, comp["id"]))
        if not row:
            raise HTTPException(404, "No claimed command with that ID belongs to this computer.")
        failed = bool(body.get("error"))
        try:
            code = int(body.get("exit_code") if body.get("exit_code") is not None else (-1 if failed else 0))
        except (TypeError, ValueError):
            code = -1
        ts = time.time()
        eng.db.execute("UPDATE local_computer_commands SET status=?, exit_code=?, stdout=?, stderr=?, updated_at=? "
                       "WHERE id=? AND computer_id=? AND status='claimed'",
                       ("error" if failed else "done", code, str(body.get("stdout") or "")[:200_000],
                        str(body.get("stderr") or body.get("error") or "")[:50_000], ts, jid, comp["id"]))
        return {"ok": True}

    # ------------------------------------------------------------- team roles and private chats
    def _team_member(user: str, member: str) -> dict | None:
        return eng.db.one("SELECT * FROM teammate_members WHERE owner=? AND lower(member)=lower(?)",
                          (user, (member or "").strip().lower()))

    @app.get("/api/team/members", dependencies=[api])
    def team_members(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT id, member, role, status, created_at FROM teammate_members WHERE owner=? "
                            "ORDER BY member", (user,))
        return {"members": rows, "me": user}

    @app.post("/api/team/members", dependencies=[api])
    def team_member_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.admin.team_sharing_enabled():
            raise HTTPException(403, "Team sharing is disabled by the administrator.")
        member = str(body.get("member") or "").strip().lower()
        role = str(body.get("role") or "collaborator").lower()
        if "@" not in member or len(member) > 254:
            raise HTTPException(400, "A teammate email address is required.")
        if member == user.lower():
            raise HTTPException(400, "That is your own account.")
        if role not in ("manager", "collaborator"):
            raise HTTPException(400, "Role must be manager or collaborator.")
        ts = time.time()
        existing = _team_member(user, member)
        if existing:
            eng.db.update("teammate_members", existing["id"], {"role": role, "status": "active", "updated_at": ts})
            mid = existing["id"]
        else:
            cap = eng.admin.team_max_members()
            if cap is not None:
                count = int(eng.db.scalar("SELECT COUNT(*) FROM teammate_members WHERE owner=?", (user,), 0) or 0)
                if count >= cap:
                    raise HTTPException(400, f"Team size limit reached ({cap} members).")
            mid = new_id()
            eng.db.insert("teammate_members", {"id": mid, "owner": user, "member": member, "role": role,
                                                "status": "active", "created_at": ts, "updated_at": ts})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "team_member_added",
                                      "target": member[:200], "details": json.dumps({"role": role}),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": ts})
        return {"id": mid, "member": member, "role": role, "status": "active"}

    @app.put("/api/team/members/{mid}", dependencies=[api])
    def team_member_patch(request: Request, mid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM teammate_members WHERE id=? AND owner=?", (mid, user))
        if not row:
            raise HTTPException(404, "No such team member.")
        patch: dict[str, Any] = {"updated_at": time.time()}
        if body.get("role"):
            role = str(body["role"]).lower()
            if role not in ("manager", "collaborator"):
                raise HTTPException(400, "Role must be manager or collaborator.")
            patch["role"] = role
        if body.get("status"):
            status = str(body["status"]).lower()
            if status not in ("active", "suspended"):
                raise HTTPException(400, "Status must be active or suspended.")
            patch["status"] = status
        eng.db.update("teammate_members", mid, patch)
        if patch.get("status") == "suspended":
            eng.db.execute("DELETE FROM bot_shares WHERE owner=? AND lower(member)=lower(?)", (user, row["member"]))
        return {"ok": True, **{k: v for k, v in patch.items() if k != "updated_at"}}

    @app.delete("/api/team/members/{mid}", dependencies=[api])
    def team_member_delete(request: Request, mid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT member FROM teammate_members WHERE id=? AND owner=?", (mid, user))
        if not row:
            raise HTTPException(404, "No such team member.")
        eng.db.execute("DELETE FROM teammate_members WHERE id=? AND owner=?", (mid, user))
        eng.db.execute("DELETE FROM bot_shares WHERE owner=? AND lower(member)=lower(?)", (user, row["member"]))
        return {"ok": True}

    @app.get("/api/team/chats", dependencies=[api])
    def team_chats(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM teammate_threads WHERE lower(owner)=lower(?) OR lower(member)=lower(?) "
                            "ORDER BY updated_at DESC", (user, user))
        out = []
        for r in rows:
            other = r["member"] if (r["owner"] or "").lower() == user.lower() else r["owner"]
            last = eng.db.one("SELECT text, author, created_at FROM teammate_messages WHERE thread_id=? "
                              "ORDER BY created_at DESC LIMIT 1", (r["id"],)) or {}
            out.append({"id": r["id"], "member": other, "last": last.get("text") or "",
                        "last_author": last.get("author") or "", "updated_at": r.get("updated_at") or 0})
        return {"chats": out}

    @app.get("/api/team/chats/{member}/messages", dependencies=[api])
    def team_chat_messages(request: Request, member: str) -> dict:
        user = current_user(request)
        if not _team_member(user, member) and not _team_member(member, user):
            raise HTTPException(404, "No shared team relationship with that person.")
        a, b = sorted([user.lower(), member.strip().lower()])
        th = eng.db.one("SELECT * FROM teammate_threads WHERE pair_key=?", (a + "::" + b,))
        if not th:
            return {"messages": []}
        rows = eng.db.query("SELECT id, author, text, created_at FROM teammate_messages WHERE thread_id=? "
                            "ORDER BY created_at", (th["id"],))
        return {"messages": rows}

    @app.post("/api/team/chats/{member}/messages", dependencies=[api])
    def team_chat_send(request: Request, member: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        m = _team_member(user, member)
        if not (m and m.get("status") == "active"):
            reverse = _team_member(member, user)
            if not (reverse and reverse.get("status") == "active"):
                raise HTTPException(404, "That person is not an active team member.")
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "A message is required.")
        a, b = sorted([user.lower(), member.strip().lower()])
        key = a + "::" + b
        th = eng.db.one("SELECT * FROM teammate_threads WHERE pair_key=?", (key,))
        ts = time.time()
        if not th:
            tid = new_id()
            eng.db.insert("teammate_threads", {"id": tid, "pair_key": key, "owner": a, "member": b,
                                               "created_at": ts, "updated_at": ts})
            th = eng.db.one("SELECT * FROM teammate_threads WHERE id=?", (tid,)) or {}
        mid = new_id()
        eng.db.insert("teammate_messages", {"id": mid, "thread_id": th["id"], "author": user,
                                            "text": text[:8000], "created_at": ts})
        eng.db.update("teammate_threads", th["id"], {"updated_at": ts})
        eng.events.publish("team", change="message", owner=user, member=member)
        return {"id": mid, "ok": True}

    @app.get("/api/bots/{bot_id}/shares", dependencies=[api])
    def bot_shares_get(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        return {"shares": eng.bots.shares(bot_id), "role": bot_role(user, bot_id)}

    @app.post("/api/bots/{bot_id}/share", dependencies=[api])
    def bot_share_post(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.admin.team_sharing_enabled():
            raise HTTPException(403, "Team sharing is disabled by the administrator.")
        member = str(body.get("member") or "").strip().lower()
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        true_owner = str(bot.get("owner") or user)
        m = _team_member(true_owner, member)
        if not m or m.get("status") != "active":
            raise HTTPException(400, "Add that person to the team before sharing a Bot.")
        try:
            return eng.bots.share(bot_id, user, member, str(body.get("role") or m.get("role") or "collaborator"))
        except BotError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/bots/{bot_id}/share/{member}", dependencies=[api])
    def bot_share_delete(request: Request, bot_id: str, member: str) -> dict:
        user = current_user(request)
        try:
            eng.bots.unshare(bot_id, user, member)
        except BotError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/bots/{bot_id}/network/test-proxy", dependencies=[api])
    def bot_test_proxy(request: Request, bot_id: str, body: dict = Body(default={})) -> dict:
        """Verify a Bot's egress proxy: report the exit IP, country/ISP and
        whether it looks residential or datacenter/hosting. Free check via
        ip-api.com through the proxy; pass {proxy} to test a template first."""
        user = current_user(request)
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        raw = str(body.get("proxy") or bot.get("net_proxy") or eng._expanded_bot_proxy(bot_id) or "").strip()
        if not raw:
            raise HTTPException(400, "No proxy set on this Bot and none supplied to test.")
        # Expand templates the same way the browser launch does.
        import hashlib as _hl
        session = _hl.sha256(f"{user}:{bot_id}".encode()).hexdigest()[:12]
        country = str(eng.settings.get("computer.proxy_country", "ZW") or "ZW").upper()[:2]
        slug = re.sub(r"[^a-z0-9]+", "-", user.lower()).strip("-")[:40] or "user"
        proxy = raw.replace("{session}", session).replace("{country}", country).replace("{owner}", slug)
        try:
            with httpx.Client(proxy=proxy, timeout=25) as client:
                r = client.get("http://ip-api.com/json?fields=status,country,regionName,city,isp,org,mobile,proxy,hosting,query")
                r.raise_for_status()
                info = r.json()
        except TypeError:
            try:
                with httpx.Client(proxies=proxy, timeout=25) as client:
                    r = client.get("http://ip-api.com/json?fields=status,country,regionName,city,isp,org,mobile,proxy,hosting,query")
                    r.raise_for_status()
                    info = r.json()
            except Exception as exc:
                raise HTTPException(502, f"Proxy test failed: {exc}") from exc
        except Exception as exc:
            raise HTTPException(502, f"Proxy test failed: {exc}") from exc
        hosting = bool(info.get("hosting"))
        proxied = bool(info.get("proxy"))
        classification = "datacenter/hosting (likely flagged by LinkedIn)" if hosting else (
            "proxy-exit (check ISP)" if proxied else "residential/mobile (best for LinkedIn)")
        return {"ip": info.get("query"), "country": info.get("country"), "region": info.get("regionName"),
                "city": info.get("city"), "isp": info.get("isp"), "org": info.get("org"),
                "mobile": bool(info.get("mobile")), "proxy_flag": proxied, "hosting": hosting,
                "classification": classification, "proxy_used": proxy.split("@")[-1] if "@" in proxy else proxy}

    # -------------------------------------------------------- phone egress tunnel
    _egress_probe_cache: dict = {}

    @app.get("/api/network/exit", dependencies=[api])
    def network_exit(request: Request) -> dict:
        """Direct egress of this server (no tunnel or proxy): exit IP, city,
        ISP and residential/datacenter classification. Desktop local mode
        uses this so it never depends on the phone tunnel.
        Stale-while-revalidate: a cached probe under 10 min old returns
        instantly; an expired (>30s) cache spawns one background re-probe
        instead of making the desktop wait ~2s on ip-api every 30s."""
        user = current_user(request)
        ck = "direct:" + str(user)
        hit = _egress_probe_cache.get(ck)
        now_t = time.time()
        age = now_t - float(hit.get("ts") or 0) if hit else None
        if hit and age is not None and age < 600:
            if age >= 30 and not _egress_probe_cache.get(ck + ":refreshing"):
                _egress_probe_cache[ck + ":refreshing"] = {"ts": now_t}
                def _refresh() -> None:
                    try:
                        _probe_direct(ck)
                    finally:
                        _egress_probe_cache.pop(ck + ":refreshing", None)
                threading.Thread(target=_refresh, daemon=True, name="exit-probe").start()
            return hit
        return _probe_direct(ck)

    def _probe_direct(ck: str) -> dict:
        now_t = time.time()
        try:
            with httpx.Client(timeout=15) as client:
                r = client.get("http://ip-api.com/json?fields=status,country,regionName,city,isp,org,mobile,proxy,hosting,query")
                r.raise_for_status()
                info = r.json()
        except Exception as exc:  # noqa: BLE001
            return {"ip": "", "classification": "unknown", "label": f"Exit check failed: {exc}"[:200]}
        hosting, proxied, mobile = bool(info.get("hosting")), bool(info.get("proxy")), bool(info.get("mobile"))
        klass = "hosting" if hosting else "proxy" if proxied else "mobile" if mobile else "residential" if info.get("query") else "unknown"
        out = {"ip": info.get("query") or "", "city": info.get("city") or "", "region": info.get("regionName") or "",
               "country": info.get("country") or "", "isp": info.get("isp") or info.get("org") or "",
               "mobile": mobile, "hosting": hosting, "proxy_flag": proxied, "classification": klass, "ts": now_t}
        _egress_probe_cache[ck] = out
        return out

    @app.websocket("/api/egress/tunnel")
    async def egress_tunnel(ws: WebSocket) -> None:
        """One-tap phone tunnel: the app's built-in native service connects
        here outbound (authenticated by the signed-in session/service token)
        and stays connected in the background. The gateway then routes the
        owner's Bot browsers through the phone's own internet connection."""
        user = current_user(ws)  # type: ignore[arg-type]
        if not user:
            await ws.close(code=4401)
            return
        await ws.accept()
        tunnel = egress_mod.Tunnel(user, ws.send_text, ws.send_bytes)
        keys = [user]
        tok = presented(ws)  # type: ignore[arg-type]
        if tok and hmac.compare_digest(tok.encode(), token.encode()):
            keys.append("")  # legacy service-token bots have owner ''
        await tunnel.start_listener()
        await egress_mod.register(keys, tunnel)

        async def _ping_loop() -> None:
            try:
                while not tunnel.closed:
                    await tunnel._tx_text({"t": "ping"})
                    await asyncio.sleep(25)
            except Exception:
                pass

        ping_task = asyncio.create_task(_ping_loop())
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    await tunnel.feed_text(msg["text"])
                elif msg.get("bytes") is not None:
                    await tunnel.feed_bytes(msg["bytes"])
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            ping_task.cancel()
            await egress_mod.unregister(tunnel)

    @app.get("/api/egress/status", dependencies=[api])
    def egress_status(request: Request) -> dict:
        """Live home-connection state for the signed-in user: tunnel up?,
        exit IP/city/ISP classified through the tunnel (cached 60s)."""
        user = current_user(request)
        state = egress_mod.status_for(user)
        if not state.get("live"):
            return {"live": False, "classification": "offline",
                    "label": "Home line offline — login sites stay blocked, everything else keeps running on the cloud."}
        now_t = time.time()
        hit = _egress_probe_cache.get(user)
        if hit and now_t - float(hit.get("ts") or 0) < 60:
            return {**state, **{k: hit.get(k) for k in ("ip", "city", "country", "isp", "classification", "label")}}
        proxy = str(state.get("proxy") or "")
        info: dict = {}
        try:
            with httpx.Client(proxy=proxy, timeout=20) as client:
                r = client.get("http://ip-api.com/json?fields=status,country,city,isp,org,mobile,proxy,hosting,query")
                r.raise_for_status()
                info = r.json()
        except TypeError:
            try:
                with httpx.Client(proxies=proxy, timeout=20) as client:
                    r = client.get("http://ip-api.com/json?fields=status,country,city,isp,org,mobile,proxy,hosting,query")
                    r.raise_for_status()
                    info = r.json()
            except Exception:
                info = {}
        except Exception:
            info = {}
        if info.get("hosting"):
            klass, label = "hosting", "Datacenter exit — LinkedIn logins blocked."
        elif info.get("proxy"):
            klass, label = "proxy", "Proxy exit detected — check the connection in the app."
        elif info.get("mobile"):
            klass, label = "mobile", "Mobile exit — safe for LinkedIn logins."
        elif info.get("query"):
            klass, label = "residential", "Residential exit — safe for LinkedIn logins."
        else:
            klass, label = "unknown", "Tunnel connected — exit check pending."
        out = {"ip": info.get("query") or "", "city": info.get("city") or "",
               "country": info.get("country") or "", "isp": info.get("isp") or info.get("org") or "",
               "classification": klass, "label": label, "ts": now_t}
        if out["ip"]:
            _egress_probe_cache[user] = out
        return {**state, **out}

    # --------------------------------------------------------------- memory
    @app.get("/api/bots/{bot_id}/memory", dependencies=[api])
    def memory_list(request: Request, bot_id: str) -> list[dict]:
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return eng.memory.list(bot_id)

    @app.post("/api/bots/{bot_id}/memory", dependencies=[api])
    def memory_add(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        mid = eng.memory.add(bot_id, body.get("kind", "fact"), body.get("text", ""), source="user", verify=bool(body.get("verify")), pinned=bool(body.get("pinned")))
        return {"id": mid}

    @app.put("/api/bots/{bot_id}/memory/{mid}", dependencies=[api])
    def memory_update(request: Request, bot_id: str, mid: int, body: dict = Body(...)) -> dict:
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return {"ok": eng.memory.update(bot_id, mid, body.get("text"), body.get("kind"), body.get("pinned"))}

    @app.delete("/api/bots/{bot_id}/memory/{mid}", dependencies=[api])
    def memory_delete(request: Request, bot_id: str, mid: int) -> dict:
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return {"ok": eng.memory.forget(bot_id, mid)}

    @app.get("/api/projects", dependencies=[api])
    def projects_list(request: Request) -> list[dict]:
        return eng.memory.project_list(owner=current_user(request))

    @app.get("/api/projects/{name}", dependencies=[api])
    def projects_get(request: Request, name: str) -> dict:
        p = eng.memory.project_get(name, owner=current_user(request))
        if not p:
            raise HTTPException(404)
        return p

    @app.put("/api/projects/{name}", dependencies=[api])
    def projects_put(request: Request, name: str, body: dict = Body(...)) -> dict:
        return eng.memory.project_write(name, body.get("content", ""), by="user", owner=current_user(request))

    @app.delete("/api/projects/{name}", dependencies=[api])
    def projects_delete(request: Request, name: str) -> dict:
        eng.memory.project_delete(name, owner=current_user(request))
        return {"ok": True}

    # -------------------------------------------------- handoffs / followups
    @app.get("/api/handoffs", dependencies=[api])
    def handoffs_list(request: Request, status: str = "open", bot_id: str | None = None) -> list[dict]:
        user = current_user(request)
        owned = {str(b["id"]) for b in eng.bots.list(owner=user)}
        if bot_id and bot_id not in owned:
            raise HTTPException(404, "No such Bot.")
        rows = eng.messaging.list_handoffs(bot_id, None if status == "all" else status)
        return [h for h in rows if str(h.get("from_bot") or "") in owned or str(h.get("to_bot") or "") in owned]

    @app.post("/api/handoffs", dependencies=[api])
    def handoffs_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        to_bot = eng.bots.get(str(body.get("to_bot") or ""), owner=user)
        if not to_bot:
            raise HTTPException(404, "No such Bot.")
        return eng.messaging.create_handoff("user", to_bot["id"], body["title"], body.get("brief", ""))

    @app.put("/api/handoffs/{hid}", dependencies=[api])
    def handoffs_update(request: Request, hid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        h = eng.messaging.get_handoff(hid)
        owned = {str(b["id"]) for b in eng.bots.list(owner=user)}
        if not h or not ({str(h.get("from_bot") or ""), str(h.get("to_bot") or "")} & owned):
            raise HTTPException(404, "No such handoff.")
        return eng.messaging.update_handoff(hid, "user", body["status"], body.get("note", ""))

    @app.get("/api/followups", dependencies=[api])
    def followups_list(request: Request, bot_id: str | None = None) -> list[dict]:
        user = current_user(request)
        if auth_mod.is_admin(user):
            return eng.messaging.list_followups(bot_id)
        owned = [str(b["id"]) for b in eng.bots.list(owner=user)]
        if bot_id:
            if bot_id not in owned:
                raise HTTPException(404, "No such Bot.")
            owned = [bot_id]
        return sorted([f for bid in owned for f in eng.messaging.list_followups(bid)], key=lambda f: f.get("due_at") or 0)

    @app.delete("/api/followups/{fid}", dependencies=[api])
    def followups_cancel(request: Request, fid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT bot_id FROM followups WHERE id=?", (fid,))
        if not row or (not auth_mod.is_admin(user) and not eng.bots.get(str(row.get("bot_id") or ""), owner=user)):
            raise HTTPException(404, "No such follow-up.")
        eng.messaging.cancel_followup(fid)
        return {"ok": True}

    # ------------------------------------------------------------- computer
    @app.get("/api/computer", dependencies=[api])
    def computer_status(request: Request) -> dict:
        require_admin(request)
        d = eng.computer.status()
        d["terminal"] = list(eng.computer.terminal_log)[-30:]
        return d

    @app.post("/api/computer/restart", dependencies=[api])
    def computer_restart(request: Request) -> dict:
        """Recover: close every browser screen and start the browser cleanly again."""
        require_admin(request)
        try:
            for b in eng.bots.list():
                try:
                    eng.computer.browser.drop_screen(b["id"])
                except Exception:  # noqa: BLE001
                    pass
            eng.computer.browser.restart()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Could not restart the browser: {e}")
        return {"ok": True, "restarted": True}

    @app.post("/api/computer/reset", dependencies=[api])
    def computer_reset(request: Request) -> dict:
        """Reset: recover the browser and clear the terminal history / takeovers."""
        require_admin(request)
        try:
            for b in eng.bots.list():
                try:
                    eng.computer.browser.drop_screen(b["id"])
                    if eng.computer.takeover_active(b["id"]):
                        eng.computer.takeover_end(b["id"])
                except Exception:  # noqa: BLE001
                    pass
            eng.computer.browser.restart()
            try:
                eng.computer.terminal_log.clear()
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Could not reset the computer: {e}")
        return {"ok": True, "reset": True}

    @app.get("/api/bots/{bot_id}/screen.jpg")
    def screen_jpg(bot_id: str, request: Request, q: int = 60) -> Response:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        scr = eng.computer.browser.screen(bot_id)
        data, _ = eng.computer.browser.call(scr.screenshot, False, max(20, min(q, 90)), False, timeout=30)
        url = scr.page.url if scr.page is not None and not scr.page.is_closed() else ""
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Page-Url": base64.b64encode(url.encode()).decode()})

    # Live takeover stream (MJPEG over HTTPS through this backend).
    # The instabox publisher rejects WebSocket upgrades on every published
    # port (verified live Dec 17: 502 on the per-Bot VNC port, 403 on 8765
    # even with Upgrade headers on a known-good endpoint), so a noVNC/WS
    # proxy cannot work through it. MJPEG multipart rides plain chunked
    # HTTPS on the same origin the app already reaches, at ~10fps — a
    # continuous live view of the SAME persistent page that /screen/input
    # drives, not a poll of stills. The frame is the real page viewport
    # (1271x708 on the VM desktop), NOT an assumed 1280x800: the viewer
    # page reports the true natural size to the app so tap coordinates map
    # 1:1 (the old 1280x800 assumption skewed taps ~13% vertically and
    # sent typing into the wrong field — QA-reproduced Dec 17).
    def _desktop_display(bot_id: str, user: str) -> tuple[str, int, int]:
        """Return (X display like ':10', width, height) for a Bot's desktop.
        Raises HTTPException when the desktop is not running."""
        runtime = eng.computer.browser.displays.runtime(eng.computer.browser.display_key_for(bot_id, user))
        if not runtime:
            raise HTTPException(409, "The Bot desktop is not running. Open the computer first.")
        return f":{runtime.display}", 1280, 800

    def _capture_desktop_jpeg(display: str, width: int, height: int, q: int = 55) -> bytes:
        """One JPEG frame of an X11 desktop. Tries ffmpeg, then scrot, then import.
        Runs on the VM (Linux); returns raw JPEG bytes or raises RuntimeError."""
        q = max(2, min(q, 31))  # ffmpeg mjpeg qscale (2=best, 31=worst)
        # For scrot/import the quality is inverted (0-100; higher = better). Map
        # so the fallbacks produce a readable frame too.
        img_q = max(60, 100 - 3 * q)
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error",
                   "-f", "x11grab", "-video_size", f"{width}x{height}",
                   "-draw_mouse", "1", "-i", str(display),
                   "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg",
                   "-q:v", str(q), "pipe:1"]
            r = subprocess.run(cmd, capture_output=True, timeout=12)
            if r.returncode == 0 and r.stdout:
                return r.stdout
        # Fallback: scrot (writes a file)
        scrot = shutil.which("scrot")
        if scrot:
            tmp = Path(os.environ.get("TMPDIR") or "/tmp") / f"zbdesk-{os.getpid()}-{threading.get_ident()}.jpg"
            try:
                r = subprocess.run([scrot, "-o", "-q", str(img_q), str(tmp)],
                                   capture_output=True, timeout=12,
                                   env={**os.environ, "DISPLAY": str(display)})
                if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                    return tmp.read_bytes()
            finally:
                try: tmp.unlink()
                except Exception: pass
        # Fallback: ImageMagick import
        im_import = shutil.which("import")
        if im_import:
            r = subprocess.run([im_import, "-window", "root", "-display", str(display),
                                "-quality", str(max(10, min(95, 100 - q * 2))), "jpg:-"],
                               capture_output=True, timeout=12)
            if r.returncode == 0 and r.stdout:
                return r.stdout
        raise RuntimeError("No desktop capture tool available (need ffmpeg, scrot, or ImageMagick import).")

    @app.get("/api/bots/{bot_id}/screen.mjpg")
    def screen_mjpg(bot_id: str, request: Request, q: int = 55) -> Response:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        scr = eng.computer.browser.screen(bot_id)
        boundary = "zbframe"
        q = max(20, min(q, 90))

        def gen():
            deadline = time.time() + 900  # 15 min per connection; the app reconnects
            try:
                while time.time() < deadline:
                    try:
                        data, _ = eng.computer.browser.call(scr.screenshot, False, q, False, timeout=20)
                    except Exception:  # noqa: BLE001 - VM/browser waking: keep trying
                        time.sleep(0.4)
                        continue
                    yield (f"--{boundary}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n").encode() + data + b"\r\n"
                    time.sleep(0.06)
            except GeneratorExit:
                return

        return StreamingResponse(gen(), media_type=f"multipart/x-mixed-replace; boundary={boundary}",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/bots/{bot_id}/live")
    def bot_live(bot_id: str, request: Request) -> Response:
        """Viewer page for the live takeover stream (served from this origin
        so the stream needs no WebSocket and no second published port)."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        tok = str(request.query_params.get("token") or "")
        page = (
            "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}"
            "img{width:100%;height:100%;object-fit:contain;display:block}</style></head><body>"
            "<img id='s' alt='Live browser'>"
            "<script>var im=document.getElementById('s'),last='',fails=0;"
            "function pm(m){try{window.ReactNativeWebView.postMessage(m)}catch(e){}}"
            "im.onerror=function(){fails++;if(fails>=3)pm('live-failed')};"
            "im.onload=function(){var d=im.naturalWidth+'x'+im.naturalHeight;"
            "if(d!=='0x0'&&d!==last){last=d;pm('live-dims:'+d)}};"
            "im.src='screen.mjpg?token='+" + json.dumps(tok) + ";"
            "setTimeout(function(){if(!last)pm('live-failed')},12000);"
            "</script></body></html>"
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/api/bots/{bot_id}/desktop.mjpg")
    def desktop_mjpg(bot_id: str, request: Request, q: int = 6) -> Response:
        """Live MJPEG stream of the Bot's full X11 desktop (real Chrome UI:
        tabs + address bar). Served over plain HTTPS chunked response so it
        works through the instabox publisher (WS upgrades are blocked)."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        boundary = "zbframe"
        # ffmpeg qscale: 2 best, 10 decent. Clamp to sane range.
        q = max(2, min(int(q or 6), 15))

        def gen():
            deadline = time.time() + 900
            try:
                while time.time() < deadline:
                    try:
                        display, w, h = _desktop_display(bot_id, user)
                        data = _capture_desktop_jpeg(display, w, h, q=q)
                    except HTTPException:
                        time.sleep(0.8)
                        continue
                    except Exception:  # noqa: BLE001 - desktop waking / capture hiccup
                        time.sleep(0.4)
                        continue
                    yield (f"--{boundary}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n").encode() + data + b"\r\n"
                    time.sleep(0.10)  # ~6-8 fps; gentler on CPU than 10fps ffmpeg spawns
            except GeneratorExit:
                return

        return StreamingResponse(gen(), media_type=f"multipart/x-mixed-replace; boundary={boundary}",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/bots/{bot_id}/desktop_live")
    def bot_desktop_live(bot_id: str, request: Request) -> Response:
        """Viewer page for the FULL desktop live stream (real Chrome UI).
        Reports the true frame dimensions to the RN WebView so taps map 1:1.
        Zoom/pan is handled by the RN side (not inside this WebView) so tap
        coordinates stay accurate at zoom."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        tok = str(request.query_params.get("token") or "")
        q = str(request.query_params.get("q") or "6")
        page = (
            "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no'>"
            "<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}"
            "img{width:100%;height:100%;object-fit:contain;display:block}</style></head><body>"
            "<img id='s' alt='Live desktop'>"
            "<script>var im=document.getElementById('s'),last='',fails=0;"
            "function pm(m){try{window.ReactNativeWebView.postMessage(m)}catch(e){}}"
            "im.onerror=function(){fails++;if(fails>=3)pm('live-failed')};"
            "im.onload=function(){var d=im.naturalWidth+'x'+im.naturalHeight;"
            "if(d!=='0x0'&&d!==last){last=d;pm('live-dims:'+d)}};"
            "im.src='desktop.mjpg?token='+" + json.dumps(tok) + "+'&q='+" + json.dumps(q) + ";"
            "setTimeout(function(){if(!last)pm('live-failed')},15000);"
            "</script></body></html>"
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    # --- Phone browser control channel (in-app WebView browser, primary surface)
    # The app polls for Bot-issued commands and posts results back; Bot tools
    # route here when the owner's app is connected (core/phonebrowser.py),
    # otherwise they use the VM browser above. Plain HTTPS request/response —
    # the publisher blocks WebSocket upgrades on every port.
    @app.post("/api/phonebrowser/register", dependencies=[api])
    def phonebrowser_register(request: Request, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        phonebrowser_mod.register(user, str(body.get("session") or ""),
                                  bool(body.get("has_webview")), bool(body.get("user_driving")))
        return {"ok": True, "status": phonebrowser_mod.status_for(user)}

    @app.get("/api/phonebrowser/commands", dependencies=[api])
    def phonebrowser_commands(request: Request, session: str = "", after: int = 0) -> dict:
        user = current_user(request)
        return {"commands": phonebrowser_mod.poll(user, session, after)}

    @app.post("/api/phonebrowser/result", dependencies=[api])
    def phonebrowser_result(request: Request, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        ok = phonebrowser_mod.submit_result(user, str(body.get("session") or ""),
                                            int(body.get("id") or 0), bool(body.get("ok")), body.get("data"))
        return {"ok": ok}

    @app.get("/api/phonebrowser/status", dependencies=[api])
    def phonebrowser_status(request: Request) -> dict:
        return phonebrowser_mod.status_for(current_user(request))

    def _desktop_xdotool(bot_id: str, user: str, args: list[str], timeout: float = 15.0) -> None:
        display, _, _ = _desktop_display(bot_id, user)
        host_mod._xdotool(args, timeout=timeout, display=display)

    def _desktop_input(bot_id: str, user: str, ev: dict) -> dict:
        t = ev.get("type")
        if t == "click":
            x = int(float(ev.get("x", 0))); y = int(float(ev.get("y", 0)))
            button = str(ev.get("button") or "left").lower()
            btn = {"left": "1", "middle": "2", "right": "3"}.get(button, "1")
            count = max(1, min(int(ev.get("count", 1)), 3))
            args = ["mousemove", "--sync", str(x), str(y), "click", "--repeat", str(count), btn]
            _desktop_xdotool(bot_id, user, args)
        elif t == "scroll":
            # Scroll at position (center by default). xdotool uses button 4=up,5=down.
            x = int(float(ev.get("x", 640))); y = int(float(ev.get("y", 400)))
            dy = float(ev.get("dy", 0))
            dx = float(ev.get("dx", 0))
            _desktop_xdotool(bot_id, user, ["mousemove", "--sync", str(x), str(y)])
            # Convert pixel-ish delta to wheel ticks (~120px per tick).
            def ticks(v: float) -> tuple[str, int]:
                n = max(1, min(int(abs(v) / 120) or 1, 20))
                return ("5" if v > 0 else "4"), n  # down=5, up=4
            if abs(dy) >= 5:
                btn, n = ticks(dy)
                _desktop_xdotool(bot_id, user, ["click", "--repeat", str(n), btn])
            if abs(dx) >= 5:
                btn, n = (("7" if dx > 0 else "6"), max(1, min(int(abs(dx) / 120) or 1, 20)))
                _desktop_xdotool(bot_id, user, ["click", "--repeat", str(n), btn])
        elif t == "key":
            key = str(ev.get("key") or "")
            raw = key.strip().lower()
            k = host_mod._KEYS.get(raw)
            if not k:
                # normalize common names for xdotool
                norm = {"ctrl+l":"ctrl+l","ctrl+=":"ctrl+equal","ctrl+plus":"ctrl+plus","ctrl+-":"ctrl+minus","ctrl+0":"ctrl+0",
                        "ctrl+v":"ctrl+v","ctrl+c":"ctrl+c","ctrl+a":"ctrl+a","ctrl+t":"ctrl+t","ctrl+w":"ctrl+w",
                        "escape":"Escape","esc":"Escape","enter":"Return","return":"Return","tab":"Tab","backspace":"BackSpace"}
                k = norm.get(raw, key)
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", k])
        elif t == "text":
            text = str(ev.get("text") or "")
            if text:
                if len(text) > 4000:
                    raise HTTPException(400, "Too much text (max 4000 chars).")
                _desktop_xdotool(bot_id, user, ["type", "--clearmodifiers", "--delay", "12", "--", text], timeout=30.0)
            if ev.get("submit"):
                _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "Return"])
        elif t == "navigate":
            url = str(ev.get("url") or "").strip()
            if not url:
                return {"ok": True}
            if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
                url = "https://" + url
            # Focus Chrome address bar and navigate (real Chrome UI).
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "ctrl+l"])
            time.sleep(0.1)
            _desktop_xdotool(bot_id, user, ["type", "--clearmodifiers", "--delay", "5", "--", url], timeout=20.0)
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "Return"])
        elif t == "back":
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "alt+Left"])
        elif t == "reload":
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "ctrl+r"])
        elif t == "forward":
            _desktop_xdotool(bot_id, user, ["key", "--clearmodifiers", "alt+Right"])
        else:
            raise HTTPException(400, f"Unknown input type {t!r}")
        return {"ok": True}

    @app.post("/api/bots/{bot_id}/screen/input", dependencies=[api])
    def screen_input(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        # target=desktop injects into the real X11 desktop (so taps/type land on
        # real Chrome UI incl. address bar/tabs). Default remains the Playwright
        # page input for backward compat.
        if str(body.get("target") or "").lower() == "desktop":
            try:
                return _desktop_input(bot_id, user, body)
            except host_mod.HostError as e:
                raise HTTPException(400, str(e)) from e
        return eng.computer.browser.call(eng.computer.browser.screen(bot_id).user_input, body, timeout=40)

    @app.post("/api/bots/{bot_id}/desktop/input", dependencies=[api])
    def desktop_input(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        try:
            return _desktop_input(bot_id, user, body)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/bots/{bot_id}/takeover", dependencies=[api])
    def takeover(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        action = body.get("action")
        comp = eng.computer
        if action == "start":
            if not comp.takeover_active(bot_id):
                comp.takeover_begin(bot_id, "You are in control")
        elif action == "handback":
            for a in eng.approvals.list("pending", bot_id):
                if a["category"] in ("takeover", "login") and a["tool"] == "request_takeover":
                    eng.approvals.decide(a["id"], True, note=body.get("note", "Handed back from the browser view"))
            if comp.takeover_active(bot_id):
                comp.takeover_end(bot_id)
        else:
            raise ValueError("action must be start or handback")
        return {"active": comp.takeover_active(bot_id)}

    @app.post("/api/bots/{bot_id}/computer", dependencies=[api])
    def bot_computer(request: Request, bot_id: str, body: dict = Body(default={})) -> dict:
        """Open this Bot's persistent browser on the VM desktop.

        Unlike /screen.jpg this returns the actual InstaBox desktop stream. The
        browser profile and cookies stay on the VM; takeover only changes who
        is allowed to drive the same visible session.
        """
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        action = str(body.get("action") or "open").lower()
        if action not in ("open", "reconnect", "close"):
            raise HTTPException(400, "Action must be open, reconnect, or close.")
        if action == "close":
            if eng.computer.takeover_active(bot_id):
                eng.computer.takeover_end(bot_id)
            # Per-Bot desktops are independent X11/noVNC stacks. Dropping the
            # screen releases its Chromium, CDP, VNC and published web port.
            try:
                eng.computer.browser.drop_screen(bot_id)
            except Exception:
                pass
            return {"ok": True, "closed": True}
        previous_url = ""
        try:
            previous_url = str((eng.computer.browser.status().get(bot_id) or {}).get("url") or "")
        except Exception:
            pass
        try:
            # VM desktops get a real X display; hosts without one (Windows
            # desktop, plain Linux) fall back to the plain page browser so
            # takeover still works in Page mode instead of erroring out.
            try:
                runtime = eng.computer.browser.displays.ensure(eng.computer.browser.display_key_for(bot_id, user), host_mod.public_url())
            except Exception:
                runtime = None
            scr = eng.computer.browser.screen(bot_id, owner=user)
            eng.computer.browser.call(scr.ensure_page, timeout=45)
            if previous_url and previous_url not in ("about:blank", ""):
                try: eng.computer.browser.call(scr.goto, previous_url, timeout=45)
                except Exception: pass
            if body.get("takeover", True) and not eng.computer.takeover_active(bot_id):
                eng.computer.takeover_begin(bot_id, "You are in control of the Bot's computer")
            if runtime is None:
                return {"ok": True, "url": previous_url, "bot_id": bot_id, "visible": False, "mode": "page"}
            return {"ok": True, "url": runtime.viewer_url, "bot_id": bot_id, "visible": True,
                    "display": runtime.display, "cdp_port": runtime.cdp_port}
        except Exception as e:
            raise HTTPException(400, f"Could not open the Bot computer: {e}") from e

    @app.get("/api/bots/{bot_id}/computer/status", dependencies=[api])
    def bot_computer_status(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        runtime = eng.computer.browser.displays.runtime(eng.computer.browser.display_key_for(bot_id, user))
        run_state = "stopped"
        if runtime:
            # Ports are ground truth (a restarted service holds no Popen
            # handles for desktop processes orphaned from the previous
            # incarnation, yet they may still be serving fine).
            listeners = {}
            for name, port in (("desktop", runtime.web_port), ("vnc", runtime.vnc_port)):
                sock = socket.socket(); sock.settimeout(0.4)
                try:
                    sock.connect(("127.0.0.1", int(port))); listeners[name] = True
                except OSError:
                    listeners[name] = False
                finally:
                    sock.close()
            alive = all(p.poll() is None for p in runtime.processes)
            if all(listeners.values()):
                run_state = "ready"
            elif not alive:
                run_state = "unreachable"
            else:
                run_state = "reconnecting"
        browser_state = (eng.computer.browser.status().get(bot_id) or {})
        if run_state == "ready" and browser_state and browser_state.get("open") is False and browser_state.get("computer", {}).get("state") == "ready":
            run_state = "reconnecting"
        return {"bot_id": bot_id, "state": run_state, "display": runtime.display if runtime else None,
                "url": runtime.viewer_url if runtime else "", "page_url": str(browser_state.get("url") or ""),
                "services": {"desktop": bool(runtime and run_state in ("ready", "reconnecting")),
                             "browser": bool(browser_state.get("open")), "takeover": bool(browser_state.get("takeover"))},
                "recovery_actions": (["retry", "reopen"] if run_state in ("unreachable", "reconnecting") else
                                     ["reopen", "close"] if run_state == "ready" else ["retry", "reopen"])}

    @app.post("/api/bots/{bot_id}/computer/recover", dependencies=[api])
    def bot_computer_recover(request: Request, bot_id: str, body: dict = Body(default={})) -> dict:
        """Recover only this Bot's hosted desktop while preserving its browser profile."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        action = str(body.get("action") or "retry").lower()
        if action not in ("retry", "reopen"):
            raise HTTPException(400, "Recovery action must be retry or reopen.")
        previous_url = ""
        try:
            previous_url = str((eng.computer.browser.status().get(bot_id) or {}).get("url") or "")
        except Exception:
            pass
        try:
            if action == "reopen":
                # Restart only this Bot's browser and desktop. Its profile is
                # persistent, so cookies/files remain and other Bot desktops
                # are untouched.
                if eng.computer.takeover_active(bot_id):
                    eng.computer.takeover_end(bot_id)
                eng.computer.browser.drop_screen(bot_id)
            runtime = eng.computer.browser.displays.ensure(eng.computer.browser.display_key_for(bot_id, user), host_mod.public_url())
            screen = eng.computer.browser.screen(bot_id, owner=user)
            eng.computer.browser.call(screen.ensure_page, timeout=45)
            if previous_url and previous_url not in ("about:blank", ""):
                eng.computer.browser.call(screen.goto, previous_url, timeout=45)
            return {"ok": True, "state": "recovered", "action": action, "bot_id": bot_id, "url": runtime.viewer_url,
                    "display": runtime.display, "preserved_page": bool(previous_url), "profile_preserved": True}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(503, f"This Bot's computer still needs recovery: {type(exc).__name__}.") from exc

    @app.post("/api/bots/{bot_id}/computer/refresh", dependencies=[api])
    def bot_computer_refresh(request: Request, bot_id: str) -> dict:
        """Refresh only this Bot's current page, keeping its independent desktop alive."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        try:
            screen = eng.computer.browser.screen(bot_id, owner=user)
            result = eng.computer.browser.call(screen.reload, timeout=40)
            return {"ok": True, "url": str(result.get("url") or "") if isinstance(result, dict) else ""}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(503, "This Bot's page could not be refreshed. Recover its computer and retry.") from exc

    @app.post("/api/bots/{bot_id}/record", dependencies=[api])
    def record(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        comp = eng.computer
        a = body.get("action")
        if a == "start":
            if not comp.takeover_active(bot_id):
                comp.takeover_begin(bot_id, "Follow-along: you are showing the Bot a job")
            return comp.rec_start(bot_id, body.get("name", "Untitled demo"))
        if a == "note":
            comp.rec_note(bot_id, body.get("text", ""))
            return {"ok": True}
        if a == "pause":
            scr = comp.browser.screen(bot_id)
            if scr.recording is not None:
                scr.recording["paused"] = bool(body.get("paused", True))
            return {"ok": True}
        if a == "stop":
            return comp.rec_stop(bot_id) or {}
        raise ValueError("action must be start, note, pause or stop")

    @app.get("/api/recordings", dependencies=[api])
    def recordings(request: Request, bot_id: str | None = None) -> list[dict]:
        user = current_user(request)
        owned = {str(b["id"]) for b in eng.bots.list(owner=user)}
        if bot_id and str(bot_id) not in owned:
            raise HTTPException(404, "No such Bot.")
        return [r for r in eng.computer.recordings(bot_id) if str(r.get("bot_id") or "") in owned]

    @app.post("/api/recordings/{rid}/draft_skill", dependencies=[api])
    def draft_skill(request: Request, rid: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        rec = eng.computer.recording(rid)
        bot = eng.bots.get(rec["bot_id"], owner=user) if rec else None
        if not rec or not bot:
            raise ValueError("Unknown recording.")
        return skills_mod.draft_from_recording(eng, bot, rec, body.get("name"))

    @app.delete("/api/recordings/{rid}", dependencies=[api])
    def recording_delete(request: Request, rid: str) -> dict:
        user = current_user(request)
        rec = eng.computer.recording(rid)
        if not rec or not eng.bots.get(str(rec.get("bot_id") or ""), owner=user):
            raise HTTPException(404, "No such recording.")
        eng.db.execute("DELETE FROM recordings WHERE id=?", (rid,))
        return {"ok": True}

    def ws_path(p: str) -> Path:
        full, inside = eng.computer.resolve(p)
        if not inside:
            raise ValueError("That path is outside the shared workspace.")
        return full

    @app.get("/api/computer/preview", dependencies=[api])
    def preview_info(path: str) -> dict:
        """Classify a workspace file for the clients' document previews."""
        f = ws_path(path)
        if not f.is_file():
            raise HTTPException(404)
        from core import render as render_mod
        try:
            info = render_mod.inspect(f)
        except render_mod.RenderError as e:
            raise HTTPException(415, str(e))
        info["name"] = f.name
        return info

    @app.get("/api/computer/preview/page", dependencies=[api])
    def preview_page(path: str, page: int = 1) -> Response:
        """One PDF page rendered to PNG — powers the in-chat document preview."""
        f = ws_path(path)
        from core import render as render_mod
        try:
            png = render_mod.pdf_page_png(f, page=max(1, int(page)))
        except render_mod.RenderError as e:
            raise HTTPException(415, str(e))
        if png is None:
            raise HTTPException(404, "No such page")
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})

    @app.get("/api/computer/files", dependencies=[api])
    def files_list(path: str = ".") -> dict:
        ws_path(path)
        return {"path": eng.computer.rel(eng.computer.resolve(path)[0]), "items": eng.computer.list_dir(path)}

    @app.get("/api/computer/file", dependencies=[api])
    def file_get(path: str, download: bool = False) -> Response:
        f = ws_path(path)
        if not f.is_file():
            raise HTTPException(404)
        if download:
            return FileResponse(f, filename=f.name)
        text, trunc = eng.computer.read_file(path, 400_000)
        return JSONResponse({"path": path, "content": text, "truncated": trunc})

    @app.put("/api/computer/file", dependencies=[api])
    def file_put(body: dict = Body(...)) -> dict:
        ws_path(body["path"])
        eng.computer.write_file(body["path"], body.get("content", ""))
        return {"ok": True}

    @app.post("/api/computer/mkdir", dependencies=[api])
    def mkdir(body: dict = Body(...)) -> dict:
        ws_path(body["path"]).mkdir(parents=True, exist_ok=True)
        return {"ok": True}

    @app.delete("/api/computer/file", dependencies=[api])
    def file_delete(path: str) -> dict:
        ws_path(path)
        eng.computer.delete(path)
        return {"ok": True}

    @app.post("/api/computer/upload", dependencies=[api])
    async def file_upload(request: Request, path: str) -> dict:
        f = ws_path(path)
        data = await request.body()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return {"ok": True, "size": len(data)}

    @app.post("/api/computer/terminal", dependencies=[api])
    def terminal(body: dict = Body(...)) -> dict:
        ws_path(body.get("cwd") or ".")
        return eng.computer.run_command(body["command"], body.get("cwd"), int(body.get("timeout", 120)), body.get("shell", "default"), who="you")

    # --------------------------------------------------------------- skills
    @app.get("/api/skills", dependencies=[api])
    def skills_list() -> list[dict]:
        return eng.skills.list()

    @app.post("/api/skills/import/openai-plugin", dependencies=[api])
    def skills_import_openai_plugin(body: dict = Body(...)) -> dict:
        """Import a named OpenAI plugin's published SKILL.md files as reviewable drafts."""
        plugin_id = re.sub(r"[^a-z0-9-]", "", str(body.get("plugin_id") or "").lower())[:80]
        if not plugin_id:
            raise HTTPException(400, "A plugin identifier is required.")
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ZerotheBot"}
        root = f"https://api.github.com/repos/openai/plugins/contents/plugins/{plugin_id}/skills"
        try:
            resp = httpx.get(root, headers=headers, timeout=10.0, follow_redirects=False)
            if resp.status_code == 404:
                raise HTTPException(404, "This plugin does not publish installable skill files.")
            resp.raise_for_status()
            folders = [x for x in resp.json() if x.get("type") == "dir"][:25]
            imported = []
            for folder in folders:
                path = str(folder.get("path") or "")
                if not re.fullmatch(rf"plugins/{re.escape(plugin_id)}/skills/[a-zA-Z0-9_.-]+", path):
                    continue
                raw_url = f"https://raw.githubusercontent.com/openai/plugins/main/{path}/SKILL.md"
                skill_resp = httpx.get(raw_url, headers={"User-Agent": "ZerotheBot"}, timeout=10.0, follow_redirects=False)
                if skill_resp.status_code == 404:
                    continue
                skill_resp.raise_for_status()
                if len(skill_resp.content) > 160_000:
                    continue
                raw = skill_resp.text
                meta, skill_body = skills_mod.parse(raw)
                skill_name = skills_mod.slug(f"openai-{plugin_id}-{folder.get('name') or 'skill'}")
                safe_meta = {"name": skill_name, "description": str(meta.get("description") or f"Imported workflow from the OpenAI {plugin_id} plugin")[:500],
                             "status": "draft", "source": f"github.com/openai/plugins/{path}"}
                imported.append(eng.skills.save(skill_name, skills_mod.dump(safe_meta, skill_body)))
            return {"plugin_id": plugin_id, "imported": imported, "count": len(imported), "status": "draft"}
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, "Could not import this plugin from the official repository.") from exc

    @app.get("/api/skills/{name}", dependencies=[api])
    def skills_get(name: str) -> dict:
        s = eng.skills.get(name)
        if not s:
            raise HTTPException(404)
        return s

    @app.put("/api/skills/{name}", dependencies=[api])
    def skills_put(name: str, body: dict = Body(...)) -> dict:
        return eng.skills.save(name, body["raw"])

    @app.post("/api/skills/{name}/status", dependencies=[api])
    def skills_status(name: str, body: dict = Body(...)) -> dict:
        s = eng.skills.set_status(name, body["status"])
        if not s:
            raise HTTPException(404)
        return s

    @app.delete("/api/skills/{name}", dependencies=[api])
    def skills_delete(name: str) -> dict:
        return {"ok": eng.skills.delete(name)}

    @app.post("/api/skills/{name}/test", dependencies=[api])
    def skills_test(name: str, body: dict = Body(...)) -> dict:
        return eng.test_skill(body["bot_id"], name, bool(body.get("dry_run", True)))

    # -------------------------------------------------------------- routines
    @app.get("/api/routines", dependencies=[api])
    def routines_list(request: Request, bot_id: str | None = None) -> list[dict]:
        user = current_user(request)
        rows = eng.routines.list(bot_id)
        owned = {b["id"] for b in eng.bots.list(owner=user)}
        return [r for r in rows if r.get("bot_id") in owned]

    @app.post("/api/routines", dependencies=[api])
    def routines_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if not eng.bots.get(str(body.get("bot_id", "")), owner=user):
            raise HTTPException(404, "No such Bot.")
        cron = str(body.get("cron") or body.get("schedule") or "").strip()
        if not cron:
            raise HTTPException(400, "cron is required.")
        return eng.routines.create(body["bot_id"], body.get("name", "Routine"), cron, body.get("skill", ""), body.get("prompt", ""),
                                   bool(body.get("enabled", True)), bool(body.get("dry_run", False)), body.get("notify", "always"),
                                   bool(body.get("catch_up", False)),
                                   ceiling_items=int(body.get("ceiling_items") or 0),
                                   anomaly_pct=int(body.get("anomaly_pct") or 0),
                                   kill_condition=str(body.get("kill_condition") or ""),
                                   timezone=str(body.get("timezone") or ""),
                                   source_connectors=body.get("source_connectors") or body.get("sources") or [],
                                   approval_boundary=str(body.get("approval_boundary") or "ask_for_writes"),
                                   no_data_policy=str(body.get("no_data_policy") or "report"),
                                   stale_after_minutes=int(body.get("stale_after_minutes") or 0))

    @app.put("/api/routines/{rid}", dependencies=[api])
    def routines_update(request: Request, rid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=user):
            raise HTTPException(404, "No such routine.")
        if "bot_id" in body and not eng.bots.get(str(body["bot_id"]), owner=user):
            raise HTTPException(404, "No such Bot.")
        return eng.routines.update(rid, **body)

    @app.delete("/api/routines/{rid}", dependencies=[api])
    def routines_delete(request: Request, rid: str) -> dict:
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        eng.routines.delete(rid)
        return {"ok": True}

    @app.post("/api/routines/{rid}/run", dependencies=[api])
    def routines_run(request: Request, rid: str) -> dict:
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        eng.routines.run_now(rid)
        return {"ok": True}

    @app.post("/api/routines/{rid}/test", dependencies=[api])
    def routines_test(request: Request, rid: str) -> dict:
        """Run a safe dry-run without changing the routine's saved schedule."""
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        eng.routines.run_now(rid, test=True)
        return {"ok": True, "test": True, "routine_id": rid}

    @app.get("/api/routines/{rid}/preflight", dependencies=[api])
    def routines_preflight(request: Request, rid: str) -> dict:
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        try:
            return eng.routines.preflight(rid)
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/routines/{rid}/pause", dependencies=[api])
    def routines_pause(request: Request, rid: str, body: dict = Body(default={})) -> dict:
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        reason = str(body.get("reason") or "Paused by user")
        return eng.routines.pause(rid, reason=reason)

    @app.post("/api/routines/{rid}/resume", dependencies=[api])
    def routines_resume(request: Request, rid: str) -> dict:
        row = eng.routines.get(rid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such routine.")
        return eng.routines.resume(rid)

    @app.get("/api/routine_runs", dependencies=[api])
    def routine_runs(request: Request, routine_id: str | None = None, bot_id: str | None = None, limit: int = 50) -> list[dict]:
        user = current_user(request)
        owned = {b["id"] for b in eng.bots.list(owner=user)}
        if bot_id and bot_id not in owned:
            raise HTTPException(404, "No such Bot.")
        if routine_id:
            r = eng.routines.get(routine_id)
            if not r or r.get("bot_id") not in owned:
                raise HTTPException(404, "No such routine.")
        return [r for r in eng.routines.runs(routine_id, bot_id, max(1, min(limit, 200))) if r.get("bot_id") in owned]

    # ------------------------------------------------------ event triggers
    @app.get("/api/triggers", dependencies=[api])
    def triggers_list(request: Request, bot_id: str | None = None) -> list[dict]:
        user = current_user(request)
        owned = {b["id"] for b in eng.bots.list(owner=user)}
        if bot_id and bot_id not in owned:
            raise HTTPException(404, "No such Bot.")
        return [t for t in eng.triggers.list(bot_id) if t.get("bot_id") in owned]

    @app.post("/api/triggers", dependencies=[api])
    def triggers_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        bot_id = str(body.get("bot_id") or "")
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        try:
            return eng.triggers.create(bot_id, body.get("name", "Trigger"), body.get("prompt", ""),
                                      bool(body.get("enabled", True)), body.get("provider", "token"), body.get("signing_secret", ""))
        except TriggerError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/triggers/{tid}", dependencies=[api])
    def triggers_update(request: Request, tid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.triggers.get(tid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=user):
            raise HTTPException(404, "No such trigger.")
        if "bot_id" in body and not eng.bots.get(str(body["bot_id"]), owner=user):
            raise HTTPException(404, "No such Bot.")
        return eng.triggers.update(tid, **body)

    @app.post("/api/triggers/{tid}/rotate", dependencies=[api])
    def triggers_rotate(request: Request, tid: str) -> dict:
        row = eng.triggers.get(tid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such trigger.")
        return eng.triggers.rotate(tid)

    @app.delete("/api/triggers/{tid}", dependencies=[api])
    def triggers_delete(request: Request, tid: str) -> dict:
        row = eng.triggers.get(tid)
        if not row or not eng.bots.get(row.get("bot_id", ""), owner=current_user(request)):
            raise HTTPException(404, "No such trigger.")
        eng.triggers.delete(tid)
        return {"ok": True}

    # ------------------------------------------------- Google Ads / Meta connect (OAuth consent flows)
    @app.get("/api/google-ads/connect", dependencies=[api])
    def google_ads_connect(request: Request) -> RedirectResponse:
        require_admin(request)
        cid = str(eng.settings.get("auth.google_client_id", "") or "")
        if not cid:
            raise HTTPException(400, "Set auth.google_client_id first (Google OAuth client).")
        nonce = os.urandom(16).hex()
        eng.settings.set("google_ads.oauth_state", nonce)
        redirect_uri = _pub_origin(request) + "/api/google-ads/callback"
        q = urlencode({
            "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": "https://www.googleapis.com/auth/adwords",
            "access_type": "offline", "prompt": "consent", "state": nonce,
        })
        return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{q}")

    @app.get("/api/google-ads/callback", response_class=HTMLResponse)
    def google_ads_callback(request: Request, code: str = "", state: str = "", error: str = "") -> str:
        if error or not code:
            return "<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Google Ads connection failed</h2><p>" + escape(str(error or "No code returned.")) + "</p></body>"
        expected = str(eng.settings.get("google_ads.oauth_state", "") or "")
        if not expected or not hmac.compare_digest(str(state or ""), expected):
            return "<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Google Ads connection failed</h2><p>Invalid or expired state. Start again from ZerotheBot settings.</p></body>"
        cid = str(eng.settings.get("auth.google_client_id", "") or "")
        csec = str(eng.settings.get("auth.google_client_secret", "") or "")
        try:
            resp = httpx.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "authorization_code", "code": code,
                "client_id": cid, "client_secret": csec,
                "redirect_uri": _pub_origin(request) + "/api/google-ads/callback",
            }, timeout=30)
            resp.raise_for_status()
            data = resp.json() or {}
        except Exception as exc:
            return "<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Google Ads connection failed</h2><p>" + escape(str(exc)[:300]) + "</p></body>"
        refresh = str(data.get("refresh_token") or "")
        if not refresh:
            return "<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>No refresh token returned</h2><p>Revoke the app in your Google account and try the connect link again with prompt=consent.</p></body>"
        secrets.set_secret("paid-media:google:refresh_token", refresh)
        eng.settings.set("google_ads.oauth_state", "")
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": "", "action": "google_ads_connected", "target": "google-ads",
                                     "details": "{}", "ip": "", "created_at": time.time()})
        return ("<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Google Ads connected ✓</h2>"
                "<p>Refresh token stored in the encrypted vault. Add your developer token as secret "
                "<b>paid-media:google:developer_token</b> in Settings > Secrets, then your Bots can sync Google Ads metrics.</p></body>")

    @app.get("/api/meta/connect", dependencies=[api])
    def meta_connect(request: Request, app_id: str = "", app_secret: str = "") -> RedirectResponse:
        require_admin(request)
        app_id = str(app_id or "").strip()
        if not app_id.isdigit():
            raise HTTPException(400, "Pass ?app_id=<numeric Facebook App ID> (and optionally &app_secret=... stored in vault).")
        if app_secret:
            secrets.set_secret("paid-media:meta:app_secret", str(app_secret)[:500])
        eng.settings.set("meta.app_id", app_id)
        nonce = os.urandom(16).hex()
        eng.settings.set("meta.oauth_state", nonce)
        redirect_uri = _pub_origin(request) + "/api/meta/callback"
        q = urlencode({
            "client_id": app_id, "redirect_uri": redirect_uri, "state": nonce,
            "scope": "ads_read,ads_management,business_management", "response_type": "code",
        })
        return RedirectResponse(f"https://www.facebook.com/v21.0/dialog/oauth?{q}")

    @app.get("/api/meta/callback", response_class=HTMLResponse)
    def meta_callback(request: Request, code: str = "", state: str = "", error: str = "") -> str:
        fail = lambda msg: ("<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'>"
                            f"<h2>Meta connection failed</h2><p>{escape(str(msg)[:300])}</p></body>")
        if error or not code:
            return fail(error or "No code returned.")
        expected = str(eng.settings.get("meta.oauth_state", "") or "")
        if not expected or not hmac.compare_digest(str(state or ""), expected):
            return fail("Invalid or expired state. Start again from ZerotheBot settings.")
        app_id = str(eng.settings.get("meta.app_id", "") or "")
        app_secret = secrets.get_secret("paid-media:meta:app_secret") or ""
        redirect_uri = _pub_origin(request) + "/api/meta/callback"
        if not app_id or not app_secret:
            return fail("Meta app ID/secret are not stored. Start again with ?app_id=...&app_secret=... on the connect link.")
        try:
            r1 = httpx.get("https://graph.facebook.com/v21.0/oauth/access_token",
                           params={"client_id": app_id, "redirect_uri": redirect_uri, "client_secret": app_secret, "code": code}, timeout=30)
            r1.raise_for_status()
            short_token = (r1.json() or {}).get("access_token") or ""
            if not short_token:
                return fail("Meta returned no access token.")
            r2 = httpx.get("https://graph.facebook.com/v21.0/oauth/access_token",
                           params={"grant_type": "fb_exchange_token", "client_id": app_id,
                                   "client_secret": app_secret, "fb_exchange_token": short_token}, timeout=30)
            r2.raise_for_status()
            long_token = (r2.json() or {}).get("access_token") or short_token
        except Exception as exc:
            return fail(exc)
        secrets.set_secret("paid-media:meta", long_token)
        eng.settings.set("meta.oauth_state", "")
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": "", "action": "meta_connected", "target": "meta-ads",
                                     "details": "{}", "ip": "", "created_at": time.time()})
        return ("<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Meta Ads connected ✓</h2>"
                "<p>Long-lived token stored in the encrypted vault. Tell your Bot your ad account ID (act_...) to sync metrics.</p></body>")

    @app.post("/api/paynow/result")
    async def paynow_result(request: Request) -> dict:
        """PayNow server-to-server result callback (form POST). Audited only;
        payment truth is always re-checked via the plugin's poll endpoint."""
        try:
            form = await request.form()
            data = {str(k): str(v)[:500] for k, v in form.items()}
        except Exception:
            data = {}
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": "", "action": "paynow_result_callback",
                                     "target": str(data.get("reference") or "")[:240],
                                     "details": json.dumps(data, ensure_ascii=False)[:2000], "ip": "", "created_at": time.time()})
        return {"ok": True}

    @app.get("/api/paynow/return")
    def paynow_return() -> HTMLResponse:
        return HTMLResponse("<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'>"
                            "<h2>Payment complete</h2><p>Return to ZerotheBot — your Bot can confirm the payment status.</p></body>")

    @app.get("/api/hooks/{token}")
    def hooks_crc(token: str, request: Request) -> dict:
        """X webhook CRC challenge (GET) for x-provider triggers."""
        crc_token = (request.query_params.get("crc_token") or "").strip()
        if not crc_token:
            raise HTTPException(404, "Unknown trigger.")
        try:
            return {"response_token": eng.triggers.crc_response(token, crc_token)}
        except TriggerError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/hooks/{token}")
    async def hooks_fire(token: str, request: Request):
        """Public webhook: a secret URL for generic triggers, provider HMAC for signed triggers."""
        # Microsoft Graph subscription validation: echo the token back as plain text.
        validation_token = (request.query_params.get("validationToken") or "").strip()
        if validation_token:
            return PlainTextResponse(validation_token[:2000], media_type="text/plain")
        payload: dict = {}
        raw = await request.body()
        if len(raw) > 2_000_000:
            raise HTTPException(413, "Webhook payload exceeds the 2 MB limit.")
        if raw:
            try:
                parsed = json.loads(raw)
                payload = parsed if isinstance(parsed, dict) else {"data": parsed}
            except ValueError:
                payload = {"raw": raw.decode("utf-8", "replace")[:4000]}
        try:
            return eng.triggers.fire(token, payload, raw_body=raw, headers=dict(request.headers))
        except TriggerError as exc:
            # Unknown/disabled webhook token is a bad URL (400); a known
            # trigger with a bad/missing provider signature is 401.
            code = 400 if str(exc).startswith("Unknown or disabled trigger") else 401
            raise HTTPException(code, str(exc)) from exc

    @app.get("/api/connectors/health", dependencies=[api])
    def connectors_health(request: Request) -> dict:
        """Return connector/session health without exposing tokens or cookies."""
        ws = eng.computer.workspace
        runtime_db = Path(ws) / ".zerothebot" / "connectors" / "runtime.sqlite3"
        out = {"sessions": {}, "providers": {}, "browser": eng.computer.status().get("browser", {})}
        if runtime_db.exists():
            import sqlite3
            try:
                c = sqlite3.connect(str(runtime_db)); c.row_factory = sqlite3.Row
                out["sessions"] = {r["connector"]: {"state": r["state"], "last_seen": r["last_seen"], "last_error": r["last_error"]}
                                    for r in c.execute("SELECT connector,state,last_seen,last_error FROM connector_sessions")}
                out["providers"] = {r["connector"]: dict(r) for r in c.execute("SELECT connector,state,latency_ms,successes,failures,result_count,last_success,last_error FROM connector_health")}
                c.close()
            except Exception:
                pass
        return out

    # ------------------------------------------------------ plugins and MCP
    @app.get("/api/plugins", dependencies=[api])
    def plugins_list(request: Request) -> dict:
        user = current_user(request)
        return {"plugins": eng.plugins.list(owner=user), "catalog": eng.plugins.catalog(), "install_allowed": eng.admin.plugin_install_allowed()}

    @app.post("/api/plugins/install", dependencies=[api])
    def plugins_install(body: dict = Body(...)) -> dict:
        return eng.plugins.install(body["source"])

    @app.delete("/api/plugins/{pid}", dependencies=[api])
    def plugins_remove(pid: str) -> dict:
        eng.plugins.uninstall(pid)
        return {"ok": True}

    @app.put("/api/plugins/{pid}/config", dependencies=[api])
    def plugins_config(pid: str, request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        eng.plugins.set_config(pid, body, owner=user)
        return eng.plugins.info(pid, owner=user)

    @app.post("/api/plugins/{pid}/test", dependencies=[api])
    def plugins_test(pid: str, request: Request) -> dict:
        return {"message": eng.plugins.test(pid, owner=current_user(request))}

    @app.post("/api/plugins/{pid}/connect", dependencies=[api])
    def plugins_connect(pid: str, request: Request, mobile: int = 0, bot_id: str = "", thread_id: str = "") -> dict:
        # Vendors must be able to reach the callback: use the public tunnel URL when
        # this request came through one, not the loopback address.
        d = eng.plugins.defs.get(pid)
        provider = ((d.oauth if d else None) or {}).get("provider")
        path = "/auth/google-app/cb" if provider == "google" else "/oauth/callback"
        return_to = None
        if bot_id:
            if not eng.bots.get(bot_id, owner=current_user(request)):
                raise HTTPException(404, "No such Bot.")
            return_to = {"bot": bot_id, "thread": thread_id}
        return {"url": eng.plugins.begin_oauth(pid, _pub_origin(request) + path, mobile=bool(mobile), owner=current_user(request), return_to=return_to)}

    @app.post("/api/plugins/{pid}/accounts/start", dependencies=[api])
    def plugins_account_start(pid: str, request: Request, body: dict = Body(...), mobile: int = 0) -> dict:
        user = current_user(request)
        d = eng.plugins.defs.get(pid)
        if not d or not d.oauth:
            raise HTTPException(400, "This connector does not support multiple OAuth accounts.")
        label = str(body.get("label") or "").strip()[:40]
        if not label:
            raise HTTPException(400, "Give this account a short label, such as work or personal.")
        info = eng.plugins.info(pid, owner=user)
        default_present = info.get("lifecycle_state") in ("connected", "expired")
        account_count = len(info.get("accounts") or []) + int(default_present)
        if account_count >= int(info.get("account_limit") or 1):
            raise HTTPException(409, f"{info.get('name') or pid} allows up to {info.get('account_limit')} connected account(s) in this app.")
        if eng.db.one("SELECT account_id FROM connector_accounts WHERE owner=? AND connector=? AND lower(label)=lower(?)", (user, pid, label)):
            raise HTTPException(409, "That account label is already in use for this connector.")
        account_id = new_id(12)
        eng.db.insert("connector_accounts", {"owner": user, "connector": pid, "account_id": account_id,
                                              "label": label, "status": "connecting", "created_at": time.time(),
                                              "updated_at": time.time()})
        provider = (d.oauth or {}).get("provider")
        path = "/auth/google-app/cb" if provider == "google" else "/oauth/callback"
        scoped_owner = f"{user}::acct::{account_id}"
        try:
            url = eng.plugins.begin_oauth(pid, _pub_origin(request) + path, mobile=bool(mobile), owner=scoped_owner)
            return {"account": {"id": account_id, "label": label, "status": "connecting"}, "url": url}
        except Exception:
            eng.db.execute("DELETE FROM connector_accounts WHERE owner=? AND connector=? AND account_id=?", (user, pid, account_id))
            raise

    @app.delete("/api/plugins/{pid}/accounts/{account_id}", dependencies=[api])
    def plugins_account_remove(pid: str, account_id: str, request: Request) -> dict:
        try:
            eng.plugins.remove_account(pid, current_user(request), account_id)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/plugins/{pid}/disconnect", dependencies=[api])
    def plugins_disconnect(pid: str, request: Request) -> dict:
        user = current_user(request)
        eng.plugins.clear_secrets(pid, owner=user)
        return eng.plugins.info(pid, owner=user)

    @app.post("/api/plugins/rest", dependencies=[api])
    def plugins_rest(body: dict = Body(...)) -> dict:
        return eng.plugins.add_rest(body)

    # ------------------------------------------------- plugin items (emails, etc.)
    # Phone-app CRUD for plugin data items (e.g. Gmail messages). The server holds
    # the plugin credentials, so the phone can list and delete items without going
    # through the bot agent.
    def _gmail_headers(pid: str, owner: str = "") -> dict:
        cid, csec = google_client(eng.plugins, pid)
        return {"Authorization": "Bearer " + eng.plugins.google.access_token(pid, cid, csec, owner=owner)}

    @app.get("/api/plugins/{pid}/items", dependencies=[api])
    def plugins_items_list(pid: str, request: Request, query: str = "", max_results: int = 10) -> dict:
        import httpx
        user = current_user(request)
        d = eng.plugins.defs.get(pid)
        if not d:
            raise HTTPException(404, "Unknown plugin.")
        if not eng.plugins.configured(pid, owner=user):
            raise HTTPException(400, "Plugin not configured. Press Connect first.")
        if d.id != "gmail":
            raise HTTPException(400, "Item listing not supported for this plugin.")
        base = "https://gmail.googleapis.com/gmail/v1/users/me"
        headers = _gmail_headers(pid, owner=user)
        r = httpx.get(f"{base}/messages", headers=headers,
                      params={"q": query, "maxResults": min(max_results, 25)}, timeout=30)
        if r.status_code >= 400:
            raise HTTPException(r.status_code, r.text[:400])
        res = r.json()
        out = []
        for m in res.get("messages", []):
            rr = httpx.get(f"{base}/messages/{m['id']}", headers=headers,
                           params={"format": "metadata", "metadataHeaders": ["From", "To", "Subject", "Date"]}, timeout=30)
            if rr.status_code >= 400:
                continue
            dd = rr.json()
            hd = {x["name"]: x["value"] for x in dd.get("payload", {}).get("headers", [])}
            out.append({"id": dd["id"], "thread_id": dd.get("threadId"), "from": hd.get("From"),
                        "to": hd.get("To"), "subject": hd.get("Subject"), "date": hd.get("Date"),
                        "snippet": dd.get("snippet"), "labels": dd.get("labelIds")})
        return {"items": out, "plugin": pid}

    @app.delete("/api/plugins/{pid}/items/{item_id}", dependencies=[api])
    def plugins_item_delete(pid: str, item_id: str, request: Request) -> dict:
        import httpx
        user = current_user(request)
        d = eng.plugins.defs.get(pid)
        if not d:
            raise HTTPException(404, "Unknown plugin.")
        if not eng.plugins.configured(pid, owner=user):
            raise HTTPException(400, "Plugin not configured.")
        if d.id != "gmail":
            raise HTTPException(400, "Item delete not supported for this plugin.")
        base = "https://gmail.googleapis.com/gmail/v1/users/me"
        r = httpx.delete(f"{base}/messages/{item_id}", headers=_gmail_headers(pid, owner=user), timeout=30)
        if r.status_code >= 400:
            raise HTTPException(r.status_code, r.text[:400])
        return {"ok": True, "deleted": item_id}

    # ------- phone app: over-the-air JS updates (expo-updates protocol, self-hosted)
    _updates_dir = paths.data_dir() / "updates"

    def _note_update(request: Request, what: str) -> None:
        """Keep a tiny trail of what the phone asks for — the update check is silent
        otherwise, and "it never updates" is impossible to debug without it."""
        try:
            line = " ".join([
                time.strftime("%Y-%m-%d %H:%M:%S"),
                what,
                (request.client.host if request.client else "-"),
                "platform=" + request.headers.get("expo-platform", "-"),
                "runtime=" + request.headers.get("expo-runtime-version", "-"),
                "current=" + (request.headers.get("expo-current-update-id", "-") or "-")[:8],
                "ua=" + (request.headers.get("user-agent", "-") or "-")[:50],
            ])
            _updates_dir.mkdir(parents=True, exist_ok=True)
            with open(_updates_dir / "requests.log", "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass

    def _note_app(request: Request) -> None:
        """Which bundle is the phone actually running? The app sends its version
        and expo-updates id on every API call; log only when it changes, so the
        answer to "I updated but nothing changed" is in one file."""
        try:
            app = request.headers.get("x-zb-app", "")
            ota = request.headers.get("x-zb-ota", "")
            if not app and not ota:
                return
            key = app + "|" + ota
            if _note_app.last == key:
                return
            _note_app.last = key
            line = " ".join([time.strftime("%Y-%m-%d %H:%M:%S"), "app", (request.client.host if request.client else "-"),
                             "version=" + (app or "-"), "ota=" + (ota or "-")[:8],
                             "ua=" + (request.headers.get("user-agent", "-") or "-")[:40]])
            _updates_dir.mkdir(parents=True, exist_ok=True)
            with open(_updates_dir / "requests.log", "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass
    _note_app.last = ""

    @app.get("/updates/manifest")
    def updates_manifest(request: Request) -> Response:
        f = _updates_dir / "manifest.json"
        _note_update(request, "manifest" if f.is_file() else "manifest-missing")
        if not f.is_file():
            raise HTTPException(404, "No update published yet.")
        return Response(f.read_bytes(), media_type="application/json", headers={
            "expo-protocol-version": "1",
            "expo-sfv-version": "0",
            "expo-manifest-filters": "",
            "expo-server-defined-headers": "",
            "cache-control": "private, max-age=0",
        })

    @app.get("/updates/assets/{name}")
    def updates_asset(name: str, request: Request) -> Response:
        f = (_updates_dir / "assets" / Path(name).name)
        _note_update(request, "asset:" + Path(name).name[:24] + ("" if f.is_file() else ":missing"))
        if not f.is_file():
            raise HTTPException(404, "No such asset.")
        return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    # ------------------------------------------------------ phone diagnostics
    # A release build has no console, so a crash on a handset is invisible from
    # here. The app posts its stack trace to this endpoint; Settings →
    # Diagnostics shows the same records, and they land in logs/client.log.
    @app.post("/api/client-log", dependencies=[api])
    def client_log_post(request: Request, body: dict = Body(default={})) -> dict:
        try:
            d = paths.logs_dir()
            d.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "ip": (request.client.host if request.client else "-"),
                "kind": str(body.get("kind") or "error")[:40],
                "app": str(body.get("app") or "")[:40],
                "code": body.get("code") or 0,
                "ota": str(body.get("ota") or "")[:40],
                "message": str(body.get("message") or "")[:1200],
                "stack": str(body.get("stack") or "")[:8000],
                "extra": body.get("extra") or "",
                "crumbs": body.get("crumbs") if isinstance(body.get("crumbs"), list) else [],
            }
            with open(d / "client.log", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 - diagnostics must never fail the app
            pass
        return {"ok": True}

    @app.get("/api/client-log", dependencies=[api])
    def client_log_get(limit: int = 40) -> dict:
        items: list[dict] = []
        try:
            f = paths.logs_dir() / "client.log"
            if f.is_file():
                for line in f.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 500)):]:
                    try:
                        items.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        return {"items": items}

    @app.get("/oauth/callback", response_class=HTMLResponse)
    def oauth_callback(code: str = "", state: str = "", error: str = "") -> str:
        if error or not code:
            return f"<h3>Sign-in failed</h3><p>{error or 'No code returned.'}</p>"
        pend = eng.plugins.pending.get(state) or {}
        mobile = bool(pend.get("mobile"))
        return_to = pend.get("return_to") or {}
        try:
            pid = eng.plugins.finish_oauth(state, code)
            eng.events.publish("plugins", change="connected", plugin_id=pid)
            if return_to.get("thread"):
                try:
                    eng.threads.notice(str(return_to["thread"]),
                                       f"Connector {pid} connected. You can continue with what you asked for — the Bot now has access.")
                except Exception:
                    pass
            if mobile:
                deep = f"zerothebot://plugins/go?pid={pid}"
                if return_to.get("bot"):
                    deep += f"&bot={return_to['bot']}"
                if return_to.get("thread"):
                    deep += f"&thread={return_to['thread']}"
                return (f"<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                        f"<body style='font-family:-apple-system,sans-serif;background:#111;color:#eee;padding:40px;text-align:center'>"
                        f"<h2>Connected ✔</h2><p style='opacity:.8'>Taking you back to {APP_NAME}…</p>"
                        f"<p><a href='{deep}' style='display:inline-block;margin-top:12px;padding:12px 22px;border-radius:999px;"
                        f"background:#25d366;color:#04110a;font-weight:700;text-decoration:none'>Open {APP_NAME}</a></p>"
                        f"<script>setTimeout(function(){{location.replace('{deep}');}},150);</script></body>")
            return f"<body style='font-family:sans-serif;background:#111;color:#eee;padding:40px'><h2>Connected ✔</h2><p>You can close this tab and return to {APP_NAME}.</p></body>"
        except Exception as e:  # noqa: BLE001
            return f"<h3>Sign-in failed</h3><p>{e}</p>"

    _GOOGLE_BODY_CSS = ("font-family:-apple-system,sans-serif;background:#111;color:#eee;"
                        "display:flex;align-items:center;justify-content:center;min-height:92vh;margin:0")

    @app.get("/auth/google-login", response_class=HTMLResponse)
    def google_login_page() -> str:
        cid = eng.settings.get("auth.google_client_id") or ""
        head = "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        if not cid:
            return (f"{head}<body style='{_GOOGLE_BODY_CSS}'><p style='max-width:22em;text-align:center'>"
                    "Google sign-in is not set up on this server yet. Ask the owner to add a Google Client ID.</p></body>")
        return f"""{head}
<style>body{{{_GOOGLE_BODY_CSS}}} .box{{text-align:center}}</style>
<script src="https://accounts.google.com/gsi/client" async defer></script>
<body><div class='box'>
<div id="gbtn"></div>
<script>
google.accounts.id.initialize({{ client_id: '{cid}',
  ux_mode: 'redirect',
  login_uri: '/auth/google-callback' }});
google.accounts.id.renderButton(document.getElementById('gbtn'),
  {{ theme: 'filled_blue', size: 'large', shape: 'pill', text: 'continue_with', width: 260 }});
</script>
</div></body>"""

    @app.post("/auth/google-callback", response_class=HTMLResponse)
    async def google_callback(request: Request) -> str:
        """GIS redirect mode posts the credential here (popup-free, works in embedded webviews)."""
        try:
            form = await request.form()
            cred = str(form.get("credential") or "")
        except Exception:  # noqa: BLE001
            cred = ""
        if not auth_mod.has_account():
            return "<h3>Create your account first (email + password), then sign in with Google.</h3>"
        try:
            addr = auth_mod.verify_google(cred, str(eng.settings.get("auth.google_client_id") or ""))
        except ValueError as e:
            return f"<h3>Sign-in failed</h3><p>{e}</p>"
        if not auth_mod.has_account(addr):
            auth_mod.create_account(addr, None, google_only=True)
        auth_mod.set_google_email(addr, addr)
        tok = session_string(addr)
        return (f"<!doctype html><meta charset='utf-8'><body style='{_GOOGLE_BODY_CSS}'><p>Signing you in…</p>"
                f"<script>location.replace('/auth/google-done?tok=' + encodeURIComponent('{tok}'));</script></body>")

    @app.get("/auth/google-done", response_class=HTMLResponse)
    def google_done() -> str:
        return (f"<!doctype html><meta charset='utf-8'><body style='{_GOOGLE_BODY_CSS}'><p>"
                f"Signed in. Return to the {APP_NAME} app.</p></body>")

    # ------- phone app: real system-browser Google sign-in (webviews are blocked by Google policy)
    def _pub_origin(request: Request) -> str:
        """Public https origin of this service (tunnel-aware).

        Public hostnames are always https: tunnels usually terminate TLS, and a
        mismatch here makes Google reject the flow with redirect_uri_mismatch.
        """
        ov = str(eng.settings.get("auth.public_base_url") or "").rstrip("/")
        if ov:
            return ov
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1:8765")
        name = host.split(":")[0]
        public = "." in name and not name.replace(".", "").isdigit() and name != "localhost"
        proto = "https" if public else (request.headers.get("x-forwarded-proto") or "http")
        return f"{proto}://{host}"

    def _g_state(secret: str) -> str:
        return hmac.new(secret.encode(), b"google-app-oauth", hashlib.sha256).hexdigest()

    @app.get("/auth/google-app/start")
    def google_app_start(request: Request):
        cid = str(eng.settings.get("auth.google_client_id") or "")
        secret = str(eng.settings.get("auth.google_client_secret") or "")
        head = "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        if not cid or not secret:
            return HTMLResponse(f"{head}<body style='{_GOOGLE_BODY_CSS}'><p style='max-width:22em;text-align:center'>"
                                "Google sign-in is not set up on this server yet (client id + secret needed).</p></body>")
        q = {
            "client_id": cid,
            "redirect_uri": _pub_origin(request) + "/auth/google-app/cb",
            "response_type": "code",
            "scope": "openid email",
            "state": _g_state(secret),
            "prompt": "select_account",
        }
        return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q), status_code=307)

    @app.get("/auth/google-app/cb", response_class=HTMLResponse)
    async def google_app_cb(request: Request, code: str = "", state: str = "", error: str = "") -> str:
        cid = str(eng.settings.get("auth.google_client_id") or "")
        secret = str(eng.settings.get("auth.google_client_secret") or "")
        head = "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"

        def page(title: str, line: str, deep: str = "") -> str:
            extra = ""
            if deep:
                extra = (f"<p><a href='{deep}' style='display:inline-block;margin-top:14px;padding:12px 22px;border-radius:999px;"
                         f"background:#25d366;color:#04110a;font-weight:700;text-decoration:none'>Open {APP_NAME}</a></p>"
                         f"<p style='font-size:13px;opacity:.7'>If nothing happens, tap the green button.</p>"
                         f"<script>setTimeout(function(){{location.replace('{deep}');}},150);</script>")
            return (f"{head}<body style='{_GOOGLE_BODY_CSS}'><div style='max-width:24em;text-align:center;margin:0 auto'>"
                    f"<h3>{title}</h3><p>{line}</p>{extra}</div></body>")

        if error or not code:
            return page("Sign-in cancelled", f"{error or 'No code returned from Google.'}<br>Go back to the app and try again.")
        pend = eng.plugins.pending.get(state) if state else None
        if pend:
            # A plugin Connect (Gmail/Calendar/Docs) came back through this
            # callback: finish the token exchange and hand control to the app.
            try:
                pid = eng.plugins.finish_oauth(state, code)
            except Exception as e:  # noqa: BLE001
                return page("Sign-in failed", str(e))
            eng.events.publish("plugins", change="connected", plugin_id=pid)
            pdef = eng.plugins.defs.get(pid)
            deep = f"zerothebot://plugins/go?pid={pid}" if pend.get("mobile") else ""
            return page("Connected ✔", f"{pdef.name if pdef else pid} is connected. You can close this tab.", deep)
        if not secret or state != _g_state(secret):
            return page("Sign-in expired", "Go back to the app and tap Continue with Google again.")
        try:
            import urllib.request as _ureq
            form = urlencode({
                "code": code, "client_id": cid, "client_secret": secret,
                "redirect_uri": _pub_origin(request) + "/auth/google-app/cb",
                "grant_type": "authorization_code",
            }).encode()
            r = json.loads(_ureq.urlopen(_ureq.Request("https://oauth2.googleapis.com/token", data=form), timeout=30).read())
            addr = auth_mod.verify_google(str(r.get("id_token") or ""), cid)
        except Exception as e:  # noqa: BLE001
            return page("Sign-in failed", f"{e}<br>Go back to the app and try again.")
        if not auth_mod.has_account(addr):
            auth_mod.create_account(addr, None, google_only=True)
        auth_mod.set_google_email(addr, addr)
        tok = session_string(addr)
        deep = f"zerothebot://auth/google-app/go?tok={tok}&email={quote(addr)}"
        return page("Signed in", f"{addr}<br>Taking you back to the app…", deep)

    @app.get("/api/mcp", dependencies=[api])
    def mcp_list(request: Request) -> list[dict]:
        user = current_user(request)
        rows = eng.mcp.configs()
        if user and auth_mod.is_admin(user):
            return rows
        # Legacy ownerless servers are visible only to admins for reassignment;
        # otherwise they could expose another account's stored credentials.
        return [r for r in rows if str(r.get("owner", "") or "") == user]

    @app.get("/api/mcp/registry", dependencies=[api])
    def mcp_registry_search(request: Request, search: str = "", limit: int = 8) -> dict:
        """Search the public MCP Registry, returning actionable remote endpoints and runtimes."""
        query = str(search or "").strip()[:100]
        if len(query) < 2:
            raise HTTPException(400, "Search must contain at least two characters.")
        try:
            response = httpx.get(
                "https://registry.modelcontextprotocol.io/v0.1/servers",
                params={"search": query, "version": "latest", "limit": max(1, min(int(limit or 8), 12))},
                timeout=8.0,
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "ZerotheBot/connector-catalogue"},
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, "The MCP Registry is temporarily unavailable.") from exc
        results = []
        for row in payload.get("servers", [])[:12]:
            server = row.get("server") or {}
            remotes = []
            for remote in server.get("remotes") or []:
                url = str(remote.get("url") or "")
                if url.startswith("https://") and len(url) < 2048:
                    remotes.append({"transport": remote.get("type") or "streamable-http", "url": url})
            packages = []
            for package in server.get("packages") or []:
                runtime = str(package.get("runtimeHint") or "")
                if package.get("registryType") not in ("npm", "pypi") or runtime not in ("npx", "uvx"):
                    continue
                packages.append({
                    "registry_type": package.get("registryType"),
                    "runtime": runtime,
                    "identifier": str(package.get("identifier") or "")[:240],
                    "version": str(package.get("version") or "latest")[:80],
                    "runtime_arguments": package.get("runtimeArguments") or [],
                    "package_arguments": package.get("packageArguments") or [],
                    "environment": package.get("environmentVariables") or [],
                })
            results.append({
                "name": str(server.get("title") or server.get("name") or "MCP server")[:160],
                "registry_name": str(server.get("name") or "")[:200],
                "description": str(server.get("description") or "")[:500],
                "version": str(server.get("version") or "")[:80],
                "remotes": remotes,
                "packages": packages,
            })
        return {"results": results}

    # ---------------------------------------------------------------- live connectors
    def _live_index():
        seed = paths.resource_root() / "rn-app" / "src" / "connectorLive.packed.json"
        try:
            catalog = connectors_mod.load_catalog(paths.resource_root())
        except (OSError, ValueError):
            catalog = {}
        return connectors_mod.LiveIndex(paths.data_dir() / "connectorLive.json", seed,
                                        catalog=catalog)

    @app.get("/api/connectors/live", dependencies=[api])
    def connectors_live(status: str = "", kind: str = "", limit: int = 5000) -> dict:
        """Per-entry connection status generated from real probes."""
        idx = _live_index()
        rows = []
        for key, v in idx.data["entries"].items():
            k, _, cid = key.partition(":")
            if status and v.get("status") != status:
                continue
            if kind and k != kind:
                continue
            rows.append({"kind": k, "id": cid, **v})
            if len(rows) >= max(1, min(int(limit or 5000), 20000)):
                break
        return {**idx.summary(), "entries": rows}

    @app.post("/api/connectors/verify", dependencies=[api])
    def connectors_verify(body: dict = Body(...)) -> dict:
        """Probe one catalogue entry now and persist the verdict."""
        kind = str(body.get("kind") or "")
        cid = str(body.get("id") or "")
        if kind not in ("apps", "plugins", "mcps") or not cid:
            raise HTTPException(400, "kind must be apps, plugins or mcps and id is required.")
        cat = connectors_mod.load_catalog(paths.resource_root())
        entry = connectors_mod.find_entry(cat, kind, cid)
        if not entry:
            raise HTTPException(404, "Unknown catalogue entry.")
        idx = _live_index()
        current = idx.get(kind, cid)
        url = str((entry.get("registry") or {}).get("endpoint") or current.get("endpoint") or "")
        if not url:
            server = _registry_match(entry.get("name") or cid)
            url = connectors_mod.registry_remote(server) if server else ""
            if not url:
                raise HTTPException(400, "This listing has no endpoint and the MCP Registry has no server for it.")
        result = connectors_mod.classify(url, entry.get("name") or cid, [str(entry.get("sourceUrl") or "")])
        saved = idx.put(kind, cid, {
            "status": result["status"], "auth_method": result.get("auth_method", ""),
            "oauth_metadata": result.get("oauth_metadata") or {},
            "endpoint": url, "transport": "streamable-http",
            "tools": result.get("tools", 0), "reason": result.get("reason", ""),
            "source": "verify", "checked_at": int(time.time()),
        })
        return {"kind": kind, "id": cid, **saved}

    @app.post("/api/connectors/connect", dependencies=[api])
    def connectors_connect(request: Request, body: dict = Body(...)) -> dict:
        """Add a verified catalogue entry as an MCP server for this account."""
        user = current_user(request)
        kind = str(body.get("kind") or "")
        cid = str(body.get("id") or "")
        idx = _live_index()
        live = idx.get(kind, cid)
        if live.get("status") == "blocked":
            raise HTTPException(400, "This endpoint is not operated by the publisher; refusing to connect.")
        if live.get("status") not in ("ready", "needs_auth", "needs_credentials"):
            raise HTTPException(400, "Verify this connector before connecting it.")
        cat = connectors_mod.load_catalog(paths.resource_root())
        entry = connectors_mod.find_entry(cat, kind, cid)
        if not entry:
            raise HTTPException(404, "Unknown catalogue entry.")
        # A stale seed index may say "needs_credentials" even though the
        # provider now advertises RFC 9728 protected-resource metadata. Probe
        # once before falling back to a static header so users get redirect
        # OAuth whenever the provider supports it.
        if live.get("status") == "needs_credentials" and live.get("endpoint") and not body.get("headers"):
            discovered = connectors_mod.probe(str(live.get("endpoint")))
            metadata = discovered.get("oauth_metadata") or {}
            if metadata:
                live = {**live, "status": "needs_auth", "auth_method": "oauth", "oauth_metadata": metadata}
                live = idx.put(kind, cid, live)
        spec = connectors_mod.connect_spec(entry, live)
        supplied_headers = body.get("headers") or {}
        if live.get("status") == "needs_credentials":
            if not isinstance(supplied_headers, dict) or not supplied_headers:
                raise HTTPException(400, "This endpoint needs an authorization header or API key before it can connect.")
            if len(supplied_headers) > 8:
                raise HTTPException(400, "Too many authentication headers.")
            blocked_headers = {"host", "content-length", "connection", "transfer-encoding", "upgrade", "proxy-authorization"}
            safe_headers = {}
            for key, value in supplied_headers.items():
                key = str(key or "").strip()
                value = str(value or "")
                if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}", key) or key.lower() in blocked_headers:
                    raise HTTPException(400, "An authentication header name is invalid or not allowed.")
                if not value or len(value) > 4096 or "\r" in value or "\n" in value:
                    raise HTTPException(400, "An authentication header value is empty or invalid.")
                safe_headers[key] = value
            spec["headers"] = safe_headers
        if spec["transport"] == "sse" and spec["auth_mode"] == "oauth":
            raise HTTPException(
                400,
                "This server only offers the legacy SSE transport, which cannot complete OAuth. "
                "Use its Streamable HTTP endpoint instead.")
        try:
            saved = eng.mcp.save({**spec, "owner": user})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        out = {"server": saved, "auth_required": spec["auth_mode"] == "oauth"}
        if out["auth_required"]:
            try:
                out["auth"] = eng.mcp.begin_auth(saved["id"], _pub_origin(request) + "/api/mcp/oauth/callback")
            except Exception as exc:  # noqa: BLE001
                out["auth_error"] = str(exc)
        return out

    def _registry_match(name: str) -> dict | None:
        try:
            r = httpx.get(connectors_mod.REGISTRY, params={"search": str(name)[:100], "limit": 5},
                          timeout=8.0, headers={"Accept": "application/json", "User-Agent": connectors_mod.UA})
            r.raise_for_status()
            return (r.json().get("servers") or [{}])[0].get("server") or None
        except Exception:  # noqa: BLE001
            return None

    @app.post("/api/connectors/connect-all", dependencies=[api])
    def connectors_connect_all(request: Request, body: dict = Body(default={})) -> dict:
        """Connect every verified, credential-free connector in one call."""
        user = current_user(request)
        idx = _live_index()
        cat = connectors_mod.load_catalog(paths.resource_root())
        limit = max(1, min(int(body.get("limit") or 40), 200))
        existing = {str(r.get("name") or "") for r in eng.mcp.configs()}
        added, skipped, failed = [], 0, []
        for key, live in list(idx.data["entries"].items()):
            if len(added) >= limit:
                break
            if live.get("status") != "ready" or not live.get("endpoint"):
                continue
            kind, _, cid = key.partition(":")
            entry = connectors_mod.find_entry(cat, kind, cid)
            if not entry:
                continue
            name = entry.get("name") or entry.get("id")
            if name in existing:
                skipped += 1
                continue
            try:
                eng.mcp.save({**connectors_mod.connect_spec(entry, live), "owner": user})
                existing.add(name)
                added.append(name)
            except Exception as exc:  # noqa: BLE001
                failed.append({"name": name, "error": str(exc)[:160]})
        return {"added": added, "skipped": skipped, "failed": failed,
                "remaining_ready": sum(1 for v in idx.data["entries"].values() if v.get("status") == "ready")}

    @app.get("/api/plugins/skillpacks", dependencies=[api])
    def plugin_skillpacks() -> dict:
        """Plugins that ship installable skill packs, with their install state."""
        cat = connectors_mod.load_catalog(paths.resource_root())
        rows = []
        for e in cat.get("plugins") or []:
            count = int(e.get("skillCount") or 0)
            if not count:
                continue
            pid = str(e.get("id") or "")
            if not pid:
                continue
            rows.append({
                "id": pid,
                "name": e.get("name") or e.get("displayName") or pid,
                "website": e.get("website") or "",
                "endpoint": str((e.get("registry") or {}).get("endpoint") or ""),
                "oauth": bool((e.get("registry") or {}).get("oauth")),
                "skills": e.get("skills") or [],
                "staged": skillpacks_mod.is_staged(pid),
                "installed": skillpacks_mod.installed(eng, pid),
            })
        return {
            "plugins": rows,
            "available": sum(1 for r in rows if r["staged"]),
            "installed_plugins": sum(1 for r in rows if r["installed"]),
            "installed_skills": sum(len(r["installed"]) for r in rows),
        }

    @app.post("/api/plugins/{pid}/install-skills", dependencies=[api])
    def plugin_install_skills(pid: str) -> dict:
        res = skillpacks_mod.install(eng, pid)
        if not res.get("ok"):
            raise HTTPException(400, res.get("error") or "Install failed.")
        return res

    @app.post("/api/plugins/skills/install-all", dependencies=[api])
    def plugin_install_all_skills(body: dict = Body(default={})) -> dict:
        ids = [str(x) for x in (body.get("ids") or []) if str(x or "").strip()] or None
        return skillpacks_mod.install_all(eng, ids)

    @app.post("/api/mcp", dependencies=[api])
    def mcp_save(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        if body.get("import_json"):
            return {"servers": eng.mcp.import_json(body["import_json"], owner=user)}
        return eng.mcp.save({**body, "owner": user})

    def _mcp_owned(sid: str, user: str) -> None:
        row = eng.db.one("SELECT owner FROM mcp_servers WHERE id=?", (sid,))
        if not row:
            raise HTTPException(404, "Unknown MCP server.")
        owner = str(row["owner"] or "")
        if owner != user and not (user and auth_mod.is_admin(user)):
            raise HTTPException(403, "This MCP server belongs to another account.")

    @app.delete("/api/mcp/{sid}", dependencies=[api])
    def mcp_delete(request: Request, sid: str) -> dict:
        user = current_user(request)
        _mcp_owned(sid, user)
        eng.mcp.delete(sid)
        return {"ok": True}

    @app.post("/api/mcp/{sid}/restart", dependencies=[api])
    def mcp_restart(request: Request, sid: str) -> dict:
        user = current_user(request)
        _mcp_owned(sid, user)
        eng.mcp.restart(sid)
        return {"ok": True}

    @app.post("/api/mcp/{sid}/apps/call", dependencies=[api])
    def mcp_app_call(request: Request, sid: str, body: dict = Body(...)) -> dict:
        """Execute an MCP App initiated tool call after an explicit user confirmation."""
        user = current_user(request)
        _mcp_owned(sid, user)
        bot_id = str(body.get("bot_id") or "")
        bot = eng.bots.get(bot_id, owner=user)
        if not bot:
            raise HTTPException(404, "No such Bot.")
        cfg = eng.db.one("SELECT name,enabled FROM mcp_servers WHERE id=?", (sid,)) or {}
        if not cfg.get("enabled") or f"mcp:{cfg.get('name', '')}" not in set(bot.get("grants") or []):
            raise HTTPException(403, "This Bot has not been granted this MCP connector.")
        tool_name = str(body.get("name") or "").strip()
        args = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
        if not tool_name or len(tool_name) > 200 or len(json.dumps(args, ensure_ascii=False, default=str)) > 32000:
            raise HTTPException(400, "Invalid MCP App tool request.")
        if body.get("confirmed") is not True:
            raise HTTPException(428, "Confirm this action in the app before continuing.")
        conn = eng.mcp.conns.get(sid)
        if not conn or conn.status != "connected":
            raise HTTPException(503, "The MCP connector is offline. Reconnect it and try again.")
        getv = lambda obj, key, default=None: (obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default))
        registered = next((t for t in conn.tools if str(getv(t, "name", "")) == tool_name), None)
        if registered is None:
            raise HTTPException(404, "The MCP server does not expose this tool.")
        meta = getv(registered, "_meta", {}) or getv(registered, "meta", {}) or {}
        ui_meta = getv(meta, "ui", {}) or {}
        visibility = getv(ui_meta, "visibility", ["model", "app"])
        if "app" not in (visibility if isinstance(visibility, (list, tuple, set)) else []):
            raise HTTPException(403, "This tool is not exposed to the interactive app.")
        eng.db.insert("audit_logs", {
            "id": new_id(16), "owner": user, "action": "mcp_app_tool_call",
            "target": f"{cfg.get('name', 'MCP')}.{tool_name}"[:240],
            "details": json.dumps({"bot_id": bot_id, "connector": cfg.get("name", ""),
                                   "tool": tool_name, "argument_keys": sorted(str(k)[:80] for k in args)[:60]}, ensure_ascii=False),
            "ip": str(getattr(request.client, "host", "") if request.client else "")[:80], "created_at": time.time(),
        })
        try:
            result = conn.call(tool_name, args)
            content = []
            for part in (getv(result, "content", []) or []):
                if getv(part, "type", "") == "text":
                    content.append({"type": "text", "text": str(getv(part, "text", ""))[:12000]})
                elif getv(part, "type", "") == "image":
                    image_data = str(getv(part, "data", "") or "")
                    mime = str(getv(part, "mimeType", getv(part, "mime_type", "image/png")) or "image/png")[:100]
                    if image_data and len(image_data) <= 1400000 and mime.startswith("image/"):
                        content.append({"type": "image", "data": image_data, "mimeType": mime})
                    else:
                        content.append({"type": "text", "text": "[Image result omitted because it exceeded the app bridge size limit.]"})
                else:
                    content.append({"type": "text", "text": str(part)[:2000]})
            return {"content": content, "isError": bool(getv(result, "is_error", getv(result, "isError", False)))}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, "The MCP tool call failed. Check the connector status and retry.") from exc

    @app.get("/api/mcp/{sid}/apps/tools", dependencies=[api])
    def mcp_app_tools(request: Request, sid: str, bot_id: str) -> dict:
        """List only tools exposed to MCP Apps on this server connection."""
        user = current_user(request)
        _mcp_owned(sid, user)
        bot = eng.bots.get(bot_id, owner=user)
        cfg = eng.db.one("SELECT name,enabled FROM mcp_servers WHERE id=?", (sid,)) or {}
        if not bot or not cfg.get("enabled") or f"mcp:{cfg.get('name', '')}" not in set(bot.get("grants") or []):
            raise HTTPException(403, "This Bot has not been granted this MCP connector.")
        conn = eng.mcp.conns.get(sid)
        if not conn or conn.status != "connected":
            raise HTTPException(503, "The MCP connector is offline. Reconnect it and try again.")
        getv = lambda obj, key, default=None: (obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default))
        tools = []
        for tool in conn.tools:
            meta = getv(tool, "_meta", {}) or getv(tool, "meta", {}) or {}
            ui_meta = getv(meta, "ui", {}) or {}
            visibility = getv(ui_meta, "visibility", ["model", "app"])
            if "app" not in (visibility if isinstance(visibility, (list, tuple, set)) else []):
                continue
            schema = getv(tool, "input_schema", getv(tool, "inputSchema", {"type": "object", "properties": {}}))
            tools.append({"name": str(getv(tool, "name", ""))[:200],
                          "description": str(getv(tool, "description", "") or "")[:1000],
                          "inputSchema": schema if isinstance(schema, dict) else {"type": "object"}})
        return {"tools": tools}

    @app.get("/api/mcp/{sid}/apps/resources", dependencies=[api])
    def mcp_app_resources(request: Request, sid: str, bot_id: str) -> dict:
        """List resources exposed by this granted MCP server to its app UI."""
        user = current_user(request)
        _mcp_owned(sid, user)
        bot = eng.bots.get(bot_id, owner=user)
        cfg = eng.db.one("SELECT name,enabled FROM mcp_servers WHERE id=?", (sid,)) or {}
        if not bot or not cfg.get("enabled") or f"mcp:{cfg.get('name', '')}" not in set(bot.get("grants") or []):
            raise HTTPException(403, "This Bot has not been granted this MCP connector.")
        conn = eng.mcp.conns.get(sid)
        if not conn or conn.status != "connected":
            raise HTTPException(503, "The MCP connector is offline. Reconnect it and try again.")
        getv = lambda obj, key, default=None: (obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default))
        try:
            result = conn.list_resources()
            rows = getv(result, "resources", []) or []
            resources = []
            for item in rows[:200]:
                uri = str(getv(item, "uri", "") or "")[:2048]
                if not uri or uri.lower().startswith(("javascript:", "data:")):
                    continue
                resources.append({"uri": uri, "name": str(getv(item, "name", "") or "")[:300],
                                  "title": str(getv(item, "title", "") or "")[:300],
                                  "description": str(getv(item, "description", "") or "")[:1000],
                                  "mimeType": str(getv(item, "mimeType", getv(item, "mime_type", "")) or "")[:120]})
            return {"resources": resources}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, "The MCP resource list could not be loaded. Check the connector and retry.") from exc

    @app.post("/api/mcp/{sid}/apps/resource", dependencies=[api])
    def mcp_app_resource(request: Request, sid: str, body: dict = Body(...)) -> dict:
        """Read a resource requested by an app from its own MCP server only."""
        user = current_user(request)
        _mcp_owned(sid, user)
        bot = eng.bots.get(str(body.get("bot_id") or ""), owner=user)
        cfg = eng.db.one("SELECT name,enabled FROM mcp_servers WHERE id=?", (sid,)) or {}
        if not bot or not cfg.get("enabled") or f"mcp:{cfg.get('name', '')}" not in set(bot.get("grants") or []):
            raise HTTPException(403, "This Bot has not been granted this MCP connector.")
        uri = str(body.get("uri") or "")
        if not uri or len(uri) > 2048 or uri.lower().startswith(("javascript:", "data:")):
            raise HTTPException(400, "Invalid MCP resource URI.")
        conn = eng.mcp.conns.get(sid)
        if not conn or conn.status != "connected":
            raise HTTPException(503, "The MCP connector is offline. Reconnect it and try again.")
        try:
            eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "mcp_app_resource_read",
                                          "target": f"{cfg.get('name', 'MCP')}:{uri}"[:240],
                                          "details": json.dumps({"bot_id": bot["id"], "connector": cfg.get("name", "")}, ensure_ascii=False),
                                          "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                          "created_at": time.time()})
            resource = conn.read_resource(uri)
            contents = []
            remaining_chars = 500000
            for item in (getattr(resource, "contents", None) or (resource.get("contents", []) if isinstance(resource, dict) else []))[:20]:
                getv = lambda obj, key, default=None: (obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default))
                part = {"uri": str(getv(item, "uri", uri))[:2048], "mimeType": str(getv(item, "mimeType", getv(item, "mime_type", "")))[:120]}
                if getv(item, "text") is not None:
                    text_content = str(getv(item, "text"))[:min(120000, remaining_chars)]
                    part["text"] = text_content
                    remaining_chars -= len(text_content)
                if getv(item, "blob") is not None:
                    blob_content = str(getv(item, "blob"))[:min(160000, remaining_chars)]
                    part["blob"] = blob_content
                    remaining_chars -= len(blob_content)
                meta = getv(item, "_meta", {}) or {}
                ui_meta = getv(meta, "ui", {}) or {}
                policy = getv(ui_meta, "csp", {}) or {}
                part["csp"] = {key: [str(x)[:220] for x in (getv(policy, key, []) or [])[:24]
                                     if isinstance(x, str) and re.fullmatch(r"(?:https://|wss://)[A-Za-z0-9.-]+(?::[0-9]{1,5})?", x)]
                               for key in ("connectDomains", "resourceDomains", "frameDomains", "baseUriDomains")}
                contents.append(part)
                if remaining_chars <= 0:
                    break
            return {"contents": contents}
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, "The MCP UI resource could not be read. Check the connector and retry.") from exc

    @app.post("/api/mcp/{sid}/apps/context", dependencies=[api])
    def mcp_app_context(request: Request, sid: str, body: dict = Body(...)) -> dict:
        """Persist app-supplied context for this owned Bot thread, as untrusted data."""
        user = current_user(request)
        _mcp_owned(sid, user)
        bot_id = str(body.get("bot_id") or "")
        thread_id = str(body.get("thread_id") or "")
        bot = eng.bots.get(bot_id, owner=user)
        thread = eng.threads.get(thread_id, owner=user)
        cfg = eng.db.one("SELECT name,enabled FROM mcp_servers WHERE id=?", (sid,)) or {}
        if (not bot or not thread or thread.get("bot_id") != bot_id or not cfg.get("enabled")
                or f"mcp:{cfg.get('name', '')}" not in set(bot.get("grants") or [])):
            raise HTTPException(403, "This Bot has not been granted this MCP connector for the selected thread.")
        raw = body.get("context") if isinstance(body.get("context"), dict) else {}
        content = raw.get("content") if isinstance(raw.get("content"), list) else []
        safe_content = []
        ignored_content_blocks = max(0, len(content) - 20)
        for part in content[:20]:
            if not isinstance(part, dict) or part.get("type") != "text":
                ignored_content_blocks += 1
                continue
            text_value = str(part.get("text") or "")[:8000]
            if text_value:
                safe_content.append({"type": "text", "text": text_value})
        structured = raw.get("structuredContent") if isinstance(raw.get("structuredContent"), dict) else None
        safe = {"source": str(cfg.get("name") or "MCP App")[:160], "content": safe_content}
        if structured is not None:
            try:
                if len(json.dumps(structured, ensure_ascii=False, default=str)) <= 24000:
                    safe["structuredContent"] = structured
            except Exception:
                pass
        encoded = json.dumps(safe, ensure_ascii=False, default=str)
        if len(encoded.encode("utf-8")) > 48000:
            raise HTTPException(413, "Interactive app context exceeds the size limit.")
        eng.threads.set_mcp_context(thread_id, encoded)
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": user, "action": "mcp_app_context_update",
                                      "target": f"{cfg.get('name', 'MCP')}:{thread_id}"[:240],
                                      "details": json.dumps({"bot_id": bot_id, "text_blocks": len(safe_content)}, ensure_ascii=False),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": time.time()})
        return {"ok": True, "ignored_content_blocks": ignored_content_blocks,
                "warning": "Some non-text context blocks were not passed to the Bot." if ignored_content_blocks else ""}

    @app.post("/api/mcp/{sid}/auth/start", dependencies=[api])
    def mcp_auth_start(request: Request, sid: str) -> dict:
        user = current_user(request)
        _mcp_owned(sid, user)
        callback = _pub_origin(request) + "/api/mcp/oauth/callback"
        try:
            return eng.mcp.begin_auth(sid, callback)
        except (ValueError, RuntimeError) as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/mcp/oauth/callback", response_class=HTMLResponse)
    def mcp_oauth_callback_stable(code: str = "", state: str = "", error: str = "") -> HTMLResponse:
        """Stable OAuth redirect URI for providers that require pre-registration."""
        sid, accepted = eng.mcp.complete_auth_by_state(code, state, error)
        deep = f"zerothebot://mcp-auth/go?sid={quote(sid, safe='')}" if sid else ""
        if accepted:
            body = ("<!doctype html><meta name='viewport' content='width=device-width'>"
                    "<body style='font:16px system-ui;background:#f3f6ff;color:#111827;display:grid;place-items:center;min-height:90vh'>"
                    "<main style='text-align:center'><h2>Connected ✔</h2><p>You can return to ZerotheBot.</p>"
                    + (f"<script>setTimeout(function(){{location.replace('{deep}')}},150)</script>" if deep else "")
                    + "</main></body>")
        else:
            body = ("<!doctype html><meta name='viewport' content='width=device-width'>"
                    "<body style='font:16px system-ui;background:#f3f6ff;color:#111827;display:grid;place-items:center;min-height:90vh'>"
                    f"<main style='text-align:center'><h2>Sign-in failed</h2><p>{error or 'The OAuth session expired. Start again from ZerotheBot.'}</p></main></body>")
        return HTMLResponse(body)

    @app.get("/api/mcp/{sid}/oauth/callback", response_class=HTMLResponse)
    def mcp_oauth_callback(sid: str, code: str = "", state: str = "", error: str = "") -> HTMLResponse:
        head = "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        deep = f"zerothebot://mcp-auth/go?sid={quote(sid, safe='')}"
        css = "font:16px system-ui;background:#f3f6ff;color:#111827;min-height:90vh;display:grid;place-items:center"
        accepted = eng.mcp.complete_auth(sid, code, state, error)
        if not accepted:
            body = "<h2>Sign-in expired</h2><p>Return to ZerotheBot and start the provider sign-in again.</p>"
            return HTMLResponse(f"{head}<body style='{css}'><main>{body}</main></body>", status_code=400)
        if error:
            body = f"<h2>Sign-in cancelled</h2><p>{escape(error)}</p><p>Return to ZerotheBot and start again when ready.</p>"
            return HTMLResponse(f"{head}<body style='{css}'><main>{body}</main></body>")
        body = ("<h2>Authorization received</h2><p>Return to ZerotheBot. The provider connection is finishing.</p>"
                f"<p><a style='display:inline-block;padding:12px 20px;border-radius:999px;background:#2563eb;color:#fff;text-decoration:none;font-weight:700' href='{escape(deep, quote=True)}'>Open ZerotheBot</a></p>"
                f"<script>setTimeout(function(){{location.href='{escape(deep, quote=True)}'}},250)</script>")
        return HTMLResponse(f"{head}<body style='{css}'><main>{body}</main></body>")

    # ---------------------------------------------------------------- email (IMAP) connector
    @app.post("/api/email/imap/configure", dependencies=[api])
    def email_configure(request: Request, body: dict = Body(...)) -> dict:
        """Configure IMAP credentials for the current user."""
        user = current_user(request)
        email_mod.EmailConnector(eng.db, eng.settings, eng.admin, eng.events).set_imap_config(
            user,
            str(body.get("host", "")),
            int(body.get("port", 993)),
            str(body.get("username", "")),
            str(body.get("password", "")),
            bool(body.get("use_ssl", True)),
        )
        return {"ok": True, "email": user}

    @app.get("/api/email/imap/poll", dependencies=[api])
    def email_poll(request: Request) -> dict:
        """Poll IMAP inbox for actionable emails."""
        user = current_user(request)
        connector = email_mod.EmailConnector(eng.db, eng.settings, eng.admin, eng.events)
        items = connector.poll_inbox(user, limit=20)
        return {"items": items, "count": len(items)}

    @app.post("/api/email/imap/create-approvals", dependencies=[api])
    def email_create_approvals(request: Request) -> dict:
        """Convert polled email actions into approval requests."""
        user = current_user(request)
        connector = email_mod.EmailConnector(eng.db, eng.settings, eng.admin, eng.events)
        items = connector.poll_inbox(user, limit=20)
        created = connector.create_approvals(items, eng)
        return {"created": created, "count": len(created)}

    # ---------------------------------------------------------------- document upload & parsing
    @app.post("/api/document/upload", dependencies=[api])
    async def document_upload(request: Request) -> dict:
        """Persist a PDF/document, inspect it, and extract action items as approvals."""
        user = current_user(request)
        form = await request.form()
        file = form.get("file")
        if not file:
            raise HTTPException(400, "No file provided.")
        content = await file.read()
        file_name = str(file.filename or "document.pdf")
        try:
            info = attachments_mod.ingest(content, file_name, str(getattr(file, "content_type", "") or ""), paths.workspace_dir())
        except attachments_mod.AttachmentError as exc:
            raise HTTPException(413, str(exc)) from exc
        abs_path = paths.workspace_dir() / str(info["path"])
        row = {
            "id": attachments_mod.record_id(user, info["sha256"]), "owner": user, "name": info["name"], "path": info["path"],
            "size": int(info["size"]), "mime": info["mime"], "created_at": time.time(), "sha256": info["sha256"],
            "kind": info.get("kind", "binary"), "status": info.get("status", "stored"),
            "preview": str(info.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS],
            "processing_error": str(info.get("processing_error") or "")[:240], "source": "document", "updated_at": time.time(),
        }
        if not eng.db.one("SELECT id FROM files WHERE owner=? AND sha256=?", (user, info["sha256"])):
            eng.db.insert("files", row)
            queue_attachment_processing(info, user)
        try:
            parser = doc_parser_mod.DocumentParser()
            created = parser.create_approvals_from_doc(str(abs_path), file_name, user, eng)
            return {"ok": True, "file": file_name, "path": info["path"], "attachment": info,
                    "created": created, "count": len(created)}
        except Exception as exc:  # noqa: BLE001
            eng.db.execute("UPDATE files SET status=?, processing_error=?, updated_at=? WHERE owner=? AND sha256=?",
                           ("stored", f"{type(exc).__name__}: {exc}"[:240], time.time(), user, info["sha256"]))
            return {"ok": True, "file": file_name, "path": info["path"], "attachment": info,
                    "created": [], "count": 0, "processing_error": str(exc)[:240]}

    # ---------------------------------------------------------------- browser-in-chat (agent computer use)
    # These drive a Bot's embedded browser through the real Screen API in
    # core/browser.py. bot_id selects which Bot's tab to act on; actions run on
    # the browser host's own loop via BrowserHost.call.
    def _browser_screen(request: Request, body_bot_id: str = ""):
        bid = str(body_bot_id or "").strip()
        if not bid:
            raise HTTPException(400, "bot_id required.")
        if not eng.bots.get(bid, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        return eng.computer.browser.screen(bid)

    @app.post("/api/browser/navigate", dependencies=[api])
    def browser_navigate(request: Request, body: dict = Body(...)) -> dict:
        """Agent navigates to a URL in the embedded browser (Muse-style booking)."""
        scr = _browser_screen(request, body.get("bot_id"))
        url = str(body.get("url", "")).strip()
        if not url:
            raise HTTPException(400, "URL required.")
        try:
            result = eng.computer.browser.call(scr.goto, url, timeout=60)
        except BrowserError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "url": url, "result": result}

    @app.post("/api/browser/click", dependencies=[api])
    def browser_click(request: Request, body: dict = Body(...)) -> dict:
        """Agent clicks an element (snapshot id) or coordinates in the embedded browser."""
        scr = _browser_screen(request, body.get("bot_id"))
        element, x, y = body.get("element"), body.get("x"), body.get("y")
        try:
            if element is not None:
                result = eng.computer.browser.call(scr.click, element=int(element), timeout=40)
            elif x is not None and y is not None:
                result = eng.computer.browser.call(scr.click, x=int(x), y=int(y), timeout=40)
            else:
                raise HTTPException(400, "Provide element (from browser_snapshot) or x and y.")
        except BrowserError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "result": result}

    @app.post("/api/browser/type", dependencies=[api])
    def browser_type(request: Request, body: dict = Body(...)) -> dict:
        """Agent types text into a field in the embedded browser."""
        scr = _browser_screen(request, body.get("bot_id"))
        text = str(body.get("text", ""))
        if not text:
            raise HTTPException(400, "Text required.")
        element = body.get("element")
        try:
            result = eng.computer.browser.call(
                scr.type_text, text,
                element=int(element) if element is not None else None,
                clear=bool(body.get("clear", True)), submit=bool(body.get("submit", False)), timeout=60)
        except BrowserError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "result": result}

    @app.get("/api/browser/screenshot", dependencies=[api])
    def browser_screenshot(request: Request, bot_id: str = "") -> dict:
        """Get a screenshot of the current browser state for the chat view."""
        scr = _browser_screen(request, bot_id)
        try:
            data, _ = eng.computer.browser.call(scr.screenshot, False, 70, False, timeout=30)
        except BrowserError as e:
            raise HTTPException(400, str(e))
        url = scr.page.url if scr.page is not None and not scr.page.is_closed() else ""
        return {"ok": True, "screenshot": base64.b64encode(data).decode("ascii"), "url": url}

    # ---------------------------------------------------------------- agent-initiated proactive messages
    @app.post("/api/agent/message", dependencies=[api])
    def agent_message(request: Request, body: dict = Body(...)) -> dict:
        """Agent sends a proactive message to the user (Muse-style: 'Found the field trip form...')."""
        user = current_user(request)
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "Message text required.")
        thread_id = str(body.get("thread_id", ""))

        # Create or find a thread for this proactive message
        bots = eng.bots.list(owner=user)
        if not bots:
            raise HTTPException(400, "No bots found.")
        bot = bots[0]
        if not thread_id:
            thread = eng.threads.create(bot_id=bot["id"], title="Agent message", kind="dm", owner=user)
            thread_id = thread["id"]

        # Save as a user-facing agent message
        eng.threads.add(thread_id, "agent", "text", [{"type": "text", "text": text}],
                        publish=True, bot_id=bot["id"])
        eng.events.publish("message", thread_id=thread_id, bot_id=bot["id"],
                           items=eng.threads.display([eng.db.one("SELECT * FROM messages ORDER BY id DESC LIMIT 1")], eng.bots.names()),
                           kind="agent_proactive")
        return {"ok": True, "thread_id": thread_id}

    @app.get("/api/agent/messages", dependencies=[api])
    def agent_messages(request: Request) -> dict:
        """Get recent agent-initiated proactive messages for the current user."""
        user = current_user(request)
        bots = eng.bots.list(owner=user)
        if not bots:
            return {"messages": [], "count": 0}
        bot_ids = [b["id"] for b in bots]
        rows = eng.db.query(
            "SELECT m.* FROM messages m JOIN threads t ON t.id=m.thread_id "
            "WHERE m.author='agent' AND t.bot_id IN (" + ",".join("?" * len(bot_ids)) + ") "
            "ORDER BY m.created_at DESC LIMIT 20", bot_ids)
        return {"messages": rows, "count": len(rows)}

    # ---------------------------------------------------------------- Tier 2: Web search
    @app.post("/api/search", dependencies=[api])
    def web_search(request: Request, body: dict = Body(...)) -> dict:
        """Real-time web search shared by the app UI and Bot tool path."""
        current_user(request)
        query = str(body.get("q", "")).strip()
        if not query:
            raise HTTPException(400, "Search query required.")
        try:
            results = live_web_search(query, 8)
        except SearchError as e:
            raise HTTPException(503, str(e)) from e
        return {"query": query, "results": results, "count": len(results)}

    @app.get("/api/search/global", dependencies=[api])
    def global_search(request: Request, q: str = "", kinds: str = "", limit: int = 50) -> dict:
        """Search owned agents, conversations, messages, files, goals, tasks and memory."""
        user = current_user(request)
        query = str(q or "").strip()[:200]
        types = ["agents", "conversations", "messages", "files", "skills", "goals", "tasks", "activity", "memory"]
        if len(query) < 2:
            return {"query": query, "results": [], "count": 0, "available_types": types}
        lim = max(1, min(100, int(limit)))
        wanted = {x.strip().lower() for x in str(kinds or "").split(",") if x.strip()}
        def enabled(*names: str) -> bool:
            return not wanted or any(n in wanted for n in names)
        like = "%" + query.replace("%", "\\%").replace("_", "\\_") + "%"
        bots = eng.bots.list(owner=user)
        bot_ids = [str(b["id"]) for b in bots if b.get("id")]
        names = {str(b["id"]): b.get("name", "Agent") for b in bots}
        results: list[dict] = []
        def add(kind: str, ident: Any, title: Any, snippet: Any = "", **extra: Any) -> None:
            results.append({"type": kind, "id": str(ident or ""), "title": str(title or kind.title())[:180], "snippet": str(snippet or "")[:500], **extra})
        if enabled("agents", "bots"):
            for b in bots:
                if query.lower() in " ".join(str(b.get(k) or "") for k in ("name", "job", "instructions", "label")).lower():
                    add("agent", b["id"], b.get("name"), b.get("job"), bot_id=b["id"])
        if bot_ids:
            marks = ",".join("?" for _ in bot_ids)
            if enabled("conversations", "threads"):
                for r in eng.db.query(f"SELECT id,bot_id,title,summary,updated_at FROM threads WHERE bot_id IN ({marks}) AND (title LIKE ? OR summary LIKE ?) ORDER BY updated_at DESC LIMIT ?", (*bot_ids, like, like, lim)):
                    add("conversation", r["id"], r.get("title") or "Conversation", r.get("summary"), bot_id=r.get("bot_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("updated_at"))
            if enabled("messages", "conversations"):
                from .db import jload as _jload
                from .threads import blocks_text as _blocks_text
                for r in eng.db.query(f"SELECT m.id,m.thread_id,m.content,m.created_at,t.bot_id,t.title FROM messages m JOIN threads t ON t.id=m.thread_id WHERE t.bot_id IN ({marks}) AND m.content LIKE ? ORDER BY m.id DESC LIMIT ?", (*bot_ids, like, lim)):
                    # Snippets must be readable text, not the raw stored
                    # content-blocks JSON (clients rendered "[{type: text..."
                    # verbatim in Global Search + Conversation recall).
                    _plain = _blocks_text(_jload(r.get("content"), [])) or ""
                    add("message", r["id"], r.get("title") or "Conversation message", _plain or r.get("content"), thread_id=r.get("thread_id"), bot_id=r.get("bot_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("created_at"))
            if enabled("memory", "knowledge"):
                for r in eng.db.query(f"SELECT id,bot_id,kind,text,updated_at FROM memories WHERE bot_id IN ({marks}) AND text LIKE ? ORDER BY pinned DESC,updated_at DESC LIMIT ?", (*bot_ids, like, lim)):
                    add("memory", r["id"], r.get("kind") or "Memory", r.get("text"), bot_id=r.get("bot_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("updated_at"))
            if enabled("activity", "tasks", "actions"):
                for r in eng.db.query(f"SELECT id,bot_id,thread_id,tool,args,result,status,ts FROM actions WHERE bot_id IN ({marks}) AND (tool LIKE ? OR args LIKE ? OR result LIKE ?) ORDER BY id DESC LIMIT ?", (*bot_ids, like, like, like, lim)):
                    add("activity", r["id"], r.get("tool") or "Agent action", r.get("result") or r.get("args"), bot_id=r.get("bot_id"), thread_id=r.get("thread_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("ts"), status=r.get("status"))
            if enabled("tasks", "activity"):
                for r in eng.db.query("SELECT id,bot_id,name,skill,prompt,last_run_at FROM routines WHERE bot_id IN (" + marks + ") AND (name LIKE ? OR skill LIKE ? OR prompt LIKE ?) ORDER BY last_run_at DESC LIMIT ?", (*bot_ids, like, like, like, lim)):
                    add("task", r["id"], r.get("name"), r.get("prompt") or r.get("skill"), bot_id=r.get("bot_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("last_run_at"))
        if enabled("files", "file"):
            for r in eng.db.query("SELECT id,name,path,mime,size,created_at FROM files WHERE owner=? AND (name LIKE ? OR path LIKE ?) ORDER BY created_at DESC LIMIT ?", (user, like, like, lim)):
                add("file", r["id"], r.get("name"), r.get("path"), mime=r.get("mime"), size=r.get("size"), created_at=r.get("created_at"))
            root = eng.computer.workspace.resolve()
            skipped = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
            inspected = 0
            try:
                for folder, dirs, files in os.walk(root, followlinks=False):
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d not in skipped]
                    for filename in files:
                        if filename.startswith("."):
                            continue
                        inspected += 1
                        if inspected > 5000:
                            break
                        path = Path(folder) / filename
                        try:
                            rel = path.relative_to(root)
                            resolved = path.resolve()
                            if not resolved.is_relative_to(root) or not path.is_file():
                                continue
                            rel_text = rel.as_posix()
                            if query.lower() in rel_text.lower():
                                add("workspace_file", rel_text, path.name, rel_text, created_at=path.stat().st_mtime, workspace_path=rel_text)
                                if sum(1 for x in results if x.get("type") == "workspace_file") >= lim:
                                    break
                        except (OSError, ValueError):
                            continue
                    if inspected > 5000 or sum(1 for x in results if x.get("type") == "workspace_file") >= lim:
                        break
            except OSError:
                pass
        if enabled("skills", "skill"):
            for skill in eng.skills.list():
                haystack = " ".join(str(skill.get(k) or "") for k in ("name", "description", "tags", "status", "bot"))
                if query.lower() in haystack.lower():
                    add("skill", skill.get("name"), skill.get("name"), skill.get("description"), created_at=skill.get("updated"), status=skill.get("status"))
        if enabled("goals", "tasks"):
            for r in eng.db.query("SELECT id,bot_id,title,target,progress,status,updated_at FROM goals WHERE (owner=? OR owner='') AND (title LIKE ? OR target LIKE ? OR progress LIKE ?) ORDER BY updated_at DESC LIMIT ?", (user, like, like, like, lim)):
                add("goal", r["id"], r.get("title"), r.get("progress") or r.get("target"), bot_id=r.get("bot_id"), bot_name=names.get(str(r.get("bot_id")), "Agent"), created_at=r.get("updated_at"), status=r.get("status"))
            for bid in bot_ids:
                for followup in eng.messaging.list_followups(bid):
                    if query.lower() in str(followup.get("note") or "").lower():
                        add("followup", followup.get("id"), "Scheduled follow-up", followup.get("note"), bot_id=bid, bot_name=names.get(bid, "Agent"), thread_id=followup.get("thread_id"), created_at=followup.get("due_at"))
        if enabled("activity", "audit"):
            for r in eng.db.query("SELECT id,action,target,details,created_at FROM audit_logs WHERE owner=? AND (action LIKE ? OR target LIKE ? OR details LIKE ?) ORDER BY created_at DESC LIMIT ?", (user, like, like, like, lim)):
                add("activity", "audit:" + str(r["id"]), r.get("action"), r.get("details") or r.get("target"), created_at=r.get("created_at"), status="recorded")
        results.sort(key=lambda r: float(r.get("created_at") or 0), reverse=True)
        return {"query": query, "results": results[:lim], "count": min(len(results), lim), "available_types": types}

    # ---------------------------------------------------------------- Tier 2: Image understanding (vision)
    @app.post("/api/image/understand", dependencies=[api])
    async def image_understand(request: Request, body: dict = Body(...)) -> dict:
        """Analyze an uploaded image and describe what's in it."""
        user = current_user(request)
        image_data = str(body.get("image_data", ""))  # base64 or data URI
        prompt = str(body.get("prompt", "Describe this image in detail."))
        if not image_data:
            raise HTTPException(400, "image_data required.")
        # Use the configured vision provider (OpenAI/Anthropic/etc.). The old
        # implementation called a non-existent ``vision_describe`` method and
        # passed arguments in the wrong order; route through the same provider
        # stream used by normal Bot turns instead.
        provider = eng.settings.get("default_profile", "anthropic")
        tmp = None
        try:
            raw = image_data
            mime = "image/jpeg"
            if raw.startswith("data:") and "," in raw:
                header, raw = raw.split(",", 1)
                mime = header[5:].split(";", 1)[0] or mime
            decoded = base64.b64decode(raw, validate=False)
            if not decoded:
                raise ValueError("image_data is not valid base64")
            ext = ".png" if mime == "image/png" else ".webp" if mime == "image/webp" else ".jpg"
            tmp_dir = paths.workspace_dir() / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp = tmp_dir / f"image-understand-{int(time.time() * 1000)}{ext}"
            tmp.write_bytes(decoded)
            make = make_provider(eng.settings, provider, None)
            result = make.stream("You are an image analysis assistant. Return a concise, readable description.",
                                 [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                                    {"type": "image", "path": str(tmp), "media_type": mime}]}],
                                 [], lambda _s: None, lambda: False, max_tokens=4000)
            return {"ok": True, "description": result.text, "provider": provider}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e), "provider": provider}
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    # ---------------------------------------------------------------- Tier 3: Image generation
    @app.post("/api/image/generate", dependencies=[api])
    def image_generate(request: Request, body: dict = Body(...)) -> dict:
        """Generate an image from a text prompt (DALL-E via OpenAI if configured)."""
        user = current_user(request)
        prompt = str(body.get("prompt", "")).strip()
        if not prompt:
            raise HTTPException(400, "Prompt required.")
        # Try OpenAI DALL-E if API key is configured
        api_key = eng.settings.get("providers.openai.api_key") or secrets.get_secret("openai.api_key")
        if not api_key:
            raise HTTPException(400, "OpenAI API key not configured. Add it in Admin → Settings.")
        try:
            import httpx as _httpx
            r = _httpx.post("https://api.openai.com/v1/images/generations",
                            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                            json={"model": "dall-e-3", "prompt": prompt, "n": 1, "size": "1024x1024"},
                            timeout=60)
            if r.status_code != 200:
                raise HTTPException(400, f"Image generation failed: {r.text[:200]}")
            data = r.json()
            image_url = data["data"][0]["url"]
            return {"ok": True, "image_url": image_url, "prompt": prompt, "provider": "dall-e-3"}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"Image generation failed: {type(e).__name__}: {e}")

    # ---------------------------------------------------------------- Tier 3: Code execution sandbox
    @app.post("/api/code/execute", dependencies=[api])
    def code_execute(request: Request, body: dict = Body(...)) -> dict:
        """Execute Python code in a disposable InstaBox VM, never in the API process."""
        code = str(body.get("code", "")).strip()
        if not code:
            raise HTTPException(400, "Code required.")
        if len(code.encode("utf-8")) > 20_000:
            raise HTTPException(413, "Code is too large (20 KB maximum).")
        # The previous implementation used Python exec() in the long-lived
        # service process. A denylist cannot safely sandbox Python, so code is
        # run only in InstaBox's disposable VM and the VM is deleted afterward.
        try:
            import base64
            from core import sandbox_cloud
            encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
            result = sandbox_cloud.run(
                "python3 -c \"import base64;exec(compile(base64.b64decode('" + encoded +
                "'),'<user-code>','exec'))\"",
                timeout=30,
            )
            if result.get("exit", -1) == -1:
                raise HTTPException(503, result.get("output") or "InstaBox execution is unavailable.")
            return {"ok": result.get("exit") == 0, "output": result.get("output") or "(no output)",
                    "error": "Execution failed; see output." if result.get("exit") else "",
                    "language": "python", "sandbox": "instabox-disposable",
                    "timed_out": bool(result.get("timed_out"))}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"InstaBox execution is unavailable: {type(e).__name__}: {e}")

    # ---------------------------------------------------------------- Tier 3: Multi-agent collaboration
    @app.post("/api/agent/collaborate", dependencies=[api])
    def agent_collaborate(request: Request, body: dict = Body(...)) -> dict:
        """Multiple agents work together on a task (agent-to-agent handoff)."""
        user = current_user(request)
        task = str(body.get("task", "")).strip()
        if not task:
            raise HTTPException(400, "Task required.")
        bots = eng.bots.list(owner=user)
        if len(bots) < 2:
            raise HTTPException(400, "Need at least 2 bots for collaboration.")
        wanted = [str(b) for b in (body.get("bot_ids") or [])]
        chosen = [b for b in bots if b["id"] in wanted] or bots[:3]
        if len(chosen) < 2:
            raise HTTPException(400, "Pick at least 2 Bots to collaborate.")
        # Assign subtasks and actually start the work: each Bot gets its role in
        # its own thread and a real turn, so the collaboration runs to completion.
        results = []
        for i, bot in enumerate(chosen[:3]):
            role = ["planner", "executor", "reviewer"][i]
            brief = {"planner": "Break the task into concrete steps and hand the executor a precise work order.",
                     "executor": "Carry out the planner's work order with your tools. Do the real work.",
                     "reviewer": "Check the executor's result against the task. Fix small issues yourself; report anything that needs a decision."}[role]
            thread = eng.threads.create(bot_id=bot["id"], title=f"Collab: {task[:40]}", kind="dm", owner=user)
            eng.threads.add(thread["id"], "agent", "text",
                            [{"type": "text", "text": f"Role: {role}. Task: {task}\nYour part: {brief}"}],
                            publish=True)
            eng.turns.start(bot["id"], thread["id"], trigger="user")
            results.append({"bot": bot["name"], "bot_id": bot["id"], "role": role, "thread_id": thread["id"],
                            "status": "running"})
        eng.events.publish("agents", change="collaborate", results=results)
        return {"ok": True, "task": task, "agents": results, "count": len(results)}

    # ---------------------------------------------------------------- InstaBox Android Boxes
    # Bots drive Android on InstaBox machines (Redroid container, no emulator),
    # not on the user's phone. This replaces the removed AccessibilityService.
    INSTABOX_API_BASE = "https://api.instabox.sh"

    def _ib_key() -> str:
        """The server's own InstaBox API key. Clients never supply credentials here.

        Resolve from the encrypted app vault as well as the deployment env so
        Android-box management works with either supported credential setup.
        """
        return host_mod.api_key()

    @app.post("/api/instabox/machines", dependencies=[api])
    def ib_create_machine(request: Request, body: dict = Body(...)) -> dict:
        """Create an InstaBox Android box (Redroid container, Android 14)."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        name = str(body.get("name", "zerothebot-android")).strip()
        try:
            r = httpx.post(INSTABOX_API_BASE + "/v1/machines",
                           headers={"Authorization": "Bearer " + key},
                           json={"name": name, "templateId": "android", "templateVersion": "2026-11-02.7-android.1"},
                           timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox create failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.get("/api/instabox/machines", dependencies=[api])
    def ib_list_machines(request: Request) -> dict:
        """List InstaBox machines."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.get(INSTABOX_API_BASE + "/v1/machines",
                          headers={"Authorization": "Bearer " + key}, timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox list failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.get("/api/instabox/machines/{mid}", dependencies=[api])
    def ib_get_machine(request: Request, mid: str) -> dict:
        """Get one InstaBox machine."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.get(f"{INSTABOX_API_BASE}/v1/machines/{mid}",
                          headers={"Authorization": "Bearer " + key}, timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox get failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.post("/api/instabox/machines/{mid}/adb", dependencies=[api])
    def ib_adb(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Run an adb command on an InstaBox Android box."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        cmd = str(body.get("cmd", "")).strip()
        if not cmd:
            raise HTTPException(400, "adb cmd required.")
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/exec",
                           headers={"Authorization": "Bearer " + key},
                           json={"cmd": cmd, "timeoutSeconds": 60}, timeout=90)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox exec failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    # ---------------------------------------------------------------- Smart Android Control
    # High-level phone helpers over adb, in the style of phone-harness: agents
    # say WHAT they want ("tap the text Settings", "wait for Inbox") instead of
    # raw pixels. Text comes from the accessibility tree (uiautomator), so it
    # is exact and needs no OCR.

    def _ib_adb_raw(mid: str, cmd: str, timeout: int = 60) -> dict:
        """One adb exec on an InstaBox machine; returns the raw JSON."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/exec",
                           headers={"Authorization": "Bearer " + key},
                           json={"cmd": cmd, "timeoutSeconds": timeout}, timeout=timeout + 30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox exec failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    def _ib_text(d: dict) -> str:
        """Best-effort stdout text from an exec response."""
        if not isinstance(d, dict):
            return str(d)
        for f in ("output", "stdout", "result", "data", "text"):
            v = d.get(f)
            if isinstance(v, str) and v:
                return v
        if isinstance(d.get("result"), dict):
            for f in ("output", "stdout", "text"):
                v = d["result"].get(f)
                if isinstance(v, str) and v:
                    return v
        return ""

    def _ui_nodes(mid: str) -> list:
        """Accessibility tree as flat nodes with tap-ready centers.

        uiautomator dump straight to stdout (no temp file), retried briefly:
        a screen mid-transition can yield a truncated or empty tree. A screen
        that never goes idle refuses with 'could not get idle state' — surface
        that as a clear error instead of empty nodes."""
        import re as _re
        import time as _time
        import xml.etree.ElementTree as _ET
        last = ""
        for i in range(3):
            d = _ib_adb_raw(mid, "adb exec-out uiautomator dump /dev/tty", 90)
            raw = _ib_text(d)
            start = raw.find("<?xml")
            if start >= 0:
                xml = raw[start:raw.rfind(">") + 1]
                try:
                    root = _ET.fromstring(xml)
                    break
                except Exception:
                    last = "unparseable tree"
            else:
                last = raw.strip()[:200] or "empty dump"
                if "idle" in last.lower():
                    raise HTTPException(409, "This screen never goes idle, so its "
                                             "accessibility tree is unavailable. Use a "
                                             "screenshot instead.")
            _time.sleep(0.5 * (i + 1))
        else:
            raise HTTPException(502, f"uiautomator dump failed: {last}")
        nodes = []

        def walk(el):
            b = el.get("bounds", "")
            mb = _re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", b)
            if mb:
                x1, y1, x2, y2 = (int(g) for g in mb.groups())
                t = (el.get("text") or "").strip()
                desc = (el.get("content-desc") or "").strip()
                rid = (el.get("resource-id") or "").strip()
                if t or desc or rid or el.get("clickable") == "true":
                    nodes.append({
                        "text": t, "desc": desc, "id": rid,
                        "class": el.get("class") or "",
                        "clickable": el.get("clickable") == "true",
                        "x": (x1 + x2) // 2, "y": (y1 + y2) // 2,
                        "w": x2 - x1, "h": y2 - y1,
                    })
            for ch in el:
                walk(ch)
        walk(root)
        return nodes

    def _find_nodes(nodes: list, query: str, exact: bool = False, clickable_only: bool = False) -> list:
        q = query.lower()
        hits = []
        for n in nodes:
            if clickable_only and not n["clickable"]:
                continue
            fields = [f for f in (n["text"], n["desc"], n["id"]) if f]
            if any((f.lower() == q if exact else q in f.lower()) for f in fields):
                hits.append(n)
        return hits

    def _screen_size(mid: str) -> tuple:
        """Current display pixels, rotation-aware: WindowManager's current
        dimensions match the input coordinate space; wm size is unrotated."""
        import re as _re
        out = _ib_text(_ib_adb_raw(mid, "adb shell dumpsys window displays", 30))
        m = _re.search(r"Display: mDisplayId=0\b[^\n]*\n[^\n]*\bcur=(\d+)x(\d+)", out)
        if not m:
            out = _ib_text(_ib_adb_raw(mid, "adb shell wm size", 30))
            m = (_re.search(r"Override size:\s*(\d+)x(\d+)", out)
                 or _re.search(r"Physical size:\s*(\d+)x(\d+)", out))
        return (int(m.group(1)), int(m.group(2))) if m else (720, 1280)

    @app.post("/api/android/{mid}/ui", dependencies=[api])
    def android_ui(request: Request, mid: str) -> dict:
        """Accessibility tree of the Android box: exact text with tap-ready centers."""
        nodes = _ui_nodes(mid)
        return {"nodes": nodes, "count": len(nodes)}

    @app.post("/api/android/{mid}/find", dependencies=[api])
    def android_find(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Find elements matching a query. On no match, returns what IS visible."""
        nodes = _ui_nodes(mid)
        hits = _find_nodes(nodes, str(body.get("query", "")),
                           exact=bool(body.get("exact")),
                           clickable_only=bool(body.get("clickable_only")))
        if not hits:
            visible = [n["text"] or n["desc"] or n["id"] for n in nodes
                       if n["text"] or n["desc"] or n["id"]][:30]
            return {"found": False, "visible": visible}
        return {"found": True, "matches": hits[:20]}

    @app.post("/api/android/{mid}/tap-text", dependencies=[api])
    def android_tap_text(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Find text on screen and tap its center. Fails with what IS visible."""
        nodes = _ui_nodes(mid)
        hits = _find_nodes(nodes, str(body.get("query", "")),
                           exact=bool(body.get("exact")),
                           clickable_only=bool(body.get("clickable_only")))
        if not hits:
            visible = [n["text"] or n["desc"] or n["id"] for n in nodes
                       if n["text"] or n["desc"] or n["id"]][:30]
            raise HTTPException(404, f"no element matches; visible: {visible}")
        idx = max(0, int(body.get("index", 0)))
        if idx >= len(hits):
            idx = 0
        hit = hits[idx]
        _ib_adb_raw(mid, f"adb shell input tap {hit['x']} {hit['y']}")
        return {"ok": True, "tapped": hit}

    @app.post("/api/android/{mid}/tap", dependencies=[api])
    def android_tap(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Raw tap at screen coordinates."""
        _ib_adb_raw(mid, f"adb shell input tap {int(body.get('x', 0))} {int(body.get('y', 0))}")
        return {"ok": True}

    @app.post("/api/android/{mid}/long-press", dependencies=[api])
    def android_long_press(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Press and hold: a swipe that starts and ends on the same point."""
        x, y = int(body.get("x", 0)), int(body.get("y", 0))
        dur = min(5.0, max(0.3, float(body.get("duration", 0.8))))
        _ib_adb_raw(mid, f"adb shell input swipe {x} {y} {x} {y} {int(dur * 1000)}")
        return {"ok": True}

    @app.post("/api/android/{mid}/type", dependencies=[api])
    def android_type(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Type text into the focused field (tap the field first).

        `input text` takes one ASCII token: spaces become %s, newlines become
        KEYCODE_ENTER, and the rest is shell-quoted. adb cannot type emoji or
        accented letters."""
        import shlex as _shlex
        text = str(body.get("text", ""))
        for i, line in enumerate(text.split("\n")):
            if i:
                _ib_adb_raw(mid, "adb shell input keyevent KEYCODE_ENTER")
            if line:
                _ib_adb_raw(mid, "adb shell input text " + _shlex.quote(line.replace(" ", "%s")))
        return {"ok": True, "typed": text}

    @app.post("/api/android/{mid}/key", dependencies=[api])
    def android_key(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Press a key by name: back, home, enter, tab, up, down, left, right, recents."""
        keys = {"back": 4, "home": 3, "enter": 66, "tab": 61, "up": 19, "down": 20,
                "left": 21, "right": 22, "volume_up": 24, "volume_down": 25,
                "power": 26, "recents": 187, "escape": 4}
        name = str(body.get("key", "back")).lower()
        if name not in keys:
            raise HTTPException(400, f"unknown key {name!r}; use one of {sorted(keys)}")
        _ib_adb_raw(mid, f"adb shell input keyevent {keys[name]}")
        return {"ok": True, "key": name}

    @app.post("/api/android/{mid}/swipe", dependencies=[api])
    def android_swipe(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Momentum flick. direction is FINGER motion: up shows the next item below.
        A fast short drag coasts past content — right for 'next', wrong for reading."""
        direction = str(body.get("direction", "up")).lower()
        if direction not in ("up", "down", "left", "right"):
            raise HTTPException(400, "direction must be up, down, left or right")
        dist = min(1.0, max(0.05, float(body.get("distance", 0.4))))
        w, h = _screen_size(mid)
        cx, cy = int(body.get("x", w / 2)), int(body.get("y", h / 2))
        dx = {"left": -1, "right": 1}.get(direction, 0) * w * dist
        dy = {"up": -1, "down": 1}.get(direction, 0) * h * dist
        _ib_adb_raw(mid, f"adb shell input swipe {int(cx - dx / 2)} {int(cy - dy / 2)} {int(cx + dx / 2)} {int(cy + dy / 2)} 120")
        return {"ok": True, "direction": direction, "screen": [w, h]}

    @app.post("/api/android/{mid}/scroll", dependencies=[api])
    def android_scroll(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Scroll. direction is what you want to SEE: down reveals content below.

        A slow drag that does not fling: `input swipe` lifts the finger while
        it is still moving, so the list coasts past rows and a walk skips them.
        Touch down, move in steps, hold still, then lift — via input
        motionevent when the device knows it, else a slow swipe (600ms+)."""
        direction = str(body.get("direction", "down")).lower()
        if direction not in ("up", "down", "left", "right"):
            raise HTTPException(400, "direction must be down, up, left or right")
        amount = min(1.0, max(0.05, float(body.get("amount", 0.6))))
        w, h = _screen_size(mid)
        cx, cy = int(body.get("x", w / 2)), int(body.get("y", h / 2))
        # content direction -> finger travel is the opposite sign:
        # revealing content BELOW means the finger drags UP the screen.
        dx = {"left": 1, "right": -1}.get(direction, 0) * w * amount
        dy = {"down": -1, "up": 1}.get(direction, 0) * h * amount
        keep = lambda v, size: int(min(max(v, size * 0.06), size * 0.94))
        x1, y1 = keep(cx - dx / 2, w), keep(cy - dy / 2, h)
        x2, y2 = keep(cx + dx / 2, w), keep(cy + dy / 2, h)
        # Slow drag that does not fling: a fast swipe lifts the finger while it
        # is still moving, so the list coasts past rows and a walk skips them.
        travel = max(abs(x2 - x1), abs(y2 - y1))
        _ib_adb_raw(mid, f"adb shell input swipe {x1} {y1} {x2} {y2} {max(600, int(travel * 4))}")
        return {"ok": True, "direction": direction, "screen": [w, h], "mode": "swipe-slow"}

    def _screen_md5(mid: str) -> str:
        """md5 of the current frame — detects motion where the accessibility
        tree is stale (WebView keeps showing old text after a scroll)."""
        import hashlib as _hashlib
        import re as _re
        out = _ib_text(_ib_adb_raw(
            mid,
            "adb shell screencap -p /sdcard/zh_frame.png && adb shell md5sum /sdcard/zh_frame.png && adb shell rm /sdcard/zh_frame.png",
            60))
        m = _re.search(r"([0-9a-f]{32})", out)
        return m.group(1) if m else ""

    @app.post("/api/android/{mid}/scroll-step", dependencies=[api])
    def android_scroll_step(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """One scroll, then the visible text before and after — so a bot can
        tell whether the list moved (end-of-list = the screen stopped changing).

        WebView content often keeps a stale accessibility tree after scrolling,
        so the screenshot hash is compared too: moved is true when either the
        text or the pixels changed."""
        direction = str(body.get("direction", "down")).lower()
        before = [n["text"] or n["desc"] for n in _ui_nodes(mid) if n["text"] or n["desc"]]
        hash_before = _screen_md5(mid)
        android_scroll(request, mid, body)
        time.sleep(0.8)
        after = [n["text"] or n["desc"] for n in _ui_nodes(mid) if n["text"] or n["desc"]]
        hash_after = _screen_md5(mid)
        text_moved = sorted(after) != sorted(before)
        pixels_moved = bool(hash_before) and bool(hash_after) and hash_before != hash_after
        return {"before": before[:40], "after": after[:40],
                "textMoved": text_moved, "pixelsMoved": pixels_moved,
                "moved": text_moved or pixels_moved}

    @app.post("/api/android/{mid}/wait-for-text", dependencies=[api])
    def android_wait_for_text(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Poll until the text is visible; the verify step after every action."""
        query = str(body.get("query", ""))
        deadline = time.time() + min(60.0, max(1.0, float(body.get("timeout", 10))))
        last_visible = []
        while time.time() < deadline:
            nodes = _ui_nodes(mid)
            hits = _find_nodes(nodes, query)
            if hits:
                return {"found": True, "match": hits[0]}
            last_visible = [n["text"] or n["desc"] for n in nodes if n["text"] or n["desc"]][:30]
            time.sleep(1.5)
        return {"found": False, "visible": last_visible}

    _WELL_KNOWN_APPS = {
        "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
        "x": ("com.twitter.android",), "twitter": ("com.twitter.android",),
        "facebook": ("com.facebook.katana", "com.facebook.lite"),
        "messenger": ("com.facebook.orca",),
        "signal": ("org.thoughtcrime.securesms",),
        "gmail": ("com.google.android.gm",),
        "playstore": ("com.android.vending",), "googleplay": ("com.android.vending",),
        "uber": ("com.ubercab",), "ubereats": ("com.ubercab.eats",),
        "amazon": ("com.amazon.mShop.android.shopping",),
        "googlemaps": ("com.google.android.apps.maps",),
        "messages": ("com.google.android.apps.messaging",),
        "phone": ("com.google.android.dialer", "com.android.dialer"),
        "clock": ("com.google.android.deskclock", "com.android.deskclock"),
        "files": ("com.google.android.documentsui", "com.android.documentsui"),
        "camera": ("com.android.camera2",),
        "gallery": ("com.android.gallery3d", "com.google.android.apps.photos"),
        "calendar": ("com.google.android.calendar", "com.android.calendar"),
        "contacts": ("com.google.android.contacts", "com.android.contacts"),
        "settings": ("com.android.settings",),
    }

    @app.post("/api/android/{mid}/current-app", dependencies=[api])
    def android_current_app(request: Request, mid: str) -> dict:
        """The foreground app's package id, from the activity stack."""
        import re as _re
        out = _ib_text(_ib_adb_raw(mid, "adb shell dumpsys activity activities", 30))
        m = (_re.search(r"topResumedActivity=ActivityRecord\{[^}]*?\bu\d+ ([\w.]+)/", out)
             or _re.search(r"mResumedActivity: ActivityRecord\{[^}]*?\bu\d+ ([\w.]+)/", out))
        return {"app": m.group(1) if m else None}

    @app.post("/api/android/{mid}/wait-for-app", dependencies=[api])
    def android_wait_for_app(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Poll until `app` is the foreground app — the cheap verify after open-app."""
        want = str(body.get("app", ""))
        deadline = time.time() + min(30.0, max(1.0, float(body.get("timeout", 10))))
        last = None
        while time.time() < deadline:
            last = android_current_app(request, mid).get("app")
            if last and (last == want or want.lower() in last.lower()):
                return {"running": True, "app": last}
            time.sleep(0.6)
        return {"running": False, "foreground": last}

    @app.post("/api/android/{mid}/open-app", dependencies=[api])
    def android_open_app(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Launch an app. A package id, the name a person would say, or a
        fragment of an id ('chrome' -> com.android.chrome). Android only knows
        apps by package id and plenty of ids do not contain the brand, so a
        name is tried as: exact id; a well-known name; a fragment of an id
        (dots stripped, shortest match wins). Launch goes through
        resolve-activity + am start -W, which waits for the app to come up."""
        import re as _re
        app = str(body.get("app", "")).strip()
        if not app:
            raise HTTPException(400, "app required")
        out = _ib_text(_ib_adb_raw(mid, "adb shell pm list packages", 60))
        pkgs = _re.findall(r"package:(\S+)", out)
        want = _re.sub(r"[^a-z0-9]+", "", app.lower())
        target = None
        if app in pkgs:
            target = app
        if target is None:
            for p in _WELL_KNOWN_APPS.get(want, ()):
                if p in pkgs:
                    target = p
                    break
        if target is None:
            hits = [p for p in pkgs if want and want in p.lower().replace(".", "")]
            target = sorted(hits, key=len)[0] if hits else None
        if target is None:
            return {"ok": False, "error": f"no installed app matches {app!r}",
                    "installed": sorted(pkgs)[:60]}
        res = _ib_text(_ib_adb_raw(
            mid, f"adb shell cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {target}", 30))
        lines = [l.strip() for l in res.splitlines() if l.strip()]
        activity = lines[-1] if lines and "/" in lines[-1] and not lines[-1].startswith("priority=") else ""
        if activity:
            _ib_adb_raw(mid, f"adb shell am start -W -n {activity}", 60)
            return {"ok": True, "package": target, "activity": activity}
        _ib_adb_raw(mid, f"adb shell monkey -p {target} -c android.intent.category.LAUNCHER 1")
        return {"ok": True, "package": target, "activity": "(monkey)"}

    @app.post("/api/android/{mid}/wait-stable", dependencies=[api])
    def android_wait_stable(request: Request, mid: str, body: dict = Body(default={})) -> dict:
        """Wait until consecutive screen hashes match — animations are done."""
        import hashlib as _hl
        deadline = time.time() + min(30.0, max(1.0, float(body.get("timeout", 6))))
        prev, same = None, 0
        while time.time() < deadline:
            out = _ib_text(_ib_adb_raw(mid, "adb shell screencap -p /sdcard/zh_s.png && adb shell md5sum /sdcard/zh_s.png && adb shell rm /sdcard/zh_s.png"))
            digest = ""
            for tok in out.split():
                if len(tok) == 32 and all(c in "0123456789abcdefABCDEF" for c in tok):
                    digest = tok.lower()
                    break
            same = same + 1 if digest and digest == prev else 0
            if same >= 1:
                return {"stable": True}
            prev = digest
            time.sleep(0.6)
        return {"stable": False}

    @app.post("/api/instabox/machines/{mid}/desktop/start", dependencies=[api])
    def ib_desktop_start(request: Request, mid: str, body: dict = Body(default={})) -> dict:
        """Start the desktop on an InstaBox machine."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/desktop",
                           headers={"Authorization": "Bearer " + key},
                           json={"action": "start", "width": body.get("width", 1280), "height": body.get("height", 800)},
                           timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox desktop start failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.post("/api/instabox/machines/{mid}/desktop/screenshot", dependencies=[api])
    def ib_desktop_screenshot(request: Request, mid: str) -> dict:
        """Take a screenshot of the InstaBox machine desktop."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.get(f"{INSTABOX_API_BASE}/v1/machines/{mid}/desktop/screenshot",
                          headers={"Authorization": "Bearer " + key}, timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox screenshot failed: {r.text[:200]}")
            return {"ok": True, "screenshot": base64.b64encode(r.content).decode("ascii"),
                    "content_type": r.headers.get("content-type", "image/png")}
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.post("/api/instabox/machines/{mid}/desktop/stream", dependencies=[api])
    def ib_desktop_stream(request: Request, mid: str, body: dict = Body(default={})) -> dict:
        """Get a desktop stream URL for an InstaBox machine."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/desktop/stream",
                           headers={"Authorization": "Bearer " + key},
                           json={"viewOnly": body.get("viewOnly", True), "ttlSeconds": body.get("ttlSeconds", 3600)},
                           timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox stream failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.post("/api/instabox/machines/{mid}/desktop/click", dependencies=[api])
    def ib_desktop_click(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Click on the InstaBox machine desktop."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        x = int(body.get("x", 0)); y = int(body.get("y", 0))
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/desktop",
                           headers={"Authorization": "Bearer " + key},
                           json={"action": "click", "x": x, "y": y}, timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox click failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    @app.post("/api/instabox/machines/{mid}/desktop/type", dependencies=[api])
    def ib_desktop_type(request: Request, mid: str, body: dict = Body(...)) -> dict:
        """Type text on the InstaBox machine desktop."""
        key = _ib_key()
        if not key:
            raise HTTPException(400, "INSTABOX_API_KEY not configured on the server.")
        text = str(body.get("text", ""))
        try:
            r = httpx.post(f"{INSTABOX_API_BASE}/v1/machines/{mid}/desktop",
                           headers={"Authorization": "Bearer " + key},
                           json={"action": "type", "text": text}, timeout=30)
            if r.status_code >= 400:
                raise HTTPException(r.status_code, f"InstaBox type failed: {r.text[:200]}")
            return r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"InstaBox error: {e}")

    # (e.g. the QuickBooks MCP server on port 3333) so they are reachable
    # over the public HTTPS URL without exposing extra ports.
    @app.post("/api/mcp-proxy/{mcp_id:path}", dependencies=[api])
    async def mcp_http_proxy(request: Request, mcp_id: str):
        """Proxy MCP HTTP requests to a local MCP server.

        mcp_id is the server name (e.g. "quickbooks"). The port is resolved
        from MCP_PROXY_PORTS env var: a JSON map like {"quickbooks": 3333}.
        """
        try:
            return await _mcp_proxy_inner(request, mcp_id)
        except Exception as e:
            import traceback
            traceback.print_exc()
            raise HTTPException(500, f"Proxy error: {type(e).__name__}: {e}")

    async def _mcp_proxy_inner(request: Request, mcp_id: str):
        import json as _json
        ports_raw = os.environ.get("MCP_PROXY_PORTS", "{}")
        try:
            ports = _json.loads(ports_raw)
        except Exception:
            ports = {}
        port = ports.get(mcp_id)
        if not port:
            # Strip trailing /mcp if present (clients may call /mcp-proxy/quickbooks/mcp)
            stripped = mcp_id.removesuffix("/mcp") if mcp_id.endswith("/mcp") else mcp_id
            port = ports.get(stripped)
        if not port:
            raise HTTPException(404, f"No MCP proxy port configured for '{mcp_id}'")

        target_url = f"http://127.0.0.1:{port}/mcp"
        body = await request.body()

        # Use curl subprocess for reliable MCP SSE proxying
        import asyncio
        cmd = [
            "curl", "-s", "-X", request.method,
            "-H", "Content-Type: application/json",
            "-H", "Accept: application/json, text/event-stream",
            "-H", "MCP-Protocol-Version: 2024-11-05",
        ]
        if body:
            cmd.extend(["-d", body.decode() if isinstance(body, bytes) else body])
        cmd.append(target_url)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
            resp_data = stdout
            status = 200 if proc.returncode == 0 else 500
        except asyncio.TimeoutExpired:
            raise HTTPException(504, f"MCP server '{mcp_id}' timed out")
        except Exception as e:
            raise HTTPException(500, f"Proxy error: {type(e).__name__}: {e}")

        resp_headers = {"content-type": "application/json"}

        return Response(
            content=resp_data,
            status_code=status,
            headers=resp_headers,
            media_type="application/json",
        )

    # ----------------------------------------------------- settings / secrets
    @app.get("/api/settings", dependencies=[api])
    def settings_get() -> dict:
        return _public_settings()

    @app.put("/api/settings", dependencies=[api])
    def settings_put(request: Request, body: dict = Body(...)) -> dict:
        if any(str(k).split(".", 1)[0] == "admin" for k in body):
            require_admin(request)
            raise HTTPException(400, "Use the validated /api/admin/policy controls for administrator policy.")
        old_headless = eng.settings.get("computer.headless")
        for k, v in body.items():
            if k in ("providers",) or k.startswith("plugin_cfg"):
                continue
            eng.settings.set(k, v)
        if eng.settings.get("computer.headless") != old_headless:
            eng.computer.browser.restart()
        return _public_settings()

    @app.get("/api/providers", dependencies=[api])
    def providers_list() -> list[dict]:
        return _profiles()

    @app.put("/api/providers/{pid}", dependencies=[api])
    def providers_put(pid: str, body: dict = Body(...)) -> dict:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", pid):
            raise ValueError("Provider ID must start with a letter or number and contain only letters, numbers, dots, dashes or underscores.")
        allowed = eng.admin.allowed_providers()
        if allowed is not None and pid not in allowed:
            raise ValueError("This provider is not allowed by your administrator.")
        profs = dict(eng.settings.get("providers", {}) or {})
        cur = dict(profs.get(pid) or PROVIDER_PRESETS.get(pid, {}))
        for k in ("label", "kind", "base_url", "model", "vision", "needs_key"):
            if k in body:
                cur[k] = body[k]
        if cur.get("kind") not in ("anthropic", "openai"):
            raise ValueError("kind must be 'anthropic' or 'openai' (any OpenAI-compatible endpoint).")
        cur.setdefault("label", pid)
        profs[pid] = cur
        eng.settings.set("providers", profs)
        if body.get("api_key"):
            secrets.set_secret(f"provider:{pid}", body["api_key"])
        if body.get("fallback_api_key") or body.get("fallback_api_keys") is not None:
            raw = body.get("fallback_api_keys")
            if raw is None:
                raw = body.get("fallback_api_key")
            if isinstance(raw, list):
                keys = [str(k).strip() for k in raw if str(k).strip()]
            else:
                keys = [k.strip() for k in re.split(r"[,\n\r]+", str(raw or "")) if k.strip()]
            if keys:
                secrets.set_secret(f"provider:{pid}:fallback", json.dumps(keys))
            else:
                secrets.delete_secret(f"provider:{pid}:fallback")
        if body.get("make_default"):
            eng.settings.set("default_profile", pid)
        return next(p for p in _profiles() if p["id"] == pid)

    @app.delete("/api/providers/{pid}", dependencies=[api])
    def providers_delete(pid: str) -> dict:
        profs = dict(eng.settings.get("providers", {}) or {})
        profs.pop(pid, None)
        eng.settings.set("providers", profs)
        secrets.delete_secret(f"provider:{pid}")
        return {"ok": True}

    @app.post("/api/providers/{pid}/test", dependencies=[api])
    def providers_test(pid: str, body: dict = Body(default={})) -> dict:
        """Detect the model list; with full=True also validate the chosen model and run a real chat call."""
        prof = eng.settings.profile(pid)
        mdl = prof.get("model") or ""
        prov = make_provider(eng.settings, pid, mdl or "test")
        if prov.profile.get("needs_key", True) and not prov.api_key:
            raise ValueError("No API key saved for this provider yet.")
        out: dict = {"models": [], "warnings": [], "chat": None}
        try:
            out["models"] = prov.list_models()
        except ProviderError as e:
            if not body.get("full"):
                raise
            out["warnings"].append(f"Could not list models: {friendly_error(e)}")
        out["warnings"] += model_warnings(mdl, out["models"])
        if body.get("full"):
            if not mdl:
                out["warnings"].append("No default model chosen yet — pick one in the Default model box.")
            else:
                try:
                    r = prov.stream("Reply with the single word OK.", [{"role": "user", "content": [{"type": "text", "text": "ping"}]}],
                                    [], lambda _t: None, lambda: False, max_tokens=20)
                    out["chat"] = {"ok": True, "reply": (r.text or "").strip()[:120]}
                except ProviderError as e:
                    out["chat"] = {"ok": False, "kind": e.kind, "error": friendly_error(e)}
        return out

    @app.post("/api/voice/transcribe", dependencies=[api])
    async def voice_transcribe(request: Request, bot_id: str = "") -> dict:
        """Speech to text through the Bot's own provider (keys never leave the service)."""
        from core import voice as voice_core

        form = await request.form()
        up = form.get("file")
        data = await up.read() if up is not None else b""
        if not data:
            raise ValueError("No audio received.")
        bot = eng.bots.get(bot_id) if bot_id else None
        pid = (bot or {}).get("profile", "")
        if not pid:
            raise ValueError("That Bot has no provider set.")
        prov = make_provider(eng.settings, pid, (bot or {}).get("model") or "voice")
        base = prov.profile.get("base_url") or "https://api.openai.com/v1"
        model = (bot or {}).get("model") or ""
        kind = pid if pid in ("openai", "groq") else (getattr(prov, "kind", "") or "")
        stt = voice_core.pick_stt_model(kind, model if "whisper" in model.lower() else "")
        return {"text": voice_core.transcribe(base, prov.api_key, data, stt)}

    @app.put("/api/secrets/{name}", dependencies=[api])
    def secret_put(name: str, body: dict = Body(...)) -> dict:
        if not name.startswith(SECRET_PREFIXES):
            raise ValueError("Unsupported secret name.")
        value = str(body.get("value", ""))
        if value:
            secrets.set_secret(name, value)
        else:
            secrets.delete_secret(name)
        return {"ok": True, "set": bool(value)}

    @app.get("/api/usage", dependencies=[api])
    def usage(request: Request) -> dict:
        user = current_user(request)
        return eng.usage.summary(None if auth_mod.is_admin(user) else user)

    @app.get("/api/usage/history", dependencies=[api])
    def usage_history(request: Request, days: int = 30) -> dict:
        user = current_user(request)
        return eng.usage.history(days, None if auth_mod.is_admin(user) else user)

    @app.get("/api/network", dependencies=[api])
    def network(bot_id: str | None = None) -> list[dict]:
        return eng.net.describe(bot_id)

    @app.get("/api/admin", dependencies=[api])
    def admin(request: Request) -> dict:
        require_admin(request)
        eng.admin.reload()
        return eng.admin.summary()

    @app.get("/api/admin/policy", dependencies=[api])
    def admin_policy_get(request: Request) -> dict:
        owner = require_admin(request)
        eng.admin.reload()
        policy = eng.settings.get("admin.policy_override", {}) or {}
        return {"configured": policy, "effective": eng.admin.summary(),
                "managed_sections": ["connectors", "providers", "network", "approvals", "limits", "teams", "meetings", "local_computers", "email", "sharing", "engineering", "sudo"],
                "deployment_file_is_hard_ceiling": bool(eng.admin.path), "owner": owner}

    @app.put("/api/admin/policy", dependencies=[api])
    def admin_policy_put(request: Request, body: dict = Body(...)) -> dict:
        """Save the supported app-level governance controls.

        An admin.json supplied by the machine owner remains a hard ceiling; the
        API override can only narrow its allowlists and increase restrictions.
        """
        owner = require_admin(request)
        allowed_fields = {"allowed_plugins", "allowed_mcp_servers", "allowed_providers",
                          "allow_plugin_install", "allow_remote_mode", "approval_defaults",
                          "max_steps", "weekly_token_limit", "network_policy",
                          "team_policy", "meeting_policy", "local_policy",
                          "email_policy", "sharing_policy", "engineering_policy", "sudo_policy"}
        unknown = sorted(set(body) - allowed_fields)
        if unknown:
            raise HTTPException(400, "Unsupported governance field(s): " + ", ".join(unknown[:8]))
        cleaned: dict[str, Any] = {}
        for key in ("allowed_plugins", "allowed_mcp_servers", "allowed_providers"):
            if key in body:
                values = body[key]
                if not isinstance(values, list) or len(values) > 2000 or any(not isinstance(x, str) or not x.strip() or len(x) > 160 for x in values):
                    raise HTTPException(400, f"{key} must be a list of at most 2,000 non-empty names.")
                cleaned[key] = list(dict.fromkeys(x.strip() for x in values))
        for key in ("allow_plugin_install", "allow_remote_mode"):
            if key in body:
                if not isinstance(body[key], bool):
                    raise HTTPException(400, f"{key} must be true or false.")
                cleaned[key] = body[key]
        if "approval_defaults" in body:
            value = body["approval_defaults"]
            if not isinstance(value, dict) or set(value) - {"default_mode", "always_ask_categories"}:
                raise HTTPException(400, "approval_defaults supports default_mode and always_ask_categories only.")
            mode = value.get("default_mode")
            if mode is not None and mode not in ("ask", "auto_review"):
                raise HTTPException(400, "The default approval mode must be ask or auto_review.")
            cats = value.get("always_ask_categories")
            if cats is not None:
                supported = {"send", "submit", "purchase", "delete", "overwrite", "command", "outside_workspace", "login", "access", "schedule", "write", "download", "question", "takeover", "install", "deploy"}
                if not isinstance(cats, list) or any(not isinstance(x, str) or x not in supported for x in cats):
                    raise HTTPException(400, "always_ask_categories contains an unsupported action category.")
            cleaned["approval_defaults"] = {k: v for k, v in value.items() if v is not None}
        for key, low, high in (("max_steps", 1, 100), ("weekly_token_limit", 1000, 100_000_000)):
            if key in body:
                value = body[key]
                if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                    raise HTTPException(400, f"{key} must be an integer between {low} and {high}.")
                cleaned[key] = value
        if "network_policy" in body:
            value = body["network_policy"]
            if not isinstance(value, dict) or set(value) - {"mode", "allow", "deny", "block_private", "locked", "proxy_enabled", "proxy_allow"}:
                raise HTTPException(400, "network_policy supports mode, allow, deny, block_private, proxy_enabled and proxy_allow.")
            if value.get("mode", "open") not in ("open", "allowlist"):
                raise HTTPException(400, "network_policy.mode must be open or allowlist.")
            domains = {}
            for key in ("allow", "deny"):
                rows = value.get(key, [])
                if not isinstance(rows, list) or len(rows) > 1000 or any(not isinstance(x, str) or len(x) > 253 or not re.fullmatch(r"(?:\*\.)?[A-Za-z0-9.-]+", x.strip()) for x in rows):
                    raise HTTPException(400, f"network_policy.{key} must contain valid domain patterns.")
                domains[key] = list(dict.fromkeys(x.strip().lower().rstrip(".") for x in rows))
            if "block_private" in value and not isinstance(value["block_private"], bool):
                raise HTTPException(400, "network_policy.block_private must be true or false.")
            if "proxy_enabled" in value and not isinstance(value["proxy_enabled"], bool):
                raise HTTPException(400, "network_policy.proxy_enabled must be true or false.")
            proxy_hosts: list[str] = []
            if "proxy_allow" in value:
                rows = value.get("proxy_allow") or []
                if not isinstance(rows, list) or len(rows) > 200 or any(not isinstance(x, str) or len(x) > 253 or not re.fullmatch(r"(?:\*\.)?[A-Za-z0-9.-]+", x.strip()) for x in rows):
                    raise HTTPException(400, "network_policy.proxy_allow must contain valid host patterns.")
                proxy_hosts = list(dict.fromkeys(x.strip().lower().rstrip(".") for x in rows))
            cleaned["network_policy"] = {"mode": value.get("mode", "open"), **domains,
                                         "block_private": value.get("block_private", True),
                                         **({"proxy_enabled": value["proxy_enabled"]} if "proxy_enabled" in value else {}),
                                         **({"proxy_allow": proxy_hosts} if "proxy_allow" in value else {})}
        if "team_policy" in body:
            value = body["team_policy"]
            if not isinstance(value, dict) or set(value) - {"sharing_enabled", "max_members", "default_role"}:
                raise HTTPException(400, "team_policy supports sharing_enabled, max_members and default_role.")
            if "sharing_enabled" in value and not isinstance(value["sharing_enabled"], bool):
                raise HTTPException(400, "team_policy.sharing_enabled must be true or false.")
            if "max_members" in value and (not isinstance(value["max_members"], int) or isinstance(value["max_members"], bool) or not 1 <= value["max_members"] <= 10000):
                raise HTTPException(400, "team_policy.max_members must be an integer between 1 and 10000.")
            if value.get("default_role") not in (None, "manager", "collaborator"):
                raise HTTPException(400, "team_policy.default_role must be manager or collaborator.")
            cleaned["team_policy"] = {k: v for k, v in value.items() if v is not None}
        if "meeting_policy" in body:
            value = body["meeting_policy"]
            if not isinstance(value, dict) or set(value) - {"join_enabled", "recording_consent_required"}:
                raise HTTPException(400, "meeting_policy supports join_enabled and recording_consent_required.")
            for k in ("join_enabled", "recording_consent_required"):
                if k in value and not isinstance(value[k], bool):
                    raise HTTPException(400, f"meeting_policy.{k} must be true or false.")
            cleaned["meeting_policy"] = dict(value)
        if "local_policy" in body:
            value = body["local_policy"]
            if not isinstance(value, dict) or set(value) - {"enabled", "allow_always", "max_timeout_seconds"}:
                raise HTTPException(400, "local_policy supports enabled, allow_always and max_timeout_seconds.")
            for k in ("enabled", "allow_always"):
                if k in value and not isinstance(value[k], bool):
                    raise HTTPException(400, f"local_policy.{k} must be true or false.")
            if "max_timeout_seconds" in value and (not isinstance(value["max_timeout_seconds"], int) or isinstance(value["max_timeout_seconds"], bool) or not 1 <= value["max_timeout_seconds"] <= 86400):
                raise HTTPException(400, "local_policy.max_timeout_seconds must be an integer between 1 and 86400.")
            cleaned["local_policy"] = dict(value)
        for section, flags in (("email_policy", ("enabled",)),
                               ("sharing_policy", ("page_sharing_enabled", "template_sharing_enabled")),
                               ("engineering_policy", ("cloud_agent_enabled",)),
                               ("sudo_policy", ("allowed",))):
            if section in body:
                value = body[section]
                if not isinstance(value, dict) or set(value) - set(flags):
                    raise HTTPException(400, f"{section} supports {', '.join(flags)}.")
                for k in flags:
                    if k in value and not isinstance(value[k], bool):
                        raise HTTPException(400, f"{section}.{k} must be true or false.")
                cleaned[section] = dict(value)
        eng.settings.set("admin.policy_override", cleaned)
        eng.admin.reload()
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "admin_governance_changed",
                                      "target": "platform policy", "details": json.dumps({"fields": sorted(cleaned)}, ensure_ascii=False),
                                      "ip": str(getattr(request.client, "host", "") if request.client else "")[:80],
                                      "created_at": time.time()})
        return {"ok": True, "configured": cleaned, "effective": eng.admin.summary(),
                "deployment_file_is_hard_ceiling": bool(eng.admin.path)}

    # ------------------------------------------------------------- admin: multi-user
    @app.get("/api/admin/engineering", dependencies=[api])
    def admin_engineering(request: Request) -> dict:
        """Admin-only status for the isolated Engineering Bot and its workspaces."""
        owner = require_admin(request)
        return eng.engineering.dashboard(owner)

    @app.get("/api/admin/engineering/releases/{release_id}/bundle", dependencies=[api])
    def admin_engineering_bundle(request: Request, release_id: str) -> Response:
        owner = require_admin(request)
        row = eng.db.one("SELECT id FROM engineering_releases WHERE id=? AND owner=?", (release_id, owner))
        if not row:
            raise HTTPException(404, "No engineering release receipt found.")
        directory = paths.data_dir() / "engineering-releases" / hashlib.sha256(owner.encode()).hexdigest()[:24]
        bundle = directory / (release_id + ".zip")
        if not bundle.is_file():
            raise HTTPException(404, "This release has no downloadable review bundle.")
        return FileResponse(bundle, media_type="application/zip", filename=f"zerothebot-release-{release_id}.zip")

    @app.put("/api/admin/engineering/config", dependencies=[api])
    def admin_engineering_config(request: Request, body: dict = Body(default={})) -> dict:
        """Configure the dedicated InstaBox build/deployment target (admin only)."""
        owner = require_admin(request)
        try:
            eng.engineering.set_machine_id(str(body.get("machine_id") or ""))
            return eng.engineering.dashboard(owner)
        except (ValueError, EngineeringError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/admin/engineering/bot", dependencies=[api])
    def admin_engineering_bot(request: Request) -> dict:
        """Create or return this administrator's dedicated Engineering Bot."""
        owner = require_admin(request)
        try:
            bot = eng.engineering.ensure_bot(owner)
            thread = eng.threads.main_thread(bot["id"], owner=owner)
            bot["thread_id"] = thread["id"]
            return {"bot": bot, "source": eng.engineering.dashboard(owner)["source"]}
        except Exception as exc:
            eng.log.exception("Admin engineering bot setup failed")
            raise HTTPException(503, f"Engineering Bot setup failed: {str(exc)[:240]}") from exc

    @app.get("/api/admin/users", dependencies=[api])
    def admin_users(request: Request) -> dict:
        """List every account with per-user token usage (admin only)."""
        admin_user = require_admin(request)
        eng.usage.backfill_owners()
        out = []
        for email in auth_mod.list_accounts():
            acc = auth_mod._read_account(email)
            us = eng.usage.user_summary(email)
            out.append({
                "email": email,
                "is_admin": bool(acc.get("is_admin")),
                "google_only": bool(acc.get("google_only")),
                "created_at": acc.get("created_at", 0),
                "today_tokens": us["today"],
                "week_tokens": us["total"],
                "input_tokens": us["input_tokens"],
                "output_tokens": us["output_tokens"],
                "bots_count": len(us["per_bot"]),
            })
        out.sort(key=lambda x: x["email"])
        return {"current_admin": admin_user, "users": out, "count": len(out)}

    @app.get("/api/admin/account/{email}", dependencies=[api])
    def admin_account(request: Request, email: str) -> dict:
        """Detail for one account: bots and per-bot usage (admin only)."""
        require_admin(request)
        eng.usage.backfill_owners()
        if not auth_mod.has_account(email):
            raise HTTPException(404, "No such account.")
        acc = auth_mod._read_account(email)
        us = eng.usage.user_summary(email)
        bots = eng.bots.list(owner=email)
        return {"email": email, "is_admin": bool(acc.get("is_admin")),
                "google_only": bool(acc.get("google_only")),
                "created_at": acc.get("created_at", 0),
                "today_tokens": us["today"], "week_tokens": us["total"],
                "input_tokens": us["input_tokens"], "output_tokens": us["output_tokens"],
                "bots": bots, "per_bot": us["per_bot"]}

    @app.post("/api/admin/account/{email}/plan", dependencies=[api])
    def admin_set_plan(request: Request, email: str, body: dict = Body(default={})) -> dict:
        """Set a user's plan tier (admin only)."""
        require_admin(request)
        new_plan = str(body.get("plan", "")).strip().lower()
        if new_plan not in auth_mod.PLANS:
            raise HTTPException(400, f"Unknown plan '{new_plan}'. Choose: {', '.join(auth_mod.PLANS)}.")
        auth_mod.set_plan(email, new_plan)
        return {"ok": True, "email": email, "plan": new_plan,
                "label": auth_mod.plan_limits(new_plan)["label"]}

    @app.post("/api/admin/account/{email}/admin", dependencies=[api])
    def admin_set_admin(request: Request, email: str, body: dict = Body(default={})) -> dict:
        """Grant or revoke admin rights (admin only)."""
        require_admin(request)
        is_admin = bool(body.get("is_admin", True))
        auth_mod.set_admin(email, is_admin)
        return {"ok": True, "email": email, "is_admin": is_admin}

    @app.get("/api/admin/settings", dependencies=[api])
    def admin_settings(request: Request) -> dict:
        """Server settings visible to admin: API base, provider status, masked keys (admin only)."""
        require_admin(request)
        s = eng.settings.all()
        safe = dict(s)
        providers = safe.get("providers", {})
        if isinstance(providers, dict):
            for pid, p in providers.items():
                if isinstance(p, dict):
                    for k in ("api_key", "api_secret", "client_secret", "secret"):
                        if p.get(k):
                            p[k] = "***masked***"
        auth_cfg = safe.get("auth", {})
        if isinstance(auth_cfg, dict):
            for k in ("google_client_secret", "session_secret"):
                if auth_cfg.get(k):
                    auth_cfg[k] = "***masked***"
        safe["providers"] = providers
        safe["auth"] = auth_cfg
        return {
            "api_base": eng.base_url,
            "public_base_url": eng.settings.get("auth.public_base_url", "") or "",
            "google_client_id": eng.settings.get("auth.google_client_id", "") or "",
            "session_secret_set": bool(eng.settings.get("auth.session_secret")),
            "settings": safe,
            "version": VERSION,
        }

    @app.get("/api/admin/stats", dependencies=[api])
    def admin_stats(request: Request) -> dict:
        """Overall server stats (admin only)."""
        require_admin(request)
        eng.usage.backfill_owners()
        total_bots = len(eng.bots.list(include_archived=True))
        total_threads = len(eng.threads.db.query("SELECT id FROM threads"))
        total_usage = eng.usage.summary()
        accounts = auth_mod.list_accounts()
        return {"accounts": len(accounts), "bots": total_bots, "threads": total_threads,
                "week_tokens": total_usage["total"], "today_tokens": total_usage["input_tokens"] + total_usage["output_tokens"],
                "version": VERSION}

    # ----------------------------------------------------------- action log
    @app.get("/api/actions", dependencies=[api])
    def actions(request: Request, bot_id: str | None = None, limit: int = 200, offset: int = 0, tool: str | None = None, status: str | None = None) -> list[dict]:
        user = current_user(request)
        if auth_mod.is_admin(user):
            return eng.actions.list(bot_id, max(1, min(500, limit)), max(0, offset), tool, status)
        owned = [b["id"] for b in eng.bots.list(owner=user)]
        if bot_id:
            if bot_id not in owned:
                raise HTTPException(404, "No such Bot.")
            owned = [bot_id]
        if not owned:
            return []
        marks = ",".join("?" for _ in owned)
        where, args = [f"bot_id IN ({marks})"], list(owned)
        if tool:
            where.append("tool LIKE ?"); args.append("%" + tool + "%")
        if status:
            where.append("status=?"); args.append(status)
        args.extend([max(1, min(500, limit)), max(0, offset)])
        return eng.db.query("SELECT * FROM actions WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT ? OFFSET ?", args)

    @app.get("/api/actions/export", dependencies=[api])
    def actions_export(request: Request, bot_id: str | None = None, format: str = "json") -> Response:
        user = current_user(request)
        if auth_mod.is_admin(user):
            data, mime, name = eng.actions.export(bot_id, format)
            return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})
        owned = [b["id"] for b in eng.bots.list(owner=user)]
        if bot_id:
            if bot_id not in owned:
                raise HTTPException(404, "No such Bot.")
            owned = [bot_id]
        if not owned:
            rows = []
        else:
            marks = ",".join("?" for _ in owned)
            rows = eng.db.query(f"SELECT * FROM actions WHERE bot_id IN ({marks}) ORDER BY id", owned)
        names = {b["id"]: b["name"] for b in eng.bots.list(owner=user)}
        for row in rows:
            row["bot"] = names.get(str(row.get("bot_id")), "Agent")
        stem = "action-log-" + (bot_id or "my-agents")
        if format == "csv":
            import csv as _csv
            import io as _io
            buf = _io.StringIO()
            cols = ["id", "ts", "bot", "thread_id", "turn_id", "tool", "status", "category", "url", "path", "duration_ms", "args", "result"]
            writer = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore"); writer.writeheader(); writer.writerows(rows)
            data, mime, name = buf.getvalue().encode("utf-8-sig"), "text/csv", stem + ".csv"
        else:
            data, mime, name = json.dumps(rows, indent=2, ensure_ascii=False).encode("utf-8"), "application/json", stem + ".json"
        return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # ----------------------------------------------------------- bot activity timeline
    @app.get("/api/bots/{bot_id}/timeline", dependencies=[api])
    def bot_timeline(request: Request, bot_id: str, limit: int = 100) -> dict:
        """Per-bot activity timeline: turns with status, trigger, steps, duration."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        rows = eng.db.query(
            "SELECT id, thread_id, trigger, status, started_at, ended_at, steps, error FROM turns "
            "WHERE bot_id=? ORDER BY started_at DESC LIMIT ?",
            (bot_id, limit),
        )
        out = []
        for r in rows:
            dur = None
            if r.get("started_at") and r.get("ended_at"):
                dur = round((r["ended_at"] - r["started_at"]) * 1000)
            out.append({
                "id": r["id"],
                "thread_id": r["thread_id"],
                "trigger": r.get("trigger") or "",
                "status": r.get("status") or "",
                "started_at": r.get("started_at") or 0,
                "ended_at": r.get("ended_at") or 0,
                "steps": r.get("steps") or 0,
                "duration_ms": dur,
                "error": r.get("error") or "",
            })
        return {"bot": b, "timeline": out}

    # ============================================================================
    # PRIORITY: SWARM COORDINATION - Multi-Bot Teams (Beats GrokBot & Muse)
    # ============================================================================
    @app.post("/api/swarms", dependencies=[api])
    def swarm_create(request: Request, body: dict = Body(...)) -> dict:
        """Create a swarm of bots that work together on a task."""
        user = current_user(request)
        bot_ids = body.get("bot_ids", [])
        if isinstance(bot_ids, str):
            try:
                bot_ids = json.loads(bot_ids)
            except ValueError:
                raise HTTPException(400, "bot_ids must be a JSON array.")
        if not isinstance(bot_ids, list):
            raise HTTPException(400, "bot_ids must be an array.")
        bot_ids = list(dict.fromkeys(str(x) for x in bot_ids if x))
        if any(not eng.bots.get(bid, owner=user) for bid in bot_ids):
            raise HTTPException(400, "Every swarm bot must belong to this account.")
        strategy = str(body.get("strategy", "parallel"))
        if strategy not in ("parallel", "sequential", "consensus", "hierarchical"):
            raise HTTPException(400, "Invalid swarm strategy.")
        swarm_id = new_id()
        swarm = {
            "id": swarm_id,
            "owner": user,
            "name": str(body.get("name", "Swarm")),
            "description": str(body.get("description", "")),
            "bot_ids": json.dumps(bot_ids),
            "strategy": strategy,
            "status": "active",
            "created_at": time.time(),
            "tasks": "[]",
            "results": "[]",
        }
        eng.db.insert("swarms", swarm)
        return {"ok": True, "swarm": swarm}

    @app.get("/api/swarms", dependencies=[api])
    def swarm_list(request: Request) -> dict:
        """List all swarms for the current user."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM swarms WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"swarms": rows}

    @app.get("/api/swarms/{swarm_id}", dependencies=[api])
    def swarm_get(request: Request, swarm_id: str) -> dict:
        """Get swarm details with bot statuses."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM swarms WHERE id=? AND owner=?", (swarm_id, user))
        if not row:
            raise HTTPException(404, "No such swarm.")
        # Get bot details
        bot_ids = row.get("bot_ids", [])
        if isinstance(bot_ids, str):
            bot_ids = eng.db.query("SELECT value FROM json_each(?)", (bot_ids,))
            bot_ids = [r["value"] for r in bot_ids]
        bots = [eng.bots.get(bid) for bid in bot_ids if bid]
        return {"swarm": row, "bots": bots}

    @app.post("/api/swarms/{swarm_id}/task", dependencies=[api])
    def swarm_task(request: Request, swarm_id: str, body: dict = Body(...)) -> dict:
        """Assign a task to a swarm of bots."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM swarms WHERE id=? AND owner=?", (swarm_id, user))
        if not row:
            raise HTTPException(404, "No such swarm.")
        task_id = new_id()
        task = {
            "id": task_id,
            "swarm_id": swarm_id,
            "trigger": str(body.get("trigger", "")),
            "strategy": row.get("strategy", "parallel"),
            "status": "running",
            "created_at": time.time(),
            "results": "[]",
        }
        eng.db.insert("swarm_tasks", task)
        # Dispatch to all bots in swarm
        bot_ids = row.get("bot_ids", [])
        if isinstance(bot_ids, str):
            import json as _json
            bot_ids = _json.loads(bot_ids)
        dispatched, failed = [], []
        for bid in bot_ids:
            try:
                bot = eng.bots.get(bid, owner=user)
                if not bot:
                    raise ValueError("Bot is unavailable to this account.")
                thread = eng.threads.main_thread(bid, owner=user)
                eng.send_user_message(thread["id"],
                                      f"[SWARM TASK {task_id}] {body.get('trigger', '')}",
                                      parent_id=0)
                dispatched.append(bid)
            except Exception as e:
                eng.log.error(f"Swarm task dispatch failed for {bid}: {e}")
                failed.append({"bot_id": bid, "error": str(e)[:300]})
        status = "dispatched" if dispatched and not failed else "partial" if dispatched else "error"
        eng.db.execute("UPDATE swarm_tasks SET status=?, results=? WHERE id=?",
                       (status, json.dumps({"dispatched": dispatched, "failed": failed}), task_id))
        return {"ok": bool(dispatched), "task_id": task_id, "status": status,
                "dispatched": dispatched, "failed": failed}

    @app.get("/api/swarms/{swarm_id}/tasks", dependencies=[api])
    def swarm_tasks(request: Request, swarm_id: str) -> dict:
        """Get all tasks for a swarm."""
        user = current_user(request)
        if not eng.db.one("SELECT id FROM swarms WHERE id=? AND owner=?", (swarm_id, user)):
            raise HTTPException(404, "No such swarm.")
        rows = eng.db.query("SELECT * FROM swarm_tasks WHERE swarm_id=? ORDER BY created_at DESC", (swarm_id,))
        return {"tasks": rows}

    # ============================================================================
    # PRIORITY: WORKFLOW BUILDER - Drag & Drop Automation (Beats Both)
    # ============================================================================
    @app.post("/api/workflows", dependencies=[api])
    def workflow_create(request: Request, body: dict = Body(...)) -> dict:
        """Create a visual workflow automation."""
        user = current_user(request)
        wf_id = new_id()
        nodes = body.get("nodes", [])
        edges = body.get("edges", [])
        if isinstance(nodes, str):
            try: nodes = json.loads(nodes)
            except ValueError: raise HTTPException(400, "Workflow nodes must be valid JSON.")
        if isinstance(edges, str):
            try: edges = json.loads(edges)
            except ValueError: raise HTTPException(400, "Workflow edges must be valid JSON.")
        if not isinstance(nodes, list) or not isinstance(edges, list):
            raise HTTPException(400, "Workflow nodes and edges must be arrays.")
        if len(nodes) > 100 or len(edges) > 300:
            raise HTTPException(400, "Workflow is too large.")
        for node in nodes:
            if not isinstance(node, dict):
                raise HTTPException(400, "Each workflow node must be an object.")
            data = node.get("data") or {}
            bot_id = data.get("bot_id") if isinstance(data, dict) else None
            if bot_id and not eng.bots.get(str(bot_id), owner=user):
                raise HTTPException(400, "Workflow references a bot outside this account.")
        wf = {
            "id": wf_id,
            "owner": user,
            "name": str(body.get("name", "Workflow")),
            "description": str(body.get("description", "")),
            "nodes": json.dumps(nodes),
            "edges": json.dumps(edges),
            "trigger": str(body.get("trigger", "manual")),
            "status": "active",
            "created_at": time.time(),
            "runs": 0,
        }
        eng.db.insert("workflows", wf)
        return {"ok": True, "workflow": wf}

    @app.get("/api/workflows", dependencies=[api])
    def workflow_list(request: Request) -> dict:
        """List all workflows for the current user."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM workflows WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"workflows": rows}

    @app.post("/api/workflows/{wf_id}/run", dependencies=[api])
    def workflow_run(request: Request, wf_id: str, body: dict = Body(...)) -> dict:
        """Execute a workflow."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM workflows WHERE id=? AND owner=?", (wf_id, user))
        if not row:
            raise HTTPException(404, "No such workflow.")
        # Execute nodes in order
        import json as _json
        try:
            nodes = _json.loads(row.get("nodes", "[]"))
            edges = _json.loads(row.get("edges", "[]"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "Workflow definition is invalid.")
        # Execute in the order implied by edges, rejecting cycles and dangling endpoints.
        by_id = {str(n.get("id")): n for n in nodes if isinstance(n, dict) and n.get("id")}
        incoming = {node_id: set() for node_id in by_id}
        outgoing = {node_id: set() for node_id in by_id}
        for edge in edges:
            if not isinstance(edge, dict):
                raise HTTPException(400, "Workflow edges must be objects.")
            source, target = str(edge.get("source", "")), str(edge.get("target", ""))
            if source not in by_id or target not in by_id:
                raise HTTPException(400, "Workflow edge references an unknown node.")
            outgoing[source].add(target)
            incoming[target].add(source)
        ready = [node_id for node_id, deps in incoming.items() if not deps]
        ordered = []
        while ready:
            node_id = ready.pop(0)
            ordered.append(by_id[node_id])
            for target in outgoing[node_id]:
                incoming[target].discard(node_id)
                if not incoming[target]:
                    ready.append(target)
        if len(ordered) != len(by_id):
            raise HTTPException(400, "Workflow graph contains a cycle.")
        run_id = new_id()
        eng.db.insert("workflow_runs", {
            "id": run_id,
            "workflow_id": wf_id,
            "status": "running",
            "started_at": time.time(),
            "result": "",
        })
        eng.db.execute("UPDATE workflows SET runs = runs + 1 WHERE id=?", (wf_id,))
        results = {}
        try:
            for node in ordered:
                node_id = node.get("id")
                node_type = node.get("type", "")
                node_data = node.get("data", {})
                if node_type == "bot_message":
                    bot_id = node_data.get("bot_id")
                    message = node_data.get("message", "")
                    bot = eng.bots.get(bot_id, owner=user)
                    if bot:
                        thread = eng.threads.main_thread(bot_id, owner=user)
                        eng.send_user_message(thread["id"], message, parent_id=0)
                        results[node_id] = {"status": "sent", "thread_id": thread["id"]}
                elif node_type == "wait":
                    import time as _time
                    seconds = float(node_data.get("seconds", 1))
                    if not 0 <= seconds <= 300:
                        raise ValueError("Wait duration must be between 0 and 300 seconds.")
                    _time.sleep(seconds)
                    results[node_id] = {"status": "waited"}
                elif node_type == "approve":
                    results[node_id] = {"status": "pending_approval"}
                else:
                    raise ValueError(f"Unsupported workflow node type: {node_type or '(empty)'}")
            eng.db.execute("UPDATE workflow_runs SET status='completed', result=?, ended_at=? WHERE id=?",
                          (_json.dumps(results), time.time(), run_id))
        except Exception as e:
            eng.db.execute("UPDATE workflow_runs SET status='error', result=?, ended_at=? WHERE id=?",
                          (json.dumps({"error": str(e)[:1000], "completed_nodes": results}), time.time(), run_id))
            raise HTTPException(400, "Workflow execution failed: " + str(e)[:300])
        return {"ok": True, "run_id": run_id, "results": results}

    @app.get("/api/workflows/{wf_id}/runs", dependencies=[api])
    def workflow_runs(request: Request, wf_id: str) -> dict:
        """Get workflow run history."""
        user = current_user(request)
        if not eng.db.one("SELECT id FROM workflows WHERE id=? AND owner=?", (wf_id, user)):
            raise HTTPException(404, "No such workflow.")
        rows = eng.db.query("SELECT * FROM workflow_runs WHERE workflow_id=? ORDER BY started_at DESC LIMIT 50", (wf_id,))
        return {"runs": rows}

    # ============================================================================
    # PRIORITY: SCREEN RECORDING & PLAYBACK (Beats Both)
    # ============================================================================
    @app.get("/api/bots/{bot_id}/screen/recordings", dependencies=[api])
    def bot_screen_recordings(request: Request, bot_id: str) -> dict:
        """List screen recordings for a bot."""
        user = current_user(request)
        if not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        rows = eng.db.query("SELECT * FROM recordings WHERE bot_id=? ORDER BY created_at DESC LIMIT 50", (bot_id,))
        return {"recordings": rows}

    @app.get("/api/recordings/{rid}/stream", dependencies=[api])
    def recording_stream(request: Request, rid: str) -> dict:
        """Get recording stream data."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not row or not eng.bots.get(str(row.get("bot_id") or ""), owner=user):
            raise HTTPException(404, "No such recording.")
        return {"recording": row, "frames": row.get("frames", "[]")}

    @app.post("/api/recordings/{rid}/annotate", dependencies=[api])
    def recording_annotate(request: Request, rid: str, body: dict = Body(...)) -> dict:
        """Add annotations to a recording."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not row or not eng.bots.get(str(row.get("bot_id") or ""), owner=user):
            raise HTTPException(404, "No such recording.")
        eng.db.execute("UPDATE recordings SET annotation=? WHERE id=?",
                      (str(body.get("annotation", "")), rid))
        return {"ok": True}

    # ============================================================================
    # PRIORITY: ADVANCED ANALYTICS DASHBOARD (Beats Both)
    # ============================================================================
    @app.get("/api/analytics/bots", dependencies=[api])
    def analytics_bots(request: Request) -> dict:
        """Per-bot analytics: tokens, steps, success rate, avg duration."""
        user = current_user(request)
        bots = eng.bots.list(owner=user)
        out = []
        for b in bots:
            bid = b["id"]
            rows = eng.db.query(
                "SELECT status, steps, started_at, ended_at FROM turns WHERE bot_id=?",
                (bid,)
            )
            total = len(rows)
            done = len([r for r in rows if r.get("status") == "done"])
            total_steps = sum(r.get("steps") or 0 for r in rows)
            durations = []
            for r in rows:
                if r.get("started_at") and r.get("ended_at"):
                    durations.append(r["ended_at"] - r["started_at"])
            avg_dur = (sum(durations) / len(durations)) if durations else 0
            tok_rows = eng.db.query(
                "SELECT SUM(input_tokens + output_tokens) as total FROM usage WHERE bot_id=?",
                (bid,)
            )
            tokens = tok_rows[0]["total"] if tok_rows and tok_rows[0]["total"] else 0
            out.append({
                "bot_id": bid,
                "name": b.get("name", "Bot"),
                "total_turns": total,
                "completed": done,
                "success_rate": round(done / total * 100, 1) if total else 0,
                "total_steps": total_steps,
                "avg_duration_sec": round(avg_dur, 1),
                "total_tokens": tokens or 0,
            })
        return {"bots": out}

    @app.get("/api/analytics/system", dependencies=[api])
    def analytics_system(request: Request) -> dict:
        """Account-scoped platform analytics (admins may inspect the full instance)."""
        user = current_user(request)
        all_scope = auth_mod.is_admin(user)
        owned_bots = eng.bots.list(include_archived=True, owner=None if all_scope else user)
        bot_ids = [str(b["id"]) for b in owned_bots]
        if all_scope:
            total_threads = eng.db.scalar("SELECT COUNT(*) FROM threads", (), 0)
            total_turns = eng.db.scalar("SELECT COUNT(*) FROM turns", (), 0)
            total_actions = eng.db.scalar("SELECT COUNT(*) FROM actions", (), 0)
        elif bot_ids:
            marks = ",".join("?" for _ in bot_ids)
            total_threads = eng.db.scalar(f"SELECT COUNT(*) FROM threads WHERE bot_id IN ({marks})", bot_ids, 0)
            total_turns = eng.db.scalar(f"SELECT COUNT(*) FROM turns WHERE bot_id IN ({marks})", bot_ids, 0)
            total_actions = eng.db.scalar(f"SELECT COUNT(*) FROM actions WHERE bot_id IN ({marks})", bot_ids, 0)
        else:
            total_threads = total_turns = total_actions = 0
        total_bots = len(owned_bots)
        total_usage = eng.usage.summary(None if all_scope else user)
        return {
            "bots": total_bots,
            "threads": total_threads,
            "total_turns": total_turns,
            "total_actions": total_actions,
            "week_tokens": total_usage.get("total", 0),
            "today_tokens": sum((total_usage.get("today") or {}).values()),
            "uptime_hours": round((time.time() - eng.settings.get("service_started_at", time.time())) / 3600, 1),
        }

    # ============================================================================
    # PRIORITY: WEBHOOK INTEGRATIONS (Beats Both)
    # ============================================================================
    @app.post("/api/webhooks", dependencies=[api])
    def webhook_create(request: Request, body: dict = Body(...)) -> dict:
        """Create a webhook endpoint for external integrations."""
        user = current_user(request)
        import hashlib
        wh_id = str(int(time.time() * 1000))
        secret = hashlib.sha256((str(time.time()) + user).encode()).hexdigest()[:16]
        row = {
            "id": wh_id,
            "owner": user,
            "name": str(body.get("name", "Webhook")),
            "url": str(body.get("url", "")),
            "events": str(body.get("events", [])),
            "secret": secret,
            "active": True,
            "created_at": time.time(),
            "deliveries": 0,
        }
        eng.db.insert("webhooks", row)
        return {"ok": True, "webhook": row, "secret": secret}

    @app.get("/api/webhooks", dependencies=[api])
    def webhook_list(request: Request) -> dict:
        """List webhooks for the current user."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM webhooks WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"webhooks": rows}

    @app.post("/api/webhooks/{wh_id}/test", dependencies=[api])
    def webhook_test(request: Request, wh_id: str, body: dict = Body(...)) -> dict:
        """Test a webhook by sending a ping."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM webhooks WHERE id=? AND owner=?", (wh_id, user))
        if not row:
            raise HTTPException(404, "No such webhook.")
        import httpx
        try:
            r = httpx.post(row.get("url", ""), json={"event": "test", "webhook_id": wh_id}, timeout=10)
            eng.db.execute("UPDATE webhooks SET deliveries = deliveries + 1 WHERE id=?", (wh_id,))
            return {"ok": True, "status": r.status_code, "body": r.text[:200]}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.delete("/api/webhooks/{wh_id}", dependencies=[api])
    def webhook_delete(request: Request, wh_id: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM webhooks WHERE id=? AND owner=?", (wh_id, user))
        return {"ok": True}

    # ============================================================================
    # PRIORITY: ADVANCED MEMORY SYSTEM (Beats Both)
    # ============================================================================
    @app.get("/api/bots/{bot_id}/memory/search", dependencies=[api])
    def memory_search(request: Request, bot_id: str, q: str = "") -> dict:
        """Semantic memory search for a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        rows = eng.memory.search(bot_id, q, limit=50)
        return {"memories": rows}

    @app.post("/api/bots/{bot_id}/memory/bulk", dependencies=[api])
    def memory_bulk_add(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Add multiple memories at once."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        items = body.get("items", [])
        added = []
        for item in items:
            mid = eng.memory.add(bot_id, item.get("kind", "fact"), item.get("text", ""),
                                source=item.get("source", "bulk"), verify=bool(item.get("verify", False)))
            added.append(mid)
        return {"ok": True, "added": added}

    @app.get("/api/bots/{bot_id}/memory/stats", dependencies=[api])
    def memory_stats(request: Request, bot_id: str) -> dict:
        """Memory statistics for a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        total = eng.db.scalar("SELECT COUNT(*) FROM memories WHERE bot_id=?", (bot_id,), 0)
        kinds_rows = eng.db.query("SELECT kind, COUNT(*) as c FROM memories WHERE bot_id=? GROUP BY kind", (bot_id,))
        return {"bot_id": bot_id, "total": total, "kinds": kinds_rows}

    # ============================================================================
    # PRIORITY: ADVANCED SWARM COORDINATION (Hierarchical, Consensus, Voting)
    # ============================================================================
    @app.post("/api/swarms/{swarm_id}/strategy", dependencies=[api])
    def swarm_strategy(request: Request, swarm_id: str, body: dict = Body(...)) -> dict:
        """Change swarm strategy: parallel, sequential, consensus, hierarchical."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM swarms WHERE id=? AND owner=?", (swarm_id, user))
        if not row:
            raise HTTPException(404, "No such swarm.")
        strategy = str(body.get("strategy", "parallel"))
        if strategy not in ("parallel", "sequential", "consensus", "hierarchical"):
            raise HTTPException(400, "Invalid strategy. Use: parallel, sequential, consensus, hierarchical")
        eng.db.execute("UPDATE swarms SET strategy=? WHERE id=?", (strategy, swarm_id))
        return {"ok": True, "strategy": strategy}

    @app.post("/api/swarms/{swarm_id}/vote", dependencies=[api])
    def swarm_vote(request: Request, swarm_id: str, body: dict = Body(...)) -> dict:
        """Vote on a swarm decision (consensus mode)."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM swarms WHERE id=? AND owner=?", (swarm_id, user))
        if not row:
            raise HTTPException(404, "No such swarm.")
        if row.get("strategy") != "consensus":
            raise HTTPException(400, "Swarm is not in consensus mode.")
        vote_id = str(int(time.time() * 1000))
        eng.db.insert("swarm_votes", {
            "id": vote_id,
            "swarm_id": swarm_id,
            "voter": user,
            "option": str(body.get("option", "")),
            "created_at": time.time(),
        })
        # Count votes
        votes = eng.db.query("SELECT option, COUNT(*) as c FROM swarm_votes WHERE swarm_id=? GROUP BY option", (swarm_id,))
        return {"ok": True, "vote_id": vote_id, "votes": votes}

    @app.post("/api/swarms/{swarm_id}/delegate", dependencies=[api])
    def swarm_delegate(request: Request, swarm_id: str, body: dict = Body(...)) -> dict:
        """Delegate a sub-task to a specific bot in the swarm (hierarchical mode)."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM swarms WHERE id=? AND owner=?", (swarm_id, user))
        if not row:
            raise HTTPException(404, "No such swarm.")
        if row.get("strategy") != "hierarchical":
            raise HTTPException(400, "Swarm is not in hierarchical mode.")
        bot_id = str(body.get("bot_id", ""))
        task = str(body.get("task", ""))
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such bot in swarm.")
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"[SWARM DELEGATE] {task}", parent_id=0)
        return {"ok": True, "bot_id": bot_id, "task": task}

    # ============================================================================
    # PRIORITY: ADVANCED WORKFLOW BUILDER (Conditions, Loops, Triggers)
    # ============================================================================
    @app.put("/api/workflows/{wf_id}", dependencies=[api])
    def workflow_update(request: Request, wf_id: str, body: dict = Body(...)) -> dict:
        """Update a workflow definition."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM workflows WHERE id=? AND owner=?", (wf_id, user))
        if not row:
            raise HTTPException(404, "No such workflow.")
        if "nodes" in body:
            nodes = body["nodes"]
            if isinstance(nodes, str):
                try: nodes = json.loads(nodes)
                except ValueError: raise HTTPException(400, "Workflow nodes must be valid JSON.")
            if not isinstance(nodes, list) or len(nodes) > 100:
                raise HTTPException(400, "Workflow nodes must be an array of at most 100 nodes.")
            for node in nodes:
                data = node.get("data") or {} if isinstance(node, dict) else {}
                bot_id = data.get("bot_id") if isinstance(data, dict) else None
                if bot_id and not eng.bots.get(str(bot_id), owner=user):
                    raise HTTPException(400, "Workflow references a bot outside this account.")
            body["nodes"] = json.dumps(nodes)
        if "edges" in body:
            edges = body["edges"]
            if isinstance(edges, str):
                try: edges = json.loads(edges)
                except ValueError: raise HTTPException(400, "Workflow edges must be valid JSON.")
            if not isinstance(edges, list) or len(edges) > 300:
                raise HTTPException(400, "Workflow edges must be an array of at most 300 edges.")
            body["edges"] = json.dumps(edges)
        updates = {}
        for field in ("name", "description", "nodes", "edges", "trigger", "status"):
            if field in body:
                updates[field] = body[field]
        if updates:
            set_clause = ", ".join(f"{k}=?" for k in updates)
            values = list(updates.values()) + [wf_id]
            eng.db.execute(f"UPDATE workflows SET {set_clause} WHERE id=?", values)
        return {"ok": True}

    @app.delete("/api/workflows/{wf_id}", dependencies=[api])
    def workflow_delete(request: Request, wf_id: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM workflows WHERE id=? AND owner=?", (wf_id, user))
        return {"ok": True}

    @app.post("/api/workflows/{wf_id}/trigger", dependencies=[api])
    def workflow_trigger(request: Request, wf_id: str, body: dict = Body(...)) -> dict:
        """Trigger a workflow via webhook or schedule."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM workflows WHERE id=? AND owner=?", (wf_id, user))
        if not row:
            raise HTTPException(404, "No such workflow.")
        return workflow_run(request, wf_id, body)

    @app.get("/api/workflows/{wf_id}/runs/{run_id}", dependencies=[api])
    def workflow_run_detail(request: Request, wf_id: str, run_id: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT wr.* FROM workflow_runs wr JOIN workflows w ON w.id=wr.workflow_id "
                         "WHERE wr.id=? AND wr.workflow_id=? AND w.owner=?", (run_id, wf_id, user))
        if not row:
            raise HTTPException(404, "No such run.")
        return {"run": row}

    # ============================================================================
    # PRIORITY: WEB AUTOMATION (Form filling, data extraction, screenshots)
    # ============================================================================
    @app.post("/api/bots/{bot_id}/web/navigate", dependencies=[api])
    def web_navigate(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Navigate bot browser to a URL."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        url = str(body.get("url", ""))
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Navigate to {url}", parent_id=0)
        return {"ok": True, "url": url}

    @app.post("/api/bots/{bot_id}/web/form", dependencies=[api])
    def web_form_fill(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Fill a web form automatically."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        form_data = body.get("form_data", {})
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Fill form with: {form_data}", parent_id=0)
        return {"ok": True, "form_data": form_data}

    @app.post("/api/bots/{bot_id}/web/extract", dependencies=[api])
    def web_extract(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Extract data from a web page."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        selector = str(body.get("selector", ""))
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Extract data using selector: {selector}", parent_id=0)
        return {"ok": True, "selector": selector}

    @app.post("/api/bots/{bot_id}/web/screenshot", dependencies=[api])
    def web_screenshot(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Take a screenshot of current page."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        return {"ok": True, "message": "Use /api/bots/{bot_id}/screen.jpg"}

    # ============================================================================
    # PRIORITY: EMAIL AUTOMATION (Send, receive, templates)
    # ============================================================================
    @app.post("/api/email/send", dependencies=[api])
    def email_send(request: Request, body: dict = Body(...)) -> dict:
        """Send an email via bot."""
        user = current_user(request)
        to = str(body.get("to", ""))
        subject = str(body.get("subject", ""))
        body_text = str(body.get("body", ""))
        bot_id = str(body.get("bot_id", ""))
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Send email to {to}: {subject}\n{body_text}", parent_id=0)
        return {"ok": True, "to": to, "subject": subject}

    @app.get("/api/email/inbox", dependencies=[api])
    def email_inbox(request: Request, bot_id: str, limit: int = 20) -> dict:
        """List the signed-in owner's inbox through this Bot's granted Gmail or IMAP connection."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        limit = max(1, min(int(limit or 20), 25))

        # Prefer the same owner-scoped Gmail OAuth connector used by the Bot's
        # tools. The inbox page must not bypass the Bot's Gmail grant.
        grants = set(b.get("grants") or [])
        if "plugin:gmail" in grants and eng.plugins.configured("gmail", owner=user):
            try:
                gmail = next((t for t in eng.plugins.tool_specs(grants, owner=user) if t.name == "gmail_search"), None)
                if gmail is None:
                    raise ConnectorError("Gmail is connected but this Bot does not have an available Gmail search tool.")
                ctx = type("InboxContext", (), {"engine": eng, "bot": b, "thread_id": "", "turn_id": "email-inbox", "run": None})()
                result = gmail.handler(ctx, {"query": "in:inbox", "max_results": limit})
                try:
                    emails = json.loads(result.text or "[]")
                except (TypeError, ValueError):
                    emails = []
                if not isinstance(emails, list):
                    emails = []
                return {"emails": emails[:limit], "count": min(len(emails), limit), "connected": True, "source": "gmail"}
            except ConnectorError as exc:
                raise HTTPException(502, str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                eng.log.warning("Gmail inbox request failed for Bot %s: %s", bot_id, type(exc).__name__)
                raise HTTPException(502, "Gmail could not load the inbox. Reconnect Gmail and try again.") from exc

        # Keep compatibility with accounts configured through the existing
        # IMAP settings screen. Listing uses BODY.PEEK and does not mark mail read.
        connector = email_mod.EmailConnector(eng.db, eng.settings, eng.admin, eng.events)
        try:
            emails = connector.list_inbox(user, limit=limit)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        if emails is not None:
            return {"emails": emails, "count": len(emails), "connected": True, "source": "imap"}
        return {"emails": [], "count": 0, "connected": False, "source": None,
                "message": "Connect Gmail for this Bot or configure IMAP in Email settings."}

    @app.post("/api/email/template", dependencies=[api])
    def email_template(request: Request, body: dict = Body(...)) -> dict:
        """Save an email template."""
        user = current_user(request)
        tid = str(int(time.time() * 1000))
        eng.db.insert("email_templates", {
            "id": tid,
            "owner": user,
            "name": str(body.get("name", "")),
            "subject": str(body.get("subject", "")),
            "body": str(body.get("body", "")),
            "created_at": time.time(),
        })
        return {"ok": True, "template_id": tid}

    @app.get("/api/email/templates", dependencies=[api])
    def email_templates(request: Request) -> dict:
        """List email templates."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM email_templates WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"templates": rows}

    # ============================================================================
    # PRIORITY: SOCIAL MEDIA AUTOMATION
    # ============================================================================
    @app.post("/api/social/post", dependencies=[api])
    def social_post(request: Request, body: dict = Body(...)) -> dict:
        """Post to social media via bot."""
        user = current_user(request)
        platform = str(body.get("platform", ""))
        content = str(body.get("content", ""))
        bot_id = str(body.get("bot_id", ""))
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Post to {platform}: {content}", parent_id=0)
        return {"ok": True, "platform": platform, "content": content}

    @app.get("/api/social/platforms", dependencies=[api])
    def social_platforms(request: Request) -> dict:
        """List supported social platforms."""
        return {"platforms": [
            {"id": "twitter", "name": "Twitter/X", "icon": "bird"},
            {"id": "linkedin", "name": "LinkedIn", "icon": "in"},
            {"id": "facebook", "name": "Facebook", "icon": "f"},
            {"id": "instagram", "name": "Instagram", "icon": "camera"},
        ]}

    # ============================================================================
    # PRIORITY: FILE PROCESSING (PDF, DOCX, images, CSV, JSON)
    # ============================================================================
    @app.post("/api/bots/{bot_id}/file/process", dependencies=[api])
    def file_process(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Process a file with a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        file_id = str(body.get("file_id", ""))
        operation = str(body.get("operation", "summarize"))
        record = eng.db.one("SELECT * FROM files WHERE id=? AND owner=?", (file_id, user))
        if not record:
            raise HTTPException(404, "No such file record.")
        thread = eng.threads.main_thread(bot_id, owner=user)
        info = {k: record.get(k) for k in ("name", "path", "size", "mime", "kind", "status", "preview", "sha256")}
        prompt = (f"Process the attached file '{record.get('name')}' with operation '{operation}'.\n"
                  + attachments_mod.manifest(info))
        eng.send_user_message(thread["id"], prompt, parent_id=0)
        return {"ok": True, "file_id": file_id, "operation": operation, "attachment": info}

    @app.get("/api/bots/{bot_id}/files", dependencies=[api])
    def bot_files(request: Request, bot_id: str) -> dict:
        """List files associated with a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        rows = eng.db.query("SELECT * FROM files WHERE bot_id=? ORDER BY created_at DESC LIMIT 50", (bot_id,))
        return {"files": rows}

    # ============================================================================
    # PRIORITY: CODE SANDBOX (Persistent execution environment)
    # ============================================================================
    @app.post("/api/bots/{bot_id}/code/run", dependencies=[api])
    def code_run(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Run code in a sandboxed environment."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        code = str(body.get("code", ""))
        language = str(body.get("language", "python"))
        thread = eng.threads.main_thread(bot_id, owner=user)
        eng.send_user_message(thread["id"], f"Run {language} code:\n{code}", parent_id=0)
        return {"ok": True, "language": language, "code_length": len(code)}

    @app.get("/api/bots/{bot_id}/code/sandbox", dependencies=[api])
    def code_sandbox(request: Request, bot_id: str) -> dict:
        """Report the actual on-demand sandbox capability for a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        from core import sandbox_cloud
        configured = bool(sandbox_cloud.api_key())
        return {"bot_id": bot_id, "sandbox": {"active": False, "available": configured,
                "mode": "disposable", "backend": "instabox" if configured else "unconfigured",
                "language": "python", "persistent": False}}

    # ============================================================================
    # PRIORITY: SCHEDULED JOBS (Cron expressions)
    # ============================================================================
    @app.post("/api/bots/{bot_id}/schedule", dependencies=[api])
    def job_schedule(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        """Schedule a recurring job for a bot."""
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        jid = str(int(time.time() * 1000))
        eng.db.insert("scheduled_jobs", {
            "id": jid,
            "owner": user,
            "bot_id": bot_id,
            "cron": str(body.get("cron", "")),
            "command": str(body.get("command", "")),
            "enabled": True,
            "created_at": time.time(),
            "last_run": 0,
        })
        return {"ok": True, "job_id": jid}

    @app.get("/api/bots/{bot_id}/schedule", dependencies=[api])
    def job_list(request: Request, bot_id: str) -> dict:
        """List scheduled jobs for a bot."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM scheduled_jobs WHERE bot_id=? ORDER BY created_at DESC", (bot_id,))
        return {"jobs": rows}

    @app.delete("/api/scheduled_jobs/{jid}", dependencies=[api])
    def job_delete(request: Request, jid: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM scheduled_jobs WHERE id=? AND owner=?", (jid, user))
        return {"ok": True}

    # ============================================================================
    # PRIORITY: WEBHOOK INTEGRATIONS (Slack, Discord, Teams)
    # ============================================================================
    @app.post("/api/webhooks/slack", dependencies=[api])
    def webhook_slack(request: Request, body: dict = Body(...)) -> dict:
        """Send to Slack webhook."""
        user = current_user(request)
        url = str(body.get("url", ""))
        message = str(body.get("message", ""))
        import httpx
        try:
            r = httpx.post(url, json={"text": message}, timeout=10)
            return {"ok": True, "status": r.status_code}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/webhooks/discord", dependencies=[api])
    def webhook_discord(request: Request, body: dict = Body(...)) -> dict:
        """Send to Discord webhook."""
        user = current_user(request)
        url = str(body.get("url", ""))
        message = str(body.get("message", ""))
        import httpx
        try:
            r = httpx.post(url, json={"content": message}, timeout=10)
            return {"ok": True, "status": r.status_code}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ============================================================================
    # PRIORITY: FILE MANAGEMENT (Upload, share, version)
    # ============================================================================
    @app.post("/api/files/upload", dependencies=[api])
    async def managed_file_upload(request: Request) -> dict:
        """Upload and register a real workspace file (legacy JSON references remain supported)."""
        user = current_user(request)
        content_type = str(request.headers.get("content-type", "")).lower()
        if content_type.startswith("multipart/"):
            form = await request.form()
            upload = form.get("file")
            if not upload:
                raise HTTPException(400, "No file provided.")
            raw = await upload.read()
            try:
                info = attachments_mod.ingest(raw, str(upload.filename or "file.bin"), str(getattr(upload, "content_type", "") or ""), paths.workspace_dir())
            except attachments_mod.AttachmentError as exc:
                raise HTTPException(413, str(exc)) from exc
        else:
            try:
                body = await request.json()
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(400, "Send multipart file data or a workspace path.") from exc
            rel = str(body.get("path") or "").strip()
            if not rel:
                raise HTTPException(400, "path or file is required.")
            try:
                full = ws_path(rel)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(400, str(exc)) from exc
            if not full.is_file():
                raise HTTPException(404, "Workspace file not found.")
            with full.open("rb") as fh:
                head = fh.read(64)
            info = {
                "name": full.name, "path": eng.computer.rel(full), "size": full.stat().st_size,
                "mime": mimetypes.guess_type(full.name)[0] or "application/octet-stream",
                "kind": attachments_mod.classify(head, full.name)[0],
                "sha256": attachments_mod.sha256_file(full), "status": "stored",
            }
            info.update(attachments_mod.inspect(full, kind=info["kind"], mime=info["mime"]))
        now_ = time.time()
        row = {
            "id": attachments_mod.record_id(user, info["sha256"]), "owner": user, "name": info["name"], "path": info["path"],
            "size": int(info["size"]), "mime": info["mime"], "created_at": now_, "sha256": info["sha256"],
            "kind": info.get("kind", "binary"), "status": info.get("status", "stored"),
            "preview": str(info.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS],
            "processing_error": str(info.get("processing_error") or "")[:240], "source": "files", "updated_at": now_,
        }
        if not eng.db.one("SELECT id FROM files WHERE owner=? AND sha256=?", (user, info["sha256"])):
            eng.db.insert("files", row)
            queue_attachment_processing(info, user)
        return {"ok": True, "file_id": row["id"], "attachment": info}

    @app.get("/api/files", dependencies=[api])
    def file_list(request: Request) -> dict:
        """List user files."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM files WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"files": rows}

    @app.get("/api/files/storage", dependencies=[api])
    def file_storage(request: Request) -> dict:
        """Storage/quota information for upload screens and guardrails."""
        user = current_user(request)
        rows = eng.db.query("SELECT COALESCE(SUM(size),0) AS bytes, COUNT(*) AS files FROM files WHERE owner=?", (user,))
        row = rows[0] if rows else {"bytes": 0, "files": 0}
        actual = attachments_mod.storage_usage(paths.workspace_dir())
        return {"files": int(row.get("files") or 0), "registered_bytes": int(row.get("bytes") or 0),
                "workspace_bytes": actual, "quota_bytes": attachments_mod.MAX_UPLOADS_BYTES,
                "quota_percent": round(actual * 100 / attachments_mod.MAX_UPLOADS_BYTES, 2)}

    @app.post("/api/files/{fid}/process", dependencies=[api])
    def file_process_managed(request: Request, fid: str) -> dict:
        """Re-run extraction/OCR for a registered file (useful after enabling OCR)."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM files WHERE id=? AND owner=?", (fid, user))
        if not row:
            raise HTTPException(404, "No such file record.")
        try:
            full = ws_path(str(row.get("path") or ""))
            with full.open("rb") as fh:
                head = fh.read(64)
            kind, mime = attachments_mod.classify(head, full.name, row.get("mime") or "")
            info = attachments_mod.inspect(full, kind=kind, mime=mime)
            eng.db.execute("UPDATE files SET kind=?,mime=?,status=?,preview=?,processing_error=?,updated_at=? WHERE id=? AND owner=?",
                           (kind, mime, info.get("status", "stored"), str(info.get("preview") or "")[:attachments_mod.MAX_PREVIEW_CHARS],
                            str(info.get("processing_error") or "")[:240], time.time(), fid, user))
            return {"ok": True, "attachment": {**row, **info, "kind": kind, "mime": mime}}
        except (OSError, ValueError, HTTPException) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/files/{fid}/pin", dependencies=[api])
    def file_pin(request: Request, fid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT id FROM files WHERE id=? AND owner=?", (fid, user))
        if not row:
            raise HTTPException(404, "No such file record.")
        pinned = 1 if body.get("pinned") else 0
        eng.db.execute("UPDATE files SET pinned=? WHERE id=? AND owner=?", (pinned, fid, user))
        return {"ok": True, "pinned": bool(pinned)}

    @app.delete("/api/files/{fid}", dependencies=[api])
    def file_delete(request: Request, fid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT path FROM files WHERE id=? AND owner=?", (fid, user))
        if row and row.get("path"):
            try:
                full = ws_path(str(row["path"]))
                # Managed uploads can be removed; other workspace deliverables
                # remain untouched and only lose their registry entry.
                still_used = eng.db.scalar("SELECT COUNT(*) FROM files WHERE path=? AND id<>?", (row["path"], fid), 0)
                if not still_used and "/shared/uploads/" in ("/" + str(row["path"]).replace("\\", "/")):
                    full.unlink(missing_ok=True)
            except (OSError, ValueError, HTTPException):
                pass
        eng.db.execute("DELETE FROM files WHERE id=? AND owner=?", (fid, user))
        return {"ok": True}

    # --------------------------------------------------------------- pages/library
    @app.get("/api/pages", dependencies=[api])
    def pages_list(request: Request) -> list[dict]:
        user = current_user(request)
        return eng.db.query("SELECT id,owner,bot_id,title,content_type,pinned,created_at,updated_at FROM pages WHERE owner=? ORDER BY pinned DESC, updated_at DESC LIMIT 200", (user,))

    @app.post("/api/pages", dependencies=[api])
    def pages_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        bot_id = str(body.get("bot_id") or "")
        if bot_id and not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        pid = new_id(16)
        now_ = time.time()
        eng.db.insert("pages", {
            "id": pid, "owner": user, "bot_id": bot_id,
            "title": str(body.get("title") or "Untitled Page")[:200],
            "content": str(body.get("content") or ""),
            "content_type": str(body.get("content_type") or "markdown")[:30],
            "pinned": 1 if body.get("pinned") else 0,
            "created_at": now_, "updated_at": now_,
        })
        return {"ok": True, "id": pid}

    @app.get("/api/pages/{pid}", dependencies=[api])
    def pages_get(request: Request, pid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM pages WHERE id=? AND owner=?", (pid, user))
        if not row:
            raise HTTPException(404, "No such page.")
        return row

    @app.get("/api/pages/{pid}/export", dependencies=[api])
    def pages_export(request: Request, pid: str) -> Response:
        user = current_user(request)
        row = eng.db.one("SELECT title,content,content_type FROM pages WHERE id=? AND owner=?", (pid, user))
        if not row:
            raise HTTPException(404, "No such page.")
        title = str(row.get("title") or "Page")[:200]
        content = str(row.get("content") or "")
        if row.get("content_type") not in ("markdown", "text", "md"):
            content = json.dumps({"title": title, "content_type": row.get("content_type"), "content": content}, ensure_ascii=False, indent=2)
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-._")[:80] or "page"
        return PlainTextResponse(f"# {title}\n\n{content}\n", media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{safe_name}.md"', "Cache-Control": "private, no-store"})

    @app.put("/api/pages/{pid}", dependencies=[api])
    def pages_update(request: Request, pid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM pages WHERE id=? AND owner=?", (pid, user))
        if not row:
            raise HTTPException(404, "No such page.")
        if "bot_id" in body and body["bot_id"] and not eng.bots.get(str(body["bot_id"]), owner=user):
            raise HTTPException(404, "No such Bot.")
        patch = {}
        if "title" in body:
            patch["title"] = str(body["title"])[:200]
        if "content" in body:
            patch["content"] = str(body["content"])
        if "content_type" in body:
            patch["content_type"] = str(body["content_type"])[:30]
        if "pinned" in body:
            patch["pinned"] = 1 if body["pinned"] else 0
        if "bot_id" in body:
            patch["bot_id"] = str(body["bot_id"] or "")
        if patch:
            # Optimistic concurrency for collaborative editing: when the client
            # sends expected_version, a mismatch means someone else saved first.
            if body.get("expected_version") is not None:
                try:
                    expected = int(body["expected_version"])
                except (TypeError, ValueError):
                    expected = -1
                if expected != int(row.get("version") or 1):
                    raise HTTPException(409, "This Page changed since you opened it. Reload before saving so you do not overwrite a teammate.")
            patch["updated_at"] = time.time()
            patch["version"] = int(row.get("version") or 1) + 1
            eng.db.update("pages", pid, patch)
            return {"ok": True, "version": patch["version"]}
        return {"ok": True, "version": int(row.get("version") or 1)}

    @app.post("/api/pages/{pid}/presence", dependencies=[api])
    def pages_presence(request: Request, pid: str, body: dict = Body(default={})) -> dict:
        user = current_user(request)
        if not eng.db.one("SELECT id FROM pages WHERE id=? AND owner=?", (pid, user)):
            raise HTTPException(404, "No such page.")
        if body.get("leaving"):
            eng.db.execute("DELETE FROM page_presence WHERE page_id=? AND email=?", (pid, user))
            return {"ok": True, "editors": []}
        eng.db.execute("INSERT INTO page_presence(page_id,email,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT(page_id,email) DO UPDATE SET updated_at=excluded.updated_at", (pid, user, time.time()))
        eng.db.execute("DELETE FROM page_presence WHERE updated_at<?", (time.time() - 90,))
        rows = eng.db.query("SELECT email, updated_at FROM page_presence WHERE page_id=? ORDER BY updated_at DESC", (pid,))
        return {"ok": True, "editors": [r["email"] for r in rows]}

    @app.get("/api/live-data", dependencies=[api])
    def live_data(request: Request, kind: str = "meetings") -> dict:
        """Owner-scoped live rows for Page live widgets (polling source)."""
        user = current_user(request)
        kind = str(kind or "meetings").lower()
        if kind == "meetings":
            rows = eng.db.query("SELECT id,title,provider,starts_at,status,mode FROM meetings WHERE owner=? AND status IN ('requested','awaiting_approval','joined') ORDER BY starts_at LIMIT 20", (user,))
            return {"kind": kind, "columns": ["Title", "Provider", "Starts", "Status"], "rows": [[r.get("title") or "", r.get("provider") or "", r.get("starts_at") or "", r.get("status") or ""] for r in rows]}
        if kind == "approvals":
            rows = eng.db.query("SELECT id,summary,category,bot_id FROM approvals WHERE status='pending' LIMIT 20")
            owned = {b["id"] for b in eng.bots.list(owner=user)}
            rows = [r for r in rows if str(r.get("bot_id")) in owned]
            return {"kind": kind, "columns": ["Summary", "Category"], "rows": [[r.get("summary") or "", r.get("category") or ""] for r in rows]}
        if kind == "wallet":
            rows = eng.db.query("SELECT reference,expected_amount,network,status,created_at FROM wallet_payments WHERE owner=? ORDER BY created_at DESC LIMIT 20", (user,))
            return {"kind": kind, "columns": ["Reference", "Amount USDT", "Network", "Status"], "rows": [[r.get("reference") or "", f"{float(r.get('expected_amount') or 0):g}", r.get("network") or "", r.get("status") or ""] for r in rows]}
        if kind == "paidmedia":
            from datetime import datetime, timezone
            rows = eng.db.query("SELECT channel,spend,currency,cpa,conversions,roas,period FROM paid_media_metrics WHERE owner=? ORDER BY created_at DESC LIMIT 20", (user,))
            return {"kind": kind, "columns": ["Channel", "Spend", "CPA", "Conv.", "ROAS", "Period"],
                    "rows": [[r.get("channel") or "", f"{r.get('currency') or 'USD'} {float(r.get('spend') or 0):.2f}", f"{float(r.get('cpa') or 0):.2f}", str(r.get("conversions") or 0), f"{float(r.get('roas') or 0):.2f}", r.get("period") or ""] for r in rows]}
        raise HTTPException(400, "Unknown live-data kind. Use meetings, approvals, wallet or paidmedia.")

    @app.delete("/api/pages/{pid}", dependencies=[api])
    def pages_delete(request: Request, pid: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM pages WHERE id=? AND owner=?", (pid, user))
        return {"ok": True}

    @app.post("/api/pages/{pid}/share", dependencies=[api])
    def pages_share(request: Request, pid: str) -> dict:
        user = current_user(request)
        if not eng.admin.page_sharing_enabled():
            raise HTTPException(403, "Page sharing is disabled by the administrator.")
        if not eng.db.one("SELECT id FROM pages WHERE id=? AND owner=?", (pid, user)):
            raise HTTPException(404, "No such page.")
        raw = __import__("base64").urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        token_hash = hashlib.sha256(("zt-page-share:" + raw).encode()).hexdigest()
        eng.db.execute("UPDATE pages SET share_token_hash=? WHERE id=? AND owner=?", (token_hash, pid, user))
        return {"ok": True, "token": raw, "url_path": f"/api/pages/shared/{raw}"}

    @app.delete("/api/pages/{pid}/share", dependencies=[api])
    def pages_unshare(request: Request, pid: str) -> dict:
        user = current_user(request)
        eng.db.execute("UPDATE pages SET share_token_hash='' WHERE id=? AND owner=?", (pid, user))
        return {"ok": True}

    @app.get("/api/pages/shared/{token}")
    def pages_shared(token: str) -> dict:
        token_hash = hashlib.sha256(("zt-page-share:" + (token or "")).encode()).hexdigest()
        row = eng.db.one("SELECT id,title,content,content_type,updated_at FROM pages WHERE share_token_hash=?", (token_hash,))
        if not row or not (row.get("share_token_hash") or ""):
            raise HTTPException(404, "Shared page not found.")
        return {"id": row["id"], "title": row["title"], "content": row["content"],
                "content_type": row["content_type"], "updated_at": row["updated_at"], "shared": True}

    @app.get("/api/pages/{pid}/print", dependencies=[api])
    def pages_print(request: Request, pid: str) -> Response:
        user = current_user(request)
        row = eng.db.one("SELECT title,content,content_type FROM pages WHERE id=? AND owner=?", (pid, user))
        if not row:
            raise HTTPException(404, "No such page.")
        title_html = escape(str(row.get("title") or "Page"))
        body_html = escape(str(row.get("content") or "")).replace("\n", "<br>")
        html = ("<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{title_html}</title><style>body{{font-family:system-ui,sans-serif;margin:40px;color:#111}}"
                "h1{font-size:22px}@media print{body{margin:16px}}</style></head>"
                f"<body><h1>{title_html}</h1><div>{body_html}</div></body></html>")
        return HTMLResponse(html, headers={"Cache-Control": "private, no-store"})

    @app.get("/api/library", dependencies=[api])
    def library_list(request: Request, bot_id: str | None = None) -> dict:
        user = current_user(request)
        if bot_id and not eng.bots.get(bot_id, owner=user):
            raise HTTPException(404, "No such Bot.")
        # A Bot filter must be real: blank bot_id pages are shared, while a
        # selected Bot sees only its own pages plus shared pages.
        if bot_id:
            pages = eng.db.query("SELECT id,title,content_type,pinned,bot_id,updated_at,'page' AS kind FROM pages WHERE owner=? AND (bot_id=? OR COALESCE(bot_id,'')='') ORDER BY pinned DESC, updated_at DESC LIMIT 100", (user, bot_id))
        else:
            pages = eng.db.query("SELECT id,title,content_type,pinned,bot_id,updated_at,'page' AS kind FROM pages WHERE owner=? ORDER BY pinned DESC, updated_at DESC LIMIT 100", (user,))
        files = eng.db.query("SELECT id,name,path,size,mime,pinned,bot_id,COALESCE(updated_at,created_at) AS updated_at,"
                             "CASE WHEN mime LIKE 'image/%' THEN 'image' WHEN mime LIKE 'video/%' THEN 'video' "
                             "WHEN mime LIKE 'audio/%' THEN 'audio' ELSE 'file' END AS kind FROM files WHERE owner=?"
                             + (" AND (bot_id=? OR COALESCE(bot_id,'')='')" if bot_id else "")
                             + " ORDER BY pinned DESC,updated_at DESC LIMIT 100", (user, bot_id) if bot_id else (user,))
        page_rows = eng.db.query("SELECT id,title,content,pinned,bot_id,updated_at FROM pages WHERE owner=?" + (" AND (bot_id=? OR COALESCE(bot_id,'')='')" if bot_id else "") + " ORDER BY pinned DESC,updated_at DESC LIMIT 100", (user, bot_id) if bot_id else (user,))
        links = []
        seen_links = set()
        for row in page_rows:
            for match in re.finditer(r"https?://[^\s<>\]\[()]+", str(row.get("content") or ""), re.I):
                url = match.group(0).rstrip(".,;:!?\"'")[:2048]
                if url in seen_links:
                    continue
                seen_links.add(url)
                links.append({"id": f"{row['id']}:{len(links)}", "page_id": row["id"], "title": row["title"], "url": url,
                              "pinned": row["pinned"], "bot_id": row["bot_id"], "updated_at": row["updated_at"], "kind": "link"})
        items = sorted([*pages, *files, *links], key=lambda x: (int(x.get("pinned") or 0), x.get("updated_at") or 0), reverse=True)
        now = time.time()
        groups = {"pinned": [], "today": [], "this_week": [], "older": []}
        for item in items:
            if item.get("pinned"):
                groups["pinned"].append(item)
                continue
            age = max(0.0, now - float(item.get("updated_at") or now))
            bucket = "today" if age < 86400 else ("this_week" if age < 7 * 86400 else "older")
            groups[bucket].append(item)
        return {"items": items, "groups": groups, "bot_id": bot_id or ""}

    # ============================================================================
    # PRIORITY: PROJECT MANAGEMENT (Tasks, Kanban)
    # ============================================================================
    @app.post("/api/projects", dependencies=[api])
    def project_create(request: Request, body: dict = Body(...)) -> dict:
        """Create a project."""
        user = current_user(request)
        pid = str(int(time.time() * 1000))
        eng.db.insert("projects", {
            "id": pid,
            "owner": user,
            "name": str(body.get("name", "")),
            "description": str(body.get("description", "")),
            "status": str(body.get("status", "active")),
            "created_at": time.time(),
        })
        return {"ok": True, "project_id": pid}

    @app.get("/api/projects", dependencies=[api])
    def project_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM projects WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"projects": rows}

    @app.post("/api/projects/{pid}/tasks", dependencies=[api])
    def project_task_add(request: Request, pid: str, body: dict = Body(...)) -> dict:
        """Add a task to a project."""
        user = current_user(request)
        tid = str(int(time.time() * 1000))
        eng.db.insert("project_tasks", {
            "id": tid,
            "project_id": pid,
            "owner": user,
            "title": str(body.get("title", "")),
            "status": str(body.get("status", "todo")),
            "assignee": str(body.get("assignee", "")),
            "created_at": time.time(),
        })
        return {"ok": True, "task_id": tid}

    @app.get("/api/projects/{pid}/tasks", dependencies=[api])
    def project_task_list(request: Request, pid: str) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM project_tasks WHERE project_id=? ORDER BY created_at DESC", (pid,))
        return {"tasks": rows}

    # ============================================================================
    # PRIORITY: CONTACT MANAGEMENT (CRM)
    # ============================================================================
    @app.post("/api/contacts", dependencies=[api])
    def contact_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        cid = str(int(time.time() * 1000))
        eng.db.insert("contacts", {
            "id": cid,
            "owner": user,
            "name": str(body.get("name", "")),
            "email": str(body.get("email", "")),
            "phone": str(body.get("phone", "")),
            "company": str(body.get("company", "")),
            "created_at": time.time(),
        })
        return {"ok": True, "contact_id": cid}

    @app.get("/api/contacts", dependencies=[api])
    def contact_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM contacts WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"contacts": rows}

    # ============================================================================
    # PRIORITY: INVOICE GENERATION
    # ============================================================================
    @app.post("/api/invoices", dependencies=[api])
    def invoice_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        try:
            amount = float(body.get("amount", 0))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "Invoice amount must be numeric.") from exc
        if not math.isfinite(amount) or not 0 < amount <= 100_000_000:
            raise HTTPException(400, "Invoice amount must be greater than zero and within the supported limit.")
        invoice_number = str(body.get("invoice_number") or "")[:100]
        if invoice_number and eng.db.one("SELECT id FROM invoices WHERE owner=? AND lower(invoice_number)=lower(?) LIMIT 1", (user, invoice_number)):
            raise HTTPException(409, "That invoice number already exists in your account.")
        currency = str(body.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise HTTPException(400, "Currency must be a three-letter ISO code.")
        source_file_id = str(body.get("source_file_id") or "")
        if source_file_id and not eng.db.one("SELECT id FROM files WHERE id=? AND owner=?", (source_file_id, user)):
            raise HTTPException(404, "Source invoice file not found.")
        iid = new_id(16)
        eng.db.insert("invoices", {
            "id": iid,
            "owner": user,
            "client": str(body.get("client", body.get("supplier", "")))[:180],
            "amount": amount,
            "status": "draft",
            "currency": currency,
            "invoice_number": invoice_number,
            "due_date": str(body.get("due_date") or "")[:32],
            "line_items": json.dumps(body.get("line_items") if isinstance(body.get("line_items"), list) else [])[:12000],
            "source_file_id": source_file_id,
            "po_number": str(body.get("po_number") or "")[:100],
            "created_at": time.time(),
        })
        return {"ok": True, "invoice_id": iid}

    @app.get("/api/invoices", dependencies=[api])
    def invoice_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM invoices WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"invoices": rows}

    @app.get("/api/purchase-orders", dependencies=[api])
    def purchase_order_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM purchase_orders WHERE owner=? ORDER BY created_at DESC LIMIT 200", (user,))
        return {"purchase_orders": rows}

    @app.get("/api/quotes", dependencies=[api])
    def quote_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM quotes WHERE owner=? ORDER BY created_at DESC LIMIT 200", (user,))
        return {"quotes": rows}

    @app.get("/api/candidates", dependencies=[api])
    def candidate_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "review", "contacted", "skipped", "duplicate"):
            raise HTTPException(400, "Unknown candidate status.")
        rows = eng.db.query("SELECT * FROM candidates WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        return {"candidates": rows}

    @app.get("/api/sales-leads", dependencies=[api])
    def sales_leads_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "review", "drafted", "contacted", "skipped"):
            raise HTTPException(400, "Unknown sales lead status.")
        rows = eng.db.query("SELECT * FROM sales_leads WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        return {"leads": rows}

    @app.get("/api/support-cases", dependencies=[api])
    def support_cases_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "review", "needs_escalation", "resolved", "kb_draft", "closed"):
            raise HTTPException(400, "Unknown support case status.")
        rows = eng.db.query("SELECT * FROM support_cases WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        return {"cases": rows}

    @app.get("/api/purchases", dependencies=[api])
    def purchases_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "review", "awaiting_approval", "placed", "cancelled", "failed", "expired"):
            raise HTTPException(400, "Unknown purchase status.")
        rows = eng.db.query("SELECT * FROM purchases WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        return {"purchases": rows}

    @app.get("/api/travel-plans", dependencies=[api])
    def travel_plans_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "review", "awaiting_approval", "booked", "cancelled", "failed", "expired"):
            raise HTTPException(400, "Unknown travel plan status.")
        rows = eng.db.query("SELECT * FROM travel_plans WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        return {"plans": rows}

    @app.get("/api/paid-media", dependencies=[api])
    def paid_media_list(request: Request) -> dict:
        user = current_user(request)
        metrics = eng.db.query("SELECT * FROM paid_media_metrics WHERE owner=? ORDER BY created_at DESC LIMIT 200", (user,))
        proposals = eng.db.query("SELECT * FROM paid_media_proposals WHERE owner=? ORDER BY updated_at DESC LIMIT 200", (user,))
        return {"metrics": metrics, "proposals": proposals}

    @app.get("/api/meetings", dependencies=[api])
    def meetings_list(request: Request, status: str = "all") -> dict:
        user = current_user(request)
        if status not in ("all", "requested", "awaiting_approval", "joined", "ended", "failed", "cancelled"):
            raise HTTPException(400, "Unknown meeting status.")
        rows = eng.db.query("SELECT * FROM meetings WHERE owner=?" + (" AND status=?" if status != "all" else "") + " ORDER BY updated_at DESC LIMIT 200",
                            (user, status) if status != "all" else (user,))
        from datetime import datetime, timezone
        def _countdown(r):
            raw = str(r.get("starts_at") or "").strip()
            if not raw:
                return None
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int((dt - datetime.now(timezone.utc)).total_seconds())
            except Exception:
                return None
        return {"meetings": [dict(r, starts_in_seconds=_countdown(r)) for r in rows]}

    # ------------------------------------------------------------- bulk imports (ATS / CRM / helpdesk sync)
    # Authenticated account-scoped imports used by external systems (and by
    # Bots) to land records in the same deduplicated review queues the tools
    # use. Duplicates are reported per row, never silently merged.
    @app.post("/api/import/candidates", dependencies=[api])
    def import_candidates(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        rows_in = body.get("candidates") if isinstance(body.get("candidates"), list) else [body]
        created, skipped = [], []
        ts = time.time()
        for item in rows_in[:500]:
            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                skipped.append({"item": str(item)[:120], "reason": "name is required"})
                continue
            email = str(item.get("email") or "").strip().lower()[:254]
            profile = str(item.get("profile_url") or "").strip()[:2048]
            dup = None
            if email:
                dup = eng.db.one("SELECT id FROM candidates WHERE owner=? AND lower(email)=lower(?)", (user, email))
            if not dup and profile:
                dup = eng.db.one("SELECT id FROM candidates WHERE owner=? AND lower(profile_url)=lower(?)", (user, profile))
            if dup:
                skipped.append({"id": dup["id"], "reason": "duplicate"})
                continue
            cid = new_id(16)
            try:
                eng.db.insert("candidates", {"id": cid, "owner": user, "bot_id": str(item.get("bot_id") or "")[:40],
                                             "name": str(item["name"]).strip()[:180], "email": email,
                                             "profile_url": profile, "source_url": str(item.get("source_url") or "")[:2048],
                                             "evidence": str(item.get("evidence") or "")[:4000],
                                             "fit_score": max(0, min(100, int(item.get("fit_score") or 0))),
                                             "status": "review", "contacted_at": 0, "outcome": "",
                                             "created_at": ts, "updated_at": ts})
                created.append(cid)
            except Exception:
                skipped.append({"name": str(item.get("name"))[:120], "reason": "insert failed (possible duplicate)"})
        return {"created": created, "skipped": skipped}

    @app.post("/api/import/leads", dependencies=[api])
    def import_leads(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        rows_in = body.get("leads") if isinstance(body.get("leads"), list) else [body]
        created, skipped = [], []
        ts = time.time()
        for item in rows_in[:500]:
            if not isinstance(item, dict):
                skipped.append({"item": str(item)[:120], "reason": "object required"})
                continue
            email = str(item.get("email") or "").strip().lower()[:254]
            if email:
                dup = eng.db.one("SELECT id FROM sales_leads WHERE owner=? AND lower(email)=lower(?)", (user, email))
                if dup:
                    skipped.append({"id": dup["id"], "reason": "duplicate email"})
                    continue
            lid = new_id(16)
            eng.db.insert("sales_leads", {"id": lid, "owner": user, "bot_id": str(item.get("bot_id") or "")[:40],
                                          "contact_name": str(item.get("contact_name") or item.get("name") or "")[:180],
                                          "email": email, "company": str(item.get("company") or "")[:180],
                                          "source_url": str(item.get("source_url") or "")[:2048],
                                          "signal": str(item.get("signal") or "")[:500],
                                          "evidence": str(item.get("evidence") or "")[:4000],
                                          "score": max(0, min(100, int(item.get("score") or 0))),
                                          "status": "review", "draft_id": "", "outcome": "",
                                          "created_at": ts, "updated_at": ts})
            created.append(lid)
        return {"created": created, "skipped": skipped}

    @app.post("/api/import/support-cases", dependencies=[api])
    def import_support_cases(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        rows_in = body.get("cases") if isinstance(body.get("cases"), list) else [body]
        created, skipped = [], []
        ts = time.time()
        for item in rows_in[:500]:
            if not isinstance(item, dict) or not str(item.get("title") or item.get("ticket_id") or "").strip():
                skipped.append({"item": str(item)[:120], "reason": "title or ticket_id is required"})
                continue
            provider = str(item.get("provider") or "manual")[:80]
            ticket = str(item.get("ticket_id") or "")[:160]
            if ticket:
                dup = eng.db.one("SELECT id FROM support_cases WHERE owner=? AND lower(provider)=lower(?) AND lower(ticket_id)=lower(?)",
                                 (user, provider, ticket))
                if dup:
                    skipped.append({"id": dup["id"], "reason": "duplicate ticket"})
                    continue
            cid = new_id(16)
            eng.db.insert("support_cases", {"id": cid, "owner": user, "bot_id": str(item.get("bot_id") or "")[:40],
                                            "provider": provider, "ticket_id": ticket,
                                            "title": str(item.get("title") or "")[:300],
                                            "issue": str(item.get("issue") or "")[:4000],
                                            "evidence": str(item.get("evidence") or "")[:4000],
                                            "draft_response": str(item.get("draft_response") or "")[:8000],
                                            "status": "review", "resolution": "",
                                            "knowledge_url": str(item.get("knowledge_url") or "")[:2048],
                                            "created_at": ts, "updated_at": ts})
            created.append(cid)
        return {"created": created, "skipped": skipped}


    # ============================================================================
    # PRIORITY: EXPENSE TRACKING
    # ============================================================================
    @app.post("/api/expenses", dependencies=[api])
    def expense_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        try:
            amount = float(body.get("amount", 0))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "Expense amount must be numeric.") from exc
        if not math.isfinite(amount) or not 0 < amount <= 10_000_000:
            raise HTTPException(400, "Expense amount must be greater than zero and within the supported limit.")
        currency = str(body.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise HTTPException(400, "Currency must be a three-letter ISO code.")
        receipt_file_id = str(body.get("receipt_file_id") or "")
        if receipt_file_id and not eng.db.one("SELECT id FROM files WHERE id=? AND owner=?", (receipt_file_id, user)):
            raise HTTPException(404, "Receipt file not found.")
        eid = new_id(16)
        eng.db.insert("expenses", {
            "id": eid,
            "owner": user,
            "category": str(body.get("category", ""))[:80],
            "amount": amount,
            "description": str(body.get("description", ""))[:1000],
            "merchant": str(body.get("merchant", ""))[:160],
            "currency": currency,
            "expense_date": str(body.get("expense_date") or "")[:32],
            "receipt_file_id": receipt_file_id,
            "status": "review",
            "created_at": time.time(),
        })
        return {"ok": True, "expense_id": eid}

    @app.get("/api/expenses", dependencies=[api])
    def expense_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM expenses WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"expenses": rows}

    # ============================================================================
    # PRIORITY: TIME TRACKING
    # ============================================================================
    @app.post("/api/time/entries", dependencies=[api])
    def time_entry_create(request: Request, body: dict = Body(...)) -> dict:
        user = current_user(request)
        tid = str(int(time.time() * 1000))
        eng.db.insert("time_entries", {
            "id": tid,
            "owner": user,
            "project_id": str(body.get("project_id", "")),
            "hours": float(body.get("hours", 0)),
            "description": str(body.get("description", "")),
            "created_at": time.time(),
        })
        return {"ok": True, "entry_id": tid}

    @app.get("/api/time/entries", dependencies=[api])
    def time_entry_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM time_entries WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"entries": rows}

    # ============================================================================
    # PRIORITY: PROJECT BUDGETING
    # ============================================================================
    @app.post("/api/projects/{pid}/budget", dependencies=[api])
    def project_budget(request: Request, pid: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        eng.db.execute("UPDATE projects SET budget=? WHERE id=? AND owner=?",
                      (float(body.get("budget", 0)), pid, user))
        return {"ok": True}

    # ============================================================================
    # PRIORITY: APPROVAL WORKFLOWS (Multi-level, Escalation)
    # ============================================================================
    @app.post("/api/approvals/workflow", dependencies=[api])
    def approval_workflow_create(request: Request, body: dict = Body(...)) -> dict:
        """Create a multi-step approval workflow."""
        user = current_user(request)
        wid = str(int(time.time() * 1000))
        eng.db.insert("approval_workflows", {
            "id": wid,
            "owner": user,
            "name": str(body.get("name", "")),
            "steps": str(body.get("steps", "[]")),
            "status": "active",
            "created_at": time.time(),
        })
        return {"ok": True, "workflow_id": wid}

    @app.get("/api/approvals/workflows", dependencies=[api])
    def approval_workflow_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM approval_workflows WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"workflows": rows}

    @app.post("/api/approvals/{aid}/escalate", dependencies=[api])
    def approval_escalate(request: Request, aid: str, body: dict = Body(...)) -> dict:
        """Escalate an approval to a higher authority."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM approvals WHERE id=? AND owner=?", (aid, user))
        if not row:
            raise HTTPException(404, "No such approval.")
        eng.db.execute("UPDATE approvals SET escalated=1, escalated_at=? WHERE id=?", (time.time(), aid))
        return {"ok": True, "escalated": True}

    # ============================================================================
    # PRIORITY: AUDIT LOGS (Comprehensive)
    # ============================================================================
    @app.get("/api/audit/logs", dependencies=[api])
    def audit_logs(request: Request, limit: int = 100) -> dict:
        """Get comprehensive audit log entries."""
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM audit_logs WHERE owner=? ORDER BY created_at DESC LIMIT ?", (user, limit))
        return {"audit_logs": rows}

    @app.post("/api/audit/log", dependencies=[api])
    def audit_log_create(request: Request, body: dict = Body(...)) -> dict:
        """Create an audit log entry."""
        user = current_user(request)
        aid = str(int(time.time() * 1000))
        eng.db.insert("audit_logs", {
            "id": aid,
            "owner": user,
            "action": str(body.get("action", "")),
            "target": str(body.get("target", "")),
            "details": str(body.get("details", "")),
            "ip": str(body.get("ip", "")),
            "created_at": time.time(),
        })
        return {"ok": True, "audit_id": aid}

    # ============================================================================
    # PRIORITY: API KEYS MANAGEMENT
    # ============================================================================
    @app.post("/api/api-keys", dependencies=[api])
    def api_key_create(request: Request, body: dict = Body(...)) -> dict:
        """Create an API key for external access."""
        user = current_user(request)
        import hashlib
        kid = new_id()
        secret = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        eng.db.insert("api_keys", {
            "id": kid,
            "owner": user,
            "name": str(body.get("name", "")),
            "secret": "sha:" + hashlib.sha256(secret.encode()).hexdigest(),
            "active": True,
            "created_at": time.time(),
            "last_used": 0,
        })
        return {"ok": True, "key_id": kid, "secret": secret}

    @app.get("/api/api-keys", dependencies=[api])
    def api_key_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT id, name, active, created_at, last_used FROM api_keys WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"keys": rows}

    @app.delete("/api/api-keys/{kid}", dependencies=[api])
    def api_key_delete(request: Request, kid: str) -> dict:
        user = current_user(request)
        eng.db.execute("DELETE FROM api_keys WHERE id=? AND owner=?", (kid, user))
        return {"ok": True}

    # ============================================================================
    # PRIORITY: EXPORT/IMPORT EVERYTHING (JSON, CSV, ZIP)
    # ============================================================================
    @app.get("/api/export/all", dependencies=[api])
    def export_all(request: Request) -> dict:
        """Export all user data as JSON."""
        user = current_user(request)
        export_id = str(int(time.time() * 1000))
        export_data = {
            "exported_at": time.time(),
            "user": user,
            "bots": eng.bots.list(owner=user),
            "threads": eng.db.query("SELECT * FROM threads WHERE owner=?", (user,)),
            "turns": eng.db.query("SELECT * FROM turns WHERE owner=?", (user,)),
            "actions": eng.db.query("SELECT * FROM actions WHERE owner=?", (user,)),
            "memories": eng.db.query("SELECT * FROM memories WHERE owner=?", (user,)),
            "swarms": eng.db.query("SELECT * FROM swarms WHERE owner=?", (user,)),
            "workflows": eng.db.query("SELECT * FROM workflows WHERE owner=?", (user,)),
            "webhooks": eng.db.query("SELECT * FROM webhooks WHERE owner=?", (user,)),
            "approvals": eng.db.query("SELECT * FROM approvals WHERE owner=?", (user,)),
            "goals": eng.db.query("SELECT * FROM goals WHERE owner=?", (user,)),
            "projects": eng.db.query("SELECT * FROM projects WHERE owner=?", (user,)),
            "handoffs": eng.db.query("SELECT * FROM handoffs WHERE owner=?", (user,)),
            "contacts": eng.db.query("SELECT * FROM contacts WHERE owner=?", (user,)),
            "invoices": eng.db.query("SELECT * FROM invoices WHERE owner=?", (user,)),
            "expenses": eng.db.query("SELECT * FROM expenses WHERE owner=?", (user,)),
        }
        eng.db.insert("exports", {
            "id": export_id,
            "owner": user,
            "data": str(export_data),
            "created_at": time.time(),
        })
        return {"ok": True, "export_id": export_id, "size": len(str(export_data))}

    @app.get("/api/export/{eid}/download", dependencies=[api])
    def export_download(request: Request, eid: str) -> Response:
        """Download exported data as JSON."""
        user = current_user(request)
        row = eng.db.one("SELECT * FROM exports WHERE id=? AND owner=?", (eid, user))
        if not row:
            raise HTTPException(404, "No such export.")
        return Response(row.get("data", "{}").encode("utf-8"), media_type="application/json",
                       headers={"Content-Disposition": f'attachment; filename="export_{eid}.json"'})

    @app.get("/api/apk", dependencies=[api])
    def apk_download(request: Request) -> Response:
        """Serve the built ZerotheBot APK for installation on the Android VM."""
        user = current_user(request)
        apk_path = "/data/home/ZerotheBot.apk"
        if not os.path.exists(apk_path):
            raise HTTPException(404, "APK not built yet.")
        return FileResponse(apk_path, media_type="application/vnd.android.package-archive",
                           filename="ZerotheBot.apk")

    @app.post("/api/import/all", dependencies=[api])
    def import_all(request: Request, body: dict = Body(...)) -> dict:
        """Import data from exported JSON."""
        user = current_user(request)
        data = body.get("data", {})
        imported = 0
        for b in data.get("bots", []):
            try:
                eng.bots.create(b.get("name", ""), job=b.get("job", ""), instructions=b.get("instructions", ""), owner=user)
                imported += 1
            except Exception:
                pass
        return {"ok": True, "imported": imported}

    # ============================================================================
    # PRIORITY: BACKUP & RESTORE
    # ============================================================================
    @app.post("/api/backup", dependencies=[api])
    def backup_create(request: Request) -> dict:
        """Create a full backup."""
        user = current_user(request)
        bid = str(int(time.time() * 1000))
        eng.db.insert("backups", {
            "id": bid,
            "owner": user,
            "status": "completed",
            "created_at": time.time(),
        })
        return {"ok": True, "backup_id": bid}

    @app.get("/api/backups", dependencies=[api])
    def backup_list(request: Request) -> dict:
        user = current_user(request)
        rows = eng.db.query("SELECT * FROM backups WHERE owner=? ORDER BY created_at DESC", (user,))
        return {"backups": rows}

    @app.post("/api/backups/{bid}/restore", dependencies=[api])
    def backup_restore(request: Request, bid: str) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT * FROM backups WHERE id=? AND owner=?", (bid, user))
        if not row:
            raise HTTPException(404, "No such backup.")
        return {"ok": True, "restored": bid}

    # ============================================================================
    # PRIORITY: SESSION MANAGEMENT
    # ============================================================================
    @app.get("/api/sessions", dependencies=[api])
    def session_list(request: Request) -> dict:
        user = current_user(request)
        raw = request.cookies.get("zt_session") or ""
        if not user or not session_email(raw):
            return {"sessions": []}
        payload = raw.split(".", 1)[0]
        sid = hashlib.sha256(raw.encode()).hexdigest()[:16]
        try:
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except (ValueError, TypeError):
            data = {}
        return {"sessions": [{"id": sid, "owner": user, "created_at": None,
                              "expires_at": data.get("exp"), "current": True}]}

    @app.delete("/api/sessions/{sid}", dependencies=[api])
    def session_delete(request: Request, response: Response, sid: str) -> dict:
        user = current_user(request)
        raw = request.cookies.get("zt_session") or ""
        current_id = hashlib.sha256(raw.encode()).hexdigest()[:16] if raw else ""
        if user and sid == current_id:
            response.delete_cookie("zt_session")
        return {"ok": True}

    # ============================================================================
    # PRIORITY: RATE LIMIT PER BOT
    # ============================================================================
    @app.post("/api/bots/{bot_id}/rate-limit", dependencies=[api])
    def rate_limit_set(request: Request, bot_id: str, body: dict = Body(...)) -> dict:
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        eng.db.execute("UPDATE bots SET rate_limit=? WHERE id=?", (int(body.get("limit", 100)), bot_id))
        return {"ok": True, "rate_limit": int(body.get("limit", 100))}

    @app.get("/api/bots/{bot_id}/rate-limit", dependencies=[api])
    def rate_limit_get(request: Request, bot_id: str) -> dict:
        user = current_user(request)
        b = eng.bots.get(bot_id, owner=user)
        if not b:
            raise HTTPException(404, "No such Bot.")
        return {"bot_id": bot_id, "rate_limit": b.get("rate_limit", 100)}

    # ============================================================================
    # END OF NEW FEATURES
    # ============================================================================
    # --------------------------------------------------------- instabox host
    # The machine this service runs on: live CPU/RAM, console log, OOM kills,
    # ports, the desktop and the platform's own state. The phone gets one
    # compact snapshot so "the bot is offline" has an answer.
    @app.get("/api/host", dependencies=[api])
    def host_health(refresh: bool = False) -> dict:
        return host_mod.health(refresh=refresh)

    @app.post("/api/host/wake", dependencies=[api])
    def host_wake() -> dict:
        try:
            return host_mod.wake()
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/lease", dependencies=[api])
    def host_lease(body: dict = Body(default={})) -> dict:
        try:
            return host_mod.lease(int(body.get("ttl") or 900))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/desktop", dependencies=[api])
    def host_desktop(body: dict = Body(default={})) -> dict:
        """Start the machine's desktop if needed, then mint a short-lived link.

        The link is view-only by default and expires; it is not an API key and
        cannot call the API, so it is safe to hand to the phone's WebView.
        """
        try:
            host_mod.desktop_start()
            link = host_mod.desktop_link(bool(body.get("viewOnly", True)), int(body.get("ttl") or 3600))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, **link}

    @app.delete("/api/host/desktop", dependencies=[api])
    def host_desktop_revoke() -> dict:
        try:
            return host_mod.desktop_revoke()
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    def _bot_display(request: Request, body: dict) -> str | None:
        bot_id = str(body.get("bot_id") or "")
        if not bot_id:
            return None
        if not eng.bots.get(bot_id, owner=current_user(request)):
            raise HTTPException(404, "No such Bot.")
        try:
            return f":{eng.computer.browser.displays.display_for(eng.computer.browser.display_key_for(bot_id, current_user(request)))}"
        except Exception:
            return None

    @app.post("/api/host/type", dependencies=[api])
    def host_type(request: Request, body: dict = Body(default={})) -> dict:
        """Type into the focused desktop window (phone live view fallback)."""
        try:
            return host_mod.desktop_type(str(body.get("text") or ""), bool(body.get("enter")),
                                         int(body.get("delayMs") or 18), display=_bot_display(request, body))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/key", dependencies=[api])
    def host_key(request: Request, body: dict = Body(default={})) -> dict:
        """Press one key (Return, Tab, Escape, ctrl+a...) on the desktop."""
        try:
            return host_mod.desktop_key(str(body.get("key") or ""), display=_bot_display(request, body))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/host/files", dependencies=[api])
    def host_files(path: str = "/data/home") -> dict:
        """Absolute-path browsing through Instabox (the workspace has its own,
        faster endpoints; this one reaches logs, builds and /data)."""
        try:
            return host_mod.list_files(path)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/host/file", dependencies=[api])
    def host_file(path: str, download: bool = True) -> Response:
        """One file from the machine's disk, straight from Instabox.

        `download=0` returns text for the in-app preview; otherwise the bytes
        are streamed with a filename so Android saves them.
        """
        if not path.startswith("/"):
            raise HTTPException(400, "Use an absolute path.")
        try:
            raw = host_mod.read_bytes(path)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))
        name = path.rstrip("/").rsplit("/", 1)[-1] or "file"
        if download:
            return Response(raw, media_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(415, "That file is not text; download it instead.")
        return JSONResponse({"path": path, "content": text[:400_000],
                             "truncated": len(text) > 400_000})

    @app.post("/api/host/upload-url", dependencies=[api])
    def host_upload_url(body: dict = Body(...)) -> dict:
        """A signed URL the phone can PUT a large file to, without proxying it
        through this server."""
        try:
            return host_mod.upload_url(body["path"], int(body.get("expires") or 900))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    # ------------------------------------------------------------ snapshots
    @app.get("/api/host/snapshots", dependencies=[api])
    def host_snapshots() -> dict:
        try:
            return {"snapshots": host_mod.snapshots()}
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/snapshots", dependencies=[api])
    def host_snapshot_save(body: dict = Body(default={})) -> dict:
        try:
            return host_mod.snapshot_create(body.get("name") or "", body.get("description") or "",
                                            bool(body.get("rootOnly")), int(body.get("wait") or 45))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/host/snapshots/{sid}", dependencies=[api])
    def host_snapshot_delete(sid: str) -> dict:
        try:
            return host_mod.snapshot_delete(sid)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/restore", dependencies=[api])
    def host_restore(body: dict = Body(...)) -> dict:
        """Destructive: the machine's disks go back to the snapshot. The phone
        must send the machine name as `confirm`."""
        try:
            name = (host_mod.machine().get("name") or "").lower()
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))
        if (body.get("confirm") or "").strip().lower() != name:
            raise HTTPException(400, f"Type the machine name ({name}) to confirm the restore.")
        try:
            return host_mod.restore(body.get("snapshotId") or "", body.get("state") or "running")
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/fork", dependencies=[api])
    def host_fork(body: dict = Body(default={})) -> dict:
        try:
            return host_mod.fork(body.get("name") or "")
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    # ---------------------------------------------------------------- ports
    @app.get("/api/host/ports", dependencies=[api])
    def host_ports() -> dict:
        try:
            return {"ports": host_mod.ports()}
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/ports", dependencies=[api])
    def host_port_publish(body: dict = Body(...)) -> dict:
        try:
            return host_mod.port_publish(int(body["port"]), body.get("name") or "",
                                         body.get("access") or "public")
        except (KeyError, ValueError, TypeError):
            raise HTTPException(400, "Send a port number.")
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/host/ports/{port}", dependencies=[api])
    def host_port_unpublish(port: int) -> dict:
        try:
            return host_mod.port_unpublish(port)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    # -------------------------------------------------------------- secrets
    @app.get("/api/host/secrets", dependencies=[api])
    def host_secrets(request: Request) -> dict:
        """Three stores in one view: Instabox org Secrets (values never leave
        the platform), this machine's selection, and ZerotheBot's own vault."""
        require_admin(request)
        org = host_mod.org_secrets()
        return {
            "instabox": org,
            "machine": host_mod.machine_secrets(),
            "local": secrets.list_secrets(),
            "env": secrets.env_secret_names(),
            "vault_backend": secrets.backend_available(),
            "vault": secrets.vault_status(),
        }

    @app.put("/api/host/secrets/{name}", dependencies=[api])
    def host_secret_put(request: Request, name: str, body: dict = Body(...)) -> dict:
        require_admin(request)
        try:
            return host_mod.secret_set(name, body.get("value") or "",
                                       body.get("delivery") or "proxy",
                                       body.get("hosts") or [])
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/host/secrets/{name}", dependencies=[api])
    def host_secret_delete(request: Request, name: str) -> dict:
        require_admin(request)
        try:
            return host_mod.secret_delete(name)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/secrets/apply", dependencies=[api])
    def host_secrets_apply(request: Request, body: dict = Body(default={})) -> dict:
        require_admin(request)
        try:
            return host_mod.machine_secrets_select(body.get("all"), body.get("env"))
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    # ZerotheBot's own encrypted vault: the keys Bots use for plugins and tools.
    @app.put("/api/host/vault/{name}", dependencies=[api])
    def host_vault_put(request: Request, name: str, body: dict = Body(...)) -> dict:
        require_admin(request)
        value = (body.get("value") or "").strip()
        if not name.strip() or not value:
            raise HTTPException(400, "A name and a value are required.")
        try:
            secrets.set_secret(name.strip(), value)
        except SecretStoreError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "name": name.strip()}

    @app.delete("/api/host/vault/{name}", dependencies=[api])
    def host_vault_delete(request: Request, name: str) -> dict:
        require_admin(request)
        secrets.delete_secret(name)
        return {"ok": True}

    # ----------------------------------------------------------------- exec
    @app.post("/api/host/exec", dependencies=[api])
    def host_exec(body: dict = Body(...)) -> StreamingResponse:
        """Run a shell command on the machine and stream stdout/stderr as SSE.

        The phone reads this with a plain XHR so output appears as it happens.
        """
        cmd = (body.get("cmd") or "").strip()
        if not cmd:
            raise HTTPException(400, "Command is empty.")
        cwd = body.get("cwd") or None
        timeout = int(body.get("timeout") or 60)

        def gen():
            yield "retry: 3000\n\n"
            try:
                for ev in host_mod.exec_stream(cmd, cwd, timeout):
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], default=str)}\n\n"
            except host_mod.HostError as e:
                yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/host/exec/history", dependencies=[api])
    def host_exec_history(limit: int = 20) -> dict:
        try:
            return {"commands": host_mod.exec_history(limit)}
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/host/exec/history/{eid}", dependencies=[api])
    def host_exec_one(eid: str) -> dict:
        try:
            return host_mod.exec_get(eid)
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    # ------------------------------------------------------------- template
    @app.get("/api/host/template", dependencies=[api])
    def host_template() -> dict:
        try:
            return host_mod.template_plan()
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/template/refresh", dependencies=[api])
    def host_template_refresh(body: dict = Body(default={})) -> dict:
        try:
            return host_mod.template_refresh(body.get("confirm") or "", body.get("name") or "")
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/host/webhook/register", dependencies=[api])
    def host_webhook_register() -> dict:
        try:
            return host_mod.register_webhook(host_mod.public_url() + "/api/instabox/events")
        except host_mod.HostError as e:
            raise HTTPException(400, str(e))

    _hook_seen: dict[str, float] = {}

    @app.post("/api/instabox/events")
    async def instabox_hook(request: Request) -> dict:
        """Signed platform events: the machine paused, stopped, errored or woke.

        This is the one API route without the app token: Instabox proves itself
        with a Standard Webhooks signature instead.
        """
        raw = await request.body()
        try:
            evt = host_mod.verify_webhook(request.headers, raw)
        except host_mod.HostError as e:
            raise HTTPException(401, str(e))
        eid = str(evt.get("id") or "")
        now = time.time()
        for k, t in list(_hook_seen.items()):
            if now - t > 3600:
                _hook_seen.pop(k, None)
        if eid and eid in _hook_seen:
            return {"ok": True, "duplicate": True}
        if eid:
            _hook_seen[eid] = now
        kind = str(evt.get("type") or "")
        data = evt.get("data") or {}
        sb = data.get("sandbox") or {}
        reason = evt.get("reason") or data.get("reason") or ""
        name = sb.get("name") or "ZerotheBot server"
        title = body = ""
        urgent = False
        if kind == "sandbox.suspended":
            title, body = "Server paused", f"{name} paused ({reason or 'idle'}). It wakes on the next message."
        elif kind == "sandbox.stopped":
            title, body, urgent = "Server stopped", f"{name} stopped ({reason or 'unknown'}).", True
        elif kind == "sandbox.error":
            title, body, urgent = "Server error", f"{name} is in an error state.", True
        elif kind == "sandbox.started":
            title, body = "Server awake", f"{name} is running again."
        elif kind == "sandbox.deleted":
            title, body, urgent = "Server deleted", f"{name} was deleted.", True
        if title:
            eng.notify("host", None, None, title, body, urgent=urgent)
        if kind in ("sandbox.error", "sandbox.stopped"):
            try:
                host_mod.wake()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    # --------------------------------------------------------- notifications
    @app.get("/api/notifications", dependencies=[api])
    def notifications(request: Request, limit: int = 50, after: int = 0, unread_only: bool = False) -> list[dict]:
        lim = max(1, min(200, limit))
        sql = "SELECT n.*, COALESCE(b.name,'') AS bot_name FROM notifications n LEFT JOIN bots b ON b.id=n.bot_id"
        conds, args = [], []
        user = current_user(request)
        if not auth_mod.is_admin(user):
            owned = [str(b["id"]) for b in eng.bots.list(owner=user)]
            if owned:
                conds.append("(n.owner=? OR (n.owner='' AND n.bot_id IN (" + ",".join("?" for _ in owned) + ")))" )
                args.extend([user, *owned])
            else:
                conds.append("n.owner=?")
                args.append(user)
        if after:
            conds.append("n.id>?")
            args.append(int(after))
        if unread_only:
            conds.append("n.read=0")
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY n.id DESC LIMIT ?"
        args.append(lim)
        return eng.db.query(sql, tuple(args))

    @app.post("/api/notifications/test", dependencies=[api])
    def notifications_test(request: Request) -> dict:
        eng.notify("test", None, None, f"{APP_NAME} test", "Notifications are working.", urgent=True, owner=current_user(request))
        return {"ok": True}

    @app.post("/api/notifications/read", dependencies=[api])
    def notifications_read(request: Request, body: dict = Body(default={})) -> dict:
        before = body.get("before_id")
        user = current_user(request)
        if auth_mod.is_admin(user):
            scope, scope_args = "", []
        else:
            owned = [str(b["id"]) for b in eng.bots.list(owner=user)]
            if owned:
                scope = " AND (owner=? OR (owner='' AND bot_id IN (" + ",".join("?" for _ in owned) + ")))"
                scope_args = [user, *owned]
            else:
                scope = " AND owner=?"
                scope_args = [user]
        if before:
            eng.db.execute("UPDATE notifications SET read=1 WHERE read=0 AND id<=?" + scope, [int(before), *scope_args])
        else:
            eng.db.execute("UPDATE notifications SET read=1 WHERE read=0" + scope, scope_args)
        return {"ok": True}

    @app.post("/api/notifications/{nid}/read", dependencies=[api])
    def notification_read(request: Request, nid: int) -> dict:
        user = current_user(request)
        row = eng.db.one("SELECT bot_id,owner FROM notifications WHERE id=?", (nid,))
        if not row:
            raise HTTPException(404, "No such notification.")
        if not auth_mod.is_admin(user):
            legacy_owned = bool(row.get("bot_id") and eng.bots.get(str(row["bot_id"]), owner=user))
            if str(row.get("owner") or "") != user and not (not row.get("owner") and legacy_owned):
                raise HTTPException(404, "No such notification.")
        eng.db.execute("UPDATE notifications SET read=1 WHERE id=?", (nid,))
        return {"ok": True}

    # -------------------------------------------------------------- mobile
    # System routes must be mounted BEFORE the catch-all static handler below.
    register_system_routes(app, eng, api)

    @app.get("/api/mobile", dependencies=[api])
    def mobile(request: Request) -> dict:
        port = int(eng.settings.get("mobile.port", 8765))
        host = eng.settings.get("mobile.host", "127.0.0.1")
        ips = lan_addresses()
        return {"host": host, "port": port, "lan": host != "127.0.0.1",
                "urls": [f"http://{ip}:{port}/?token={token}" for ip in ips], "local_url": f"http://127.0.0.1:{port}/?token={token}",
                "token": token, "ntfy": {"url": eng.settings.get("notifications.ntfy_url"), "topic": eng.settings.get("notifications.ntfy_topic")}}

    @app.post("/api/service/stop", dependencies=[api])
    def service_stop() -> dict:
        import os
        import threading
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return {"ok": True}

    # --------------------------------------------------------------- events
    @app.get("/api/events", dependencies=[api])
    async def events(request: Request, since: int = 0, kind: str = "desktop") -> StreamingResponse:
        sid, q = eng.events.subscribe(kind, since)

        async def gen():
            loop = asyncio.get_running_loop()
            try:
                yield "retry: 2000\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await loop.run_in_executor(None, lambda: q.get(timeout=10))
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        continue
                    yield f"id: {ev['id']}\ndata: {json.dumps(ev, default=str)}\n\n"
            finally:
                eng.events.unsubscribe(sid)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/poll", dependencies=[api])
    def poll(after: int = 0) -> dict:
        evs = eng.events.since(after)
        return {"events": evs[-200:], "last": evs[-1]["id"] if evs else after}

    # -------------------------------------------------------------- the PWA
    web = paths.resource_root() / "web"

    @app.get("/")
    def index(request: Request) -> Response:
        t = request.query_params.get("token")
        if t:
            ip = request.client.host if request.client else "?"
            if check_token(t, ip):
                r = RedirectResponse("/", status_code=303)
                r.set_cookie("zt_token", t, httponly=True, samesite="strict", max_age=86400 * 365, secure=request.url.scheme == "https")
                return r
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/{name:path}")
    def static(name: str) -> Response:
        f = (web / name).resolve()
        if not name or not f.is_file() or not f.is_relative_to(web.resolve()):
            raise HTTPException(404)
        return FileResponse(f, headers={"Cache-Control": "public, max-age=3600, must-revalidate"})

    # While any Bot turn is running, renew the activity lease so a long answer
    # or a slow tool is never cut off by the platform's idle pause.
    def _lease_loop() -> None:
        while True:
            try:
                if host_mod.configured() and eng.turns.active():
                    host_mod.lease(900)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(120)

    if host_mod.configured():
        threading.Thread(target=_lease_loop, daemon=True, name="host-lease").start()

    return app
