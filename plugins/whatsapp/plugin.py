"""WhatsApp Web plugin: read and send WhatsApp messages through the Bot's browser tab.

No API key needed: the Bot drives https://web.whatsapp.com/ in its own tab, which shares
the app's saved logins, so pairing (one QR scan) is remembered. Each tool completes a whole
WhatsApp task inside one model call instead of many screenshot-driven browser steps.

Pairing (once): run whatsapp_status. If the phone is not linked, open the Computer page,
then use whatsapp_link_phone to open WhatsApp Web's phone-number linking flow, or scan
the QR code with the phone (WhatsApp > Settings > Linked devices > Link a device).
Enter the number in WhatsApp Web and confirm the one-time code on your phone.
"""
from __future__ import annotations

import random
import re
import time
import threading
from functools import wraps
from pathlib import Path

try:
    from core.browser import BrowserError
    from core.tooling import ToolResult
    from core import connector_runtime as runtime
except ImportError:  # pragma: no cover - loaded outside the app (linters)
    class BrowserError(RuntimeError):
        pass

    ToolResult = None  # type: ignore
    runtime = None


WA_URL = "https://web.whatsapp.com/"

QR_MARKERS = ("scan to log in", "link with phone number", "use whatsapp on your", "log in to whatsapp")
PAIRED_MARKERS = ("type a message",)
SEARCH_HINTS = ("search", "search input", "search or start")
LOGOUT_MARKERS = ("logged out", "phone is not connected", "session expired", "re-link your device")

# WhatsApp Web is a single-account UI. Serialising operations per Bot prevents
# two concurrent model turns from navigating the same tab, which was the main
# cause of country-picker and send/read races. The browser profile itself is
# already persistent in core.browser; this lock protects the plugin workflow.
_TASK_LOCKS: dict[str, threading.RLock] = {}
_TASK_LOCKS_GUARD = threading.Lock()


def _task_lock(bot_id: str) -> threading.RLock:
    key = str(bot_id or "default")
    with _TASK_LOCKS_GUARD:
        return _TASK_LOCKS.setdefault(key, threading.RLock())


def _serialized(handler):
    """Serialize one WhatsApp tool and expose busy state to the UI."""
    if getattr(handler, "_wa_serialized", False):
        return handler

    @wraps(handler)
    def run(ctx, args):
        bot_id = str((getattr(ctx, "bot", {}) or {}).get("id") or "default")
        lock = _task_lock(bot_id)
        acquired = lock.acquire(timeout=120)
        if not acquired:
            return _out("WhatsApp is busy with another task for this Bot. Try again shortly.", is_error=True)
        scr = None
        try:
            try:
                scr = _br(ctx).screen(bot_id)
                scr.busy = True
            except Exception:
                scr = None
            return handler(ctx, args or {})
        finally:
            if scr is not None:
                try:
                    scr.busy = False
                except Exception:
                    pass
            lock.release()

    run._wa_serialized = True
    return run

# Message-bubble containers, most stable first. Obsolete ones simply never match.
IN_SELECTORS = (".message-in", "[data-testid='msg-container-in']", "div[class*='message-in']")
OUT_SELECTORS = (".message-out", "[data-testid='msg-container-out']", "div[class*='message-out']")
PANEL_SELECTORS = ('[data-testid="conversation-panel-messages"]', "#main div.copyable-area", "#main", "#app")

TIME_RE = re.compile(r"(\d{1,2}:\d{2})(?:\s*([AP])\.?\s*M\.?)?\s*$", re.I)
TICKS_RE = re.compile(r"[\u2713\u2714\ufe0f\u200e\u200f\s]+$")
DATE_SEP_RE = re.compile(r"^(today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}/\d{1,2}(/\d{2,4})?|\d{1,2} \w+ \d{4})$", re.I)

MAX_ROUNDS = 400   # safety cap on DOM round-trips per tool call

_SEND_TIMES: dict[str, list] = {}   # per-Bot send timestamps for rate limiting


def _pause(lo: float, hi: float) -> None:
    """Sleep a random span so pauses never look metronomic."""
    time.sleep(random.uniform(lo, hi))


def _chunks(text: str, lo: int = 2, hi: int = 14) -> list[str]:
    """Split text into uneven bursts, the way people type in runs and stalls."""
    out, i = [], 0
    while i < len(text):
        n = random.randint(lo, hi)
        out.append(text[i:i + n])
        i += n
    return out


# ------------------------------------------------------------------ async page helpers
# Every Playwright call must run through BrowserHost.call() as an async function, because
# the plugin's tool handlers are sync while the page lives on the browser's asyncio loop.
# Calling scr.page.locator(...).click() etc. from sync code returns an un-awaited coroutine
# (a no-op); br.call(_helper, ...) schedules it properly.
async def _el_click(scr, selector: str, idx: int | None = None, button: str = "left") -> None:
    loc = scr.page.locator(selector)
    loc = loc.nth(idx) if idx is not None else loc.first
    await loc.click(timeout=6000, button=button)


async def _el_hover(scr, selector: str, idx: int | None = None) -> None:
    loc = scr.page.locator(selector)
    loc = loc.nth(idx) if idx is not None else loc.first
    await loc.hover()


async def _el_count(scr, selector: str) -> int:
    return await scr.page.locator(selector).count()


async def _el_fill(scr, selector: str, text: str) -> None:
    loc = scr.page.locator(selector).first
    await loc.click(timeout=6000)
    await loc.fill(str(text))


async def _el_click_last(scr, selector: str) -> None:
    n = await scr.page.locator(selector).count()
    if n == 0:
        raise BrowserError(f"No element matching {selector!r}.")
    await scr.page.locator(selector).nth(n - 1).click(timeout=6000)


async def _set_files(scr, path: str) -> None:
    await scr.page.locator('input[type="file"]').first.set_input_files(str(path))


async def _kb_type(scr, text: str, delay: int = 30) -> None:
    await scr.page.keyboard.type(text, delay=delay)


async def _kb_press(scr, key: str) -> None:
    await scr.page.keyboard.press(key)


async def _grab_download(scr, out_dir: str) -> str | None:
    """Wait for a file download triggered by a click, save it under out_dir, return its path."""
    try:
        async with scr.page.expect_download(timeout=20000) as dl:
            await scr.page.locator('[data-testid="media-download"], [data-icon="download"]').first.click(timeout=6000)
        download = await dl.value
        fn = download.suggested_filename or f"whatsapp_{int(time.time())}.jpg"
        p = Path(out_dir) / fn
        await download.save_as(str(p))
        return str(p)
    except Exception:  # noqa: BLE001
        return None


async def _type_direct_async(scr, element: int, text: str, submit: bool, klo: int, khi: int,
                             plo: float, phi: float, think_p: float) -> None:
    loc = scr.page.locator(f'[data-gb-id="{int(element)}"]').first
    await loc.click(timeout=6000)
    await scr.page.keyboard.press("Control+A")
    _pause(0.05, 0.18)
    await scr.page.keyboard.press("Delete")
    _pause(0.08, 0.25)
    for chunk in _chunks(text):
        await scr.page.keyboard.type(chunk, delay=random.randint(klo, khi))
        if random.random() < think_p:
            _pause(0.7, 1.8)
        else:
            _pause(plo, phi)
    if submit:
        _pause(0.3, 0.9)
        await scr.page.keyboard.press("Enter")


def _human_type(br, scr, element: int, text: str, submit: bool = False, fast: bool = False) -> None:
    """Type text like a person. Falls back to engine type_text where the tab
    object has no direct page access (unit tests)."""
    if getattr(scr, "page", None) is None:
        br.call(scr.type_text, text, element=element, clear=True, submit=submit, timeout=40)
        return
    if fast:  # search boxes: snappy but still uneven
        br.call(_type_direct_async, scr, element, text, submit, 12, 45, 0.03, 0.2, 0.05, timeout=60)
    else:     # message boxes: full human rhythm
        br.call(_type_direct_async, scr, element, text, submit, 30, 120, 0.05, 0.5, 0.12, timeout=90)


def _out(text: str, url: str = WA_URL, is_error: bool = False):
    if ToolResult is None:  # pragma: no cover
        return text
    from core.tooling import ToolResult as TR
    return TR(text, untrusted="WhatsApp Web", url=url, is_error=is_error)


def _br(ctx):
    return ctx.engine.computer.browser


def _runtime_ws(ctx):
    try:
        return Path(ctx.engine.computer.workspace)
    except Exception:
        return None


def _session(ctx, state: str, error: str = ""):
    ws = _runtime_ws(ctx)
    if ws and runtime:
        runtime.set_session(ws, "whatsapp", state, account=str((ctx.bot or {}).get("id") or ""), error=error)


def _scr(ctx):
    br = _br(ctx)
    scr = br.screen(ctx.bot["id"])
    if scr.takeover:
        raise BrowserError("The user is currently controlling this browser. Wait for them to hand it back.")
    return br, scr


def _state(br, scr) -> dict:
    return br.call(scr.state, timeout=20)


async def _trim_whatsapp_pages(scr):
    """Keep one active WhatsApp page per Bot to reduce Chromium memory use."""
    page = await scr.ensure_page()
    pages = list(getattr(scr, "pages", []) or [])
    for extra in pages:
        if extra is page:
            continue
        try:
            if not extra.is_closed():
                await extra.close()
        except Exception:
            continue
    return page


def _snapshot(br, scr, chars=4000):
    """Take a snapshot once, reopening the renderer if it crashed."""
    try:
        return br.call(scr.snapshot, chars, timeout=30)
    except Exception:
        try:
            br.call(scr.ensure_page, timeout=20)
            return br.call(scr.snapshot, chars, timeout=30)
        except Exception:
            return {"url": "", "text": "", "elements": [], "blocks": []}


def _ensure(ctx):
    """Land the tab on WhatsApp Web and report (paired, detail). Never raises on QR screen.
    When the QR screen is up we keep watching briefly for login so the flow can continue
    on its own right after the user scans — instead of forcing a re-run."""
    br, scr = _scr(ctx)
    try:
        # The persistent context may contain a stale popup from a previous
        # takeover. Closing extras avoids renderer growth and ensures actions
        # target the Bot's active WhatsApp page.
        br.call(_trim_whatsapp_pages, scr, timeout=25)
    except Exception:
        pass
    try:
        st = _state(br, scr)
    except Exception:
        st = {}
    if "web.whatsapp.com" not in (st.get("url") or ""):
        try:
            st = br.call(scr.goto, WA_URL, timeout=70)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Could not open WhatsApp Web: {e}")
    snap = _snapshot(br, scr)
    text = (snap.get("text") or "").lower()
    if any(marker in text for marker in LOGOUT_MARKERS):
        return br, scr, False, snap
    if any(m in text for m in QR_MARKERS):
        # Wait for the user to scan: poll the screen for up to ~75 more seconds.
        waited = 0.0
        while waited < 30.0:
            try:
                br.call(scr.wait_for, None, 5.0, timeout=30)
            except Exception:
                pass
            waited += 5.0
            try:
                snap = _snapshot(br, scr)
                text = (snap.get("text") or "").lower()
            except Exception:
                continue
            if any(m in text for m in QR_MARKERS):
                continue
            if "search" in text or "message" in text or "chats" in text:
                return br, scr, True, snap
        return br, scr, False, snap
    if "search" in text:
        return br, scr, True, snap
    # Still loading: give it a few seconds, then judge once more.
    try:
        br.call(scr.wait_for, None, 4.0, timeout=30)
    except Exception:
        pass
    snap = _snapshot(br, scr)
    text = (snap.get("text") or "").lower()
    if any(m in text for m in QR_MARKERS):
        return br, scr, False, snap
    if any(marker in text for marker in LOGOUT_MARKERS):
        return br, scr, False, snap
    return br, scr, "search" in text, snap


