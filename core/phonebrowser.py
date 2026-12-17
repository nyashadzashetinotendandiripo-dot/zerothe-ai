"""Phone browser control channel: the ZerotheBot app's in-app WebView browser,
driven by Bot tools over plain HTTPS polling.

Mirrors core/egress_gateway.py's per-owner live-connection registry style:
the phone app registers a session while alive (heartbeat via the poll
loop), Bot tools enqueue commands (navigate / click-by-text / tap / type /
scroll / get-text) and wait for the app to execute them inside its own
WebView and post results back. Execution happens in the phone's real
browser engine, so traffic exits via the phone's own mobile/Wi-Fi IP and
typing/zoom/tabs behave like phone Chrome by construction. When the owner
has no live phone-browser session the tools fail clearly and the Bot falls
back to the VM browser (the MJPEG fallback surface).

Polling (not WebSocket) because the instabox publisher rejects WebSocket
upgrades on every port (502 on the VNC port, 403 on 8765 — verified Dec 17).
"""
from __future__ import annotations

import threading
import time

CMD_TIMEOUT = 45.0
SESSION_TTL = 90.0  # app heartbeats every ~2 s while alive
DRIVING_GRACE = 30.0  # user-interaction window during which Bot commands pause


class _Session:
    __slots__ = ("id", "last_seen", "has_webview", "user_driving_until",
                 "seq", "queue", "results", "waiters", "lock")

    def __init__(self, sid: str):
        self.id = sid
        self.last_seen = time.time()
        self.has_webview = False
        self.user_driving_until = 0.0
        self.seq = 0
        self.queue: list[dict] = []
        self.results: dict[int, tuple[bool, object]] = {}
        self.waiters: dict[int, threading.Event] = {}
        self.lock = threading.Lock()


_registry: dict[str, _Session] = {}
_registry_lock = threading.Lock()


def _key(owner: object) -> str:
    return str(owner or "").strip().lower()


def register(owner: object, sid: str, has_webview: bool = False,
             user_driving: bool = False) -> _Session | None:
    owner = _key(owner)
    sid = str(sid or "")
    if not owner or not sid:
        return None
    with _registry_lock:
        sess = _registry.get(owner)
        if sess is None or sess.id != sid:
            sess = _Session(sid)
            _registry[owner] = sess
        with sess.lock:
            sess.last_seen = time.time()
            sess.has_webview = bool(has_webview)
            if user_driving:
                sess.user_driving_until = time.time() + DRIVING_GRACE
        return sess


def _live(owner: object) -> _Session | None:
    sess = _registry.get(_key(owner))
    if sess is None or (time.time() - sess.last_seen) > SESSION_TTL:
        return None
    return sess


def status_for(owner: object) -> dict:
    sess = _registry.get(_key(owner))
    if sess is None:
        return {"connected": False}
    age = time.time() - sess.last_seen
    with sess.lock:
        return {"connected": age <= SESSION_TTL, "session": sess.id,
                "last_seen_age_s": round(age, 1), "has_webview": sess.has_webview,
                "user_driving": time.time() < sess.user_driving_until,
                "queued": len(sess.queue)}


def poll(owner: object, sid: str, after: int) -> list[dict]:
    """App-side long-poll substitute: return unacked commands newer than `after`."""
    sess = _live(owner)
    if sess is None or sess.id != str(sid or ""):
        return []
    sess.last_seen = time.time()
    with sess.lock:
        return [dict(c) for c in sess.queue if c["id"] > (after or 0)]


def submit_result(owner: object, sid: str, cid: int, ok: bool, data: object) -> bool:
    sess = _live(owner)
    if sess is None or sess.id != str(sid or ""):
        return False
    with sess.lock:
        sess.results[int(cid)] = (bool(ok), data)
        sess.queue = [c for c in sess.queue if c["id"] != int(cid)]
        ev = sess.waiters.get(int(cid))
    if ev is not None:
        ev.set()
    return True


def run_command(owner: object, cmd: str, args: dict | None = None,
                timeout: float = CMD_TIMEOUT) -> tuple[bool, object, str]:
    """Bot-tool entry point: enqueue a command and wait for the phone's result.
    Returns (ok, data, error_message)."""
    sess = _live(owner)
    if sess is None:
        return False, None, ("Phone browser is not connected. Ask the user to open "
                              "Browser in the ZerotheBot app, or use the VM browser tools.")
    with sess.lock:
        if not sess.has_webview:
            return False, None, ("Phone browser app is connected but its Browser screen "
                                 "is not open. Ask the user to open Browser in the app, "
                                 "or use the VM browser tools.")
        if time.time() < sess.user_driving_until:
            return False, None, ("The user is interacting with the phone browser right "
                                 "now, so it is theirs to drive. Wait a moment or ask them "
                                 "to hand it over.")
        sess.seq += 1
        cid = sess.seq
        ev = threading.Event()
        sess.waiters[cid] = ev
        sess.queue.append({"id": cid, "cmd": cmd, "args": args or {}})
    if not ev.wait(timeout):
        with sess.lock:
            sess.waiters.pop(cid, None)
            sess.results.pop(cid, None)
            sess.queue = [c for c in sess.queue if c["id"] != cid]
        return False, None, ("Phone browser did not respond in time (the app may be "
                             "backgrounded or closed). Open Browser in the app and retry, "
                             "or use the VM browser tools.")
    with sess.lock:
        ok, data = sess.results.pop(cid, (False, "missing result"))
        sess.waiters.pop(cid, None)
    return ok, data, "" if ok else str(data)
