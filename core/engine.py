"""The engine wires every subsystem together. It runs inside the background service process."""
from __future__ import annotations

import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import VERSION, attachments, auth as auth_mod, backup, commands, connector_runtime, notify as notifier, paths, push, quiet
from .actionlog import ActionLog
from .agent import AgentRun, TurnManager, run_reflection
from .agentmail import AgentMail
from .approvals import ApprovalManager
from .bots import Bots
from .computer import Computer
from .db import Database, new_id, now
from .digest import Digest
from .files import Files
from .events import EventBus
from .engineering import Engineering
from .goals import Goals
from .mcp import McpManager
from .memory import Memory
from .messaging import Messaging
from .netpolicy import NetworkPolicy
from .plugins import PluginManager
from .routines import Routines
from .search import Search
from .settings import Admin, Settings, plugin_allowed
from .skills import Skills
from .templates import COMMON_STYLE, TEAM_PRESET, template as get_template
from .threads import Threads
from .tooling import ToolSpec
from .tools_builtin import builtin_tools
from .triggers import Triggers
from .updates import Updates
from .usage import Usage


def setup_logging() -> logging.Logger:
    log = logging.getLogger("zerothebot")
    if not log.handlers:
        log.setLevel(logging.INFO)
        h = logging.handlers.RotatingFileHandler(paths.logs_dir() / "service.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        log.addHandler(sh)
    return log


class Engine:
    def __init__(self) -> None:
        self.log = setup_logging()
        restored = backup.apply_pending()   # a staged restore is applied before any database connection exists
        if restored:
            self.log.info(restored)
        self.db = Database(paths.db_path())
        self.settings = Settings(self.db)
        self.admin = Admin(self.settings)
        self.events = EventBus()
        self.net = NetworkPolicy(self.db, self.settings, self.admin)
        self.bots = Bots(self.db, self.settings, self.admin, self.events)
        self.engineering = Engineering(self)
        self.memory = Memory(self.db)
        self.skills = Skills()
        self.actions = ActionLog(self.db)
        self.usage = Usage(self.db, self.settings, self.admin)
        self.approvals = ApprovalManager(self.db, self.events, self.settings, self.admin)
        self.approvals.engine = self
        self.computer = Computer(self.db, self.settings, self.net, self.events)
        # Browser cookies and local sessions follow Bot ownership. Keep the
        # first/legacy account on the old profile path so its existing logins
        # survive this migration; all other accounts get isolated profiles.
        legacy_owner = auth_mod.email().strip().lower()
        self.computer.browser.owner_for_bot = lambda bid: str((self.bots.get(bid) or {}).get("owner") or "").strip().lower()
        self.computer.browser.profile_key_for_owner = lambda owner: "" if owner and owner.strip().lower() == legacy_owner else owner
        self.computer.browser.proxy_for_bot = lambda bid: self._expanded_bot_proxy(bid)
        self.computer.admin = self.admin
        self.files = Files(self.computer.workspace)
        self.threads = Threads(self.db, self.events, self.bots.names, self.describe_tool)
        self.search = Search(self.db, self.bots.names)
        self.digest = Digest(self)
        self.updates = Updates(self.settings)
        self.mcp = McpManager(self.db, self.admin)
        self.plugins = PluginManager(self)
        self.agentmail = AgentMail(self)
        self.messaging = Messaging(self)
        self.goals = Goals(self)
        self.turns = TurnManager(self)
        self.routines = Routines(self)
        self.triggers = Triggers(self)
        self.builtin: list[ToolSpec] = builtin_tools(self)
        self._labels = {t.name: t.label for t in self.builtin if t.label}
        self.base_url = "http://127.0.0.1:8765"
        self.started = time.time()
        self._notif_lock = threading.Lock()

        # Backfill owner on legacy usage records so the admin per-user view works.
        try:
            self.usage.backfill_owners()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.recover()
        self.mcp.start_all()
        self.routines.start()
        # One-time owner backfill on legacy usage rows: cheap at startup, but
        # it must not run inside /api/me on every request (full-table scan).
        try:
            self.usage.backfill_owners()
        except Exception:
            pass
        s = self.routines.sched
        s.add_job(self.messaging.run_due_followups, "interval", minutes=1, id="_followups", replace_existing=True)
        s.add_job(self.messaging.nudge_stalled, "interval", minutes=15, id="_nudge", replace_existing=True)
        s.add_job(self.messaging.proactive_tick, "interval", minutes=10, id="_proactive", replace_existing=True)
        s.add_job(self.approvals.check_escalations, "interval", minutes=30, id="_appr_escalate", replace_existing=True)
        s.add_job(self.approvals.expire_stale, "interval", minutes=30, id="_appr_expire", replace_existing=True)
        s.add_job(self._digest_tick, "interval", minutes=1, id="_digest", replace_existing=True)
        s.add_job(self._meeting_join_tick, "interval", minutes=1, id="_meeting_join", replace_existing=True)
        s.add_job(self.goals.tick, "interval", minutes=5, id="_goals", replace_existing=True)
        s.add_job(self._housekeeping, "cron", hour=3, minute=17, id="_housekeeping", replace_existing=True)
        s.add_job(self._browser_janitor, "interval", minutes=60, id="_browser_janitor", replace_existing=True)
        self.log.info("Engine started (v%s). Data dir: %s", VERSION, paths.data_dir())

    def start_background_checks(self) -> None:
        """Only the real service calls this (tests and tools that embed the engine never touch the network)."""
        threading.Thread(target=self.updates.check, daemon=True, name="update-check").start()
        self.routines.sched.add_job(self.updates.check, "interval", hours=6, id="_updates", replace_existing=True)

    def _meeting_join_tick(self) -> None:
        """Scheduled joining: when a meeting's start time arrives, wake its Bot
        with a join task. Consent-gated exactly like the manual join tool."""
        from datetime import datetime, timezone
        now_dt = datetime.now(timezone.utc)
        try:
            rows = self.db.query("SELECT * FROM meetings WHERE status IN ('requested','awaiting_approval') LIMIT 50")
        except Exception:
            return
        for r in rows:
            raw = str(r.get("starts_at") or "").strip()
            if not raw or "auto-join attempted" in str(r.get("outcome_evidence") or ""):
                continue
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            delta = (dt - now_dt).total_seconds()
            if not (-600 <= delta <= 120):
                continue
            bot = self.bots.get(r["bot_id"]) if r.get("bot_id") else None
            if not bot or bot.get("paused") or bot.get("archived"):
                continue
            stamp = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            self.db.execute("UPDATE meetings SET outcome_evidence=?, updated_at=? WHERE id=?",
                            ((str(r.get("outcome_evidence") or "") + f" auto-join attempted {stamp}.")[:1200], time.time(), r["id"]))
            if self.admin.meeting_recording_consent_required() and not int(r.get("consent_recorded") or 0):
                self.notify("meeting", bot, None, f"Meeting needs consent before auto-join: {r.get('title') or 'Meeting'}",
                            "Its start time arrived, but recording consent is not recorded. Confirm consent and ask the Bot to join.",
                            urgent=True, owner=str(r.get("owner") or bot.get("owner") or ""))
                continue
            try:
                th = self.threads.main_thread(bot["id"], owner=str(r.get("owner") or bot.get("owner") or ""))
                task = (f"[Scheduled meeting join] '{r.get('title') or 'Meeting'}' ({r.get('provider')}) is starting now. "
                        f"Call meeting_join_browser with meeting_id={r['id']} and recording_consent=true (consent already recorded), "
                        "then capture notes/captions with meeting_captions_capture as it proceeds.")
                self.threads.add(th["id"], "user", "user", [{"type": "text", "text": task}], bot_id=bot["id"])
                self.turns.start(bot["id"], th["id"], trigger="meeting")
            except Exception:
                self.log.exception("meeting auto-join failed for %s", r.get("id"))

    def _expanded_bot_proxy(self, bot_id: str) -> str:
        """Per-Bot proxy with template expansion so ONE template serves every
        user/Bot with a sticky session: {session} is a stable per-Bot token
        (same residential IP across logins — IP-hopping is itself a tell),
        {country} comes from computer.proxy_country (default ZW), {owner} is
        the sanitized account slug. Works with any provider incl. free BYO
        proxies (Tailscale exit node / microsocks on a home device)."""
        import hashlib as _hl
        import re as _re
        bot = self.bots.get(bot_id) or {}
        raw = str(bot.get("net_proxy") or "").strip()
        owner = str(bot.get("owner") or "")
        if not raw:
            # One-tap phone tunnel: if the owner has a live phone egress
            # tunnel connected, every one of their Bots exits via the
            # phone's residential/mobile IP automatically (no per-Bot setup).
            try:
                from core import egress_gateway as _egress
                return _egress.proxy_for_owner(owner)
            except Exception:
                return ""
        session = _hl.sha256(f"{owner}:{bot_id}".encode()).hexdigest()[:12]
        country = str(self.settings.get("computer.proxy_country", "ZW") or "ZW").upper()[:2]
        slug = _re.sub(r"[^a-z0-9]+", "-", owner.lower()).strip("-")[:40] or "user"
        return (raw.replace("{session}", session)
                   .replace("{country}", country)
                   .replace("{owner}", slug))

    def _digest_tick(self) -> None:
        """Once a day at the chosen time, post the digest as a notification (quiet hours apply)."""
        cfg = self.settings.get("digest", {}) or {}
        if not cfg.get("enabled"):
            return
        today = time.strftime("%Y-%m-%d")
        if cfg.get("last_sent") == today or time.strftime("%H:%M") < str(cfg.get("time", "18:00")):
            return
        self.settings.set("digest.last_sent", today)
        d = self.digest.build("today")
        self.notify("digest", None, None, "Your daily digest", self.digest.headline(d))

    def _tidy_after_turn(self) -> None:
        """Delete the scratch files a turn leaves behind, so repeated jobs do not
        slowly fill the disk. Only temp/scratch folders are touched — deliverables
        in the workspace root and shared/ uploads are kept."""
        cutoff = time.time() - 30 * 60
        ws = paths.workspace_dir()
        roots = [ws / "tmp", ws / ".cache", ws / "scratch", ws / "whatsapp_queue",
                 paths.data_dir() / "tmp", paths.data_dir() / "tmp-plugin-install"]
        freed = 0
        for root in roots:
            if not root.is_dir():
                continue
            for f in root.rglob("*"):
                try:
                    if f.is_file() and f.stat().st_mtime < cutoff:
                        freed += f.stat().st_size
                        f.unlink()
                except OSError:
                    pass
        if freed > 2_000_000:
            self.log.info("tidy: freed %.1f MB of scratch files after the turn", freed / 1e6)

    def _prune_workspace(self, keep_days: float = 7, max_mb: int = 300) -> int:
        """Age- and size-based pruning of bot output in the workspace."""
        ws = paths.workspace_dir()
        if not ws.is_dir():
            return 0
        removed = 0
        cutoff = time.time() - keep_days * 86400
        files = []
        for f in ws.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(ws).as_posix()
            if rel.startswith("shared/") or rel.startswith("."):
                continue                      # user uploads and hidden state stay
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
            else:
                files.append((st.st_mtime, st.st_size, f))
        total = sum(sz for _m, sz, _f in files)
        if total > max_mb * 1024 * 1024:
            for _m, sz, f in sorted(files):
                if total <= max_mb * 1024 * 1024:
                    break
                try:
                    f.unlink()
                    total -= sz
                    removed += 1
                except OSError:
                    pass
        return removed

    def _housekeeping(self) -> None:
        """Nightly at 03:17: a local backup zip (kept: last 7), pruning of stale data,
        and cleanup of old workspace files created by bots to free storage."""
        try:
            bdir = paths.data_dir() / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            name = "auto-backup-" + time.strftime("%Y%m%d") + ".zip"
            data = backup.create(self, include_workspace=False)
            (bdir / name).write_bytes(data)
            keep = sorted(bdir.glob("auto-backup-*.zip"))[:-7]
            for old in keep:
                old.unlink(missing_ok=True)
            self.db.execute("DELETE FROM notifications WHERE ts < ?", (time.time() - 30 * 86400,))
            self.db.execute("DELETE FROM agentmail_events WHERE received_at < ?", (time.time() - 90 * 86400,))
            try:
                connector_runtime.prune(paths.workspace_dir(), older_than_days=90)
            except Exception:
                self.log.exception("connector runtime cleanup failed")
            # Prune bot output older than 7 days and cap the workspace size.
            removed = self._prune_workspace()
            try:
                referenced = {str(r.get("path") or "") for r in self.db.query("SELECT path FROM files WHERE path!=''")}
                removed += attachments.cleanup_untracked(paths.workspace_dir(), referenced, older_than_days=30)
            except Exception:  # noqa: BLE001
                self.log.exception("attachment cleanup failed")
            # Chromium keeps three copies of every cached asset; clear the stale ones.
            comp = paths.data_dir() / "computer"
            cache_cutoff = time.time() - 3 * 86400
            freed = 0
            if comp.is_dir():
                for pat in ("*/Default/Cache/*", "*/Default/Code Cache/*", "*/Default/GPUCache/*",
                            "*/Default/Service Worker/CacheStorage/*", "*/Default/DawnGraphiteCache/*"):
                    for f in comp.glob(pat):
                        try:
                            if f.is_file() and f.stat().st_mtime < cache_cutoff:
                                freed += f.stat().st_size
                                f.unlink()
                        except OSError:
                            pass
            self.log.info("housekeeping: auto-backup %s (%.1f MB), pruned notifications, removed %d workspace files, %.1f MB browser cache",
                          name, len(data) / 1e6, removed, freed / 1e6)
        except Exception:   # never break the scheduler
            self.log.exception("housekeeping failed")

    def _browser_janitor(self) -> None:
        """Hourly: reap Chromium processes orphaned by crashed turns or service restarts.

        Orphan = parented to init (ppid==1) and tied to our browser profile/playwright dir.
        Healthy browsers hang off our own process tree, so they are never touched.
        """
        if not sys.platform.startswith("linux") and not os.path.isdir("/proc"):
            return
        try:
            procs: dict[int, tuple[int, str]] = {}
            for s in os.listdir("/proc"):
                if not s.isdigit():
                    continue
                try:
                    raw = (Path(f"/proc/{s}/cmdline").read_bytes() or b"").split(b"\0")
                    exe = (raw[0].decode("utf-8", "ignore") if raw else "").lower()
                    if "chrom" not in exe:
                        continue
                    ppid = -1
                    for line in Path(f"/proc/{s}/status").read_text("utf-8", "ignore").splitlines():
                        if line.startswith("PPid:"):
                            ppid = int(line.split()[-1])
                            break
                    procs[int(s)] = (ppid, " ".join(x.decode("utf-8", "ignore") for x in raw))
                except (OSError, ValueError, IndexError):
                    continue
            profile = str(paths.browser_profile_dir())
            orphans = [p for p, (ppid, cmd) in procs.items()
                       if ppid == 1 and (profile in cmd or "ms-playwright" in cmd)]
            for p in orphans:
                try:
                    os.kill(p, signal.SIGTERM)
                except OSError:
                    pass
            if orphans:
                self.log.info("browser-janitor: reaped %d orphaned Chromium process(es)", len(orphans))
        except Exception:   # never break the scheduler
            self.log.exception("browser-janitor failed")

    def stop(self) -> None:
        self.turns.stop_all()
        self.routines.stop()
        self.mcp.shutdown()
        self.computer.shutdown()

    def recover(self) -> None:
        """After a restart: expire stale approvals and resume work that was interrupted."""
        self.approvals.expire_all_pending()
        rows = self.db.query("SELECT DISTINCT bot_id, thread_id, trigger FROM turns WHERE status IN ('running','queued','waiting_approval','retrying','waiting_screen')")
        self.db.execute("UPDATE turns SET status='interrupted', ended_at=? WHERE status IN ('running','queued','waiting_approval','retrying','waiting_screen')", (now(),))
        for r in rows:
            if r["trigger"] in ("proactive", "routine", "skill_test") or not self.threads.get(r["thread_id"]):
                continue
            bot = self.bots.get(r["bot_id"])
            if not bot or bot["paused"]:
                continue
            self.threads.add(r["thread_id"], "system", "user", "The service restarted while you were working on this. Check the current state of things at the source, "
                                                               "then resume where you left off.")
            self.turns.start(r["bot_id"], r["thread_id"], trigger="resume")

    # ----------------------------------------------------------------- tools
    def tools_for(self, run: AgentRun) -> list[ToolSpec]:
        owner = str(run.bot.get("owner", "") or "")
        if self.engineering.is_bot(str(run.bot.get("id") or ""), owner):
            # The Engineering Bot gets a narrow toolbelt: private source tools,
            # a way to ask the admin, and read-only web research. It cannot use
            # the shared computer, broad terminal, connectors, or other users'
            # integrations through the ordinary Bot tool path.
            safe_names = {"ask_user", "notify_user", "web_search", "web_fetch"}
            specs = [t for t in self.builtin if t.name in safe_names]
            specs.extend(self.engineering.tool_specs(run.bot))
            return specs
        # Connected integrations are account-scoped, not per-Bot secrets. Make
        # every configured, admin-allowed connector available to every Bot owned
        # by that same account; keep approval policy in each ToolSpec intact.
        owner = str(run.bot.get("owner", "") or "")
        granted = set(run.bot.get("grants") or ())
        for pid in self.plugins.defs:
            if plugin_allowed(self.admin, pid) and self.plugins.configured(pid, owner=owner):
                granted.add(f"plugin:{pid}")
        for conn in list(self.mcp.conns.values()):
            if conn.status != "connected":
                continue
            server_owner = str(conn.cfg.get("owner", "") or "")
            if (owner and server_owner == owner) or (not owner and not server_owner):
                granted.add(f"mcp:{conn.cfg['name']}")
        specs: dict[str, ToolSpec] = {t.name: t for t in self.builtin}
        for t in self.plugins.tool_specs(granted, owner=owner):
            specs.setdefault(t.name, t)
        for t in self.mcp.tool_specs(granted, owner=owner):
            specs.setdefault(t.name, t)
        for t in self.agentmail.tool_specs(run.bot):
            specs.setdefault(t.name, t)
        return list(specs.values())

    def describe_tool(self, name: str, args: dict) -> str:
        fn = self._labels.get(name)
        if fn:
            try:
                return fn(args)
            except Exception:
                pass
        first = next(iter(args.values()), "") if isinstance(args, dict) else ""
        return name.replace("_", " ") + (f": {str(first)[:50]}" if first else "")

    def connector_catalog(self, bot: dict) -> str:
        lines = []
        for pid, d in self.plugins.defs.items():
            if plugin_allowed(self.admin, pid) and self.plugins.configured(pid, owner=str(bot.get("owner") or "")):
                continue  # configured tools are already available without a per-Bot grant
            if not plugin_allowed(self.admin, pid):
                continue
            ready = "ready" if self.plugins.configured(pid, owner=str(bot.get("owner") or "")) else "user must connect it first"
            lines.append(f"  - {pid}: {d.name}, {d.description} ({ready})")
        return "\n".join(lines) or "  (none)"

    def bot_stats(self, bot_id: str) -> dict:
        """Compute activity stats for a bot from the turns table."""
        try:
            rows = self.db.query(
                "SELECT status, trigger, started FROM turns WHERE bot_id=? ORDER BY started DESC LIMIT 20",
                (bot_id,)
            )
            if not rows:
                return {"last_active": "never", "current_task": "", "steps_done": 0, "steps_total": 0, "tokens": 0}
            # Last active (most recent start time)
            last_started = max(r.get("started") or 0 for r in rows)
            # Count done turns
            done = [r for r in rows if r.get("status") == "done"]
            # Count total steps across all turns
            total_steps = sum(r.get("steps") or 0 for r in rows)
            # Most recent trigger (what the bot is doing now)
            recent = rows[0]
            trigger = recent.get("trigger", "") or ""
            # Estimate tokens from usage records if available
            try:
                tok_rows = self.db.query(
                    "SELECT SUM(input_tokens + output_tokens) as total FROM usage WHERE bot_id=?",
                    (bot_id,)
                )
                tokens = tok_rows[0]["total"] if tok_rows and tok_rows[0]["total"] else 0
            except Exception:
                tokens = 0
            # Format last_active as simple string
            if last_started and last_started > 0:
                last_active = f"active {len(rows)} turns ago"
            else:
                last_active = "never"
            return {
                "last_active": last_active,
                "current_task": trigger or "",
                "steps_done": len(done),
                "steps_total": max(total_steps, 0),
                "tokens": tokens,
            }
        except Exception:  # noqa: BLE001
            return {"last_active": "never", "current_task": "", "steps_done": 0, "steps_total": 0, "tokens": 0}

    # ---------------------------------------------------------- notifications
    def notify(self, kind: str, bot: dict | None, thread_id: str | None, title: str, body: str = "", urgent: bool = False, owner: str | None = None) -> None:
        cfg = self.settings.get("notifications", {})
        if kind in ("approval", "question", "takeover", "login") and not cfg.get("on_approval", True):
            return
        if kind == "finished" and not cfg.get("on_finish", True):
            return
        muted = quiet.is_quiet(cfg)   # quiet hours / Do Not Disturb: recorded in the Inbox, but nothing pops up, beeps or is pushed
        # Approvals and questions must always reach the user even in quiet hours — a paused turn looks exactly like an idle bot.
        if kind in ("approval", "question"):
            muted = False
        with self._notif_lock:
            notif_owner = str(owner or (bot or {}).get("owner") or "")
            nid = self.db.insert("notifications", {"ts": now(), "kind": kind, "bot_id": (bot or {}).get("id", ""), "thread_id": thread_id or "",
                                                   "title": title[:200], "body": body[:500], "owner": notif_owner})
        self.events.publish("notification", id=nid, kind=kind, bot_id=(bot or {}).get("id", ""), bot_name=(bot or {}).get("name", ""),
                            thread_id=thread_id or "", title=title, body=body, urgent=urgent, muted=muted)
        if muted:
            return
        if cfg.get("toast", True) and not self.events.has_subscriber("desktop"):
            notifier.toast(title, body)
        if cfg.get("ntfy_url") and cfg.get("ntfy_topic") and (urgent or kind in ("approval", "question", "takeover", "login", "finished", "error", "routine", "digest")):
            notifier.ntfy(cfg["ntfy_url"], cfg["ntfy_topic"], title, body, urgent)
        # Phone push (FCM): fire-and-forget; a no-op until Firebase is configured.
        if cfg.get("push", True):
            try:
                owner = (bot or {}).get("owner") or ""
                threading.Thread(target=push.send, args=(self, owner, title, body, thread_id or "", kind),
                                 daemon=True, name="push").start()
            except Exception:
                pass

    def on_turn_end(self, run: AgentRun) -> None:
        res = run.result
        bot = self.bots.get(run.bot_id)
        if not res or not bot:
            return
        th = self.threads.get(run.thread_id) or {}
        elapsed = time.time() - run.started
        min_s = float(self.settings.get("notifications.min_turn_seconds", 20))
        if res.status in ("done", "limit") and run.trigger != "routine" and run.trigger != "proactive" and th.get("kind") != "system" \
                and (elapsed >= min_s or run.steps >= 4) and res.final_text:
            self.notify("finished", bot, run.thread_id, f"{bot['name']} finished", res.final_text[:160])
        if res.status in ("done", "limit") and th.get("kind") == "group" and res.final_text:
            self.messaging.after_bot_message(run.thread_id, bot, res.final_text)
        if res.status == "done" and run.steps >= 2 and run.trigger != "proactive":
            threading.Thread(target=run_reflection, args=(self, run), daemon=True, name="reflect").start()
        if run.trigger == "goal":
            try:
                self.goals.on_turn_end(run)
            except Exception:
                self.log.exception("goal harvest failed")
        if res.status == "done" and self.turns.has_unseen_user_messages(run):
            self.turns.start(run.bot_id, run.thread_id, trigger="user")
        try:
            self._tidy_after_turn()
        except Exception:   # cleanup must never break a turn
            self.log.exception("tidy after turn failed")

    # ------------------------------------------------------- high-level actions
    def send_user_message(self, thread_id: str, text: str, image_paths: list[str] | None = None,
                          parent_id: int = 0) -> dict:
        th = self.threads.get(thread_id)
        if not th:
            raise ValueError("No such thread.")
        if text.lstrip().startswith("//"):
            text = text.lstrip()[1:]          # "//text" sends a message that really starts with a slash
        elif not image_paths:
            res = commands.run(self, thread_id, text)   # "/status", "/approve"...: handled here, not sent to the model
            if res is not None:
                if not res.get("send"):
                    return {"started": [], **{k: v for k, v in res.items() if k != "send"}}
                text = res["send"]
        blocks: list[dict] = [{"type": "text", "text": text}] if text.strip() else []
        for p in image_paths or []:
            low = str(p).lower()
            media = ("image/jpeg" if low.endswith((".jpg", ".jpeg")) else
                     "image/gif" if low.endswith(".gif") else
                     "image/webp" if low.endswith(".webp") else "image/png")
            blocks.append({"type": "image", "path": p, "media_type": media})
        if not blocks:
            raise ValueError("Empty message.")
        self.threads.add(thread_id, "user", "user", blocks, parent_id=int(parent_id or 0))
        started = []
        for bid in self.messaging.on_user_message(thread_id, text):
            if self.turns.start(bid, thread_id, trigger="user"):
                started.append(bid)
        return {"started": started}

    def create_from_template(self, tid: str, name: str | None = None, owner: str | None = None) -> dict:
        t = get_template(tid)
        if not t:
            raise ValueError("Unknown template.")
        bot = self.bots.create(name or t["name"], job=t["job"], instructions=t["instructions"].rstrip() + "\n\n" + COMMON_STYLE,
                               emoji=t["emoji"], approval_mode=t["approval_mode"], template=tid, owner=owner)
        for g in t["grants"]:
            pass   # access is requested by the Bot and approved by the user; nothing is pre-granted
        for r in (t.get("routines") or []):
            try:
                self.routines.create(bot["id"], str(r.get("name") or "Template routine"), str(r.get("cron") or "0 9 * * *"),
                                     prompt=str(r.get("prompt") or ""), enabled=False)
            except Exception:
                pass
        self.threads.main_thread(bot["id"], owner=owner)
        return bot

    def create_team(self, template_ids: list[str] | None = None, group_name: str = "Ops room", owner: str | None = None) -> dict:
        created, bots = [], []
        for tid in template_ids or TEAM_PRESET:
            t = get_template(tid)
            if not t:
                continue
            existing = self.bots.get_by_name(t["name"], owner=owner)
            bot = existing or self.create_from_template(tid, owner=owner)
            if not existing:
                created.append(bot["name"])
            bots.append(bot)
        group = None
        if len(bots) > 1:
            lead = next((b for b in bots if b["template"] == "chief_of_staff"), bots[0])
            group = self.messaging.create_group(group_name, [b["id"] for b in bots], lead=lead["id"],
                                                goal="Coordinate the team. The lead breaks goals into handoffs; specialists own their tasks; only pull the user in for judgment calls.", owner=owner)
            self.threads.add(group["thread_id"], "user", "user", "Team created. Lead: coordinate, hand work to the right specialist, and keep me posted.", publish=True)
        return {"bots": bots, "created": created, "group": group}

    def test_skill(self, bot_id: str, skill_name: str, dry_run: bool = True) -> dict:
        bot = self.bots.get(bot_id)
        sk = self.skills.get(skill_name)
        if not bot or not sk:
            raise ValueError("Unknown Bot or skill.")
        th = self.threads.create(bot_id, f"Test: {sk['name']}", kind="dm", owner=str(bot.get("owner") or ""))
        task = (f"[Skill test] Run this skill once, as a test.{' This is a DRY RUN: consequential actions will be refused, so describe what you would do there.' if dry_run else ''}\n"
                f"Report after each step what worked and what was unclear, and suggest edits to the skill.\n\n# Skill: {sk['name']}\n\n{sk['body']}")
        self.turns.start(bot_id, th["id"], trigger="skill_test", task=task, dry_run=dry_run)
        return th

    def status(self) -> dict:
        busy: dict[str, dict] = {}
        for r in self.turns.active():
            cur = busy.get(r["bot_id"])
            if not cur or r["status"] in ("waiting_approval", "waiting_screen"):
                busy[r["bot_id"]] = r
        return {"version": VERSION, "uptime": time.time() - self.started, "busy": busy, "pending_approvals": self.approvals.pending_count(),
                "computer": self.computer.status(), "usage_total": self.usage.week_total(), "admin": self.admin.summary(),
                "data_dir": str(paths.data_dir())}