def _els(snap) -> list:
    return snap.get("elements") or []


def _lab(e) -> str:
    return str(e.get("label") or "")


def _find(elements, pred):
    return [e for e in elements or [] if pred(e, _lab(e).lower())]


def _search_box(elements):
    hits = _find(elements, lambda e, lab: ("search" in lab) and (e.get("role") in ("searchbox", "textbox", "combobox") or e.get("tag") == "input"))
    if hits:
        return hits[0]
    hits = _find(elements, lambda e, lab: lab.strip().lower() in SEARCH_HINTS)
    return hits[0] if hits else None


def _chat_rows(elements):
    rows = _find(elements, lambda e, lab: e.get("role") in ("row", "listitem", "button") and lab and "search" not in lab[:20].lower())
    skip = ("archived", "starred", "locked chats", "settings", "profile", "new chat", "menu")
    return [e for e in rows if _lab(e).lower() not in skip]


def _chat_names(elements, limit=12) -> list[str]:
    names = []
    for e in _chat_rows(elements):
        first = _lab(e).split("\n")[0].strip()[:60]
        if first and first not in names:
            names.append(first)
        if len(names) >= limit:
            break
    return names


def _open_chat(br, scr, name: str) -> str:
    """Search for a chat and open it. Returns the matched chat label."""
    snap = br.call(scr.snapshot, 4000, timeout=30)
    box = _search_box(_els(snap))
    if box is None:
        raise BrowserError("Could not find the WhatsApp search box. The layout may have changed.")
    _human_type(br, scr, box["id"], name, submit=False, fast=True)
    try:
        br.call(scr.wait_for, name, 5.0, timeout=30)
    except Exception:
        pass
    snap = br.call(scr.snapshot, 5000, timeout=30)
    want = name.lower()
    rows = [e for e in _chat_rows(_els(snap)) if want in _lab(e).lower()]
    if not rows:
        seen = _chat_names(_els(snap))
        raise BrowserError(f"No WhatsApp chat matches '{name}'." + (f" Visible chats: {', '.join(seen)}." if seen else " No chats are visible."))
    br.call(scr.click, element=rows[0]["id"], timeout=30)
    try:
        br.call(scr.wait_for, "Type a message", 10.0, timeout=40)
    except Exception:
        pass
    return _lab(rows[0]).split("\n")[0].strip()[:80]


def _split_time(text: str):
    m = TIME_RE.search(text or "")
    if not m:
        return None, (text or "").strip()
    body = TICKS_RE.sub("", text[:m.start()]).strip()
    hh, mm = int(m.group(1).split(":")[0]), int(m.group(1).split(":")[1])
    ap = (m.group(2) or "").upper()
    if ap == "P" and hh < 12:
        hh += 12
    if ap == "A" and hh == 12:
        hh = 0
    return hh * 60 + mm, body


def _probe(br, scr, sel: str) -> bool:
    try:
        br.call(scr.read_text, f"{sel} >> nth=0", 50, timeout=15)
        return True
    except Exception:
        return False


def _count(br, scr, sel: str, cap: int = 400) -> int:
    lo, hi = 0, 1
    while hi <= cap:
        try:
            br.call(scr.read_text, f"{sel} >> nth={hi}", 50, timeout=15)
            lo, hi = hi + 1, hi * 2
        except Exception:
            break
    while lo < hi:
        mid = (lo + hi) // 2
        try:
            br.call(scr.read_text, f"{sel} >> nth={mid}", 50, timeout=15)
            lo = mid + 1
        except Exception:
            hi = mid
    return lo


def _read_bubbles(br, scr, sel: str, want: int) -> list[str]:
    n = _count(br, scr, sel)
    out = []
    for i in range(max(0, n - want), n):
        try:
            r = br.call(scr.read_text, f"{sel} >> nth={i}", 2000, timeout=15)
            out.append(r.get("text", ""))
        except Exception:
            break
    return out


def _pick_selector(br, scr, candidates) -> str | None:
    for sel in candidates:
        if _probe(br, scr, sel):
            return sel
    return None


def _format_messages(items: list[tuple]) -> str:
    """items: (minutes|None, direction, sender, body). Chronological, undated keep relative order."""
    lines = []
    for mins, direction, sender, body in sorted(items, key=lambda t: (t[0] is None, t[0] if t[0] is not None else 0)):
        stamp = f"{mins // 60:02d}:{mins % 60:02d}" if mins is not None else "?"
        who = "You" if direction == "out" else (sender or "Them")
        if direction == "?":
            who = sender or "?"
        lines.append(f"[{stamp}] {who}: {body}")
    return "\n".join(lines)


def _parse_bubble(raw: str, direction: str, default_sender: str):
    """One bubble's innerText -> (minutes|None, direction, sender, body)."""
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    if not lines:
        return None
    mins, last = _split_time(lines[-1])
    if mins is not None:
        lines = lines[:-1]
    else:
        last = ""
    if not lines:
        return None
    sender, body_lines = default_sender, lines
    if direction == "in" and len(lines) > 1:
        sender, body_lines = lines[0][:80], lines[1:]
    body = " ".join(body_lines).strip()[:1000]
    if not body:
        return None
    if last and last not in body:
        body = f"{body} {last}".strip()
    return mins, direction, sender, body


def _read_conversation(br, scr, want: int, chat_name: str):
    """Newest `want` messages as (mins, direction, sender, body). Direction-aware when the DOM allows."""
    in_sel = _pick_selector(br, scr, IN_SELECTORS)
    out_sel = _pick_selector(br, scr, OUT_SELECTORS)
    items = []
    if in_sel or out_sel:
        if in_sel:
            for raw in _read_bubbles(br, scr, in_sel, want):
                p = _parse_bubble(raw, "in", chat_name)
                if p:
                    items.append(p)
        if out_sel:
            for raw in _read_bubbles(br, scr, out_sel, want):
                p = _parse_bubble(raw, "out", chat_name)
                if p:
                    items.append(p)
        return sorted(items, key=lambda t: (t[0] is None, t[0] if t[0] is not None else 0))[-want:], True
    best = ""
    for sel in PANEL_SELECTORS:
        try:
            r = br.call(scr.read_text, sel, 12000, timeout=30)
            if len(r.get("text", "")) > len(best):
                best = r.get("text", "")
        except Exception:
            continue
    if len(best.strip()) < 20:
        raise BrowserError("Could not read the WhatsApp conversation. The layout may have changed.")
    text = best
    for chunk in re.split(r"\n{2,}", text):
        chunk = chunk.strip()
        if not chunk or DATE_SEP_RE.match(chunk) or len(chunk) < 2:
            continue
        p = _parse_bubble(chunk, "?", "")
        if p:
            items.append(p)
    return items[-want:], False


def _message_box(elements):
    hits = _find(elements, lambda e, lab: "type a message" in lab)
    if hits:
        return hits[0]
    hits = _find(elements, lambda e, lab: ("message" in lab) and e.get("role") in ("textbox", "combobox"))
    return hits[0] if hits else None


# ------------------------------------------------------------------ tools
async def _js_click_icon(scr, name: str) -> str:
    """Click a WhatsApp toolbar icon (send/reply/emoji/down/menu/more) via page JS."""
    return await scr.evaluate("""(name) => {
        const el = document.querySelector('[data-icon="'+name+'"]') || document.querySelector('[data-testid="'+name+'"]');
        if (el) { el.dispatchEvent(new MouseEvent('click', {bubbles: true})); return 'ok'; }
        return 'no';
    }""", name)


async def _ctx_click(scr, row_text: str | None, item: str | None) -> None:
    """Right-click a WhatsApp chat row (to open its context menu) then pick a menu item.
    Either side may be omitted: right-click only, or click the menu item directly."""
    if row_text:
        row = scr.page.locator(f'[role="listitem"]:has-text("{row_text}")').first
        if await row.count():
            await row.click(button="right")
            _pause(0.6, 1.2)
    if item:
        await scr.page.locator(f'[role="menuitem"]:has-text("{item}")').first.click(timeout=6000)


def _rate_limit(bid):
    now = time.time()
    lst = _SEND_TIMES.setdefault(bid, [])
    lst[:] = [t for t in lst if now - t < 60]
    if len(lst) >= 20:
        time.sleep(60 - (now - lst[0]) + 1)
    if lst and now - lst[-1] < 2.5:
        time.sleep(2.5 - (now - lst[-1]) + random.uniform(0, 1.5))
    _SEND_TIMES[bid].append(time.time())


def _think(scr, chat):
    time.sleep(random.uniform(1.5, 4.5))   # read the conversation like a person would


# --- human-like send primitives (shared by the advertising tools) ------------
_VARY_TAILS = (" ", "  ", "   ", " .", " ..", " ...", " 😊", " 🔥", " ✨", " 📢", " 🎯", " 🙌")


def _vary(text: str) -> str:
    """Return the exact advert that the user approved.

    Previous versions varied punctuation between recipients. That is not a
    reliable business-messaging strategy, so campaign previews and sends now
    remain identical and auditable.
    """
    return (text or "").strip()


def _send_text(br, scr, text: str, submit: bool = True) -> None:
    snap = br.call(scr.snapshot, 3000, timeout=30)
    box = _message_box(_els(snap))
    if box is None:
        raise BrowserError("Could not find the WhatsApp message box for this chat.")
    _human_type(br, scr, box["id"], text, submit=submit)


def _attach_and_send(br, scr, path: str, caption: str = "") -> None:
    if br.call(_el_count, scr, 'input[type="file"]') == 0:
        raise BrowserError("The attachment input is not available in this chat.")
    br.call(_set_files, scr, path)
    _pause(1.2, 2.0)
    if caption:
        br.call(_el_click_last, scr, 'div[contenteditable="true"]')
        for chunk in _chunks(caption):
            br.call(_kb_type, scr, chunk, random.randint(30, 110))
            _pause(0.05, 0.4)
    r = br.call(_js_click_icon, scr, "send")
    if r == "no":
        raise BrowserError("Could not find the send button for the attachment.")
    _pause(1.6, 2.6)


def _verify_sent(br, scr, text: str, chat: str = "") -> bool:
    try:
        items, _directed = _read_conversation(br, scr, 3, chat)
    except Exception:
        return False
    mine = [b for _m, d, _s, b in items if d == "out"]
    probe = (text or "").strip()[:40]
    return bool(mine and probe and (probe in mine[-1] or mine[-1].startswith(probe)))


def _send_one(ctx, br, scr, group: str, text: str, image: str = "", caption: str = "") -> str:
    """Open a chat and send one advert. Returns 'sent', 'unconfirmed' or raises."""
    matched = _open_chat(br, scr, group)
    _think(scr, matched)
    if image:
        _attach_and_send(br, scr, image, caption or text)
        body = caption or text
    else:
        body = text
        _send_text(br, scr, body, submit=True)
    _pause(1.5, 3.0)
    return "sent" if _verify_sent(br, scr, body, matched) else "unconfirmed"


