"""Named Bots: create, edit, archive. Conversation threads and memory stay separate per Bot."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from .db import Database, jdump, jload, new_id, now
from .events import EventBus
from .settings import Admin, Settings

JSON_FIELDS = {"net_allow": [], "net_deny": [], "grants": []}
EDITABLE = {"name", "emoji", "avatar", "label", "job", "instructions", "profile", "model", "approval_mode", "step_limit", "net_mode",
            "net_allow", "net_deny", "net_proxy", "grants", "proactive", "pinned", "hidden", "paused", "archived", "template", "daily_token_limit"}
APPROVAL_MODES = ("ask", "auto_review", "full_access")
PROACTIVE_LEVELS = ("off", "suggest", "act")


class BotError(ValueError):
    pass


class Bots:
    def __init__(self, db: Database, settings: Settings, admin: Admin, events: EventBus):
        self.db, self.settings, self.admin, self.events = db, settings, admin, events

    # -- helpers ---------------------------------------------------------------
    def _out(self, row: dict | None) -> dict | None:
        if not row:
            return None
        row = dict(row)
        for k, d in JSON_FIELDS.items():
            row[k] = jload(row.get(k), d)
        row["paused"] = bool(row["paused"])
        row["archived"] = bool(row["archived"])
        row["pinned"] = bool(row.get("pinned"))
        row["hidden"] = bool(row.get("hidden"))
        row["label"] = row.get("label") or ""
        row["daily_token_limit"] = int(row.get("daily_token_limit") or 0)
        row["effective_approval_mode"] = self.effective_approval_mode(row)
        return row

    def effective_approval_mode(self, bot: dict) -> str:
        adm = self.admin.approval()
        if adm.get("locked") and adm.get("mode") in APPROVAL_MODES:
            return adm["mode"]
        return bot.get("approval_mode") or self.settings.get("approval.default_mode", "ask")

    def effective_step_limit(self, bot: dict) -> int:
        """0 means unlimited (subject only to an admin cap)."""
        raw = bot.get("step_limit")
        try:
            n = int(raw)
        except (TypeError, ValueError):
            n = int(self.settings.get("defaults.step_limit", 0) or 0)
        if n <= 0:
            return self.admin.max_steps() or 0
        cap = self.admin.max_steps()
        return min(n, cap) if cap else n

    # -- CRUD ------------------------------------------------------------------
    def _owner_clause(self, owner: str | None) -> tuple[str, list]:
        """SQL + params to scope bots by owner.

        ``owner=None`` is the explicit unscoped/admin view.  A normal account
        must never inherit legacy rows whose owner is empty; those rows are
        reachable only through the service-token compatibility path.
        """
        if owner is None:
            return "", []
        # A Bot is visible to its owner and to team members the owner explicitly
        # shared it with. Sharing is opt-in per Bot; team membership alone does
        # not expose every Bot in the account.
        return (" AND (owner = ? OR id IN (SELECT bot_id FROM bot_shares WHERE lower(member)=lower(?)))",
                [owner, owner])

    def get(self, bot_id: str, owner: str | None = None) -> dict | None:
        clause, params = self._owner_clause(owner)
        return self._out(self.db.one(f"SELECT * FROM bots WHERE id=?{clause}", [bot_id] + params))

    def get_by_name(self, name: str, owner: str | None = None) -> dict | None:
        clause, params = self._owner_clause(owner)
        return self._out(self.db.one(f"SELECT * FROM bots WHERE lower(name)=lower(?) AND archived=0{clause}",
                                     [name.strip()] + params))

    def find(self, ref: str, owner: str | None = None) -> dict | None:
        """Look up by id or name (names are matched case-insensitively, @ prefix tolerated)."""
        ref = (ref or "").strip().lstrip("@")
        return self.get(ref, owner) or self.get_by_name(ref, owner)

    def list(self, include_archived: bool = False, owner: str | None = None) -> list[dict]:
        clause, params = self._owner_clause(owner)
        rows = self.db.query("SELECT * FROM bots WHERE archived=0" + clause + " ORDER BY pinned DESC, created_at",
                             params)
        if include_archived:
            # The owner clause begins with AND, so preserve a valid WHERE when
            # including archived records. This path is used by account-scoped
            # system analytics and previously failed for non-admin accounts.
            rows = self.db.query("SELECT * FROM bots WHERE 1=1" + clause + " ORDER BY pinned DESC, created_at", params)
        return [self._out(r) for r in rows]  # type: ignore

    def _validate_proxy(self, value: Any) -> str:
        proxy = str(value or "").strip()[:500]
        if not proxy:
            return ""
        parsed = urlparse(proxy)
        host_ok = bool(parsed.hostname) or "@" in parsed.netloc
        if parsed.scheme not in ("http", "https", "socks5") or not host_ok:
            raise BotError("net_proxy must be an http, https or socks5 proxy URL with a host. "
                           "Templates like socks5://user-session-{session}-country-{country}:pass@gate:7000 are accepted.")
        if not self.admin.proxy_enabled():
            raise BotError("Per-Bot proxy routing is disabled by the administrator.")
        if parsed.hostname and "{" not in (parsed.hostname or "") and not self.admin.proxy_host_allowed(parsed.hostname):
            raise BotError("That proxy host is not allowed by the administrator network policy.")
        return proxy

    def create(self, name: str, job: str = "", instructions: str = "", emoji: str = "🤖",
               owner: str | None = None, **opts: Any) -> dict:
        name = (name or "").strip()
        if not name:
            raise BotError("A Bot needs a name.")
        if self.db.one("SELECT id FROM bots WHERE lower(name)=lower(?) AND archived=0 AND owner=?",
                       (name, owner or "")):
            raise BotError(f"There is already a Bot named {name}.")
        mode = opts.get("approval_mode") or self.settings.get("approval.default_mode", "ask")
        row = {"id": new_id(), "name": name[:40], "emoji": emoji or "🤖", "avatar": str(opts.get("avatar", "") or ""),
               "label": str(opts.get("label", "") or "").strip()[:40], "job": job.strip(), "instructions": instructions.strip(),
               "profile": opts.get("profile", ""), "model": opts.get("model", ""),
               "approval_mode": mode if mode in APPROVAL_MODES else "ask",
               "step_limit": (int(opts["step_limit"]) if opts.get("step_limit") is not None
                              else int(self.settings.get("defaults.step_limit", 0) or 0)),
               "net_mode": opts.get("net_mode", "inherit"), "net_allow": jdump(opts.get("net_allow", [])),
               "net_deny": jdump(opts.get("net_deny", [])), "net_proxy": self._validate_proxy(opts.get("net_proxy", "")),
               "grants": jdump(opts.get("grants", [])),
               "proactive": opts.get("proactive", "off"), "template": opts.get("template", ""),
               "owner": owner or "", "created_at": now(), "updated_at": now()}
        self.db.insert("bots", row)
        self.events.publish("bots", change="created", bot_id=row["id"])
        return self.get(row["id"], owner)  # type: ignore

    def update(self, bot_id: str, owner: str | None = None, **fields: Any) -> dict:
        if not self.get(bot_id, owner):
            raise BotError("No such Bot.")
        patch: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in EDITABLE or v is None:
                continue
            if k == "name":
                v = str(v).strip()[:40]
                other = self.db.one("SELECT id FROM bots WHERE lower(name)=lower(?) AND archived=0 AND owner=?",
                                    (v, self.get(bot_id, owner).get("owner") or ""))
                if not v or (other and other["id"] != bot_id):
                    raise BotError("Name is empty or already used by another Bot.")
            if k in JSON_FIELDS:
                v = jdump(list(v))
            if k == "approval_mode" and v not in APPROVAL_MODES:
                raise BotError("approval_mode must be 'ask', 'auto_review' or 'full_access'.")
            if k == "proactive" and v not in PROACTIVE_LEVELS:
                raise BotError("proactive must be off, suggest or act.")
            if k in ("paused", "archived", "pinned", "hidden"):
                v = int(bool(v))
            if k == "label":
                v = str(v).strip()[:40]
            if k == "step_limit":
                v = max(0, min(100_000, int(v)))
            if k == "net_proxy":
                v = self._validate_proxy(v)
            if k == "daily_token_limit":
                v = max(0, min(1_000_000_000, int(v)))
            patch[k] = v
        patch["updated_at"] = now()
        self.db.update("bots", bot_id, patch)
        self.events.publish("bots", change="updated", bot_id=bot_id)
        return self.get(bot_id, owner)  # type: ignore

    # -- team sharing ----------------------------------------------------------
    def role_for(self, bot_id: str, user: str) -> str:
        """owner | manager | collaborator, or '' when the user has no access."""
        bot = self.db.one("SELECT owner FROM bots WHERE id=?", (bot_id,)) or {}
        # Legacy bots (owner '') belong to the service-token compatibility
        # identity, whose current_user is '' before first signup. Every
        # role_for caller is already authenticated (api dependency, bot
        # turn actor, or internal owner-scoped op), so '' == '' is ownership,
        # not anonymous access; a real account never matches '' here.
        if (bot.get("owner") or "") == user:
            return "owner"
        if not user:
            return ""
        row = self.db.one("SELECT role FROM bot_shares WHERE bot_id=? AND lower(member)=lower(?)",
                          (bot_id, user)) or {}
        role = str(row.get("role") or "")
        return role if role in ("manager", "collaborator") else ""

    def share(self, bot_id: str, owner: str, member: str, role: str = "collaborator") -> dict:
        bot = self.get(bot_id, owner)
        if not bot:
            raise BotError("No such Bot.")
        actor_role = self.role_for(bot_id, owner)
        if actor_role == "manager" and role == "manager":
            raise BotError("Managers can share this Bot as collaborator; only the owner can grant manager access.")
        if actor_role not in ("owner", "manager"):
            raise BotError("Only the Bot owner or a manager can share it.")
        member = (member or "").strip().lower()
        if not member or "@" not in member:
            raise BotError("A team member email is required.")
        if member == owner:
            raise BotError("The owner already has full access.")
        if role not in ("manager", "collaborator"):
            raise BotError("Share role must be manager or collaborator.")
        now_t = now()
        existing = self.db.one("SELECT id FROM bot_shares WHERE bot_id=? AND lower(member)=lower(?)", (bot_id, member))
        if existing:
            self.db.update("bot_shares", existing["id"], {"role": role, "updated_at": now_t})
            sid = existing["id"]
        else:
            sid = new_id()
            self.db.insert("bot_shares", {"id": sid, "bot_id": bot_id, "owner": owner, "member": member,
                                          "role": role, "created_at": now_t, "updated_at": now_t})
        self.events.publish("bots", change="shared", bot_id=bot_id)
        return {"id": sid, "bot_id": bot_id, "member": member, "role": role}

    def unshare(self, bot_id: str, owner: str, member: str) -> None:
        bot = self.get(bot_id, owner)
        if not bot or self.role_for(bot_id, owner) not in ("owner", "manager"):
            raise BotError("Only the Bot owner or a manager can stop sharing it.")
        self.db.execute("DELETE FROM bot_shares WHERE bot_id=? AND lower(member)=lower(?)", (bot_id, member))
        self.events.publish("bots", change="shared", bot_id=bot_id)

    def shares(self, bot_id: str) -> list[dict]:
        return self.db.query("SELECT id, member, role, created_at FROM bot_shares WHERE bot_id=? ORDER BY member", (bot_id,))

    def duplicate(self, bot_id: str, name: str | None = None, owner: str | None = None) -> dict:
        """A new Bot with the same job, instructions, model, approval mode and limits. It does not copy access grants,
        conversations or memory: the copy starts clean and asks for access itself."""
        src = self.get(bot_id, owner)
        if not src:
            raise BotError("No such Bot.")
        base = (name or f"{src['name']} copy").strip()[:36]
        new_name, n = base, 1
        while self.get_by_name(new_name, owner):
            n += 1
            new_name = f"{base} {n}"
        bot = self.create(new_name, job=src["job"], instructions=src["instructions"], emoji=src["emoji"], profile=src["profile"], model=src["model"],
                          owner=owner,
                          approval_mode=src["approval_mode"], step_limit=src["step_limit"], net_mode=src["net_mode"], net_allow=src["net_allow"],
                          net_deny=src["net_deny"], proactive=src["proactive"], template=src["template"])
        if src["daily_token_limit"]:
            bot = self.update(bot["id"], daily_token_limit=src["daily_token_limit"])
        return bot

    def set_paused_all(self, paused: bool) -> int:
        """Pause or resume every active Bot. Returns how many changed."""
        n = 0
        for b in self.list():
            if b["paused"] != paused:
                self.update(b["id"], paused=paused)
                n += 1
        return n

    def delete(self, bot_id: str) -> None:
        for t in self.db.query("SELECT id FROM threads WHERE bot_id=?", (bot_id,)):
            self.db.execute("DELETE FROM messages WHERE thread_id=?", (t["id"],))
        for table in ("threads", "memories", "routines", "followups", "approval_rules", "recordings"):
            self.db.execute(f"DELETE FROM {table} WHERE bot_id=?", (bot_id,))
        self.db.execute("DELETE FROM bots WHERE id=?", (bot_id,))
        self.events.publish("bots", change="deleted", bot_id=bot_id)

    # -- access grants -----------------------------------------------------------
    def grant(self, bot_id: str, resource: str) -> None:
        bot = self.get(bot_id)
        if bot and resource not in bot["grants"]:
            self.update(bot_id, grants=bot["grants"] + [resource])

    def revoke(self, bot_id: str, resource: str) -> None:
        bot = self.get(bot_id)
        if bot and resource in bot["grants"]:
            self.update(bot_id, grants=[g for g in bot["grants"] if g != resource])

    def names(self) -> dict[str, dict]:
        return {b["id"]: b for b in self.list(include_archived=True)}
