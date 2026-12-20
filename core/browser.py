"""The shared computer's browser: Playwright with a persistent profile per account.

All Playwright objects live on a dedicated asyncio loop thread; callers use BrowserHost.call().
Every Bot gets its own Screen (a tab) in the shared context, so Bots run in parallel while
sharing cookies, sessions and app logins.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import paths
from .events import EventBus
from .netpolicy import NetworkPolicy
from .settings import Settings
from .display_manager import DisplayManager


class BrowserError(RuntimeError):
    pass


SNAPSHOT_JS = r"""
() => {
  const MAX = 150;
  document.querySelectorAll('[data-gb-id]').forEach(e => e.removeAttribute('data-gb-id'));
  const sel = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=option],[role=listitem],[role=row],[role=gridcell],[onclick],[contenteditable=true],[contenteditable=""],[tabindex]:not([tabindex="-1"])';
  const out = []; let n = 0; const vh = innerHeight, vw = innerWidth;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0 || el.disabled) continue;
    if (!(r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw)) continue;
    n++; el.setAttribute('data-gb-id', String(n));
    const tag = el.tagName.toLowerCase(); const type = (el.getAttribute('type') || '').toLowerCase();
    const autocomplete = (el.getAttribute('autocomplete') || '').toLowerCase();
    const privatePhone = type === 'tel' || /(^|\s)tel([\s-]|$)/.test(autocomplete);
    const privateCode = autocomplete === 'one-time-code' || /verification|one[ -]?time|otp|security code|auth code|\bpin\b/i.test([el.name, el.id, el.placeholder, el.getAttribute('aria-label')].join(' '));
    const privateValue = privatePhone || privateCode || type === 'password';
    let label = (el.getAttribute('aria-label') || el.innerText || el.placeholder || el.title || el.alt || (privateValue ? '' : el.value) || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    if (!label && el.labels && el.labels[0]) label = el.labels[0].innerText.trim().slice(0, 80);
    const isField = tag === 'input' || tag === 'textarea' || tag === 'select';
    const hideFieldValue = privatePhone || privateCode || /phone|mobile|telephone|verification code|one.time code|security code/i.test(label);
    out.push({id: n, tag, type, role: el.getAttribute('role') || '', label, href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 100) : '',
              value: isField && type !== 'password' ? (hideFieldValue && el.value ? (privatePhone ? '<private: phone number>' : '<private: verification code>') : (hideFieldValue ? '' : String(el.value || '').slice(0, 60))) : '', checked: el.checked === true,
              password: type === 'password', x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
    if (n >= MAX) break;
  }
  return out;
}
"""

DESCRIBE_JS = r"""
(arg) => {
  let el = null;
  if (arg.id) el = document.querySelector('[data-gb-id="' + arg.id + '"]');
  else if (arg.x !== undefined) el = document.elementFromPoint(arg.x, arg.y);
  else el = document.activeElement;
  if (!el) return {found: false};
  const hit = el.closest('button,a,input,select,textarea,summary,[role=button],[role=link],label') || el;
  const form = hit.closest('form');
  const tag = hit.tagName.toLowerCase(); const type = (hit.getAttribute('type') || '').toLowerCase();
  const autocomplete = (hit.getAttribute('autocomplete') || '').toLowerCase();
  const privateValue = type === 'password' || /^cc-/i.test(autocomplete) || autocomplete === 'one-time-code' ||
    type === 'tel' || /phone|mobile|telephone|verification|one[ -]?time|otp|security code|auth code|\bpin\b/i.test([hit.name, hit.id, hit.placeholder, hit.getAttribute('aria-label')].join(' '));
  const verificationCode = autocomplete === 'one-time-code' || /verification|one[ -]?time|otp|security code|auth code|\bpin\b/i.test([hit.name, hit.id, hit.placeholder, hit.getAttribute('aria-label')].join(' '));
  const paymentField = /^cc-/i.test(autocomplete) || /card number|credit card|cvv|cvc|security code/i.test([hit.name, hit.id, hit.placeholder, hit.getAttribute('aria-label')].join(' '));
  return {found: true, tag, type, role: hit.getAttribute('role') || '',
          text: (hit.getAttribute('aria-label') || hit.innerText || (!privateValue ? hit.value : '') || hit.placeholder || hit.title || '').trim().replace(/\s+/g, ' ').slice(0, 120),
          inForm: !!form, formAction: form ? (form.getAttribute('action') || location.href) : '',
          formHasPassword: form ? !!form.querySelector('input[type=password]') : false,
          explicitType: hit.hasAttribute('type'), href: hit.getAttribute('href') || '',
          autocomplete, verificationCode, paymentField, pageUrl: location.href};
}
"""

BLOCK_JS = r"""
() => {
  const t = ((document.title || '') + ' ' + (document.body ? document.body.innerText.slice(0, 3000) : '')).toLowerCase();
  const frames = Array.from(document.querySelectorAll('iframe')).map(f => (f.src || '').toLowerCase()).join(' ');
  const pws = Array.from(document.querySelectorAll('input[type=password]')).filter(e => e.getBoundingClientRect().width > 0);
  const pw = pws.length > 0;
  const formBox = pws[0] ? pws[0].closest('form,[role=form]') : null;
  const ft = ((formBox && formBox.innerText) || '').toLowerCase();
  const signup = pws.some(e => (e.autocomplete || '').toLowerCase() === 'new-password' || /confirm|repeat|password2/.test(((e.name || '') + ' ' + (e.id || '')).toLowerCase())) ||
    !!formBox && /create\s+(an?\s+)?account|sign\s*up|register|confirm\s+password/.test(ft);
  const login = !signup && (/sign\s*in|log\s*in|session\s+expired|welcome\s+back|authenticate/.test(ft) ||
    pws.some(e => (e.autocomplete || '').toLowerCase() === 'current-password'));
  return {t: t.slice(0, 3200), frames, pw, login, signup};
}
"""

RECORDER_JS = r"""
(() => {
  if (window.__gbRec) return; window.__gbRec = true;
  const desc = (el) => {
    if (!el || !el.tagName) return {};
    const tag = el.tagName.toLowerCase(); const type = (el.getAttribute('type') || '').toLowerCase();
    const label = (el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText) || el.innerText || el.placeholder || el.title || el.alt || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    let selector = '';
    if (el.id) selector = '#' + el.id; else if (el.getAttribute('name')) selector = tag + '[name="' + el.getAttribute('name') + '"]';
    else if (el.getAttribute('data-testid')) selector = '[data-testid="' + el.getAttribute('data-testid') + '"]';
    else selector = tag + ((typeof el.className === 'string' && el.className.trim()) ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
    return {tag, type, label, selector, href: (el.getAttribute('href') || '').slice(0, 120), name: el.getAttribute('name') || '',
      id: el.getAttribute('id') || '', autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase()};
  };
  const send = (o) => { try { window.__gbRecord(Object.assign({pageUrl: location.href}, o)); } catch (e) {} };
  addEventListener('click', e => { const el = e.target.closest('a,button,input,select,textarea,[role],label,summary') || e.target; send(Object.assign({action: 'click'}, desc(el))); }, true);
  addEventListener('change', e => { const el = e.target; const d = desc(el);
    const autocomplete = el.getAttribute('autocomplete') || '';
    const privatePhone = d.type === 'tel' || /(^|\s)tel([\s-]|$)/i.test(autocomplete) || /phone|mobile|telephone/i.test(d.label);
    const privateEmail = d.type === 'email' || /email|e-mail|username|user name/i.test([d.label, d.name, d.id, autocomplete].join(' '));
    const privateCode = autocomplete.toLowerCase() === 'one-time-code' || /verification|one[ -]?time|otp|security code|auth code|\bpin\b/i.test([d.label, d.name, d.id, autocomplete].join(' '));
    const privatePayment = /^cc-/i.test(autocomplete) || /card number|credit card|cvv|cvc|security code/i.test([d.label, d.name, d.id].join(' '));
    const privateIdentity = /first name|last name|full name|street address|home address|postal code|zip code|date of birth|birth date/i.test([d.label, d.name, d.id, autocomplete].join(' '));
    const secret = d.type === 'password' || privatePayment || privatePhone || privateCode;
    send(Object.assign({action: d.tag === 'select' ? 'select' : (d.type === 'checkbox' || d.type === 'radio' ? 'toggle' : 'type'),
      value: secret ? (privatePhone ? '<private: phone number>' : (privateCode ? '<secret: verification code>' : '<secret: payment or credential input>')) : (privateEmail ? '<private: email or username>' : (privateIdentity ? '<private: personal information>' : String(el.value || '').slice(0, 200)))}, d)); }, true);
  addEventListener('keydown', e => { if (['Enter', 'Escape', 'Tab'].includes(e.key)) send(Object.assign({action: 'press', key: e.key}, desc(e.target))); }, true);
  addEventListener('submit', e => send(Object.assign({action: 'submit'}, desc(e.target))), true);
})();
"""

BLOCK_MARKERS = [
    ("captcha", "a CAPTCHA"), ("verify you are human", "a human-verification check"), ("are you a robot", "a bot check"),
    ("unusual traffic", "a bot/unusual-traffic check"), ("just a moment", "a browser check page"),
    ("checking your browser", "a browser check page"), ("press & hold", "a human-verification check"),
    ("access denied", "an access-denied page"), ("verification code", "a verification-code prompt (2FA)"),
    ("two-factor", "a two-factor prompt (2FA)"), ("2-step verification", "a 2-step verification prompt"),
    ("enter the code", "a code prompt (2FA)"), ("session expired", "an expired session"),
    ("your session has expired", "an expired session"), ("too many requests", "rate limiting"),
    ("verify your email", "email verification required"), ("confirm your email", "email verification required"),
    ("email verification", "email verification required"), ("verify your phone", "phone verification required"),
    ("phone verification", "phone verification required"), ("verify your account", "account verification required"),
    ("confirm your account", "account verification required"), ("identity verification", "identity verification required"),
]


class Screen:
    """One Bot's screen: its own tab in the shared browser."""

    def __init__(self, host: "BrowserHost", bot_id: str, owner: str = ""):
        self.host, self.bot_id, self.owner = host, bot_id, owner
        self.page: Any = None
        self.pages: list[Any] = []
        self.takeover = False
        self.takeover_reason = ""
        self.recording: dict | None = None
        self.last_dialog = ""
        self.last_status = 0
        self.busy = False
        self.last_shot: str = ""
        self.snapshot_valid = False
        self.snapshot_page: Any = None
        # Set only after the user-approved login form has been filled. A later
        # observation confirms that the login page has actually been left.
        self.pending_login_domain = ""
        self.pending_auth_credentials: dict[str, str] | None = None
        self.pending_auth_credentials_at = 0.0

    # -- page management ------------------------------------------------------
    async def ensure_page(self):
        ctx = await self.host._context(self.owner, self.bot_id)
        await self.host.apply_shared_session(ctx, self.owner, self.bot_id)
        if not self._page_is_usable(self.page, ctx):
            self.pages = [p for p in self.pages if self._page_is_usable(p, ctx)]
            if self.pages:
                self.page = self.pages[-1]
            else:
                await self._adopt(await ctx.new_page())
        return self.page

    @staticmethod
    def _page_is_usable(page, ctx) -> bool:
        if page is None or getattr(page, "_gb_crashed", False):
            return False
        try:
            return not page.is_closed() and page.context is ctx
        except Exception:  # a closed browser can make even is_closed() raise
            return False

    async def _adopt(self, page) -> None:
        self.page = page
        self.pages.append(page)
        self.host._page_owner[id(page)] = self.bot_id
        # Fingerprint consistency: when the browser egresses via the owner's
        # residential proxy/tunnel, the page timezone/locale should match the
        # exit location (default Africa/Harare for this deployment), not the
        # VM's UTC. Mismatched TZ is a cheap bot tell.
        try:
            comp = self.host.settings.get("computer", {}) or {}
            tz = str(comp.get("timezone") or "Africa/Harare")
            locale = str(comp.get("locale") or "en-GB")
            sess = await page.context.new_cdp_session(page)
            try:
                if tz:
                    await sess.send("Emulation.setTimezoneId", {"timezoneId": tz})
                if locale:
                    await sess.send("Emulation.setLocaleOverride", {"locale": locale})
            finally:
                try:
                    await sess.detach()
                except Exception:
                    pass
        except Exception:
            pass
        await page.route("**/*", self._route)
        page.on("popup", lambda p: asyncio.ensure_future(self._adopt(p)))
        page.on("dialog", lambda d: asyncio.ensure_future(self._dialog(d)))
        page.on("close", lambda *_: self._closed(page))
        page.on("crash", lambda *_: self._crashed(page))
        page.on("response", self._response)
        page.on("console", self._console)
        page.on("pageerror", self._page_error)
        page.on("download", lambda d: asyncio.ensure_future(self._download(d)))
        page.on("framenavigated", lambda f: self._navigated(page, f))

    def _closed(self, page) -> None:
        self.pages = [p for p in self.pages if p is not page]
        self.host._page_owner.pop(id(page), None)
        if self.page is page:
            self.page = self.pages[-1] if self.pages else None

    def _crashed(self, page) -> None:
        # Chromium can kill a renderer while the persistent browser context is
        # still alive (WhatsApp Web is particularly memory intensive). Do not
        # keep returning that dead page to tools: the next operation should
        # open a fresh tab in the surviving context.
        try:
            page._gb_crashed = True
        except Exception:
            pass
        self._closed(page)

    async def _route(self, route, request=None):
        req = route.request
        url = req.url
        if not url.startswith(("http://", "https://")):
            await route.continue_()
            return
        ok, why = self.host.net.check(self.bot_id, url)
        if ok:
            await route.continue_()
        else:
            if req.resource_type == "document":
                self.last_dialog = f"Navigation blocked by network policy: {why}"
            await route.abort("blockedbyclient")

    def _response(self, resp) -> None:
        try:
            if resp.request.resource_type == "document" and resp.frame == resp.frame.page.main_frame:
                self.last_status = resp.status
        except Exception:
            pass

    def _console(self, message) -> None:
        """Keep a small, redacted console trail while a user records a repro."""
        if self.recording is None:
            return
        try:
            level = str(message.type or "log").lower()
            if level not in ("error", "warning", "warn"):
                return
            text = str(message.text or "")[:1500]
        except Exception:
            return
        text = re.sub(r"(?i)(authorization\s*:\s*bearer|(?:api[_-]?key|password|passwd|token|secret)\s*[:=])\s*\S+",
                      r"\1 [REDACTED]", text)
        try:
            from . import secrets
            text = secrets.redact(text)
        except Exception:
            pass
        text = re.sub(r"https?://[^\s?#]+\?[^\s#]+", lambda m: m.group(0).split("?", 1)[0] + "?[REDACTED]", text)
        self._record({"action": "console", "level": level, "text": text})

    def _page_error(self, error) -> None:
        if self.recording is None:
            return
        text = str(error or "")[:1500]
        text = re.sub(r"(?i)(authorization\s*:\s*bearer|(?:api[_-]?key|password|passwd|token|secret)\s*[:=])\s*\S+",
                      r"\1 [REDACTED]", text)
        try:
            from . import secrets
            text = secrets.redact(text)
        except Exception:
            pass
        self._record({"action": "page_error", "text": text})

    async def _dialog(self, d) -> None:
        self.last_dialog = f"A {d.type} dialog appeared: \"{d.message[:200]}\" (it was {'accepted' if d.type in ('alert', 'beforeunload') else 'dismissed'})"
        try:
            if d.type in ("alert", "beforeunload"):
                await d.accept()
            else:
                await d.dismiss()
        except Exception:
            pass

    async def _download(self, d) -> None:
        dest_dir = paths.workspace_dir() / "downloads"
        name = re.sub(r"[^\w.\- ]", "_", d.suggested_filename or "download.bin")
        dest = dest_dir / name
        n = 1
        while dest.exists():
            dest = dest_dir / f"{dest.stem}-{n}{dest.suffix}"
            n += 1
        try:
            await d.save_as(str(dest))
            self.host._emit("download", bot_id=self.bot_id, path=str(dest), url=d.url)
            self.last_dialog = f"A file was downloaded to {dest}"
        except Exception as e:  # noqa: BLE001
            self.last_dialog = f"Download failed: {e}"

    def _navigated(self, page, frame) -> None:
        if frame == page.main_frame:
            self.snapshot_valid = False
            self.snapshot_page = None
        if self.recording is not None and frame == page.main_frame and not self.takeover_input_pending():
            self._record({"action": "navigate", "url": frame.url})

    def _invalidate_snapshot(self) -> None:
        self.snapshot_valid = False
        self.snapshot_page = None

    def takeover_input_pending(self) -> bool:
        return False

    def _record(self, step: dict) -> None:
        rec = self.recording
        if rec is None or rec.get("paused"):
            return
        if rec.get("started") and time.time() - float(rec["started"]) > 600 and not rec.get("limit_hit"):
            rec["limit_hit"] = True
            rec["paused"] = True
            rec["steps"].append({"action": "note", "text": "Recording reached the 10-minute limit and stopped automatically.", "ts": time.time()})
            self.host._emit("recording_limit", bot_id=self.bot_id, recording_id=rec.get("id"))
            return
        step = dict(step)
        for key in ("pageUrl", "url", "href", "formAction"):
            value = step.get(key)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                try:
                    parsed = urlparse(value)
                    step[key] = parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()
                except Exception:
                    step[key] = value.split("?", 1)[0].split("#", 1)[0]
        steps = rec["steps"]
        if steps and steps[-1].get("action") == step.get("action") == "navigate" and steps[-1].get("url") == step.get("url"):
            return
        if steps and step.get("action") == "type" and steps[-1].get("action") == "type" and steps[-1].get("selector") == step.get("selector"):
            steps[-1] = {**step, "ts": time.time()}
            self.host._emit("recording_step", bot_id=self.bot_id, index=len(steps) - 1, step=steps[-1])
            return
        steps.append({**step, "ts": time.time()})
        self.host._emit("recording_step", bot_id=self.bot_id, index=len(steps) - 1, step=steps[-1])

    # -- navigation and observation -----------------------------------------
    async def goto(self, url: str) -> dict:
        self._invalidate_snapshot()
        page = await self.ensure_page()
        if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
            url = "https://" + url
        ok, why = self.host.net.check(self.bot_id, url)
        if not ok:
            raise BrowserError(f"Blocked by network policy: {why}")
        gate_msg = await self.host._egress_gate(self.bot_id, self.owner, url)
        if gate_msg:
            raise BrowserError(gate_msg)
        self.last_dialog = ""
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:  # noqa: BLE001
            # If Chromium lost this renderer during navigation, reopen a tab
            # and retry the idempotent navigation once. Ordinary network
            # failures and timeouts retain their existing handling below.
            try:
                ctx = await self.host._context(self.owner, self.bot_id)
                crashed = not self._page_is_usable(page, ctx)
            except Exception:
                crashed = False
            if crashed:
                try:
                    page = await self.ensure_page()
                    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    e = None
                except Exception as retry_error:  # noqa: BLE001
                    e = retry_error
            if e is None:
                await self._settle()
                return await self.state()
            msg = str(e)
            if "ERR_BLOCKED_BY_CLIENT" in msg:
                raise BrowserError(self.last_dialog or "Blocked by network policy.") from e
            if "net::ERR_" in msg:
                raise BrowserError("Could not load the page: " + msg.split("\n")[0].replace("Page.goto: ", "")) from e
            if "Timeout" not in msg:
                raise BrowserError(msg.split("\n")[0]) from e
        await self._settle()
        return await self.state()

    async def back(self) -> dict:
        self._invalidate_snapshot()
        page = await self.ensure_page()
        try:
            await page.go_back(wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass
        await self._settle()
        return await self.state()

    async def reload(self) -> dict:
        self._invalidate_snapshot()
        page = await self.ensure_page()
        await page.reload(wait_until="domcontentloaded", timeout=30000)
        await self._settle()
        return await self.state()

    async def _settle(self, extra: float = 0.4) -> None:
        page = self.page
        if page is None:
            return
        try:
            # Persistent connections make network-idle a poor signal for SPAs.
            # Wait briefly for the DOM to stop changing instead, with a hard
            # bound so animations and live dashboards cannot stall a turn.
            await page.wait_for_load_state("domcontentloaded", timeout=2500)
        except Exception:
            pass
        try:
            await page.evaluate("""() => new Promise(resolve => {
              let done = false, quietTimer;
              const finish = () => { if (done) return; done = true; observer.disconnect(); resolve(); };
              const observer = new MutationObserver(() => {
                clearTimeout(quietTimer);
                quietTimer = setTimeout(finish, 350);
              });
              observer.observe(document.documentElement || document, {
                subtree: true, childList: true, characterData: true, attributes: true
              });
              quietTimer = setTimeout(finish, 350);
              setTimeout(finish, 1600);
            })""")
        except Exception:
            await asyncio.sleep(max(0.0, min(float(extra), 0.8)))

    async def state(self) -> dict:
        page = await self.ensure_page()
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {"url": page.url, "title": title, "status": self.last_status, "tabs": len([p for p in self.pages if not p.is_closed()]),
                "notice": self.last_dialog}

    async def detect_block(self) -> list[str]:
        page = await self.ensure_page()
        reasons: list[str] = []
        try:
            info = await page.evaluate(BLOCK_JS)
        except Exception:
            return reasons
        t = info["t"]
        for marker, name in BLOCK_MARKERS:
            if marker in t and name not in reasons:
                reasons.append(name)
        if any(k in info["frames"] for k in ("recaptcha", "hcaptcha", "turnstile", "challenges.cloudflare.com", "arkoselabs")):
            reasons.append("a CAPTCHA widget")
        if info["pw"] and info.get("login"):
            reasons.append("a login form (needs the user to sign in)")
        if info.get("pw") and info.get("signup"):
            reasons.append("an account-creation form")
        if self.last_status in (403, 429):
            reasons.append(f"HTTP {self.last_status} (the site is refusing automated access)")
        return list(dict.fromkeys(reasons))

    async def snapshot(self, text_chars: int = 5000) -> dict:
        page = await self.ensure_page()
        elements = await page.evaluate(SNAPSHOT_JS)
        self.snapshot_page = page
        self.snapshot_valid = True
        try:
            text = await page.evaluate("() => (document.body ? document.body.innerText : '')")
        except Exception:
            text = ""
        text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
        st = await self.state()
        return {**st, "elements": elements, "text": text[:text_chars], "text_truncated": len(text) > text_chars,
                "blocks": await self.detect_block()}

    async def read_text(self, selector: str | None = None, max_chars: int = 15000) -> dict:
        page = await self.ensure_page()
        try:
            text = await page.inner_text(selector or "body", timeout=5000)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Could not read text: {str(e).splitlines()[0]}") from e
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        st = await self.state()
        return {**st, "text": text[:max_chars], "truncated": len(text) > max_chars}

    async def evaluate(self, expression: str, arg=None):
        """Run JavaScript in the page context (awaited via BrowserHost.call)."""
        page = await self.ensure_page()
        return await page.evaluate(expression, arg)

    async def screenshot(self, full_page: bool = False, quality: int = 70, save: bool = True) -> tuple[bytes, str]:
        page = await self.ensure_page()
        try:
            data = await page.screenshot(type="jpeg", quality=quality, full_page=full_page, timeout=15000)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Screenshot failed: {str(e).splitlines()[0]}") from e
        path = ""
        if save:
            p = paths.screenshots_dir() / f"shot-{self.bot_id[:6]}-{int(time.time() * 1000)}.jpg"
            p.write_bytes(data)
            path = str(p)
            self.last_shot = path
        return data, path

    # -- actions ---------------------------------------------------------------
    async def describe(self, *, element: int | None = None, x: int | None = None, y: int | None = None) -> dict:
        page = await self.ensure_page()
        if element and (not self.snapshot_valid or self.snapshot_page is not page):
            return {"found": False, "stale": True}
        arg: dict[str, Any] = {}
        if element:
            arg["id"] = element
        elif x is not None and y is not None:
            arg.update(x=x, y=y)
        try:
            return await page.evaluate(DESCRIBE_JS, arg)
        except Exception:
            return {"found": False}

    async def click(self, *, element: int | None = None, x: int | None = None, y: int | None = None,
                    double: bool = False, right: bool = False) -> dict:
        page = await self.ensure_page()
        if element and (not self.snapshot_valid or self.snapshot_page is not page):
            raise BrowserError("That page element is stale. Take a fresh browser_snapshot and choose the element again.")
        before = page.url
        try:
            if element:
                loc = page.locator(f'[data-gb-id="{int(element)}"]').first
                if await loc.count() == 0:
                    raise BrowserError("That page element is stale. Take a fresh browser_snapshot and choose the element again.")
                await loc.click(timeout=8000, click_count=2 if double else 1, button="right" if right else "left")
            elif x is not None and y is not None:
                await page.mouse.click(x, y, click_count=2 if double else 1, button="right" if right else "left")
            else:
                raise BrowserError("Provide element (from browser_snapshot) or x and y.")
        except BrowserError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Click failed: {str(e).splitlines()[0]}. Take a fresh browser_snapshot; the page may have changed.") from e
        self._invalidate_snapshot()
        await self._settle()
        st = await self.state()
        st["navigated"] = st["url"] != before
        return st

    async def type_text(self, text: str, *, element: int | None = None, clear: bool = True, submit: bool = False) -> dict:
        page = await self.ensure_page()
        if element and (not self.snapshot_valid or self.snapshot_page is not page):
            raise BrowserError("That field is stale. Take a fresh browser_snapshot and choose it again.")
        info = await self.describe(element=element)
        if info.get("found") and (info.get("type") == "password" or info.get("autocomplete", "").startswith(("current-password", "new-password", "cc-"))):
            raise BrowserError("This is a password/payment field. Bots never type secrets; use login_fill for sign-in or request_takeover for payment entry.")
        if info.get("paymentField"):
            raise BrowserError("This is a payment field. The user must enter payment details through request_takeover.")
        if info.get("verificationCode"):
            raise BrowserError("This is a one-time-code field. Use ask_code only after confirming the page is asking for a verification code.")
        if not element and not info.get("found"):
            raise BrowserError("There is no focused field. Take a browser_snapshot and choose the field to type into.")
        try:
            loc = page.locator(f'[data-gb-id="{int(element)}"]').first if element else page.locator(":focus").first
            if await loc.count() == 0:
                raise BrowserError("That field is no longer on the page. Take a fresh browser_snapshot and choose it again.")
            if element:
                await loc.click(timeout=6000)
            if not await loc.is_editable(timeout=3000):
                raise BrowserError("The selected element is not an editable field. Choose a text box, search field, or editable area.")
            # fill() replaces values and dispatches the input events that
            # React-style forms expect. It also works on an already-focused
            # custom combobox when the model omits an element number.
            if clear:
                await loc.fill(str(text), timeout=6000)
            else:
                await loc.focus(timeout=3000)
                await page.keyboard.insert_text(str(text))
            if submit:
                await page.keyboard.press("Enter")
        except BrowserError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Typing failed: {str(e).splitlines()[0]}") from e
        self._invalidate_snapshot()
        await self._settle(0.3)
        return await self.state()

    async def wait_settled(self, min_ms: int = 800, max_ms: int = 2200) -> bool:
        """Human-like load settling: wait for network idle (best-effort), then a
        short randomized dwell so the page is actually readable before acting.
        Returns True when network idle was reached."""
        import random as _random
        page = await self.ensure_page()
        settled = False
        try:
            await page.wait_for_load_state("networkidle", timeout=9000)
            settled = True
        except Exception:
            pass
        await asyncio.sleep(_random.uniform(min_ms, max_ms) / 1000.0)
        return settled

    async def human_scroll(self, dy: int = 700, steps: int = 4) -> dict:
        """Gradual mouse-wheel scrolling with pauses, like a human reading.
        Triggers lazy-loaded content (feeds, profiles) before snapshots."""
        import random as _random
        page = await self.ensure_page()
        per = max(120, int(dy) // max(1, steps))
        for _ in range(max(1, steps)):
            await page.mouse.wheel(0, per)
            await asyncio.sleep(_random.uniform(0.25, 0.6))
        self._invalidate_snapshot()
        await self._settle(0.3)
        return await self.state()

    async def human_click(self, *, element: int | None = None, x: int | None = None, y: int | None = None,
                          double: bool = False, right: bool = False) -> dict:
        """Click like a person: move the mouse to the target with steps and a
        small aim offset inside the element, hover briefly, then press with a
        short randomized hold. Falls back to plain click when no box exists."""
        import random as _random
        page = await self.ensure_page()
        if element and (not self.snapshot_valid or self.snapshot_page is not page):
            raise BrowserError("That page element is stale. Take a fresh browser_snapshot and choose the element again.")
        before = page.url
        try:
            loc = None
            box = None
            if element:
                loc = page.locator(f'[data-gb-id="{int(element)}"]').first
                if await loc.count() == 0:
                    raise BrowserError("That page element is stale. Take a fresh browser_snapshot and choose the element again.")
                try:
                    box = await loc.bounding_box(timeout=3000)
                except Exception:
                    box = None
            if box:
                jx = _random.uniform(-0.18, 0.18) * max(1.0, box["width"] * 0.4)
                jy = _random.uniform(-0.18, 0.18) * max(1.0, box["height"] * 0.4)
                tx = box["x"] + box["width"] / 2 + jx
                ty = box["y"] + box["height"] / 2 + jy
                await page.mouse.move(tx, ty, steps=_random.randint(8, 16))
                await asyncio.sleep(_random.uniform(0.25, 0.75))
                await page.mouse.click(tx, ty, delay=_random.randint(60, 170), click_count=2 if double else 1, button="right" if right else "left")
            elif element and loc is not None:
                await loc.hover(timeout=4000)
                await asyncio.sleep(_random.uniform(0.2, 0.6))
                await loc.click(timeout=8000, delay=_random.randint(60, 170), click_count=2 if double else 1, button="right" if right else "left")
            elif x is not None and y is not None:
                await page.mouse.move(x, y, steps=_random.randint(8, 16))
                await asyncio.sleep(_random.uniform(0.2, 0.6))
                await page.mouse.click(x, y, delay=_random.randint(60, 170), click_count=2 if double else 1, button="right" if right else "left")
            else:
                raise BrowserError("Provide element (from browser_snapshot) or x and y.")
        except BrowserError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Click failed: {str(e).splitlines()[0]}. Take a fresh browser_snapshot; the page may have changed.") from e
        self._invalidate_snapshot()
        await self._settle()
        st = await self.state()
        st["navigated"] = st["url"] != before
        return st

    async def human_type(self, text: str, *, element: int | None = None, clear: bool = False) -> dict:
        """Type like a person: word-by-word with variable rhythm, punctuation
        pauses, and rare typo-and-correct moments. Same secret-field blocks as
        type_text (passwords/payments/codes are never typed this way)."""
        import random as _random
        page = await self.ensure_page()
        if element and (not self.snapshot_valid or self.snapshot_page is not page):
            raise BrowserError("That field is stale. Take a fresh browser_snapshot and choose it again.")
        info = await self.describe(element=element)
        if info.get("found") and (info.get("type") == "password" or info.get("autocomplete", "").startswith(("current-password", "new-password", "cc-"))):
            raise BrowserError("This is a password/payment field. Bots never type secrets; use login_fill for sign-in or request_takeover for payment entry.")
        if info.get("paymentField"):
            raise BrowserError("This is a payment field. The user must enter payment details through request_takeover.")
        if info.get("verificationCode"):
            raise BrowserError("This is a one-time-code field. Use ask_code only after confirming the page is asking for a verification code.")
        if not element and not info.get("found"):
            raise BrowserError("There is no focused field. Take a browser_snapshot and choose the field to type into.")
        try:
            loc = page.locator(f'[data-gb-id="{int(element)}"]').first if element else page.locator(":focus").first
            if await loc.count() == 0:
                raise BrowserError("That field is no longer on the page. Take a fresh browser_snapshot and choose it again.")
            if element:
                try:
                    box = await loc.bounding_box(timeout=3000)
                except Exception:
                    box = None
                if box:
                    await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=10)
                    await asyncio.sleep(_random.uniform(0.2, 0.5))
                    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                else:
                    await loc.click(timeout=6000)
            else:
                await loc.focus(timeout=3000)
            if not await loc.is_editable(timeout=3000):
                raise BrowserError("The selected element is not an editable field. Choose a text box, search field, or editable area.")
            if clear:
                await page.keyboard.press("Control+a")
                await page.keyboard.press("Backspace")
                await asyncio.sleep(_random.uniform(0.15, 0.35))
            # Read before typing: a short dwell on the focused field/page,
            # like a person orienting before they start.
            await asyncio.sleep(_random.uniform(0.3, 0.8))
            words = str(text).split(" ")
            for wi, word in enumerate(words):
                if not word and wi:
                    await page.keyboard.type(" ", delay=_random.randint(40, 90))
                    continue
                typo_at = -1
                if len(word) >= 4 and _random.random() < 0.02:
                    typo_at = _random.randrange(len(word))
                if typo_at >= 0:
                    wrong = word[:typo_at] + chr((ord(word[typo_at]) + 1) % 128) + word[typo_at + 1:]
                    await page.keyboard.type(wrong, delay=_random.randint(45, 110))
                    await asyncio.sleep(_random.uniform(0.25, 0.55))
                    await page.keyboard.press("Backspace")
                    await page.keyboard.type(word[typo_at], delay=_random.randint(45, 110))
                else:
                    await page.keyboard.type(word, delay=_random.randint(45, 115))
                if wi < len(words) - 1:
                    await page.keyboard.type(" ", delay=_random.randint(40, 90))
                    if word.endswith((".", ",", "!", "?", ";", ":")):
                        await asyncio.sleep(_random.uniform(0.25, 0.65))
                    elif _random.random() < 0.08:
                        await asyncio.sleep(_random.uniform(0.2, 0.45))
        except BrowserError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Typing failed: {str(e).splitlines()[0]}") from e
        self._invalidate_snapshot()
        await self._settle(0.3)
        st = await self.state()
        # Read back what actually landed in the field so the caller can catch
        # typos/truncation instead of narrating success (perception loop).
        try:
            readback = await loc.input_value(timeout=2000)
        except Exception:
            try:
                readback = await loc.inner_text(timeout=2000)
            except Exception:
                readback = ""
        st["field_value"] = str(readback or "")[:300]
        return st

    async def fill_credentials(self, username: str, password: str,
                               username_selector: str | None = None, password_selector: str | None = None,
                               signup: bool = False) -> dict:
        """Fill a login form with credentials the user typed in chat. Never logged, never returned to the model."""
        page = await self.ensure_page()
        p_sel = (password_selector or "").strip() or "input[type=password]"
        ok_user = ok_pass = False
        pass_group = page.locator(p_sel)
        try:
            pass_field = None
            for idx in range(await pass_group.count()):
                candidate = pass_group.nth(idx)
                if await candidate.is_visible(timeout=500) and await candidate.is_editable(timeout=500):
                    pass_field = candidate
                    break
            if pass_field is None:
                return {"filled": False, "username_filled": False, "password_required": True}
        except Exception:
            return {"filled": False, "username_filled": False, "password_required": True}

        # Restrict the username search to the same form as the password when
        # possible. Many pages place a global search box before the login form.
        scope = page
        try:
            form = pass_field.locator("xpath=ancestor::form[1]")
            if await form.count():
                scope = form
        except Exception:
            pass
        password_targets = [pass_field]
        if signup and not password_selector:
            try:
                form_passwords = scope.locator('input[type="password"]')
                password_targets = []
                for idx in range(await form_passwords.count()):
                    candidate = form_passwords.nth(idx)
                    if await candidate.is_visible(timeout=500) and await candidate.is_editable(timeout=500):
                        password_targets.append(candidate)
                if not password_targets:
                    password_targets = [pass_field]
            except Exception:
                password_targets = [pass_field]
        if username:
            if username_selector:
                candidates = [scope.locator(username_selector).first]
            else:
                selectors = (
                    'input[autocomplete="username"]:visible', 'input[type="email"]:visible',
                    'input[name*="user" i]:visible', 'input[id*="user" i]:visible',
                    'input[name*="email" i]:visible', 'input[id*="email" i]:visible',
                    'input[placeholder*="email" i]:visible', 'input[placeholder*="user" i]:visible',
                    'input[type="text"]:visible', 'input:not([type]):visible',
                )
                candidates = [scope.locator(sel).first for sel in selectors]
            for candidate in candidates:
                try:
                    if await candidate.count() and await candidate.is_visible(timeout=500) and await candidate.is_editable(timeout=500):
                        info = await candidate.evaluate("e => ({type:(e.type||'').toLowerCase(), autocomplete:(e.autocomplete||'').toLowerCase(), name:(e.name||'').toLowerCase(), id:(e.id||'').toLowerCase()})")
                        if info.get("type") in ("password", "search", "hidden") or info.get("autocomplete", "").startswith(("current-password", "new-password", "cc-")):
                            continue
                        if info.get("type") == "tel" and not username_selector:
                            continue
                        await candidate.fill(username, timeout=2500)
                        ok_user = True
                        break
                except Exception:
                    continue
        filled_passwords = 0
        for target in password_targets:
            try:
                await target.fill(password, timeout=3000)
                filled_passwords += 1
            except Exception:  # noqa: BLE001 - non-standard input: click it and keyboard-type
                try:
                    await target.click(timeout=3000)
                    await page.keyboard.type(password, delay=15)
                    filled_passwords += 1
                except Exception:
                    continue
        ok_pass = filled_passwords == len(password_targets) and filled_passwords > 0
        await self._settle(0.2)
        self._invalidate_snapshot()
        return {"filled": ok_pass, "username_filled": ok_user, "password_required": not ok_pass,
                "password_fields_filled": filled_passwords}

    async def fill_card(self, card: dict) -> dict:
        """Fill payment fields from a Vault card dict. Values go straight into
        the page, are never logged, and never returned to the model."""
        page = await self.ensure_page()
        filled = 0
        fields = [
            ("number", ('input[autocomplete="cc-number"]:visible', 'input[name*="card" i]:visible',
                        'input[id*="card" i]:visible', 'input[name*="number" i]:visible')),
            ("exp", ('input[autocomplete="cc-exp"]:visible', 'input[autocomplete="cc-exp-month"]:visible',
                     'input[name*="exp" i]:visible', 'input[id*="exp" i]:visible')),
            ("cvc", ('input[autocomplete="cc-csc"]:visible', 'input[name*="cvc" i]:visible',
                     'input[name*="cvv" i]:visible', 'input[id*="cvc" i]:visible')),
            ("name", ('input[autocomplete="cc-name"]:visible', 'input[name*="cardholder" i]:visible',
                      'input[name*="name"]')),
        ]
        for key, selectors in ((k, v) for k, v in fields):
            value = str(card.get(key) or "").strip()
            if not value:
                continue
            for sel in selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.count() and await loc.is_visible(timeout=500) and await loc.is_editable(timeout=500):
                        await loc.fill(value, timeout=2500)
                        filled += 1
                        break
                except Exception:
                    continue
        await self._settle(0.2)
        self._invalidate_snapshot()
        return {"filled": filled}

    async def otp_fill(self, code: str, press_enter: bool = True) -> dict:
        """Type a one-time code the user sent in chat. The value goes straight into the page,
        is never logged, and is never returned to the model."""
        page = await self.ensure_page()
        code = (code or "").strip()
        if not code:
            return {"filled": False, "field": "", "pressed": False}
        # Match fields that identify themselves as verification inputs. Never
        # guess at an arbitrary text/password/tel field: that can corrupt a
        # login form or put a code into the wrong account field.
        sels = [
            'input[autocomplete="one-time-code"]:visible',
            'input[aria-label*="code" i]:visible', 'input[placeholder*="code" i]:visible',
            'input[name*="code" i]:visible', 'input[id*="code" i]:visible',
            'input[name*="otp" i]:visible', 'input[id*="otp" i]:visible',
            'input[name*="verif" i]:visible, input[name*="pin" i]:visible',
            'input[id*="verif" i]:visible, input[id*="pin" i]:visible',
        ]
        field = ""
        for sel in sels:
            try:
                group = page.locator(sel)
                count = await group.count()
                if not count:
                    continue
                if count > 1 and count == len(code):
                    # Common OTP UIs render one input per digit.
                    for idx, digit in enumerate(code):
                        await group.nth(idx).fill(digit, timeout=2500)
                    await group.nth(0).focus(timeout=1000)
                    field = sel + " (segmented)"
                    break
                loc = group.first
                if not await loc.is_editable(timeout=1500):
                    continue
                await loc.fill(code, timeout=2500)
                field = sel
                break
            except Exception:  # noqa: BLE001 - wrong shape: try the next
                continue
        pressed = False
        if field and press_enter:
            try:
                await page.keyboard.press("Enter")
                pressed = True
            except Exception:  # noqa: BLE001
                pass
        await self._settle(0.5)
        self._invalidate_snapshot()
        return {"filled": bool(field), "field": field, "pressed": pressed}

    async def otp_prompt_present(self) -> bool:
        """Confirm a visible code prompt before asking the user for a code."""
        page = await self.ensure_page()
        selectors = (
            'input[autocomplete="one-time-code"]:visible',
            'input[aria-label*="code" i]:visible', 'input[placeholder*="code" i]:visible',
            'input[name*="code" i]:visible', 'input[id*="code" i]:visible',
            'input[name*="otp" i]:visible', 'input[id*="otp" i]:visible',
            'input[name*="verif" i]:visible', 'input[id*="verif" i]:visible',
            'input[name*="pin" i]:visible', 'input[id*="pin" i]:visible',
        )
        for selector in selectors:
            try:
                group = page.locator(selector)
                for idx in range(await group.count()):
                    field = group.nth(idx)
                    if await field.is_visible(timeout=300) and await field.is_editable(timeout=300):
                        return True
            except Exception:
                continue
        return False

    async def select_option(self, element: int, value: str) -> dict:
        page = await self.ensure_page()
        if not self.snapshot_valid or self.snapshot_page is not page:
            raise BrowserError("That dropdown is stale. Take a fresh browser_snapshot and choose it again.")
        loc = page.locator(f'[data-gb-id="{int(element)}"]').first
        try:
            if await loc.count() == 0:
                raise BrowserError("That dropdown is stale. Take a fresh browser_snapshot and choose it again.")
            try:
                await loc.select_option(label=value, timeout=5000)
            except Exception:
                await loc.select_option(value=value, timeout=5000)
        except BrowserError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Select failed: {str(e).splitlines()[0]}") from e
        self._invalidate_snapshot()
        await self._settle(0.3)
        return await self.state()

    async def press(self, key: str) -> dict:
        page = await self.ensure_page()
        before = page.url
        try:
            await page.keyboard.press(key)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"Key press failed: {str(e).splitlines()[0]}") from e
        self._invalidate_snapshot()
        await self._settle(0.4)
        st = await self.state()
        st["navigated"] = st["url"] != before
        return st

    async def scroll(self, direction: str = "down", amount: int = 600) -> dict:
        self._invalidate_snapshot()
        page = await self.ensure_page()
        dy = amount if direction == "down" else -amount if direction == "up" else 0
        dx = amount if direction == "right" else -amount if direction == "left" else 0
        await page.mouse.move(400, 300)
        await page.mouse.wheel(dx, dy)
        await asyncio.sleep(0.3)
        return await self.state()

    async def wait_for(self, text: str | None, seconds: float) -> dict:
        page = await self.ensure_page()
        matched = not bool(text)
        if text:
            try:
                await page.get_by_text(text).first.wait_for(timeout=int(seconds * 1000))
                matched = True
            except Exception:
                matched = False
        else:
            await asyncio.sleep(min(seconds, 30))
        state = await self.state()
        state["wait_matched"] = matched
        state["wait_text"] = str(text or "")[:160]
        return state

    # -- takeover remote-desktop input -----------------------------------------
    async def user_input(self, ev: dict) -> dict:
        self._invalidate_snapshot()
        page = await self.ensure_page()
        t = ev.get("type")
        if t == "click":
            await page.mouse.click(float(ev["x"]), float(ev["y"]), button=ev.get("button", "left"), click_count=int(ev.get("count", 1)))
        elif t == "scroll":
            await page.mouse.move(float(ev.get("x", 400)), float(ev.get("y", 300)))
            await page.mouse.wheel(float(ev.get("dx", 0)), float(ev.get("dy", 0)))
        elif t == "key":
            await page.keyboard.press(str(ev["key"]))
        elif t == "text":
            await page.keyboard.type(str(ev["text"]), delay=5)
            # Mobile takeover sends text through a native keyboard. Honour the
            # submit flag so search boxes and forms behave exactly like an
            # Android IME action instead of requiring a second tap on the page.
            if ev.get("submit"):
                await page.keyboard.press("Enter")
        elif t == "navigate":
            url = str(ev["url"])
            if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
                url = "https://" + url
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception:
                pass
        elif t == "back":
            await page.go_back(timeout=10000)
        elif t == "reload":
            await page.reload(timeout=20000)
        else:
            raise BrowserError(f"Unknown input type {t!r}")
        await asyncio.sleep(0.15)
        return await self.state()

    async def close(self) -> None:
        self._invalidate_snapshot()
        self.pending_auth_credentials = None
        self.pending_auth_credentials_at = 0.0
        self.pending_login_domain = ""
        for p in list(self.pages):
            try:
                await p.close()
            except Exception:
                pass
        self.pages, self.page = [], None


class BrowserHost:
    def __init__(self, settings: Settings, net: NetworkPolicy, events: EventBus | None = None):
        self.settings, self.net, self.events = settings, net, events
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, name="browser-host", daemon=True)
        self.thread.start()
        self._pw: Any = None
        # Each account gets its own persistent browser profile. Keep contexts
        # lazy so an account only consumes browser resources after using it.
        self._contexts: dict[str, Any] = {}
        # Proxy each cached context was LAUNCHED with. Playwright/Chrome pin
        # the proxy at launch, so when egress changes (phone tunnel connects
        # or its local port churns) the cached context must be relaunched or
        # traffic keeps exiting via the datacenter IP (QA-verified Dec 17:
        # tunnel live + residential, Bot ipify still showed the VM IP).
        self._ctx_proxy: dict[str, str] = {}
        self._cdp_browsers: dict[str, Any] = {}
        self._chrome_processes: dict[str, subprocess.Popen] = {}
        self._shared_sessions: dict[str, dict] = {}
        self._shared_session_loaded: set[str] = set()
        self._shared_session_applied: dict[int, str] = {}
        self._ctx: Any = None
        self._ctx_lock: asyncio.Lock | None = None
        self.screens: dict[str, Screen] = {}
        self._page_owner: dict[int, str] = {}
        self.owner_for_bot: Callable[[str], str] | None = None
        self.profile_key_for_owner: Callable[[str], str] | None = None
        self.proxy_for_bot: Callable[[str], str] | None = None
        self._screens_lock = threading.Lock()
        self.on_event: Callable[[str, dict], None] | None = None
        self.last_error = ""
        try:
            from . import host as host_module
            self.displays = DisplayManager(paths.data_dir(), host_module)
        except Exception:
            self.displays = DisplayManager(paths.data_dir())

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _emit(self, type_: str, **data: Any) -> None:
        if self.on_event:
            self.on_event(type_, data)

    def call(self, coro_fn: Callable, *args: Any, timeout: float = 90.0, **kwargs: Any) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro_fn(*args, **kwargs), self.loop)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise BrowserError("The browser operation timed out.") from e

    async def share_session(self, owner: str, source_bot_id: str, target_bot_id: str, domains: list[str]) -> dict:
        """Securely snapshot selected authenticated origins for one same-owner Bot handoff."""
        owner = str(owner or "").strip().lower()
        target_bot_id = str(target_bot_id or "").strip()
        source_bot_id = str(source_bot_id or "").strip()
        clean_domains = sorted({str(x).strip().lower().lstrip(".") for x in domains if str(x).strip()})[:5]
        if not owner or not source_bot_id or not target_bot_id or source_bot_id == target_bot_id or not clean_domains:
            raise BrowserError("Choose a different Bot and one to five exact website domains to share.")
        screen = self.screen(source_bot_id, owner=owner)
        page = await screen.ensure_page()
        current_host = (urlparse(page.url).hostname or "").lower()
        if urlparse(page.url).scheme != "https" or current_host not in clean_domains:
            raise BrowserError("The current page must be HTTPS and its exact hostname must be listed before its session can be shared.")
        ctx = page.context
        state = await ctx.storage_state()
        cookies = []
        for cookie in state.get("cookies", []):
            domain = str(cookie.get("domain") or "").lower().lstrip(".")
            if domain in clean_domains:
                cookies.append(cookie)
        origins = []
        for entry in state.get("origins", []):
            origin = str(entry.get("origin") or "")
            host = (urlparse(origin).hostname or "").lower()
            if urlparse(origin).scheme == "https" and host in clean_domains:
                origins.append(entry)
        transfer = {"created_at": time.time(), "expires_at": time.time() + 7 * 24 * 60 * 60,
                    "domains": clean_domains, "cookies": cookies[:500], "origins": origins[:20]}
        serialized = json.dumps(transfer, separators=(",", ":"))
        if len(serialized) > 1_000_000:
            raise BrowserError("This site's login state is too large to share safely (1 MB limit).")
        profile = str(self.profile_key_for_owner(owner) if self.profile_key_for_owner else owner).strip().lower() or "legacy"
        from . import secrets as secret_store
        key = f"browser-session-transfer:{profile}:{target_bot_id}"
        secret_store.set_secret(key, serialized)
        cache_id = profile + "::" + target_bot_id
        self._shared_sessions[cache_id] = transfer
        self._shared_session_loaded.add(cache_id)
        return {"ok": True, "target_bot_id": target_bot_id, "domains": clean_domains,
                "cookie_count": len(cookies), "origin_count": len(origins), "expires_at": transfer["expires_at"]}

    async def apply_shared_session(self, context: Any, owner: str, bot_id: str) -> None:
        owner = str(owner or "").strip().lower()
        bot_id = str(bot_id or "").strip()
        profile = str(self.profile_key_for_owner(owner) if self.profile_key_for_owner else owner).strip().lower() or "legacy"
        cache_id = profile + "::" + bot_id
        if cache_id not in self._shared_session_loaded:
            from . import secrets as secret_store
            raw = secret_store.get_secret(f"browser-session-transfer:{profile}:{bot_id}")
            transfer = None
            if raw:
                try:
                    transfer = json.loads(raw)
                    if float(transfer.get("expires_at") or 0) <= time.time():
                        secret_store.delete_secret(f"browser-session-transfer:{profile}:{bot_id}")
                        transfer = None
                except Exception:
                    transfer = None
            self._shared_sessions[cache_id] = transfer or {}
            self._shared_session_loaded.add(cache_id)
        transfer = self._shared_sessions.get(cache_id) or {}
        version = hashlib.sha256(json.dumps(transfer, sort_keys=True).encode()).hexdigest() if transfer else ""
        context_id = id(context)
        if not version or self._shared_session_applied.get(context_id) == version:
            return
        cookies = transfer.get("cookies") or []
        if cookies:
            await context.add_cookies(cookies)
        origin_data = {str(x.get("origin") or ""): {str(item.get("name") or ""): str(item.get("value") or "")
                        for item in (x.get("localStorage") or []) if item.get("name")}
                      for x in (transfer.get("origins") or []) if x.get("origin")}
        if origin_data:
            payload = json.dumps(origin_data, separators=(",", ":"))
            script = "(() => { const all = " + payload + "; const values = all[location.origin]; if (!values) return; " \
                     "for (const [k,v] of Object.entries(values)) { try { localStorage.setItem(k,v); } catch (_) {} } })();"
            await context.add_init_script(script)
            for page in context.pages:
                try:
                    await page.evaluate("values => { for (const [k,v] of Object.entries(values[location.origin] || {})) { try { localStorage.setItem(k,v); } catch (_) {} } }", origin_data)
                except Exception:
                    pass
        self._shared_session_applied[context_id] = version

    async def revoke_shared_session(self, owner: str, bot_id: str) -> None:
        """Remove an unexpired browser handoff when its target Bot is deleted."""
        owner = str(owner or "").strip().lower()
        bot_id = str(bot_id or "").strip()
        profile = str(self.profile_key_for_owner(owner) if self.profile_key_for_owner else owner).strip().lower() or "legacy"
        cache_id = profile + "::" + bot_id
        self._shared_sessions.pop(cache_id, None)
        self._shared_session_loaded.discard(cache_id)
        from . import secrets as secret_store
        secret_store.delete_secret(f"browser-session-transfer:{profile}:{bot_id}")

    # -- egress policy: login-sensitive sites require a residential exit -----
    _SENSITIVE_HOSTS = ("linkedin.com", "whatsapp.com", "web.whatsapp.com", "facebook.com",
                        "instagram.com", "x.com", "twitter.com", "mail.google.com",
                        "accounts.google.com", "amazon.", "ebay.", "takealot.", "jumia.",
                        "binance.", "kucoin.", "okx.", "bybit.", "coinbase.", "kraken.")

    @staticmethod
    def _classify_ipinfo(info: dict) -> str:
        if info.get("hosting"):
            return "hosting"
        if info.get("proxy"):
            return "proxy"
        if info.get("mobile"):
            return "mobile"
        return "residential"

    async def _egress_info(self, bot_id: str, owner: str) -> dict:
        """Exit IP classification for this Bot (cached 1h in settings)."""
        cache_key = "computer.egress_cache"
        cache = self.settings.get(cache_key, {}) or {}
        hit = cache.get(bot_id) if isinstance(cache, dict) else None
        now_t = time.time()
        if hit and now_t - float(hit.get("ts") or 0) < 3600:
            return hit
        proxy_url = ""
        try:
            if self.proxy_for_bot:
                proxy_url = str(self.proxy_for_bot(bot_id) or "")
        except Exception:
            proxy_url = ""
        if not proxy_url:
            try:
                proxy_url = str((self.settings.get("computer", {}) or {}).get("proxy") or "")
            except Exception:
                proxy_url = ""
        def _probe() -> dict:
            import httpx
            url = "http://ip-api.com/json?fields=status,country,regionName,city,isp,org,mobile,proxy,hosting,query"
            kw = {"timeout": 20}
            if proxy_url:
                try:
                    client = httpx.Client(proxy=proxy_url, **kw)
                except TypeError:
                    client = httpx.Client(proxies=proxy_url, **kw)
            else:
                client = httpx.Client(**kw)
            with client:
                r = client.get(url)
                r.raise_for_status()
                return r.json()
        try:
            info = await asyncio.to_thread(_probe)
        except Exception as exc:
            return {"classification": "unknown", "error": str(exc)[:200], "ip": "", "isp": ""}
        out = {
            "classification": self._classify_ipinfo(info),
            "ip": info.get("query") or "", "country": info.get("country") or "",
            "city": info.get("city") or "", "isp": info.get("isp") or "",
            "hosting": bool(info.get("hosting")), "proxy_flag": bool(info.get("proxy")),
            "mobile": bool(info.get("mobile")), "ts": now_t, "via_proxy": bool(proxy_url),
        }
        try:
            if not isinstance(cache, dict):
                cache = {}
            cache[bot_id] = out
            self.settings.set(cache_key, cache)
        except Exception:
            pass
        return out

    async def _egress_gate(self, bot_id: str, owner: str, url: str) -> str:
        """Permanent prevention: login-sensitive destinations may only be
        opened through a residential/mobile exit. Cloud/datacenter egress is
        refused BEFORE navigation (sign-in and sign-up alike), so a Bot can
        never establish a flagged session from the server IP. Policy from
        settings computer.egress_policy: block (default) | warn | allow."""
        try:
            comp = self.settings.get("computer", {}) or {}
        except Exception:
            comp = {}
        policy = str(comp.get("egress_policy") or "block").lower()
        if policy == "allow":
            return ""
        host = (urlparse(url).hostname or "").lower()
        sensitive = comp.get("sensitive_hosts") or list(self._SENSITIVE_HOSTS)
        if not any(host == str(h).lower().lstrip(".") or host.endswith("." + str(h).lower().lstrip(".")) or str(h).lower() in host for h in sensitive):
            return ""
        info = await self._egress_info(bot_id, owner)
        klass = str(info.get("classification") or "unknown")
        if klass in ("residential", "mobile"):
            return ""
        if policy == "warn":
            return ""
        return (f"Blocked by egress policy: {host} is a login-sensitive site and this Bot's browser "
                f"currently exits via a {klass} connection ({info.get('ip') or 'unknown IP'}"
                f"{' · ' + str(info.get('isp')) if info.get('isp') else ''}). Signing in or signing up from a "
                "datacenter IP is exactly what gets accounts flagged. Connect the home tunnel first: "
                "in Bot settings set Network proxy to your home proxy, e.g. socks5://TOKEN@100.x.x.x:1080 "
                "(Tailscale/WireGuard home device running the companion socks proxy), then tap Test proxy — "
                "or run this task on the phone itself via Device Bridge (Connect tab), where the connection "
                "is your phone's own mobile/Wi-Fi IP. "
                "Public browsing of non-login sites remains allowed from the cloud.")

    def _desired_proxy(self, bot_id: str, comp: dict) -> str:
        """Egress proxy a NEW launch for this Bot should use right now:
        per-Bot tunnel/private proxy wins over the account-wide default.
        Malformed values are denied rather than failing the launch."""
        proxy_url = ""
        if bot_id and self.proxy_for_bot:
            try:
                proxy_url = str(self.proxy_for_bot(bot_id) or "").strip()
            except Exception:
                proxy_url = ""
        if not proxy_url:
            proxy_url = str(comp.get("proxy") or "").strip()
        if proxy_url and urlparse(proxy_url).scheme not in ("http", "https", "socks5"):
            proxy_url = ""
        return proxy_url

    async def _context(self, owner: str = "", bot_id: str = ""):
        if self._ctx_lock is None:
            self._ctx_lock = asyncio.Lock()
        async with self._ctx_lock:
            owner = str(owner or "").strip().lower()
            profile_key = self.profile_key_for_owner(owner) if self.profile_key_for_owner else owner
            profile_key = str(profile_key or "").strip().lower()
            bot_id = str(bot_id or "").strip()
            disp_key = self.display_key_for(bot_id, owner) if bot_id else profile_key
            runtime = self.displays.runtime(disp_key) if bot_id else None
            comp = self.settings.get("computer", {})
            visible = bool(comp.get("visible", False)) or runtime is not None
            # One shared context per account profile in BOTH modes: Bots share
            # logins/cookies/files live, each keeping its own Screen/pages.
            context_key = profile_key
            ctx = self._contexts.get(context_key)
            if ctx is not None:
                try:
                    _ = ctx.pages
                    if not getattr(ctx, "_gb_dead", False):
                        if self._desired_proxy(bot_id, comp) == self._ctx_proxy.get(context_key, ""):
                            self._ctx = ctx
                            return ctx
                        # Egress changed since launch (phone tunnel connected,
                        # disconnected, or its local port churned): this
                        # context/Chrome process was launched with the old
                        # proxy and would keep exiting via the datacenter IP.
                        # Kill the process + context below; the persistent
                        # profile keeps cookies and logins across the relaunch.
                        proc = self._chrome_processes.pop(context_key, None)
                        if proc is not None:
                            try: proc.terminate()
                            except Exception: pass
                        cdp = self._cdp_browsers.pop(context_key, None)
                        if cdp is not None:
                            try: await cdp.close()
                            except Exception: pass
                        self._ctx_proxy.pop(context_key, None)
                except Exception:
                    pass
                self._contexts.pop(context_key, None)
                if self._ctx is ctx:
                    self._ctx = None
                try:
                    await ctx.close()
                except Exception:
                    pass
            try:
                from playwright.async_api import async_playwright
            except ImportError as e:  # pragma: no cover
                raise BrowserError("Playwright is not installed. Run: pip install playwright") from e
            if self._pw is None:
                self._pw = await async_playwright().start()
            comp = self.settings.get("computer", {})
            which = str(comp.get("browser", "chromium") or "chromium").lower()
            if which not in ("chromium", "chrome"):
                which = "chromium"
            # Chromium is the stable default; installed Chrome remains an optional
            # local choice. Playwright supplies a user agent matching the engine.
            visible = bool(comp.get("visible", False)) or runtime is not None
            launch_kw: dict[str, Any] = dict(
                headless=False if visible else bool(comp.get("headless", True)),
                viewport={"width": int(comp.get("viewport_w", 1280)), "height": int(comp.get("viewport_h", 800))},
                accept_downloads=True, locale="en-US", channel="chrome" if which == "chrome" else "chromium",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
                args=[
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--lang=en-US",
                    # Keep hosted Android/Linux sandboxes responsive when a
                    # provider page creates many renderer processes. These are
                    # conservative stability flags; website behavior remains
                    # unchanged while idle/background work uses less RAM.
                    "--renderer-process-limit=4",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-features=Translate,OptimizationHints,MediaRouter",
                ],
            )
            if visible:
                # Playwright otherwise launches a second hidden display.  On
                # the hosted Linux machine this is the same X display exposed
                # by InstaBox's interactive desktop stream.
                if runtime is None and bot_id:
                    try:
                        from . import host as host_module
                        runtime = self.displays.ensure(disp_key, host_module.public_url())
                    except Exception as e:
                        raise BrowserError(f"Could not create the Bot desktop: {e}") from e
                env = dict(os.environ)
                env["DISPLAY"] = (f":{runtime.display}" if runtime is not None else str(comp.get("display") or ":1"))
                launch_kw["env"] = env
            # Per-Bot egress proxy (user tunnel/private network) wins over the
            # account-wide default. Deny malformed values rather than letting
            # Playwright fail the whole computer launch.
            proxy_url = self._desired_proxy(bot_id, comp)
            self._ctx_proxy[context_key] = proxy_url
            if proxy_url:
                launch_kw["proxy"] = {"server": proxy_url}
                # With a residential/tunnel proxy, WebRTC must never leak the
                # VM's real IP: force proxy-only ICE handling.
                launch_kw["args"] = list(launch_kw.get("args") or []) + ["--force-webrtc-ip-handling-policy=proxy-only"]
            profile_dir = paths.browser_profile_dir(context_key or None)
            if visible:
                # Grok's hosted browser is a real Chrome-family process on the
                # X11 desktop, controlled by Playwright over CDP. Prefer the
                # platform's box-chrome wrapper; the VM currently provides
                # Chromium, so use it as the equivalent executable when the
                # wrapper/Google Chrome binary is absent.
                exe = str(comp.get("chrome_executable") or "").strip()
                if not exe:
                    wrapper = Path("/data/home/zerothebot/bin/box-chrome")
                    exe = str(wrapper) if wrapper.exists() else (shutil.which("box-chrome") or shutil.which("google-chrome") or shutil.which("chromium") or "")
                if not exe:
                    raise BrowserError("No visible Chrome-family browser is installed on the VM.")
                # Stable CDP allocation: the same account reconnects to the
                # same loopback port after a restart, while different account
                # profiles never collide.
                port = int(runtime.cdp_port) if runtime is not None else 9222 + (int(hashlib.sha256(context_key.encode()).hexdigest()[:6], 16) % 400)
                env = dict(os.environ)
                env["DISPLAY"] = (f":{runtime.display}" if runtime is not None else str(comp.get("display") or ":1"))
                cdp_args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={profile_dir}",
                            f"--window-size={int(comp.get('viewport_w', 1280))},{int(comp.get('viewport_h', 800))}",
                            "--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage",
                            "--renderer-process-limit=4"]
                if proxy_url:
                    # The visible desktop Chrome is launched as a raw process
                    # here (not via Playwright launch kwargs), so the egress
                    # proxy must go in as a Chrome flag or it is silently
                    # ignored and every Bot page exits via the datacenter IP
                    # even with the phone tunnel connected (QA Dec 17).
                    cdp_args.append(f"--proxy-server={proxy_url}")
                    cdp_args.append("--force-webrtc-ip-handling-policy=proxy-only")
                try:
                    self._enable_live_captions(profile_dir)
                    proc = subprocess.Popen(cdp_args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            start_new_session=(os.name != "nt"))
                    self._chrome_processes[context_key] = proc
                    browser = None
                    for _ in range(80):
                        try:
                            browser = await self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                            break
                        except Exception:
                            await asyncio.sleep(0.25)
                    if browser is None:
                        raise BrowserError("The visible browser did not expose its CDP endpoint.")
                    contexts = browser.contexts
                    ctx = contexts[0] if contexts else await browser.new_context(viewport={"width": 1280, "height": 800}, accept_downloads=True)
                    self._cdp_browsers[context_key] = browser
                    self._contexts[context_key] = ctx
                    self._ctx = ctx
                    return await self._finish_context(ctx, context_key)
                except Exception as e:
                    proc = self._chrome_processes.pop(context_key, None)
                    if proc:
                        try: proc.terminate()
                        except Exception: pass
                    self.last_error = str(e).splitlines()[0]
                    raise BrowserError(self.last_error) from e
            try:
                ctx = await self._pw.chromium.launch_persistent_context(str(profile_dir), **launch_kw)
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                if which == "chrome" and ("Executable doesn't exist" in msg or "Channel" in msg or "chrome" in msg.lower()):
                    try:  # installed Chrome unusable: fall back to the bundled build and say so
                        launch_kw.pop("channel", None)
                        ctx = await self._pw.chromium.launch_persistent_context(str(profile_dir), **launch_kw)
                        self.last_error = "Google Chrome could not be started, using the bundled Chromium instead."
                    except Exception as e2:  # noqa: BLE001
                        msg = str(e2)
                    else:
                        self._contexts[context_key] = ctx
                        self._ctx = ctx
                        await self._finish_context(ctx, context_key)
                        self.last_error = "Google Chrome could not be started, using the bundled Chromium instead."
                        return ctx
                if "Executable doesn't exist" in msg or "playwright install" in msg:
                    self.last_error = "The browser engine is not installed. Run:  python -m playwright install chromium"
                elif "ProcessSingleton" in msg or "user data directory is already in use" in msg:
                    self.last_error = "This account's browser profile is locked by another process. Close other ZerotheBot services using this data directory."
                else:
                    if ("shared librar" in msg or ".so" in msg) and "playwright install" not in msg:
                        # Rootless Linux host (Docker, hosted runners): fetch the missing
                        # system libraries into our data folder and try once more.
                        from . import browser_deps

                        libdir = browser_deps.ensure_for_launch(msg, paths.data_dir() / "browser-libs")
                        if libdir:
                            os.environ["LD_LIBRARY_PATH"] = libdir + (":" + os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else "")
                            try:
                                ctx = await self._pw.chromium.launch_persistent_context(str(profile_dir), **launch_kw)
                                self._contexts[context_key] = ctx
                                self._ctx = ctx
                                return await self._finish_context(ctx, context_key)
                            except Exception as e2:  # noqa: BLE001
                                msg = str(e2)
                    self.last_error = "Could not start the browser: " + msg.splitlines()[0]
                raise BrowserError(self.last_error) from e
            self._contexts[context_key] = ctx
            self._ctx = ctx
            return await self._finish_context(ctx, context_key)

    async def _finish_context(self, ctx: Any, profile_key: str) -> Any:
        self.last_error = ""

        def _context_closed(*_):
            # Capture this context. A delayed close event from an old browser
            # process must never mark a newly launched context as dead.
            setattr(ctx, "_gb_dead", True)
            if self._contexts.get(profile_key) is ctx:
                self._contexts.pop(profile_key, None)
                self._ctx_proxy.pop(profile_key, None)
            if self._ctx is ctx:
                self._ctx = None

        ctx.on("close", _context_closed)
        await ctx.expose_binding("__gbRecord", self._on_record)
        await ctx.add_init_script(RECORDER_JS)
        return ctx

    async def _on_record(self, source, data) -> None:
        page = source.get("page") if isinstance(source, dict) else getattr(source, "page", None)
        bot_id = self._page_owner.get(id(page))
        scr = self.screens.get(bot_id or "")
        if scr and scr.recording is not None:
            clean = {k: v for k, v in data.items() if v not in (None, "")}
            scr._record(clean)

    def screen(self, bot_id: str, owner: str | None = None) -> Screen:
        owner = str(owner if owner is not None else (self.owner_for_bot(bot_id) if self.owner_for_bot else "") or "").strip().lower()
        with self._screens_lock:
            scr = self.screens.get(bot_id)
            if scr is None:
                scr = self.screens[bot_id] = Screen(self, bot_id, owner)
            elif scr.owner != owner:
                raise BrowserError("This Bot's browser session belongs to a different account.")
            return scr

    def _enable_live_captions(self, profile_dir) -> None:
        """Best-effort: turn on Chrome Live Captions in the persistent profile
        so meeting audio playing in the browser gets on-screen captions that
        meeting_captions_capture can harvest from page text."""
        try:
            prefs_path = Path(profile_dir) / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs: dict = {}
            if prefs_path.is_file():
                try:
                    prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
                except Exception:
                    prefs = {}
            caps = prefs.setdefault("captions", {})
            glob = caps.setdefault("global", {})
            if glob.get("enabled") is not True:
                glob["enabled"] = True
                prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
        except Exception:
            pass

    def display_key_for(self, bot_id: str, owner: str = "") -> str:
        """Owner-shared computer key: every Bot of one account shares ONE
        visible desktop + browser profile (separate tabs/screens per Bot),
        matching the one-computer model. Legacy-profile owners key by Bot."""
        if not owner and self.owner_for_bot:
            try:
                owner = self.owner_for_bot(bot_id) or ""
            except Exception:
                owner = ""
        pk = self.profile_key_for_owner(owner) if self.profile_key_for_owner else owner
        pk = str(pk or "").strip().lower()
        return pk or f"bot:{bot_id}"

    def status(self) -> dict:
        out = {}
        for bid, s in self.screens.items():
            alive = s.page is not None and not s.page.is_closed()
            runtime = self.displays.runtime(self.display_key_for(bid, s.owner))
            out[bid] = {"bot_id": bid, "open": alive, "url": s.page.url if alive else "", "takeover": s.takeover,
                        "takeover_reason": s.takeover_reason, "recording": s.recording is not None, "busy": s.busy,
                        "computer": ({"state": "ready", "display": runtime.display, "cdp_port": runtime.cdp_port,
                                      "viewer_url": runtime.viewer_url} if runtime else {"state": "headless"})}
        return out

    def drop_screen(self, bot_id: str) -> None:
        scr = self.screens.pop(bot_id, None)
        owner = str(getattr(scr, "owner", "") or "") if scr else ""
        if scr:
            try:
                self.call(scr.close, timeout=10)
            except Exception:
                pass
        # The desktop is shared per account: only stop it when no other Bot
        # screen of the same owner remains.
        try:
            key = self.display_key_for(bot_id, owner)
            still_open = any(self.display_key_for(bid, str(getattr(s, "owner", "") or "")) == key
                             for bid, s in self.screens.items())
            if not still_open:
                self.displays.stop(key)
        except Exception:
            pass

    def restart(self) -> None:
        """Restart account browser sessions while preserving their profile data."""
        async def _stop():
            for ctx in list(self._contexts.values()):
                try:
                    await ctx.close()
                except Exception:
                    pass
            for browser in list(self._cdp_browsers.values()):
                try: await browser.close()
                except Exception: pass
            for proc in list(self._chrome_processes.values()):
                try: proc.terminate()
                except Exception: pass
            self._cdp_browsers.clear()
            self._chrome_processes.clear()
            self._contexts.clear()
            self._ctx_proxy.clear()
            self._ctx = None
            for s in self.screens.values():
                s.page, s.pages = None, []
                s._invalidate_snapshot()
                s.pending_auth_credentials = None
                s.pending_auth_credentials_at = 0.0
                s.pending_login_domain = ""
        try:
            self.call(_stop, timeout=20)
        except Exception:
            pass

    def set_visible(self, visible: bool, display: str = ":1") -> None:
        """Switch between low-RAM headless automation and visible takeover mode."""
        comp = dict(self.settings.get("computer", {}) or {})
        comp["visible"] = bool(visible)
        comp["headless"] = not bool(visible)
        if display:
            comp["display"] = str(display)
        if visible and str(comp.get("browser") or "chromium").lower() not in ("chrome", "chromium"):
            comp["browser"] = "chromium"
        self.settings.set("computer", comp)
        self.restart()

    def shutdown(self) -> None:
        async def _stop():
            try:
                for ctx in list(self._contexts.values()):
                    try:
                        await ctx.close()
                    except Exception:
                        pass
                for browser in list(self._cdp_browsers.values()):
                    try: await browser.close()
                    except Exception: pass
                for proc in list(self._chrome_processes.values()):
                    try: proc.terminate()
                    except Exception: pass
                self._cdp_browsers.clear()
                self._chrome_processes.clear()
                self._contexts.clear()
                self._ctx = None
                if self._pw is not None:
                    await self._pw.stop()
            except Exception:
                pass
        try:
            self.call(_stop, timeout=15)
        except Exception:
            pass
        try:
            self.displays.stop_all()
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
