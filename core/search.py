"""Search: web search (DuckDuckGo by default, free, no API key) + local search across conversations and Bot memory."""
from __future__ import annotations

import re
from typing import Any, Callable
from urllib.parse import urlparse

from .db import Database, jload
from .threads import blocks_text

MAX_TERMS = 5


# ---------------------------------------------------------------- live web search
class SearchError(Exception):
    """Raised when a search could not be completed."""


def _pick(d: dict, *keys: str, default: str = "") -> str:
    for k in keys:
        v = d.get(k)
        if v:
            return str(v)
    return default


def _raw_html(query: str, max_results: int) -> list[dict[str, Any]]:
    """Dependency-free fallback: DuckDuckGo's HTML endpoint via httpx.

    The VM service install missed the ddgs package (it was only in
    requirements.txt, not requirements-service.txt), which made web_search
    fail with ModuleNotFoundError and forced every search into the slow
    browser path (QA-verified). This parser needs only stdlib + httpx.
    """
    import httpx
    from html.parser import HTMLParser
    from urllib.parse import parse_qs, unquote, urlparse as _up

    class _P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.results: list[dict[str, Any]] = []
            self._cur = None
            self._field = None

        def handle_starttag(self, tag, attrs):
            a = {k: (v or "") for k, v in attrs}
            cls = a.get("class", "")
            if tag == "a" and "result__a" in cls:
                href = a.get("href", "")
                m = parse_qs(_up(href).query).get("uddg", [""])[0]
                self._cur = {"title": "", "url": unquote(m) or href, "body": ""}
                self._field = "title"
            elif tag == "a" and "result__snippet" in cls and self._cur is not None:
                self._field = "body"

        def handle_data(self, data):
            if self._cur is not None and self._field:
                self._cur[self._field] = (self._cur[self._field] + data).strip()

        def handle_endtag(self, tag):
            if tag == "a" and self._cur is not None and self._field == "title":
                if self._cur.get("url"):
                    self.results.append(self._cur)
                self._cur = None
                self._field = None
            elif tag == "a":
                self._field = None

    resp = httpx.get("https://html.duckduckgo.com/html/",
                      params={"q": query}, timeout=20,
                      headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) ZerotheBot search/1.0"})
    resp.raise_for_status()
    parser = _P()
    parser.feed(resp.text)
    return parser.results[:max_results]


def _raw(query: str, max_results: int) -> list[dict[str, Any]]:
    """ddgs first, then the dependency-free DuckDuckGo HTML endpoint.
    The library frequently comes back empty (rate limits/captcha) without
    raising, which used to surface as "No results" and sent Bots into a
    retry loop; an empty result now falls back instead."""
    out: list[dict[str, Any]] = []
    try:
        from ddgs import DDGS
    except ImportError:
        DDGS = None  # type: ignore[assignment]
    if DDGS is not None:
        try:
            with DDGS() as ddgs:
                out = list(ddgs.text(query, max_results=max_results))
        except Exception:  # noqa: BLE001 - many exception types (network, rate limit, captcha)
            out = []
    if not out:
        try:
            out = _raw_html(query, max_results)
        except Exception:  # noqa: BLE001
            out = out or []
    return out


def search_web(query: str, max_results: int = 8) -> list[dict[str, str]]:
    """Return [{"title", "url", "snippet"}] for *query*. Raises SearchError on failure."""
    query = (query or "").strip()
    if not query:
        raise SearchError("Empty search query.")
    limit = max(1, min(int(max_results or 8), 10))
    try:
        raw = _raw(query, limit)
    except SearchError:
        raise
    except Exception as e:  # noqa: BLE001 - the search library raises many types (network, rate limit, captchas)
        raise SearchError(f"Search is unavailable right now ({type(e).__name__}). Try again shortly, "
                          "or fall back to web_fetch / the browser.") from e
    out: list[dict[str, str]] = []
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        url = _pick(r, "url", "href", "link")
        if not url or urlparse(url).scheme not in ("http", "https"):
            continue
        out.append({
            "title": _pick(r, "title", default=url),
            "url": url,
            "snippet": _pick(r, "body", "description", "snippet", "content"),
        })
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------- local search (conversations + memory)
def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def snippet(text: str, terms: list[str], width: int = 70) -> str:
    flat = " ".join(text.split())
    low = flat.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - width)
    end = min(len(flat), pos + width * 2)
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


class Search:
    """Search across everything the user can see: every conversation (Bots and groups) and every Bot's memory."""

    def __init__(self, db: Database, names: Callable[[], dict[str, dict]]):
        self.db, self._names = db, names

    def run(self, query: str, limit: int = 30) -> dict:
        terms = [t for t in re.split(r"\s+", (query or "").lower().strip()) if t][:MAX_TERMS]
        if not terms or sum(len(t) for t in terms) < 2:
            return {"query": query, "messages": [], "memories": []}
        names = self._names()
        where = " AND ".join("m.content LIKE ? ESCAPE '\\'" for _ in terms)
        rows = self.db.query(
            "SELECT m.id, m.thread_id, m.author, m.role, m.content, m.created_at, t.title, t.bot_id, t.group_id, t.kind "
            f"FROM messages m JOIN threads t ON t.id=m.thread_id WHERE m.kind='llm' AND {where} ORDER BY m.id DESC LIMIT ?",
            [*(_like(t) for t in terms), limit * 4])
        groups: dict[str, str] = {}
        messages = []
        for r in rows:
            text = blocks_text(jload(r["content"], []))
            low = text.lower()
            if not text or not all(t in low for t in terms):
                continue
            if r["group_id"] and r["group_id"] not in groups:
                g = self.db.one("SELECT name FROM groups WHERE id=?", (r["group_id"],))
                groups[r["group_id"]] = g["name"] if g else "Group chat"
            bot = names.get(r["bot_id"], {})
            who = "You" if r["author"] == "user" else names.get(r["author"], {}).get("name", r["author"])
            messages.append({"type": "message", "thread_id": r["thread_id"], "bot_id": r["bot_id"], "ts": r["created_at"],
                             "title": r["title"] or "Chat", "where": groups.get(r["group_id"]) or bot.get("name", "Bot"),
                             "emoji": bot.get("emoji", ""), "who": who, "snippet": snippet(text, terms), "group_id": r["group_id"]})
            if len(messages) >= limit:
                break
        mrows = self.db.query("SELECT id, bot_id, text, updated_at FROM memories WHERE " + " AND ".join("text LIKE ? ESCAPE '\\'" for _ in terms)
                              + " ORDER BY updated_at DESC LIMIT 10", [_like(t) for t in terms])
        memories = [{"type": "memory", "bot_id": m["bot_id"], "ts": m["updated_at"], "where": names.get(m["bot_id"], {}).get("name", "Bot"),
                     "emoji": names.get(m["bot_id"], {}).get("emoji", ""), "snippet": snippet(m["text"], terms), "memory_id": m["id"]} for m in mrows]
        return {"query": query, "messages": messages, "memories": memories}
