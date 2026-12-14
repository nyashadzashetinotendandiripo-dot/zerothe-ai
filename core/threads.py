"""Conversation threads and messages.

Messages are stored in provider-neutral block format. In group threads every Bot sees the other
speakers as prefixed user messages, and only the author sees its own tool traces.
"""
from __future__ import annotations

import os
from typing import Any, Callable

from .db import Database, jdump, jload, new_id, now
from .events import EventBus

ORDER = "ORDER BY COALESCE(anchor, id), (anchor IS NOT NULL), id"


def text_blocks(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


def blocks_text(blocks: Any) -> str:
    if isinstance(blocks, str):
        return blocks
    return "\n".join(b.get("text", "") for b in blocks or [] if b.get("type") == "text").strip()


def _synthetic_results(pending: set[str]) -> list[dict]:
    return [{"type": "tool_result", "tool_use_id": p, "is_error": True,
             "content": [{"type": "text", "text": "(This action was interrupted and never completed.)"}]} for p in sorted(pending)]


def fix_pairs(msgs: list[dict], ids: list[int]) -> tuple[list[dict], list[int]]:
    """Make every tool_use followed by its tool_result (stopped or crashed turns can leave gaps)."""
    out: list[dict] = []
    oids: list[int] = []
    pending: set[str] = set()
    for m, mid in zip(msgs, ids):
        if m["role"] == "user":
            results = [b for b in m["content"] if b.get("type") == "tool_result" and b["tool_use_id"] in pending]
            rest = [b for b in m["content"] if b.get("type") != "tool_result"]
            have = {b["tool_use_id"] for b in results}
            results += _synthetic_results(pending - have)
            pending = set()
            content = results + rest
            if content:
                out.append({"role": "user", "content": content})
                oids.append(mid)
            continue
        if pending:
            out.append({"role": "user", "content": _synthetic_results(pending)})
            oids.append(0)
            pending = set()
        out.append(m)
        oids.append(mid)
        pending = {b["id"] for b in m["content"] if b.get("type") == "tool_use"}
    if pending:
        out.append({"role": "user", "content": _synthetic_results(pending)})
        oids.append(0)
    return out, oids


class Threads:
    def __init__(self, db: Database, events: EventBus, names: Callable[[], dict[str, dict]],
                 describe: Callable[[str, dict], str]):
        self.db, self.events, self._names, self._describe = db, events, names, describe

    # -- threads --------------------------------------------------------------
    def create(self, bot_id: str | None, title: str = "New thread", kind: str = "dm",
               group_id: str | None = None, owner: str | None = None) -> dict:
        tid = new_id()
        self.db.insert("threads", {"id": tid, "bot_id": bot_id or "", "group_id": group_id or "", "kind": kind, "title": title,
                                   "owner": owner or "", "created_at": now(), "updated_at": now()})
        self.events.publish("threads", change="created", thread_id=tid, bot_id=bot_id or "")
        return self.get(tid, owner)  # type: ignore

    def get(self, tid: str, owner: str | None = None) -> dict | None:
        if owner is None:
            return self.db.one("SELECT * FROM threads WHERE id=?", (tid,))
        return self.db.one("SELECT * FROM threads WHERE id=? AND owner=?", (tid, owner))

    def list_for_bot(self, bot_id: str, kinds: tuple[str, ...] = ("dm", "routine", "email"),
                     owner: str | None = None) -> list[dict]:
        marks = ",".join("?" for _ in kinds)
        if owner is None:
            return self.db.query(f"SELECT * FROM threads WHERE bot_id=? AND kind IN ({marks}) AND archived=0 ORDER BY updated_at DESC",
                                 (bot_id, *kinds))
        return self.db.query(f"SELECT * FROM threads WHERE bot_id=? AND owner=? AND kind IN ({marks}) AND archived=0 "
                             "ORDER BY updated_at DESC", (bot_id, owner, *kinds))

    def main_thread(self, bot_id: str, owner: str | None = None) -> dict:
        if owner is None:
            t = self.db.one("SELECT * FROM threads WHERE bot_id=? AND kind='dm' AND archived=0 ORDER BY created_at LIMIT 1", (bot_id,))
        else:
            t = self.db.one("SELECT * FROM threads WHERE bot_id=? AND kind='dm' AND owner=? AND archived=0 "
                            "ORDER BY created_at LIMIT 1", (bot_id, owner))
        return t or self.create(bot_id, "Main", owner=owner)

    def rename(self, tid: str, title: str) -> None:
        self.db.update("threads", tid, {"title": title[:80]})
        self.events.publish("threads", change="renamed", thread_id=tid)

    def delete(self, tid: str) -> None:
        self.db.execute("DELETE FROM messages WHERE thread_id=?", (tid,))
        self.db.execute("DELETE FROM threads WHERE id=?", (tid,))
        self.events.publish("threads", change="deleted", thread_id=tid)

    def set_summary(self, tid: str, summary: str, upto: int) -> None:
        self.db.update("threads", tid, {"summary": summary, "summary_upto": upto})

    def set_mcp_context(self, tid: str, context: str) -> None:
        """Replace the latest bounded MCP App context for the next/current turns."""
        self.db.update("threads", tid, {"mcp_context": context[:50000], "updated_at": now()})

    # -- messages -------------------------------------------------------------
    def add(self, thread_id: str, author: str, role: str, content: list[dict] | str, kind: str = "llm",
            anchor: int | None = None, turn_id: str = "", publish: bool = True, parent_id: int = 0, **extra: Any) -> int:
        blocks = text_blocks(content) if isinstance(content, str) else content
        mid = self.db.insert("messages", {"thread_id": thread_id, "author": author, "role": role, "kind": kind,
                                          "content": jdump(blocks), "anchor": anchor, "turn_id": turn_id,
                                          "parent_id": int(parent_id or 0), "created_at": now()})
        self.db.update("threads", thread_id, {"updated_at": now()})
        th = self.get(thread_id)
        if th and th["title"] in ("New thread", "Main", "") and author == "user" and role == "user":
            t = blocks_text(blocks)[:60].strip()
            if t:
                self.db.update("threads", thread_id, {"title": t})
        if publish:
            row = self.db.one("SELECT * FROM messages WHERE id=?", (mid,))
            self.events.publish("message", thread_id=thread_id, bot_id=(th or {}).get("bot_id", ""),
                                items=self.display_items([row], self._names()), **extra)  # type: ignore[arg-type]
        return mid

    def notice(self, thread_id: str, text: str, level: str = "info") -> int:
        return self.add(thread_id, "system", "user", [{"type": "text", "text": text, "level": level}], kind="notice")

    def rows(self, thread_id: str, after: int = 0) -> list[dict]:
        return self.db.query(f"SELECT * FROM messages WHERE thread_id=? AND id>? {ORDER}", (thread_id, after))

    def last_id(self, thread_id: str) -> int:
        return int(self.db.scalar("SELECT COALESCE(MAX(id),0) FROM messages WHERE thread_id=?", (thread_id,), 0))

    # -- reactions ------------------------------------------------------------
    def reactions_map(self, ids: list[int]) -> dict[int, list[dict]]:
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self.db.query(f"SELECT message_id, emoji, author FROM reactions WHERE message_id IN ({marks})", ids)
        grouped: dict[int, dict[str, dict]] = {}
        for r in rows:
            bucket = grouped.setdefault(r["message_id"], {})
            e = bucket.setdefault(r["emoji"], {"emoji": r["emoji"], "count": 0, "mine": False})
            e["count"] += 1
            if r["author"] == "user":
                e["mine"] = True
        return {k: list(v.values()) for k, v in grouped.items()}

    def toggle_reaction(self, message_id: int, emoji: str, author: str = "user") -> dict:
        emoji = (emoji or "").strip()[:16]
        row = self.db.one("SELECT thread_id FROM messages WHERE id=?", (message_id,))
        if not row or not emoji:
            return {}
        have = self.db.one("SELECT id FROM reactions WHERE message_id=? AND emoji=? AND author=?", (message_id, emoji, author))
        if have:
            self.db.execute("DELETE FROM reactions WHERE id=?", (have["id"],))
            on = False
        else:
            self.db.insert("reactions", {"message_id": message_id, "author": author, "emoji": emoji, "created_at": now()})
            on = True
        self.events.publish("reactions", change="updated", thread_id=row["thread_id"], message_id=message_id)
        return {"message_id": message_id, "emoji": emoji, "on": on, "reactions": self.reactions_map([message_id]).get(message_id, [])}

    def remove_reaction(self, message_id: int, emoji: str, author: str = "user") -> dict:
        self.db.execute("DELETE FROM reactions WHERE message_id=? AND emoji=? AND author=?", (message_id, (emoji or "")[:16], author))
        row = self.db.one("SELECT thread_id FROM messages WHERE id=?", (message_id,))
        if row:
            self.events.publish("reactions", change="updated", thread_id=row["thread_id"], message_id=message_id)
        return {"ok": True, "reactions": self.reactions_map([message_id]).get(message_id, [])}

    # -- LLM view -------------------------------------------------------------
    def _convert(self, rows: list[dict], viewer: str, group: bool, names: dict[str, dict]) -> tuple[list[dict], list[int]]:
        out: list[dict] = []
        ids: list[int] = []
        for r in rows:
            if r["kind"] != "llm":
                continue
            blocks = jload(r["content"], [])
            # File metadata is a UI artifact, not a provider-specific multimodal
            # block. Keep the stored attachment paths visible in the user's
            # message and let the Bot use its filesystem tools to read them.
            file_blocks = [b for b in blocks if isinstance(b, dict) and b.get("type") == "file"]
            if file_blocks:
                description = "Files attached to this message: " + "; ".join(
                    f"{str(b.get('name') or 'file')[:120]} at {str(b.get('path') or '')[:400]}" for b in file_blocks[:8])
                blocks = [b for b in blocks if not (isinstance(b, dict) and b.get("type") == "file")]
                text_block = next((b for b in blocks if isinstance(b, dict) and b.get("type") == "text"), None)
                if text_block is not None:
                    text_block["text"] = str(text_block.get("text") or "") + "\n\n" + description
                else:
                    blocks.insert(0, {"type": "text", "text": description})
            if r["author"] == viewer:
                out.append({"role": r["role"], "content": blocks})
            elif r["role"] == "assistant":  # another Bot speaking
                text = blocks_text(blocks)
                if not text:
                    continue
                who = names.get(r["author"], {}).get("name", r["author"])
                out.append({"role": "user", "content": [{"type": "text", "text": f"[{who}]: {text}"}]})
            else:
                if r["author"] == "user" and group:
                    blocks = [dict(x, text=f"[User]: {x['text']}") if x.get("type") == "text" and i == 0 else x
                              for i, x in enumerate(blocks)]
                elif r["author"] == "system":
                    blocks = [dict(x, text=f"[System]: {x['text']}") if x.get("type") == "text" else x for x in blocks]
                out.append({"role": "user", "content": blocks})
            ids.append(r["id"])
        return out, ids

    def llm_history(self, thread_id: str, viewer: str) -> tuple[list[dict], int, list[int]]:
        th = self.get(thread_id) or {}
        names = self._names()
        group = th.get("kind") == "group"
        rows = self.rows(thread_id, th.get("summary_upto", 0) or 0)
        last = max((r["id"] for r in rows), default=th.get("summary_upto", 0) or 0)
        msgs, ids = self._convert(rows, viewer, group, names)
        msgs, ids = fix_pairs(msgs, ids)
        return msgs, last, ids

    def external_since(self, thread_id: str, viewer: str, after_id: int) -> tuple[list[dict], int, list[int]]:
        th = self.get(thread_id) or {}
        all_rows = self.rows(thread_id, after_id)
        rows = [r for r in all_rows if r["author"] != viewer]
        last = max((r["id"] for r in all_rows), default=after_id)
        msgs, ids = self._convert(rows, viewer, th.get("kind") == "group", self._names())
        return msgs, last, ids

    # -- UI view --------------------------------------------------------------
    def display(self, thread_id: str, limit: int = 400) -> list[dict]:
        rows = self.rows(thread_id)
        if len(rows) > limit * 3:
            rows = rows[-limit * 3:]
        items = self.display_items(rows, self._names())
        return items[-limit:]

    def display_items(self, rows: list[dict], names: dict[str, dict]) -> list[dict]:
        items: list[dict] = []
        tools: dict[str, dict] = {}
        rx = self.reactions_map([r["id"] for r in rows if r])
        for r in rows:
            if not r:
                continue
            blocks = jload(r["content"], [])
            author = r["author"]
            who = names.get(author, {})
            base = {"id": r["id"], "ts": r["created_at"], "author": author, "turn_id": r.get("turn_id", ""),
                    "parent_id": r.get("parent_id", 0), "reactions": rx.get(r["id"], [])}
            if r["kind"] == "notice":
                items.append({**base, "type": "notice", "level": (blocks[0].get("level") if blocks else "info"),
                              "text": blocks_text(blocks)})
                continue
            if r["role"] == "assistant":
                text = blocks_text(blocks)
                fblocks = [b for b in blocks if isinstance(b, dict) and b.get("type") == "file"]
                if text or fblocks:
                    items.append({**base, "type": "assistant", "name": who.get("name", author), "emoji": who.get("emoji", ""),
                                  "text": text, "stream_id": blocks[0].get("stream_id", "") if blocks else "",
                                  "files": [{"path": b.get("path", ""), "name": b.get("name") or (b.get("path", "").rsplit("/", 1)[-1]),
                                             "size": b.get("size", 0), "mime": b.get("mime", "")} for b in fblocks]})
                for blk in blocks:
                    if blk.get("type") == "tool_use":
                        it = {**base, "type": "tool", "call_id": blk["id"], "tool": blk["name"], "args": blk.get("input", {}),
                              "label": blk.get("label") or self._describe(blk["name"], blk.get("input", {})), "status": "running",
                              "summary": "", "images": [], "name": who.get("name", author), "emoji": who.get("emoji", "")}
                        tools[blk["id"]] = it
                        items.append(it)
            else:
                texts, images, files = [], [], []
                for blk in blocks:
                    if blk.get("type") == "tool_result":
                        ui = blk.get("ui") or {}
                        it = tools.get(blk["tool_use_id"])
                        patch = {"status": ui.get("status", "error" if blk.get("is_error") else "ok"), "summary": ui.get("summary", ""),
                                 "images": [os.path.basename(p) for p in ui.get("images", [])],
                                 "files": ui.get("files") or [], "duration_ms": ui.get("duration_ms", 0),
                                 "url": ui.get("url", ""), "result_id": r["id"],
                                 "failure_code": ui.get("failure_code", ""),
                                 "recovery_action": ui.get("recovery_action", "")}
                        if isinstance(ui.get("mcp_app"), dict):
                            patch["mcp_app"] = ui["mcp_app"]
                        if it is not None:
                            it.update(patch)
                        else:
                            items.append({**base, "type": "tool", "call_id": blk["tool_use_id"], "partial": True,
                                          "tool": ui.get("tool", ""), "label": ui.get("label", ""), **patch})
                    elif blk.get("type") == "text":
                        texts.append(blk["text"])
                    elif blk.get("type") == "image":
                        images.append(os.path.basename(blk.get("path", "")))
                    elif blk.get("type") == "file":
                        files.append({"path": blk.get("path", ""), "name": blk.get("name", ""),
                                      "size": int(blk.get("size") or 0), "mime": blk.get("mime", "")})
                if texts or images or files:
                    t = "\n".join(texts)
                    if author == "user":
                        items.append({**base, "type": "user", "text": t, "images": images, "files": files})
                    else:
                        items.append({**base, "type": "system_note", "text": t})
        return items

    def attach_files(self, msg_id: int, files: list[dict]) -> None:
        """Append downloadable file blocks to an assistant message (dedup by path)."""
        if not files or not msg_id:
            return
        r = self.db.one("SELECT content FROM messages WHERE id=?", (msg_id,))
        if not r:
            return
        blocks = jload(r["content"], []) or []
        have = {b.get("path", "") for b in blocks if isinstance(b, dict) and b.get("type") == "file"}
        extra = []
        for f in files:
            p = (f.get("path") or "").strip()
            if p and p not in have:
                have.add(p)
                extra.append({"type": "file", "path": p, "name": f.get("name") or p.rsplit("/", 1)[-1],
                              "size": int(f.get("size") or 0), "mime": f.get("mime", "")})
        if not extra:
            return
        blocks += extra
        self.db.execute("UPDATE messages SET content=? WHERE id=?", (jdump(blocks), msg_id))

    def export_markdown(self, thread_id: str) -> str:
        """A readable transcript: who said what and when, with tool use as one-line notes. No tool arguments or results."""
        from datetime import datetime
        th = self.get(thread_id)
        if not th:
            return ""
        names = self._names()
        owner = names.get(th.get("bot_id") or "", {})
        g = self.db.one("SELECT name FROM groups WHERE id=?", (th.get("group_id"),)) if th.get("group_id") else None
        stamp = lambda ts: datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")   # noqa: E731
        lines = [f"# {th.get('title') or 'Conversation'}", "",
                 f"_{(g or {}).get('name') or owner.get('name', 'Bot')} · exported {stamp(now())} from ZerotheBot_", ""]
        for it in self.display(thread_id, 100000):
            t = it["type"]
            if t == "user":
                lines += [f"**You** · {stamp(it['ts'])}", "", it["text"], ""]
            elif t == "assistant":
                lines += [f"**{it.get('name') or 'Bot'}** · {stamp(it['ts'])}", "", it["text"], ""]
            elif t == "tool" and not it.get("partial"):
                lines += [f"> {it.get('label') or it.get('tool')} ({it.get('status', 'ok')})", ""]
        return "\n".join(lines).rstrip() + "\n"

    def last_user_text(self, thread_id: str) -> str:
        for r in reversed(self.rows(thread_id)):
            if r["kind"] == "llm" and r["author"] == "user" and r["role"] == "user":
                t = blocks_text(jload(r["content"], []))
                if t:
                    return t
        return ""

    def search(self, bot_id: str, query: str, limit: int = 10) -> list[dict]:
        like = f"%{query}%"
        rows = self.db.query(
            "SELECT m.id, m.thread_id, m.author, m.role, m.content, m.created_at, t.title FROM messages m "
            "JOIN threads t ON t.id=m.thread_id WHERE (t.bot_id=? OR t.id IN (SELECT thread_id FROM groups WHERE members LIKE ?)) "
            "AND m.kind='llm' AND m.content LIKE ? ORDER BY m.id DESC LIMIT ?", (bot_id, f"%{bot_id}%", like, limit * 3))
        out = []
        for r in rows:
            txt = blocks_text(jload(r["content"], []))
            if txt and query.lower() in txt.lower():
                out.append({"thread": r["title"], "thread_id": r["thread_id"], "author": r["author"], "ts": r["created_at"], "text": txt[:400]})
            if len(out) >= limit:
                break
        return out