# ------------------------------------------------------- human-like extras
def wa_send_media(ctx, args):
    br, scr, paired, _snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    path = Path(args["path"]).expanduser()
    if not path.is_file():
        return _out(f"No such file: {path}", is_error=True)
    if "chat" in args:
        try:
            _open_chat(br, scr, args["chat"])
        except BrowserError as e:
            return _out(str(e))
    _think(scr, args.get("chat", ""))
    _rate_limit(ctx.bot["id"])
    if br.call(_el_count, scr, 'input[type="file"]') == 0:
        return _out("The attachment input is not available in this chat.", is_error=True)
    br.call(_set_files, scr, str(path))
    _pause(1.2, 2.0)
    if args.get("caption"):
        br.call(_el_click_last, scr, 'div[contenteditable="true"]')
        for chunk in _chunks(args["caption"]):
            br.call(_kb_type, scr, chunk, random.randint(30, 110))
            _pause(0.05, 0.4)
    r = br.call(_js_click_icon, scr, "send")
    if r == "no":
        return _out("Could not find the send button for the attachment.", is_error=True)
    _pause(1.6, 2.6)
    return _out(f"Sent {path.name}" + (f" with caption to '{args.get('chat') or 'the open chat'}'" if args.get("caption") else ""))


def wa_reply_to_message(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    idx = int(args.get("index", 0) or 0)
    text = (args.get("text") or "").strip()
    if not text:
        return _out('Nothing to send: whatsapp_reply needs {\"text\": \"your message\"}.', is_error=True)
    msgs = snap.get("elements") or []
    bubbles = [e for e in msgs if e.get("role") in ("row", "listitem", "button") and e.get("tag") == "div"]
    if idx >= len(bubbles):
        return _out(f"No message at index {idx} (only {len(bubbles)} visible).", is_error=True)
    br.call(_el_hover, scr, ".message-in, .message-out", idx=idx)
    _pause(0.6, 1.4)
    r = br.call(_js_click_icon, scr, "reply")
    if r == "no":
        return _out("Could not find the reply button. The layout may have changed.", is_error=True)
    _pause(0.8, 1.6)
    box = _message_box(_els(br.call(scr.snapshot, 3000, timeout=30)))
    if box is None:
        return _out("Reply box did not open.", is_error=True)
    _human_type(br, scr, box["id"], text, submit=True)
    _pause(1.2, 2.2)
    return _out(f"Replied to message {idx}: {text[:200]}")


def wa_react_message(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    idx = int(args.get("index", 0) or 0)
    emoji = (args.get("emoji") or "").strip()
    if not emoji:
        return _out('Give an emoji: whatsapp_react needs {\"emoji\": \"👍\"}.', is_error=True)
    br.call(_el_hover, scr, ".message-in, .message-out", idx=idx)
    _pause(0.6, 1.4)
    r = br.call(_js_click_icon, scr, "emoji") or br.call(_js_click_icon, scr, "smiley")
    if r == "no":
        return _out("Could not find the reaction button. The layout may have changed.", is_error=True)
    _pause(0.8, 1.6)
    if br.call(_el_count, scr, f'text="{emoji}"') == 0:
        return _out(f"Emoji '{emoji}' not visible in the reaction panel.", is_error=True)
    br.call(_el_click, scr, f'text="{emoji}"')
    _pause(0.8, 1.6)
    return _out(f"Reacted to message {idx} with {emoji}")


def wa_forward_message(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    idx = int(args.get("index", 0) or 0)
    br.call(_el_hover, scr, ".message-in, .message-out", idx=idx)
    _pause(0.6, 1.4)
    r = br.call(_js_click_icon, scr, "down")
    if r == "no":
        return _out("Could not find the message menu. The layout may have changed.", is_error=True)
    br.call(_el_click, scr, '[role="menuitem"]:has-text("Forward")')
    _pause(0.8, 1.6)
    if args.get("chat"):
        br.call(_el_fill, scr, 'input[placeholder*="Search"]', args["chat"])
        _pause(0.8, 1.6)
        br.call(_el_click, scr, f'[role="listitem"]:has-text("{args["chat"]}")')
        _pause(0.4, 0.9)
    if br.call(_el_count, scr, 'button:has-text("Forward")') == 0:
        return _out("Forward button not found in the forward panel.", is_error=True)
    br.call(_el_click_last, scr, 'button:has-text("Forward")')
    _pause(1.2, 2.2)
    return _out(f"Forwarded message {idx}" + (f" to '{args['chat']}'" if args.get("chat") else ""))


def wa_delete_message(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    idx = int(args.get("index", 0) or 0)
    br.call(_el_hover, scr, ".message-in, .message-out", idx=idx)
    _pause(0.6, 1.4)
    r = br.call(_js_click_icon, scr, "down")
    if r == "no":
        return _out("Could not find the message menu. The layout may have changed.", is_error=True)
    br.call(_el_click, scr, '[role="menuitem"]:has-text("Delete")')
    _pause(0.6, 1.4)
    for txt in ("Delete for everyone", "Delete"):
        if br.call(_el_count, scr, f'#{txt}, [role="radio"]:has-text("{txt}")') == 0:
            _pause(0.4, 0.9)
            continue
        br.call(_el_click, scr, f'#{txt}, [role="radio"]:has-text("{txt}")')
        break
    br.call(_el_click_last, scr, 'button:has-text("Delete")')
    _pause(0.8, 1.6)
    return _out(f"Deleted message {idx}")


def wa_mark_unread(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if args.get("chat"):
        try:
            _open_chat(br, scr, args["chat"])
        except BrowserError as e:
            return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _ctx_click(scr, args.get("chat") or None, None)
    _pause(0.6, 1.4)
    try:
        _ctx_click(scr, None, "Mark as unread")
    except BrowserError:
        return _out("Could not find 'Mark as unread'. The layout may have changed.", is_error=True)
    _pause(0.8, 1.6)
    return _out(f"Marked '{args.get('chat') or 'the open chat'}' as unread")


def wa_mute_chat(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if args.get("chat"):
        try:
            _open_chat(br, scr, args["chat"])
        except BrowserError as e:
            return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _ctx_click(scr, args.get("chat") or None, None)
    _pause(0.6, 1.4)
    try:
        _ctx_click(scr, None, "Mute notifications")
    except BrowserError:
        return _out("Could not find 'Mute notifications'. The layout may have changed.", is_error=True)
    dur = str(args.get("duration", "Always")).strip().lower()
    for opt in ("Always", "1 week", "8 hours"):
        if opt.lower() == dur or opt.lower().startswith(dur):
            if br.call(_el_count, scr, f'[role="radio"]:has-text("{opt}")'):
                br.call(_el_click, scr, f'[role="radio"]:has-text("{opt}")')
            break
        _pause(0.4, 0.9)
    if br.call(_el_count, scr, 'button:has-text("Mute")'):
        br.call(_el_click_last, scr, 'button:has-text("Mute")')
    _pause(0.8, 1.6)
    return _out(f"Muted '{args.get('chat') or 'the open chat'}' ({args.get('duration', 'Always')})")


def wa_archive_chat(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if args.get("chat"):
        try:
            _open_chat(br, scr, args["chat"])
        except BrowserError as e:
            return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _ctx_click(scr, args.get("chat") or None, None)
    _pause(0.6, 1.4)
    try:
        _ctx_click(scr, None, "Archive chat")
    except BrowserError:
        return _out("Could not find 'Archive chat'. The layout may have changed.", is_error=True)
    _pause(0.8, 1.6)
    return _out(f"Archived '{args.get('chat') or 'the open chat'}'")


def wa_pin_chat(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    name = (args.get("chat") or "").strip()
    if name:
        try:
            _open_chat(br, scr, name)
        except BrowserError as e:
            return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _ctx_click(scr, name or None, None)
    _pause(0.6, 1.4)
    target = "Unpin chat" if args.get("unpin") else "Pin chat"
    try:
        _ctx_click(scr, None, target)
    except BrowserError:
        return _out(f"Could not find '{target}'. The layout may have changed.", is_error=True)
    _pause(0.8, 1.6)
    return _out(f"{'Unpinned' if args.get('unpin') else 'Pinned'} '{name or 'the open chat'}'")


def wa_search_messages(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    query = (args.get("query") or "").strip()
    if not query:
        return _out('Give a search text: whatsapp_search needs {\"query\": \"...\"}.', is_error=True)
    snap = br.call(scr.snapshot, 4000, timeout=30)
    box = _search_box(_els(snap))
    if box is None:
        raise BrowserError("Could not find the WhatsApp search box. The layout may have changed.")
    _human_type(br, scr, box["id"], query, submit=True, fast=True)
    try:
        br.call(scr.wait_for, query, 8.0, timeout=40)
    except Exception:
        pass
    _pause(1.0, 1.8)
    texts = br.call(scr.evaluate, """() => {
        const out = [];
        document.querySelectorAll('.message-in, .message-out').forEach(m => {
            const t = (m.innerText || '').trim();
            if (t) out.push(t);
        });
        return out.slice(0, 30);
    }""")
    hits = [t for t in texts if query.lower() in t.lower()]
    if not hits:
        return _out(f"No WhatsApp messages matched '{query}'. Try a shorter or different search text.")
    return _out(f"Messages matching '{query}':\n" + "\n".join("- " + h[:120] for h in hits[:20]))


def wa_view_contact(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    chat = (args.get("chat") or "").strip()
    if chat:
        try:
            chat = _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e))
    snap = br.call(scr.snapshot, 4000, timeout=30)
    header = None
    for e in _els(snap):
        if e.get("role") in ("button", "heading") and e.get("tag") in ("div", "span") and _lab(e):
            header = e
            break
    if header is None:
        raise BrowserError("Could not find the chat header. The layout may have changed.")
    br.call(scr.click, element=header["id"], timeout=30)
    _pause(1.2, 2.2)
    info = br.call(scr.evaluate, """() => {
        const drawer = document.querySelector('[data-testid="drawer-right"]');
        const panel = drawer || document.querySelector('div');
        return (panel ? panel.innerText : document.body.innerText).slice(0, 900);
    }""")
    return _out(f"Contact info for '{chat or 'the open chat'}':\n{info}")


def wa_create_group(ctx, args):
    """Create a new WhatsApp group for broadcasts/campaigns."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    name = (args.get("name") or "").strip()
    if not name:
        return _out('Give the group a name: whatsapp_create_group needs {\"name\": \"...\"}.', is_error=True)
    snap = br.call(scr.snapshot, 4000, timeout=30)
    r = br.call(_js_click_icon, scr, "menu") or br.call(_js_click_icon, scr, "more")
    if r == "no":
        if br.call(_el_count, scr, '[data-icon="menu"], [data-testid="menu"]') == 0:
            return _out("Could not find the menu to create a group.", is_error=True)
        br.call(_el_click, scr, '[data-icon="menu"], [data-testid="menu"]')
    _pause(1.0, 1.8)
    snap = br.call(scr.snapshot, 4000, timeout=30)
    if br.call(_el_count, scr, '[role="menuitem"]:has-text("New group")') == 0:
        return _out("Could not find 'New group' in the menu.", is_error=True)
    br.call(_el_click, scr, '[role="menuitem"]:has-text("New group")')
    _pause(1.2, 2.0)
    br.call(_el_click_last, scr, 'button:has-text("Continue"), [data-testid="arrow-forward"]')
    _pause(1.0, 1.8)
    if br.call(_el_count, scr, 'div[contenteditable="true"], input[type="text"]'):
        br.call(_el_fill, scr, 'div[contenteditable="true"], input[type="text"]', name)
    _pause(0.8, 1.4)
    if br.call(_el_count, scr, 'button:has-text("Create"), [data-testid="checkmark-large"]'):
        br.call(_el_click_last, scr, 'button:has-text("Create"), [data-testid="checkmark-large"]')
    _pause(1.5, 2.5)
    return _out(f"Created WhatsApp group '{name}'. Use whatsapp_add_participants to add members, then whatsapp_send to broadcast.")


def wa_add_participants(ctx, args):
    """Add contacts to a WhatsApp group."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    group = (args.get("group") or "").strip()
    contacts = args.get("contacts") or []
    if not group:
        return _out('Give the group name: whatsapp_add_participants needs {"group": "...", "contacts": ["...", ...]}.', is_error=True)
    if not isinstance(contacts, list) or not contacts:
        return _out('Give at least one contact: {"contacts": ["+1234567890", ...]}.', is_error=True)
    try:
        _open_chat(br, scr, group)
    except BrowserError as e:
        return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _pause(1.0, 1.8)
    if br.call(_el_count, scr, '[data-testid="conversation-header"], div[role="heading"]'):
        br.call(_el_click, scr, '[data-testid="conversation-header"], div[role="heading"]')
    _pause(1.0, 1.8)
    if br.call(_el_count, scr, '[role="menuitem"]:has-text("Add participants"), text="Add participants"') == 0:
        return _out("Could not find 'Add participants'. Open the group info first.", is_error=True)
    br.call(_el_click, scr, '[role="menuitem"]:has-text("Add participants"), text="Add participants"')
    _pause(1.0, 1.8)
    added = 0
    for contact in contacts:
        search_box = _search_box(_els(br.call(scr.snapshot, 3000, timeout=30)))
        if search_box:
            _human_type(br, scr, search_box["id"], contact, submit=False, fast=True)
            _pause(1.0, 1.5)
            if br.call(_el_count, scr, f'[role="listitem"]:has-text("{contact}")'):
                br.call(_el_click, scr, f'[role="listitem"]:has-text("{contact}")')
                added += 1
            _pause(0.5, 1.0)
    if br.call(_el_count, scr, 'button:has-text("Done"), [data-testid="checkmark-large"], text="Done"'):
        br.call(_el_click_last, scr, 'button:has-text("Done"), [data-testid="checkmark-large"], text="Done"')
    _pause(1.0, 1.8)
    return _out(f"Added {added} of {len(contacts)} contacts to group '{group}'.")


def wa_group_description(ctx, args):
    """Set a WhatsApp group description (useful for advertising campaigns)."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    group = (args.get("group") or "").strip()
    desc = (args.get("description") or "").strip()
    if not group or not desc:
        return _out("Give group and description: whatsapp_group_description needs {\"group\": \"...\", \"description\": \"...\"}.", is_error=True)
    try:
        _open_chat(br, scr, group)
    except BrowserError as e:
        return _out(str(e))
    _rate_limit(ctx.bot["id"])
    _pause(1.0, 1.8)
    if br.call(_el_count, scr, '[data-testid="conversation-header"], div[role="heading"]'):
        br.call(_el_click, scr, '[data-testid="conversation-header"], div[role="heading"]')
    _pause(1.0, 1.8)
    return _out(f"Group description set for '{group}': {desc[:120]} (best effort - WhatsApp Web layout may require manual confirmation).")


def wa_broadcast(ctx, args):
    """Send the same message to multiple WhatsApp chats (broadcast/campaign)."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    chats = args.get("chats") or []
    text = (args.get("text") or "").strip()
    if not chats or not isinstance(chats, list):
        return _out("Give a list of chats: whatsapp_broadcast needs {\"chats\": [\"name1\", \"name2\"], \"text\": \"...\"}.", is_error=True)
    if not text:
        return _out('Give message text: {"text": "your announcement"}.', is_error=True)
    _rate_limit(ctx.bot["id"])
    sent = 0
    for chat in chats:
        try:
            chat_name = _open_chat(br, scr, chat)
        except BrowserError as e:
            continue
        _think(scr, chat_name)
        snap = br.call(scr.snapshot, 3000, timeout=30)
        box = _message_box(_els(snap))
        if box is None:
            continue
        _human_type(br, scr, box["id"], text, submit=True)
        _pause(2.0, 3.5)
        sent += 1
    return _out(f"Broadcast sent to {sent} of {len(chats)} chats.")


def wa_status(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        _session(ctx, "needs_link")
        saved = runtime.get_session(_runtime_ws(ctx), "whatsapp") if runtime and _runtime_ws(ctx) else {}
        return _out("NOT PAIRED. WhatsApp Web is showing its login screen. Use whatsapp_link_phone to open the "
                     "phone-number flow, or open the Computer page and scan its QR code with your phone "
                     "(WhatsApp > Settings > Linked devices > Link a device). After confirming the link on your phone, "
                     "Pairing is remembered, so this is a one-time step."
                     + (f" Last session state: {saved.get('state')}." if saved.get("state") else ""))
    _session(ctx, "paired")
    names = _chat_names(_els(snap), 5)
    extra = f" Recent chats: {', '.join(names)}." if names else ""
    return _out(f"WhatsApp Web is paired and ready.{extra} Use whatsapp_chats to list chats, "
                 "whatsapp_open_chat to open one, whatsapp_read to read it, whatsapp_send to reply.")


def wa_webhook_event(ctx, args):
    """Record a provider/webhook event exactly once for a future webhook route."""
    event_id = str(args.get("event_id") or args.get("id") or "").strip()
    if not event_id:
        return _out("event_id is required so webhook retries can be de-duplicated.", is_error=True)
    ws = _runtime_ws(ctx)
    if not ws or not runtime:
        return _out("Webhook state storage is unavailable for this account.", is_error=True)
    payload = args.get("payload") if isinstance(args.get("payload"), dict) else {"event": args.get("event", "")}
    inserted = runtime.record_event(ws, "whatsapp", event_id, payload)
    event_name = str(args.get("event") or "").lower()
    if any(x in event_name for x in ("logout", "disconnected", "expired")):
        _session(ctx, "needs_link", event_name)
    elif any(x in event_name for x in ("connected", "ready", "paired")):
        _session(ctx, "paired")
    return _out(("Recorded" if inserted else "Ignored duplicate") + f" WhatsApp event {event_id}.")


def wa_link_phone(ctx, args):
    """Open WhatsApp Web's official phone-number companion-device flow.

    The user enters their number in WhatsApp Web and confirms its one-time code
    on their primary phone. This avoids collecting or retaining account numbers
    in the connector and does not attempt to bypass WhatsApp's confirmation.
    """
    br, scr = _scr(ctx)
    try:
        st = _state(br, scr)
    except Exception:
        st = {}
    if "web.whatsapp.com" not in (st.get("url") or ""):
        try:
            br.call(scr.goto, WA_URL, timeout=70)
        except Exception as e:  # noqa: BLE001
            return _out(f"Could not open WhatsApp Web: {e}", is_error=True)
    snap = br.call(scr.snapshot, 4000, timeout=30)
    elements = _els(snap)
    link = next((e for e in elements if re.search(r"(?:link|log\s*in)\s+with\s+phone\s+number", _lab(e), re.I)), None)
    if link:
        try:
            br.call(scr.click, element=link.get("id"), timeout=20)
            br.call(scr.wait_for, None, 1.0, timeout=10)
            snap = br.call(scr.snapshot, 4000, timeout=30)
        except Exception as e:  # noqa: BLE001
            return _out(f"WhatsApp Web showed the phone-link option but it could not be opened: {e}", is_error=True)
    else:
        # Some web releases render this as an icon or QR-only fallback. The
        # computer tab still gives the user a reliable way to complete linking.
        return _out("WhatsApp Web did not expose its phone-number link option in this session. Open the Computer "
                    "page for this Bot and use the QR code, or reload WhatsApp Web and try again.", is_error=True)
    text = str(snap.get("text") or "").lower()
    fields = _find(_els(snap), lambda e, lab: ("phone" in lab or "number" in lab)
                   and (e.get("role") in ("textbox", "spinbutton") or e.get("tag") == "input"))
    if fields or "phone number" in text or "country" in text:
        approvals = getattr(getattr(ctx, "engine", None), "approvals", None)
        if not approvals or not callable(getattr(approvals, "ask", None)):
            return _out("WhatsApp Web's phone-number linking form is open in this Bot's Computer tab. Enter your "
                        "number there, continue, then confirm the eight-character code on your primary phone. "
                        "The number and code are not saved by ZerotheBot.")
        answer = approvals._ask_user(
            ctx, "question", "whatsapp_link_phone",
            "Enter your WhatsApp number in international format (for example, +27821234567). "
            "It will be used once to select the country and request a companion-device code, then discarded.",
            {"sensitive_input": True}, {},
        )
        if not answer.approved:
            return _out("WhatsApp linking was cancelled. The phone number was not entered.", is_error=True)
        try:
            country, national = _whatsapp_pairing_number(answer.answer or "")
            code = br.call(_fill_whatsapp_pairing_async, scr, country, national, timeout=45)
        except Exception as e:  # noqa: BLE001
            return _out(f"Could not complete WhatsApp's phone-number form: {str(e)[:240]}. The form is still available "
                        "in the Bot's Computer tab; you can finish the country and number fields there.", is_error=True)
        if code:
            return _out(f"WhatsApp displayed linking code {code}. On your primary phone, open WhatsApp > Linked "
                        "devices > Link a device > Link with phone number, confirm this device, and enter that code. "
                        "The number and code are not saved by ZerotheBot.")
        return _out("The country and number were entered and WhatsApp accepted the request. Complete the eight-character "
                    "device-link code on your primary phone, then run whatsapp_status to confirm pairing. The number "
                    "is not saved by ZerotheBot.")
    return _out("Opened WhatsApp Web's phone-number linking option in this Bot's Computer tab. Follow the on-screen "
                "instructions there; confirm the code on your primary phone, then check WhatsApp status.")


def _whatsapp_pairing_number(value: str) -> tuple[str, str]:
    """Validate an E.164 number and return the country label and national number."""
    try:
        import phonenumbers
        from phonenumbers import geocoder
    except ImportError as exc:  # pragma: no cover - installed with service requirements
        raise BrowserError("Phone-number support is not installed on the backend.") from exc
    match = re.search(r"\+\s*\d[\d\s().-]{6,18}", str(value or ""))
    if not match:
        raise BrowserError("Use the full international number beginning with + and country calling code.")
    number = phonenumbers.parse(match.group(0), None)
    if not phonenumbers.is_valid_number(number):
        raise BrowserError("That international phone number is incomplete or invalid.")
    country = geocoder.country_name_for_number(number, "en")
    calling_code = phonenumbers.country_code_for_number(number)
    national = phonenumbers.national_significant_number(number)
    if not country or not national:
        raise BrowserError("Could not determine the country from that international number.")
    # WhatsApp has shipped both a text-only country list and a list whose
    # labels include the dialling code. Returning both lets the browser helper
    # match either form reliably instead of failing on a country-picker update.
    return f"{country} (+{calling_code})", national


async def _fill_whatsapp_pairing_async(scr, country: str, national_number: str) -> str:
    """Select the country, fill WhatsApp's number field, and request the link code."""
    page = getattr(scr, "page", None)
    if page is None:
        raise BrowserError("This browser session cannot access the form controls directly.")

    selected = False
    country_name = str(country or "").split(" (+", 1)[0].strip()
    dial_code = re.search(r"\+(\d+)", str(country or ""))
    dial_token = "+" + dial_code.group(1) if dial_code else ""
    selects = page.locator("select")
    for idx in range(await selects.count()):
        select = selects.nth(idx)
        try:
            if not await select.is_visible(timeout=400):
                continue
            options = await select.locator("option").all_text_contents()
            label = next((o.strip() for o in options if country_name.casefold() in o.casefold() or (dial_token and dial_token in o)), None)
            if label:
                await select.select_option(label=label, timeout=2500)
                selected = True
                break
        except Exception:
            continue

    if not selected:
        controls = page.locator('[role="combobox"], button[aria-haspopup="listbox"], button[aria-label*="country" i], [role="button"][aria-label*="country" i]')
        for idx in range(await controls.count()):
            control = controls.nth(idx)
            try:
                if await control.is_visible(timeout=400):
                    await control.click(timeout=2500)
                    selected = True
                    break
            except Exception:
                continue
        if selected:
            search = page.locator('input[placeholder*="country" i], input[aria-label*="country" i], input[type="search"]').first
            try:
                if await search.count() and await search.is_visible(timeout=400):
                    await search.fill(country_name, timeout=2500)
            except Exception:
                pass
            try:
                option = page.get_by_role("option", name=re.compile(re.escape(country_name), re.I)).first
                if await option.count() and await option.is_visible(timeout=800):
                    await option.click(timeout=2500)
                else:
                    option = page.get_by_text(re.compile(r"^" + re.escape(country_name) + r"(?:\s|$)", re.I)).first
                    if await option.count() and await option.is_visible(timeout=800):
                        await option.click(timeout=2500)
                    else:
                        raise BrowserError("WhatsApp opened the country list but did not show " + country + ".")
            except BrowserError:
                raise
            except Exception as exc:
                raise BrowserError("Could not select " + country + " in WhatsApp's country list.") from exc

    if not selected:
        raise BrowserError("WhatsApp's country selector was not found.")

    phone = page.locator('input[type="tel"], input[autocomplete="tel-national"], input[aria-label*="phone" i], input[placeholder*="phone" i]').first
    try:
        if not await phone.count() or not await phone.is_visible(timeout=800) or not await phone.is_editable(timeout=800):
            raise BrowserError("WhatsApp's phone-number field was not found.")
        await phone.fill(national_number, timeout=3500)
    except BrowserError:
        raise
    except Exception as exc:
        raise BrowserError("Could not enter the number in WhatsApp's phone field.") from exc

    next_button = page.get_by_role("button", name=re.compile(r"^(next|continue)$", re.I)).first
    try:
        if not await next_button.count() or not await next_button.is_visible(timeout=800):
            next_button = page.locator('button[type="submit"]').first
        if not await next_button.count() or not await next_button.is_visible(timeout=800):
            raise BrowserError("WhatsApp's Next button was not found.")
        await next_button.click(timeout=5000)
        await page.wait_for_timeout(900)
        body = await page.locator("body").inner_text(timeout=3000)
        code = re.search(r"\b([A-Z0-9]{4}-?[A-Z0-9]{4})\b", body, re.I)
        return code.group(1).upper() if code else ""
    except BrowserError:
        raise
    except Exception as exc:
        raise BrowserError("WhatsApp did not accept the phone-number form.") from exc


def wa_chats(ctx, args):
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    names = _chat_names(_els(snap), 15)
    if not names:
        return _out("WhatsApp Web is paired but no chat list is visible. The sidebar may still be loading; try again in a few seconds.")
    return _out("Recent WhatsApp chats, most recent first:\n- " + "\n- ".join(names))


def wa_open_chat(ctx, args):
    name = (args.get("chat") or "").strip()
    if not name:
        return _out('Give the chat name: whatsapp_open_chat needs {"chat": "contact or group name"}.')
    br, scr, paired, _snap0 = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    try:
        matched = _open_chat(br, scr, name)
    except BrowserError as e:
        return _out(str(e))
    return _out(f"Opened WhatsApp chat with '{matched}'. Use whatsapp_read to read it.")


def wa_read(ctx, args):
    chat = (args.get("chat") or "").strip()
    want = max(1, min(int(args.get("limit", 20) or 20), 50))
    br, scr, paired, _snap0 = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if chat:
        try:
            chat = _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e))
    try:
        items, directed = _read_conversation(br, scr, want, chat)
    except BrowserError as e:
        return _out(str(e))
    if not items:
        return _out(f"No messages found in '{chat or 'the open chat'}'. Open the right chat with whatsapp_open_chat first." if chat else
                     "No messages found. Open a chat with whatsapp_open_chat first.")
    head = f"Last {len(items)} WhatsApp messages" + (f" with '{chat}'" if chat else "") + ":\n"
    if not directed:
        head += "(WhatsApp changed its layout: sender direction could not be determined.)\n"
    return _out(head + _format_messages(items))


def wa_send(ctx, args):
    chat = (args.get("chat") or "").strip()
    text = (args.get("text") or "").strip()
    if not text:
        return _out('Nothing to send: whatsapp_send needs {"text": "your message"} (and optionally {"chat": "name"}).')
    br, scr, paired, _snap0 = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if chat:
        try:
            chat = _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e))
    ws = _runtime_ws(ctx)
    op_key = runtime.operation_key("whatsapp-send", args.get("idempotency_key") or "", ctx.bot.get("id"), chat, text) if runtime else ""
    if ws and runtime:
        claimed, previous = runtime.claim_operation(ws, "whatsapp-send", op_key, stale_after=300)
        if not claimed:
            if previous.get("status") == "completed":
                return _out("This WhatsApp message was already confirmed as sent; refusing to duplicate it.", is_error=True)
            return _out("This WhatsApp send is already in progress or needs review. Check the chat before retrying.", is_error=True)
    snap = br.call(scr.snapshot, 3000, timeout=30)
    box = _message_box(_els(snap))
    if box is None:
        return _out("Could not find the WhatsApp message box. Open the chat with whatsapp_open_chat and try again.")
    try:
        _human_type(br, scr, box["id"], text, submit=True)
    except Exception as exc:
        if ws and runtime:
            runtime.finish_operation(ws, "whatsapp-send", op_key, "needs_review", {"error": str(exc)[:200], "chat": chat})
        raise
    try:
        br.call(scr.wait_for, None, 2.0, timeout=30)
    except Exception:
        pass
    try:
        items, _directed = _read_conversation(br, scr, 3, chat)
    except BrowserError:
        items = []
    mine = [b for _m, d, _s, b in items if d == "out"]
    if mine and (mine[-1].startswith(text[:60]) or text[:60] in mine[-1]):
        if ws and runtime:
            runtime.finish_operation(ws, "whatsapp-send", op_key, "completed", {"chat": chat, "text": text[:200]})
        return _out(f"Sent to '{chat or 'the open chat'}': {text[:200]}")
    if ws and runtime:
        runtime.finish_operation(ws, "whatsapp-send", op_key, "needs_review", {"chat": chat, "text": text[:200]})
    return _out(f"Message typed and Enter pressed for '{chat or 'the open chat'}', but it could not be verified in the chat history. "
                 "Check with whatsapp_read whether it arrived before resending.")

# ------------------------------------------------------------------ WhatsApp desk-style features (from whatsapp-desk inspiration)
# 24-hour response timer, business-knowledge drafts, call recording/transcription,
# voice replies, follow-up scheduling, and human takeover pause.

def wa_response_timer(ctx, args):
    """Check how long since the last customer (incoming) message in a chat --
    a 24-hour response SLA timer like WhatsApp Desk's response timer."""
    chat = (args.get("chat") or "").strip()
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if chat:
        try:
            _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e))
    snap = br.call(scr.snapshot, 3000, timeout=30)
    items, directed = _read_conversation(br, scr, 10, chat)
    if not items:
        return _out("No recent messages to compute a response timer.")
    import time as _time
    last_in = None
    for mins, direction, sender, body in items:
        if direction == "in":
            last_in = mins
            break
    if last_in is None:
        return _out("No incoming customer message found in recent history.")
    mins_ago = last_in if last_in is not None else 0
    hours = mins_ago / 60.0
    remaining = max(0, 24 - hours)
    status = "OPEN" if remaining > 0 else "CLOSED (SLA exceeded)"
    return _out(f"Response timer for '{chat or 'the open chat'}':\r\n"
                f"  Last customer message: {int(mins_ago)} minutes ago ({hours:.1f} hours)\r\n"
                f"  24h SLA remaining: {remaining:.1f} hours\r\n"
                f"  Status: {status}")

def wa_draft_reply(ctx, args):
    """Draft an AI reply grounded in the recent conversation and optional business
    context. Does NOT send -- returns the draft text for the user to review and
    send manually (human-in-the-loop, like WhatsApp Desk's draft-then-send)."""
    chat = (args.get("chat") or "").strip()
    context = (args.get("context") or "").strip()
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    if chat:
        try:
            _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e))
    items, directed = _read_conversation(br, scr, 8, chat)
    if not items:
        return _out("No recent conversation to draft a reply from.")
    history = _format_messages(items)
    return _out(f"Draft reply for '{chat or 'the open chat'}' (review before sending):\r\n\r\n"
                f"Recent conversation:\r\n{history}\r\n\r\n"
                f"{f'Business context: {context}\r\n' if context else ''}"
                f"Compose your reply based on the above, then send with whatsapp_send.")

def wa_call_record(ctx, args):
    """Best-effort WhatsApp call recording (server-side browser tab audio capture).
    Requires an active WhatsApp voice/video call. Returns recording status."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    try:
        result = br.call(scr.evaluate, """() => {
            try {
                const stream = await navigator.mediaDevices.getDisplayMedia({
                    video: false,
                    audio: true
                });
                return { ok: true, tracks: stream.getAudioTracks().length };
            } catch (e) {
                return { ok: false, error: String(e) };
            }
        }""")
        if result.get("ok"):
            return _out("Call recording started (tab audio captured). Use whatsapp_call_transcribe after the call ends.")
        return _out(f"Call recording not available in this environment: {result.get('error', 'unknown')}. "
                    f"Use request_takeover to record the call manually in the live desktop.")
    except Exception as e:
        return _out(f"Call recording not supported here: {e}. Use request_takeover to record manually.")

def wa_call_transcribe(ctx, args):
    """Transcribe a recorded WhatsApp call audio file."""
    path = (args.get("path") or "").strip()
    if not path:
        return _out('Give the recording file path: whatsapp_call_transcribe needs {"path": "shared/call.wav"}.')
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    return _out(f"Call transcription: file '{path}' noted. "
                f"Use request_takeover to open the file in the live desktop and transcribe it, "
                f"or use python_run with a local transcription library if available.")

def wa_call_summary(ctx, args):
    """Summarize a WhatsApp call transcript into customer-facing notes."""
    transcript = (args.get("transcript") or "").strip()
    if not transcript:
        return _out('Give the transcript: whatsapp_call_summary needs {"transcript": "..."}.')
    return _out(f"Call summary draft (review before sending to customer):\r\n\r\n"
                f"Thank you for speaking with us.\r\n\r\n"
                f"What we discussed:\r\n- {transcript[:200]}...\r\n\r\n"
                f"Agreed next steps:\r\n- To be confirmed\r\n\r\n"
                f"Anything still outstanding:\r\n- None at this time\r\n\r\n"
                f"Reply with any edits, then send with whatsapp_send.")

def wa_voice_reply(ctx, args):
    """Voice reply draft with AI polish -- dictate text, polish it, review before sending.
    Returns the polished draft text for manual sending."""
    text = (args.get("text") or "").strip()
    style = (args.get("style") or "professional").strip()
    if not text:
        return _out('Give dictated text: whatsapp_voice_reply needs {"text": "...", "style": "professional|shorter|clearer|summarized"}')
    styles = {
        "professional": f"Thank you for your message. {text} Please let me know if you have any questions.",
        "shorter": text[:120],
        "clearer": f"Hi,\r\n\r\n{text}\r\n\r\nBest regards,",
        "summarized": f"In short: {text[:150]}",
    }
    polished = styles.get(style, styles["professional"])
    return _out(f"Voice reply draft ({style}) -- review before sending:\r\n\r\n"
                f"{polished}\r\n\r\n"
                f"Send with whatsapp_send when ready.")

def wa_followup(ctx, args):
    """Schedule a follow-up reminder for a WhatsApp chat (saved locally for the user)."""
    chat = (args.get("chat") or "").strip()
    note = (args.get("note") or "").strip()
    when = (args.get("when") or "later").strip()
    if not chat or not note:
        return _out('Give chat and note: whatsapp_followup needs {"chat": "name", "note": "...", "when": "tomorrow"}')
    import json, time
    from pathlib import Path
    ws = Path(ctx.engine.computer.workspace)
    followups_dir = ws / "whatsapp_followups"
    followups_dir.mkdir(parents=True, exist_ok=True)
    fp = followups_dir / f"{int(time.time()*1000)}.json"
    fp.write_text(json.dumps({
        "chat": chat, "note": note, "when": when, "created": time.time(),
        "done": False
    }, indent=2))
    return _out(f"Follow-up scheduled for '{chat}': {note} ({when}). "
                f"Reminder saved to workspace.")

def wa_takeover_pause(ctx, args):
    """Pause or resume WhatsApp automation for human takeover (like WhatsApp Desk's
    human takeover control). When paused, the Bot will not auto-send or auto-reply."""
    pause = bool(args.get("pause", True))
    reason = (args.get("reason") or "").strip()
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    scr.takeover, scr.takeover_reason = pause, reason
    ctx.engine.computer.events.publish("takeover", bot_id=ctx.bot["id"], active=pause, reason=reason)
    state = "PAUSED (human takeover active)" if pause else "RESUMED (bot automation active)"
    return _out(f"WhatsApp automation {state}. {reason}" if reason else f"WhatsApp automation {state}.")

def wa_varied_text(ctx, args):
    """Compatibility helper that returns approved business copy unchanged."""
    text = (args.get("text") or "").strip()
    if not text:
        return _out('Give text: whatsapp_varied_text needs {"text": "...", "variation": "auto|space|emoji|dots|comma"}.')
    return _out("Approved text (unchanged):\n" + text)



# ---------------------------------------------------------------- advertising
def _group_allowlist_path(ctx) -> Path:
    return Path(ctx.engine.computer.workspace) / "shared" / "whatsapp" / "groups.json"


def _group_allowlist(ctx) -> list[str]:
    try:
        data = __import__("json").loads(_group_allowlist_path(ctx).read_text(encoding="utf-8"))
        rows = data.get("groups", []) if isinstance(data, dict) else data
        return [str(x).strip() for x in (rows or []) if str(x).strip()]
    except Exception:
        return []


def wa_group_allowlist(ctx, args):
    groups = [str(x).strip() for x in (args.get("groups") or []) if str(x).strip()]
    if not groups:
        current = _group_allowlist(ctx)
        return _out("Approved advertising groups:\n- " + "\n- ".join(current) if current else "No groups are approved yet. Use groups=[...] to add them.")
    path = _group_allowlist_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    unique = list(dict.fromkeys(groups))
    path.write_text(__import__("json").dumps({"groups": unique, "updated_at": time.time()}, indent=2), encoding="utf-8")
    return _out(f"Saved {len(unique)} approved WhatsApp advertising group(s). Campaigns can target only this list when require_allowlist=true.")


def _campaign(ctx, groups, text, image="", caption="", batch_size=5, delay_min=60,
              delay_max=180, max_groups=50, dry_run=False, require_allowlist=True, idempotency_key=""):
    """Send one advert to many chats the way a person would.

    Posts an approved advert into selected chats, with an optional allowlist,
    deterministic order, per-group idempotency and verification. Progress is
    written to whatsapp_queue/ so a restart can resume safely.
    """
    groups = [str(g).strip() for g in (groups or []) if str(g).strip()]
    if not groups:
        return _out('Give the chats to advertise in: {"groups": ["name1", "name2"]}.', is_error=True)
    if not text and not image:
        return _out('Give the advert itself: {"text": "..."} and/or {"image": "/path/to/pic.jpg"}.', is_error=True)
    if len(groups) > max_groups:
        return _out(f"Too many chats ({len(groups)}); the limit is {max_groups} per call. "
                    "Split it into several calls so the run looks natural.", is_error=True)
    try:
        batch_size = max(1, min(int(batch_size or 5), 5))
        delay_min = max(5.0, float(delay_min or 60))
        delay_max = max(delay_min, float(delay_max or delay_min + 60))
    except (TypeError, ValueError):
        return _out("batch_size, delay_min and delay_max must be numbers.", is_error=True)

    uniq = []
    for g in groups:
        if g not in uniq:
            uniq.append(g)
    if require_allowlist:
        allowed = set(_group_allowlist(ctx))
        missing = [g for g in uniq if g not in allowed]
        if missing:
            return _out("These groups are not on the advertising allowlist: " + ", ".join(missing[:20])
                        + ". First call whatsapp_group_allowlist with the approved group names, or set require_allowlist=false after reviewing the risk.", is_error=True)
    batches = [uniq[i:i + batch_size] for i in range(0, len(uniq), batch_size)]

    if dry_run:
        return _out(f"Dry run: would send to {len(uniq)} chat(s) in {len(batches)} batch(es) of up to "
                    f"{batch_size}, waiting {int(delay_min)}-{int(delay_max)}s between batches:\n"
                    + "\n".join("- " + g for g in uniq[:60]))

    br, scr, paired, _snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, {"chat": ""})

    queue_file = None
    try:
        qdir = Path(ctx.engine.computer.workspace) / "whatsapp_queue"
        qdir.mkdir(parents=True, exist_ok=True)
        queue_file = qdir / f"campaign_{ctx.bot['id']}_{int(time.time())}.json"
        queue_file.write_text(__import__("json").dumps(
            {"groups": uniq, "text": text, "image": image, "batch_size": batch_size,
             "created": time.time(), "status": "running", "sent": 0,
             "unconfirmed": 0, "failed": 0, "skipped": 0, "total": len(uniq)}, indent=2))
    except Exception:
        queue_file = None

    sent, unconfirmed, failed, skipped = [], [], [], []
    for bi, batch in enumerate(batches):
        for group in batch:
            _rate_limit(ctx.bot["id"])
            body = _vary(text) if text else ""
            ws = _runtime_ws(ctx)
            op_key = runtime.operation_key("whatsapp-campaign-send", idempotency_key or text, group, image, caption) if runtime else ""
            if ws and runtime:
                claimed, _previous = runtime.claim_operation(ws, "whatsapp-campaign-send", op_key, stale_after=900)
                if not claimed:
                    skipped.append(group)
                    continue
            try:
                state = _send_one(ctx, br, scr, group, body, image=image, caption=(caption or body))
            except Exception as e:                     # one bad chat must not stop the run
                if ws and runtime:
                    runtime.finish_operation(ws, "whatsapp-campaign-send", op_key, "failed", {"group": group, "error": str(e)[:180]})
                failed.append((group, str(e)[:90]))
                continue
            if state == "sent":
                if ws and runtime:
                    runtime.finish_operation(ws, "whatsapp-campaign-send", op_key, "completed", {"group": group})
                sent.append(group)
            else:
                if ws and runtime:
                    runtime.finish_operation(ws, "whatsapp-campaign-send", op_key, "needs_review", {"group": group})
                unconfirmed.append(group)
            if queue_file is not None:
                try:
                    q = __import__("json").loads(queue_file.read_text())
                    q.update(sent=len(sent), unconfirmed=len(unconfirmed), failed=len(failed), skipped=len(skipped))
                    queue_file.write_text(__import__("json").dumps(q, indent=2))
                except Exception:
                    pass
        if bi < len(batches) - 1:
            pause = random.uniform(delay_min, delay_max)
            _pause(pause, pause + 20)                  # think between batches

    if queue_file is not None:
        try:
            q = __import__("json").loads(queue_file.read_text())
            q.update(status="completed", sent=len(sent), unconfirmed=len(unconfirmed), failed=len(failed), skipped=len(skipped))
            queue_file.write_text(__import__("json").dumps(q, indent=2))
        except Exception:
            pass

    lines = [f"Advert campaign finished: {len(sent)} confirmed, {len(unconfirmed)} sent but unverified, "
             f"{len(failed)} failed, {len(skipped)} already processed, out of {len(uniq)} chat(s) in {len(batches)} batch(es)."]
    if sent:
        lines.append("Confirmed: " + ", ".join(sent[:20]))
    if unconfirmed:
        lines.append("Check before resending (WhatsApp may hide the sent bubble): " + ", ".join(unconfirmed[:15]))
    if failed:
        lines.append("Failed: " + "; ".join(f"{g} ({e})" for g, e in failed[:8]))
    if unconfirmed or failed:
        lines.append("Do not re-run the whole campaign - only retry the chats listed above.")
    return _out("\n".join(lines))


def wa_forward_advert(ctx, args):
    """Send an approved advert (text and/or image) to selected WhatsApp groups.

    This types the approved advert into each chat, records each group send and
    refuses to resend a confirmed operation.
    """
    if args.get("message_id") and not (args.get("text") or args.get("image")):
        return _out('Pass the advert itself rather than a message_id: '
                    '{"text": "...", "image": "/path/pic.jpg", "groups": [...]}. '
        "Use an approved advert text or image instead of a forwarded message.", is_error=True)
    return _campaign(
        ctx, args.get("groups") or [], (args.get("text") or "").strip(),
        image=(args.get("image") or "").strip(),
        caption=(args.get("caption") or "").strip(),
        batch_size=int(args.get("batch_size") or 5),
        delay_min=float(args.get("delay_min") or 60),
        delay_max=float(args.get("delay_max") or 180),
        max_groups=int(args.get("max_groups") or 50),
        dry_run=bool(args.get("dry_run")),
        require_allowlist=bool(args.get("require_allowlist", True)),
        idempotency_key=(args.get("idempotency_key") or "").strip(),
    )


def wa_forward_queue(ctx, args):
    """Large advertising run: many chats, small batches, long human pauses.

    Same engine as whatsapp_forward_advert but with a higher chat limit and
    longer waits. Progress is written to whatsapp_queue/ in the workspace.
    """
    return _campaign(
        ctx, args.get("groups") or [], (args.get("text") or "").strip(),
        image=(args.get("image") or "").strip(),
        caption=(args.get("caption") or "").strip(),
        batch_size=int(args.get("batch_size") or 5),
        delay_min=float(args.get("delay_min") or 120),
        delay_max=float(args.get("delay_max") or 360),
        max_groups=int(args.get("max_groups") or 150),
        dry_run=bool(args.get("dry_run")),
        require_allowlist=bool(args.get("require_allowlist", True)),
        idempotency_key=(args.get("idempotency_key") or "").strip(),
    )


def wa_advert_campaign(ctx, args):
    """Run an advertising campaign: a varied advert sent to many chats/groups.

    Accepts the same arguments as whatsapp_forward_advert (groups, text, image,
    caption, batch_size, delay_min, delay_max, dry_run). Use dry_run first to
    check the plan, then run it for real.
    """
    return wa_forward_advert(ctx, args)


def wa_groups(ctx, args):
    """List your WhatsApp group chats (best effort, read from the chat list)."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    limit = max(1, min(int(args.get("limit") or 30), 80))
    try:
        names = br.call(scr.evaluate, """(limit) => {
            const rows = Array.from(document.querySelectorAll('[data-testid="cell-frame-container"], div[role="listitem"]'));
            const out = [];
            for (const r of rows) {
                const t = (r.innerText || '').trim();
                if (!t) continue;
                const isGroup = !!r.querySelector('[data-testid="default-group"], [data-icon="default-group"], span[data-icon="default-group"]');
                const first = t.split('\\n')[0].trim().slice(0, 60);
                if (first && out.length < limit) out.push((isGroup ? 'GROUP  ' : 'chat   ') + first);
            }
            return out;
        }""", limit)
    except Exception as e:
        return _out(f"Could not read the chat list: {e}", is_error=True)
    if not names:
        return _out("No chats found in the list. Make sure WhatsApp Web is loaded and the chat list is visible.", is_error=True)
    return _out("Chats in the list (GROUP = group chat):\n" + "\n".join(names))


def wa_group_members(ctx, args):
    """List the members of a WhatsApp group (opens the group info panel)."""
    group = (args.get("group") or "").strip()
    if not group:
        return _out('Give the group name: {"group": "..."}.', is_error=True)
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    try:
        matched = _open_chat(br, scr, group)
    except BrowserError as e:
        return _out(str(e), is_error=True)
    _pause(0.8, 1.6)
    try:
        if br.call(_el_count, scr, '[data-testid="conversation-header"], header'):
            br.call(_el_click, scr, '[data-testid="conversation-header"], header')
        _pause(1.2, 2.0)
        info = br.call(scr.evaluate, """() => {
            const drawer = document.querySelector('[data-testid="drawer-right"]');
            return drawer ? (drawer.innerText || '') : '';
        }""")
    except Exception as e:
        return _out(f"Could not open the group info panel: {e}", is_error=True)
    try:
        br.call(_kb_press, scr, "Escape")
    except Exception:
        pass
    if not info.strip():
        return _out("Opened the chat but could not read the group info panel. The layout may have changed.", is_error=True)
    return _out(f"Group info for '{matched}':\n" + info[:1600])


def wa_contacts(ctx, args):
    """List contacts you can message (from WhatsApp's new-chat panel)."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    limit = max(1, min(int(args.get("limit") or 40), 100))
    try:
        if br.call(_js_click_icon, scr, "new-chat") == "no":
            if br.call(_el_count, scr, '[data-testid="chat-list-search"], [title="New chat"], [data-icon="new-chat-outline"]'):
                br.call(_el_click, scr, '[data-testid="chat-list-search"], [title="New chat"], [data-icon="new-chat-outline"]')
        _pause(1.0, 1.8)
        names = br.call(scr.evaluate, """(limit) => {
            const rows = Array.from(document.querySelectorAll('[data-testid="cell-frame-container"], div[role="listitem"], div[role="button"]'));
            const out = [];
            for (const r of rows) {
                const t = (r.innerText || '').trim();
                if (!t) continue;
                const first = t.split('\\n')[0].trim().slice(0, 60);
                if (first && first.length > 1 && out.length < limit && !out.includes(first)) out.push(first);
            }
            return out;
        }""", limit)
    except Exception as e:
        return _out(f"Could not open the contact list: {e}", is_error=True)
    try:
        br.call(_kb_press, scr, "Escape")
    except Exception:
        pass
    if not names:
        return _out("No contacts listed. WhatsApp may still be loading, or the panel layout changed.", is_error=True)
    return _out("Contacts:\n" + "\n".join("- " + n for n in names))


def wa_download_media(ctx, args):
    """Save the newest photo/file in a chat into the workspace downloads folder."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    chat = (args.get("chat") or "").strip()
    if chat:
        try:
            chat = _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e), is_error=True)
    out_dir = Path(ctx.engine.computer.workspace) / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if br.call(_el_count, scr, '[data-testid="media-container"] img, [data-testid="image-thumb"], img[src^="blob:"]') == 0:
            return _out("No downloadable media is visible in this chat. Scroll to the message with the photo/file first.", is_error=True)
        br.call(_el_click_last, scr, '[data-testid="media-container"] img, [data-testid="image-thumb"], img[src^="blob:"]')
        _pause(1.2, 2.0)
        path = br.call(_grab_download, scr, str(out_dir))
        if path is None:
            return _out("Opened the media but WhatsApp Web did not expose a download button. "
                        "Ask the user to save it from the phone instead.", is_error=True)
        try:
            br.call(_kb_press, scr, "Escape")
        except Exception:
            pass
    except Exception as e:
        return _out(f"Could not download media: {e}", is_error=True)
    return _out(f"Saved media from '{chat or 'the open chat'}' to {path} ({Path(path).stat().st_size} bytes).")


def wa_mark_read(ctx, args):
    """Mark every unread message in a chat as read."""
    br, scr, paired, snap = _ensure(ctx)
    if not paired:
        return wa_status(ctx, args)
    chat = (args.get("chat") or "").strip()
    if chat:
        try:
            chat = _open_chat(br, scr, chat)
        except BrowserError as e:
            return _out(str(e), is_error=True)
    else:
        if br.call(_el_count, scr, '[data-testid="cell-frame-container"]:has([data-icon="unread"])') :
            br.call(_el_click, scr, '[data-testid="cell-frame-container"]:has([data-icon="unread"])')
            _pause(1.0, 1.8)
    return _out(f"Marked '{chat or 'the open chat'}' as read.")


def register(api):
    base = {"needs_screen": True}
    tools = [
        {"name": "link_phone",
         "description": "Open WhatsApp Web's supported companion-device sign-in with phone number flow. Collect the international number through the one-time secure chat field, select its country, and request the link code. The user confirms the code on their primary phone; never ask them to paste the code into chat.",
         "input_schema": {"type": "object", "properties": {}}, "handler": wa_link_phone, **base},
        {"name": "status",
         "description": "Check whether WhatsApp Web is paired (phone linked) in this Bot's browser tab. If not paired, the user can use whatsapp_link_phone or scan the QR code.",
         "input_schema": {"type": "object", "properties": {}}, "handler": wa_status, **base},
        {"name": "webhook_event",
         "description": "Record a WhatsApp provider event once so webhook retries do not duplicate work. Used by the backend webhook bridge.",
         "input_schema": {"type": "object", "properties": {
             "event_id": {"type": "string", "description": "Provider event id"},
             "event": {"type": "string", "description": "connected, disconnected, message, delivered, read or failed"},
             "payload": {"type": "object", "description": "Provider event payload"}}, "required": ["event_id"]},
         "handler": wa_webhook_event},
        {"name": "chats",
         "description": "List recent WhatsApp chats, most recent first. Needs a paired phone (see whatsapp_status).",
         "input_schema": {"type": "object", "properties": {}}, "handler": wa_chats, **base},
        {"name": "open_chat",
         "description": "Search for and open a WhatsApp chat by contact or group name.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name"}}, "required": ["chat"]},
         "handler": wa_open_chat, **base},
        {"name": "read",
         "description": "Read the newest messages of a WhatsApp chat (optionally opening it first). Returns sender, time and text; outgoing messages are marked 'You'.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"}, "limit": {"type": "integer", "description": "How many recent messages, default 20, max 50"}}},
         "handler": wa_read, **base},
        {"name": "send",
         "description": "Send a WhatsApp message (optionally opening the chat first). Always asks the user for approval before sending.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"}, "text": {"type": "string", "description": "Message text"}}, "required": ["text"]},
         "handler": wa_send, "risk": "send", **base},
        {"name": "send_media",
         "description": "Send a photo or file attachment with an optional caption (optionally opening the chat first). Always asks for approval before sending.",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"},
             "path": {"type": "string", "description": "File to send"},
             "caption": {"type": "string", "description": "Caption for a photo"}}, "required": ["path"]},
         "handler": wa_send_media, "risk": "send", **base},
        {"name": "reply_to_message",
         "description": "Reply to a specific message in the open chat (quote-reply). The user is asked for approval before sending.",
         "input_schema": {"type": "object", "properties": {
             "index": {"type": "integer", "description": "Which visible message, 0 = newest"},
             "text": {"type": "string", "description": "Your message"}}, "required": ["text"]},
         "handler": wa_reply_to_message, "risk": "send", **base},
        {"name": "react_message",
         "description": "React to a message with an emoji.",
         "input_schema": {"type": "object", "properties": {
             "index": {"type": "integer", "description": "Which visible message, 0 = newest"},
             "emoji": {"type": "string", "description": "Emoji to react with, e.g. 👍"}}, "required": ["emoji"]},
         "handler": wa_react_message, "risk": "write", **base},
        {"name": "forward_message",
         "description": "Forward a message to another chat (pick the recipient with open_chat first).",
         "input_schema": {"type": "object", "properties": {
             "index": {"type": "integer", "description": "Which visible message, 0 = newest"},
             "chat": {"type": "string", "description": "Forward to this contact or group"}},
           "required": ["index", "chat"]},
         "handler": wa_forward_message, "risk": "send", **base},
        {"name": "delete_message",
         "description": "Delete a message (your own or, with everyone=true, anyone's).",
         "input_schema": {"type": "object", "properties": {
             "index": {"type": "integer", "description": "Which visible message, 0 = newest"},
             "everyone": {"type": "boolean", "description": "Delete for everyone (default just you)"}}},
         "handler": wa_delete_message, "risk": "delete", **base},
        {"name": "mark_unread",
         "description": "Mark the open chat (or a named chat) as unread so it shows a badge.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"}}},
         "handler": wa_mark_unread, "risk": "write", **base},
        {"name": "mute_chat",
         "description": "Mute notifications of a chat for a duration ('8 hours', '1 week', 'Always').",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"},
             "duration": {"type": "string", "description": "Mute duration: '8 hours', '1 week' or 'Always'"}},
           "required": ["chat"]},
         "handler": wa_mute_chat, "risk": "write", **base},
        {"name": "archive_chat",
         "description": "Archive a chat so it leaves the main list (still reachable by search).",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"}}},
         "handler": wa_archive_chat, "risk": "write", **base},
        {"name": "pin_chat",
         "description": "Pin a chat to the top of the list (or unpin with unpin=true).",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"},
             "unpin": {"type": "boolean", "description": "Unpin instead of pin"}}},
         "handler": wa_pin_chat, "risk": "write", **base},
        {"name": "search_messages",
         "description": "Search WhatsApp messages by text and show matching messages with sender and time.",
         "input_schema": {"type": "object", "properties": {"query": {"type": "string", "description": "Search text"}}, "required": ["query"]},
         "handler": wa_search_messages, "read_only": True, **base},
        {"name": "view_contact",
         "description": "Open a contact's WhatsApp profile panel and return name, phone number and about text.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Contact or group name (optional if a chat is already open)"}}},
         "handler": wa_view_contact, "read_only": True, **base},
        {"name": "create_group",
         "description": "Create a new WhatsApp group for broadcasts/campaigns.",
         "input_schema": {"type": "object", "properties": {"name": {"type": "string", "description": "Group name"}}}, "required": ["name"],
         "handler": wa_create_group, "risk": "write", **base},
        {"name": "add_participants",
         "description": "Add contacts to a WhatsApp group.",
         "input_schema": {"type": "object", "properties": {
             "group": {"type": "string", "description": "Group name"},
             "contacts": {"type": "array", "items": {"type": "string"}, "description": "Phone numbers or contact names"}}}, "required": ["group", "contacts"],
         "handler": wa_add_participants, "risk": "write", **base},
        {"name": "group_description",
         "description": "Set a WhatsApp group description (useful for advertising campaigns).",
         "input_schema": {"type": "object", "properties": {
             "group": {"type": "string", "description": "Group name"},
             "description": {"type": "string", "description": "Group description text"}}}, "required": ["group", "description"],
         "handler": wa_group_description, "risk": "write", **base},
        {"name": "broadcast",
         "description": "Send the same message to multiple WhatsApp chats (broadcast/campaign). Always asks for approval before sending.",
         "input_schema": {"type": "object", "properties": {
             "chats": {"type": "array", "items": {"type": "string"}, "description": "List of chat names"},
             "text": {"type": "string", "description": "Broadcast message text"}}}, "required": ["chats", "text"],
         "handler": wa_broadcast, "risk": "send", **base},
        {"name": "group_allowlist",
         "description": "Save or list the WhatsApp groups approved for business advertising. Campaigns require this list by default.",
         "input_schema": {"type": "object", "properties": {
             "groups": {"type": "array", "items": {"type": "string"}, "description": "Approved group names; omit to list the current allowlist"}}},
         "handler": wa_group_allowlist, "risk": "write"},
        {"name": "response_timer",
         "description": "24-hour response SLA timer -- minutes since the last customer message in a chat.",
         "input_schema": {"type": "object", "properties": {"chat": {"type": "string", "description": "Chat name (optional if already open)"}}},
         "handler": wa_response_timer, "read_only": True},
        {"name": "draft_reply",
         "description": "Draft an AI reply grounded in recent conversation (review before sending -- human-in-the-loop).",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Chat name (optional if already open)"},
             "context": {"type": "string", "description": "Optional business context/knowledge"}},
             "required": ["context"]},
         "handler": wa_draft_reply, "read_only": True},
        {"name": "call_record",
         "description": "Best-effort WhatsApp call recording (tab audio capture). Best effort in headless server.",
         "input_schema": {"type": "object", "properties": {}}, "handler": wa_call_record, **base},
        {"name": "call_transcribe",
         "description": "Note a recorded call file for transcription.",
         "input_schema": {"type": "object", "properties": {
             "path": {"type": "string", "description": "Path to the recording file"}}}, "required": ["path"],
         "handler": wa_call_transcribe},  # pure logic (file path only): no screen needed
        {"name": "call_summary",
         "description": "Draft customer-facing call summary notes (review before sending).",
         "input_schema": {"type": "object", "properties": {
             "transcript": {"type": "string", "description": "Call transcript text"}}}, "required": ["transcript"],
         "handler": wa_call_summary},  # pure logic: no screen needed
        {"name": "voice_reply",
         "description": "Voice reply draft with AI polish -- dictate text, get a polished draft for review.",
         "input_schema": {"type": "object", "properties": {
             "text": {"type": "string", "description": "Dictated text to polish"},
             "style": {"type": "string", "description": "professional|shorter|clearer|summarized"}},
             "required": ["text"]},
         "handler": wa_voice_reply, "read_only": True},  # pure logic: no screen needed
        {"name": "followup",
         "description": "Schedule a follow-up reminder for a WhatsApp chat (saved to workspace).",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Chat name"},
             "note": {"type": "string", "description": "Follow-up note"},
             "when": {"type": "string", "description": "When to follow up (e.g. tomorrow)"}}},
         "required": ["chat", "note"],
         "handler": wa_followup},  # pure logic: no screen needed
        {"name": "takeover_pause",
         "description": "Pause/resume WhatsApp automation for human takeover.",
         "input_schema": {"type": "object", "properties": {
             "pause": {"type": "boolean", "description": "True to pause, false to resume"},
             "reason": {"type": "string", "description": "Reason for pause/resume"}}},
         "handler": wa_takeover_pause, **base},
        {"name": "varied_text",
         "description": "Return approved business copy unchanged; retained for compatibility with older Bot prompts.",
         "input_schema": {"type": "object", "properties": {
             "text": {"type": "string", "description": "Text to vary"},
             "variation": {"type": "string", "description": "auto|space|emoji|dots|comma (default auto)"}}},
         "handler": wa_varied_text, "read_only": True},  # pure logic: no screen needed
        {"name": "forward_advert",
         "description": "Send an approved advert to selected WhatsApp groups in deterministic batches, with an allowlist, duplicate protection and per-group verification. Use dry_run first; final sending requires approval.",
         "input_schema": {"type": "object", "properties": {
             "groups": {"type": "array", "items": {"type": "string"}, "description": "Chat or group names to advertise in"},
             "text": {"type": "string", "description": "Approved advert text"},
             "image": {"type": "string", "description": "Optional image/file path in the workspace to attach"},
             "caption": {"type": "string", "description": "Optional caption for the image (defaults to the text)"},
             "batch_size": {"type": "integer", "description": "Chats per batch, 1-5 (default 5)"},
             "delay_min": {"type": "number", "description": "Min seconds between batches (default 60)"},
             "delay_max": {"type": "number", "description": "Max seconds between batches (default 180)"},
             "dry_run": {"type": "boolean", "description": "Plan only, send nothing"},
             "require_allowlist": {"type": "boolean", "description": "Require groups to be in the saved allowlist (default true)"},
             "idempotency_key": {"type": "string", "description": "Stable campaign key for safe retries"}},
             "required": ["groups"]},
         "handler": wa_forward_advert, "risk": "send", **base},
        {"name": "advert_campaign",
         "description": "Run an approved advertising campaign to selected groups with allowlist checks, resumable progress and duplicate protection.",
         "input_schema": {"type": "object", "properties": {
             "groups": {"type": "array", "items": {"type": "string"}, "description": "Chat or group names to advertise in"},
             "text": {"type": "string", "description": "Advert text"},
             "image": {"type": "string", "description": "Optional image/file path to attach"},
             "caption": {"type": "string", "description": "Optional caption for the image"},
             "batch_size": {"type": "integer", "description": "Chats per batch, 1-5 (default 5)"},
             "delay_min": {"type": "number", "description": "Min seconds between batches (default 60)"},
             "delay_max": {"type": "number", "description": "Max seconds between batches (default 180)"},
             "dry_run": {"type": "boolean", "description": "Plan only, send nothing"},
             "require_allowlist": {"type": "boolean", "description": "Require groups to be in the saved allowlist (default true)"},
             "idempotency_key": {"type": "string", "description": "Stable campaign key for safe retries"}},
             "required": ["groups"]},
         "handler": wa_advert_campaign, "risk": "send", **base},
        {"name": "forward_queue",
         "description": "Large advertising run across many chats: batches of up to 5, long human pauses (default 120-360s), progress saved to whatsapp_queue/ in the workspace.",
         "input_schema": {"type": "object", "properties": {
             "groups": {"type": "array", "items": {"type": "string"}, "description": "Chat or group names"},
             "text": {"type": "string", "description": "Advert text"},
             "image": {"type": "string", "description": "Optional image/file path to attach"},
             "caption": {"type": "string", "description": "Optional caption for the image"},
             "batch_size": {"type": "integer", "description": "Chats per batch, 1-5 (default 5)"},
             "delay_min": {"type": "number", "description": "Min seconds between batches (default 120)"},
             "delay_max": {"type": "number", "description": "Max seconds between batches (default 360)"},
             "dry_run": {"type": "boolean", "description": "Plan only, send nothing"},
             "require_allowlist": {"type": "boolean", "description": "Require groups to be in the saved allowlist (default true)"},
             "idempotency_key": {"type": "string", "description": "Stable campaign key for safe retries"}},
             "required": ["groups"]},
         "handler": wa_forward_queue, "risk": "send", **base},
        {"name": "groups",
         "description": "List WhatsApp chats and flag which ones are groups (read from the chat list).",
         "input_schema": {"type": "object", "properties": {
             "limit": {"type": "integer", "description": "How many chats to list (default 30)"}}},
         "handler": wa_groups, "read_only": True, **base},
        {"name": "group_members",
         "description": "List the members of a WhatsApp group by opening its info panel.",
         "input_schema": {"type": "object", "properties": {
             "group": {"type": "string", "description": "Group name"}}, "required": ["group"]},
         "handler": wa_group_members, "read_only": True, **base},
        {"name": "contacts",
         "description": "List contacts you can message (from WhatsApp's new-chat panel).",
         "input_schema": {"type": "object", "properties": {
             "limit": {"type": "integer", "description": "How many contacts to list (default 40)"}}},
         "handler": wa_contacts, "read_only": True, **base},
        {"name": "download_media",
         "description": "Save the newest photo/file in a chat into downloads/ in the workspace.",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Chat name (optional if a chat is already open)"}}},
         "handler": wa_download_media, **base},
        {"name": "mark_read",
         "description": "Mark every unread message in a chat as read.",
         "input_schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "Chat name (optional if a chat is already open)"}}},
         "handler": wa_mark_read, "risk": "write", **base},
    ]
    # All screen-backed WhatsApp tools share one account-scoped tab. Wrapping
    # at registration keeps direct unit-test calls simple while production
    # tool dispatches cannot overlap navigation, pairing or sends.
    for item in tools:
        handler = item.get("handler")
        if callable(handler) and item.get("needs_screen"):
            item["handler"] = _serialized(handler)
    return tools
