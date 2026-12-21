"""Routines: skills saved as cron-scheduled jobs, per Bot, with run history.

Routines run inside the background service so they keep running when the app window is closed.
"""
from __future__ import annotations

import threading
import time
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import TYPE_CHECKING

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from .db import new_id, now

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Engine

PRESETS = [
    ("Every weekday at 8:00", "0 8 * * 1-5"),
    ("Every day at 7:00", "0 7 * * *"),
    ("Overnight (2:00 every day)", "0 2 * * *"),
    ("Every hour", "0 * * * *"),
    ("Every Monday at 9:00", "0 9 * * 1"),
    ("First of the month at 9:00", "0 9 1 * *"),
]


class RoutineError(ValueError):
    pass


def validate_cron(expr: str, timezone: str = "") -> CronTrigger:
    try:
        tz = ZoneInfo(timezone) if timezone else None
        return CronTrigger.from_crontab(expr.strip(), timezone=tz)
    except (ValueError, TypeError, KeyError) as e:
        raise RoutineError(f"Invalid cron expression '{expr}': {e}. Use 5 fields, e.g. '0 8 * * 1-5'.") from e


def limits_block(r: dict) -> str:
    """The ceiling, tripwire and kill condition injected into every unattended run."""
    parts = []
    if r.get("ceiling_items"):
        parts.append(f"CEILING: never process more than {int(r['ceiling_items'])} items in this run. "
                     "If you reach the limit, stop and report what you handled so far.")
    if r.get("anomaly_pct"):
        parts.append(f"TRIPWIRE: if more than {int(r['anomaly_pct'])}% of the items look unusual "
                     "(a format you have not seen, a new sender, a value that seems off), stop the run and ask the user.")
    if r.get("kill_condition"):
        parts.append(f"KILL CONDITION: if this happens - {r['kill_condition']} - stop immediately, "
                     "notify the user, and say this routine should be disabled.")
    parts.append("Finish with a short receipt every run (what you did, counts, anything parked for the user), "
                 "even when nothing matched.")
    return "\n".join(f"- {p}" for p in parts)


class Routines:
    def __init__(self, engine: "Engine"):
        self.engine = engine
        self.db = engine.db
        self.sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
        self.running: set[str] = set()

    # -- lifecycle --------------------------------------------------------------
    def start(self) -> None:
        self.sched.start()
        for r in self.db.query("SELECT * FROM routines WHERE enabled=1"):
            self._schedule(r)
            if r["catch_up"]:
                self._catch_up(r)
        for job in self.db.query("SELECT * FROM scheduled_jobs WHERE enabled=1 AND kind='message' AND run_at>0"):
            self._schedule_message(job)

    def stop(self) -> None:
        try:
            self.sched.shutdown(wait=False)
        except Exception:
            pass

    def _schedule(self, r: dict) -> None:
        try:
            trig = validate_cron(r["cron"], r.get("timezone") or "")
        except RoutineError:
            return
        self.sched.add_job(self._fire, trig, args=[r["id"]], id=r["id"], replace_existing=True)

    def _schedule_message(self, job: dict) -> None:
        """Restore a one-off chat message after a service restart."""
        run_at = float(job.get("run_at") or 0)
        if run_at <= time.time():
            return
        self.sched.add_job(self._fire_message, DateTrigger(run_date=datetime.fromtimestamp(run_at).astimezone()),
                           args=[str(job["id"])], id="message:" + str(job["id"]), replace_existing=True)

    def _fire_message(self, job_id: str) -> None:
        job = self.db.one("SELECT * FROM scheduled_jobs WHERE id=? AND enabled=1 AND kind='message'", (job_id,))
        if not job:
            return
        try:
            self.engine.send_user_message(str(job.get("thread_id") or ""), str(job.get("command") or ""))
            self.db.update("scheduled_jobs", job_id, {"enabled": 0, "last_run": now()})
        except Exception as exc:
            self.engine.log.exception("scheduled message %s failed: %s", job_id, exc)

    def _catch_up(self, r: dict) -> None:
        try:
            trig = validate_cron(r["cron"], r.get("timezone") or "")
            prev_ts = r["last_run_at"] or r["created_at"]
            prev = datetime.fromtimestamp(prev_ts).astimezone()
            nxt = trig.get_next_fire_time(prev, prev)
            if nxt and nxt.timestamp() <= time.time():
                threading.Thread(target=self._fire, args=[r["id"]], daemon=True, name="routine-catchup").start()
        except Exception:
            pass

    # -- CRUD ---------------------------------------------------------------------
    def _out(self, r: dict) -> dict:
        r = dict(r)
        job = self.sched.get_job(r["id"]) if self.sched.running else None
        r["next_run_at"] = job.next_run_time.timestamp() if job and job.next_run_time else 0
        try:
            r["source_connectors"] = json.loads(r.get("source_connectors") or "[]")
        except Exception:
            r["source_connectors"] = []
        r["running"] = r["id"] in self.running
        last = self.db.one("SELECT status, ended_at FROM routine_runs WHERE routine_id=? ORDER BY started_at DESC LIMIT 1", (r["id"],))
        r["last_status"] = last["status"] if last else ""
        bot = self.engine.bots.get(r["bot_id"])
        r["bot_name"] = bot["name"] if bot else "(deleted)"
        return r

    def list(self, bot_id: str | None = None) -> list[dict]:
        rows = self.db.query("SELECT * FROM routines" + (" WHERE bot_id=?" if bot_id else "") + " ORDER BY created_at", (bot_id,) if bot_id else ())
        return [self._out(r) for r in rows]

    def get(self, rid: str) -> dict | None:
        r = self.db.one("SELECT * FROM routines WHERE id=?", (rid,))
        return self._out(r) if r else None

    def create(self, bot_id: str, name: str, cron: str, skill: str = "", prompt: str = "", enabled: bool = True,
               dry_run: bool = False, notify: str = "always", catch_up: bool = False,
               ceiling_items: int = 0, anomaly_pct: int = 0, kill_condition: str = "",
               timezone: str = "", source_connectors: list[str] | None = None,
               approval_boundary: str = "ask_for_writes", no_data_policy: str = "report",
               stale_after_minutes: int = 0) -> dict:
        validate_cron(cron, timezone)
        if not self.engine.bots.get(bot_id):
            raise RoutineError("No such Bot.")
        if not (skill or prompt):
            raise RoutineError("A routine needs a skill, a prompt, or both.")
        if skill and not self.engine.skills.get(skill):
            raise RoutineError(f"No skill named '{skill}'.")
        rid = new_id()
        source_connectors = [str(x).strip() for x in (source_connectors or []) if str(x).strip()][:24]
        if approval_boundary not in ("ask_for_writes", "ask_every_action", "allow_reads_only"):
            approval_boundary = "ask_for_writes"
        if no_data_policy not in ("report", "pause", "skip"):
            no_data_policy = "report"
        self.db.insert("routines", {"id": rid, "bot_id": bot_id, "name": name.strip() or "Routine", "skill": skill, "prompt": prompt,
                                    "cron": cron.strip(), "enabled": int(enabled), "dry_run": int(dry_run),
                                    "notify": notify if notify in ("always", "failures", "never") else "always",
                                    "catch_up": int(catch_up),
                                    "ceiling_items": max(0, int(ceiling_items or 0)),
                                    "anomaly_pct": max(0, min(100, int(anomaly_pct or 0))),
                                    "kill_condition": str(kill_condition or "").strip()[:500],
                                    "timezone": str(timezone or "").strip()[:80],
                                    "source_connectors": json.dumps(source_connectors),
                                    "approval_boundary": approval_boundary,
                                    "no_data_policy": no_data_policy,
                                    "stale_after_minutes": max(0, int(stale_after_minutes or 0)),
                                    "created_at": now()})
        if enabled:
            self._schedule(self.db.one("SELECT * FROM routines WHERE id=?", (rid,)))  # type: ignore
        self.engine.events.publish("routines", change="created", routine_id=rid)
        return self.get(rid)  # type: ignore

    def update(self, rid: str, **f) -> dict:
        cur = self.db.one("SELECT * FROM routines WHERE id=?", (rid,))
        if not cur:
            raise RoutineError("No such routine.")
        patch = {}
        for k in ("name", "skill", "prompt", "cron", "enabled", "dry_run", "notify", "catch_up", "bot_id",
                  "ceiling_items", "anomaly_pct", "kill_condition", "paused_reason"):
            if k in f and f[k] is not None:
                if k in ("enabled", "dry_run", "catch_up", "ceiling_items", "anomaly_pct"):
                    patch[k] = int(f[k])
                else:
                    patch[k] = f[k]
        for k in ("timezone", "approval_boundary", "no_data_policy"):
            if k in f and f[k] is not None:
                patch[k] = str(f[k] or "").strip()
        if "source_connectors" in f and f["source_connectors"] is not None:
            vals = f["source_connectors"] if isinstance(f["source_connectors"], list) else []
            patch["source_connectors"] = json.dumps([str(x).strip() for x in vals if str(x).strip()][:24])
        if "stale_after_minutes" in f and f["stale_after_minutes"] is not None:
            patch["stale_after_minutes"] = max(0, int(f["stale_after_minutes"] or 0))
        if "kill_condition" in patch:
            patch["kill_condition"] = str(patch["kill_condition"]).strip()[:500]
        if "paused_reason" in patch:
            patch["paused_reason"] = str(patch["paused_reason"]).strip()[:500]
        if "anomaly_pct" in patch:
            patch["anomaly_pct"] = max(0, min(100, int(patch["anomaly_pct"])))
        if "cron" in patch:
            validate_cron(patch["cron"], patch.get("timezone", cur.get("timezone") or ""))
        if "timezone" in patch:
            validate_cron(patch.get("cron", cur["cron"]), patch["timezone"])
        if patch.get("approval_boundary") not in (None, "ask_for_writes", "ask_every_action", "allow_reads_only"):
            raise RoutineError("approval_boundary must be ask_for_writes, ask_every_action, or allow_reads_only.")
        if patch.get("no_data_policy") not in (None, "report", "pause", "skip"):
            raise RoutineError("no_data_policy must be report, pause, or skip.")
        if "enabled" in patch and int(patch["enabled"]) == 1:
            patch["paused_reason"] = ""
        if patch:
            self.db.update("routines", rid, patch)
        row = self.db.one("SELECT * FROM routines WHERE id=?", (rid,))
        try:
            self.sched.remove_job(rid)
        except Exception:
            pass
        if row and row["enabled"]:
            self._schedule(row)
        self.engine.events.publish("routines", change="updated", routine_id=rid)
        return self.get(rid)  # type: ignore

    def pause(self, rid: str, reason: str = "") -> dict:
        return self.update(rid, enabled=0, paused_reason=reason or "Paused by user")

    def resume(self, rid: str) -> dict:
        return self.update(rid, enabled=1, paused_reason="")

    def delete(self, rid: str) -> None:
        try:
            self.sched.remove_job(rid)
        except Exception:
            pass
        self.db.execute("DELETE FROM routines WHERE id=?", (rid,))
        self.engine.events.publish("routines", change="deleted", routine_id=rid)

    def runs(self, rid: str | None = None, bot_id: str | None = None, limit: int = 50) -> list[dict]:
        where, params = [], []
        if rid:
            where.append("rr.routine_id=?")
            params.append(rid)
        if bot_id:
            where.append("rr.bot_id=?")
            params.append(bot_id)
        sql = ("SELECT rr.*, r.name AS routine_name, b.name AS bot_name FROM routine_runs rr LEFT JOIN routines r ON r.id=rr.routine_id "
               "LEFT JOIN bots b ON b.id=rr.bot_id" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY rr.started_at DESC LIMIT ?")
        return self.db.query(sql, [*params, limit])

    def preflight(self, rid: str) -> dict:
        r = self.db.one("SELECT * FROM routines WHERE id=?", (rid,))
        if not r:
            raise RoutineError("No such routine.")
        try:
            sources = json.loads(r.get("source_connectors") or "[]")
        except Exception:
            sources = []
        bot = self.engine.bots.get(r["bot_id"])
        owner = str((bot or {}).get("owner") or "")
        missing: list[str] = []
        stale: list[str] = []
        states: list[dict] = []
        stale_minutes = int(r.get("stale_after_minutes") or 0)
        last_success = self._connector_last_success() if stale_minutes > 0 else {}
        for source in sources if isinstance(sources, list) else []:
            key = str(source).strip()
            if key.startswith("plugin:"):
                name = key.split(":", 1)[1]
                info = self.engine.plugins.info(name, owner=owner) if name in self.engine.plugins.defs else {}
                configured = bool(info.get("configured"))
                allowed = bool(info.get("allowed", True))
                state = "ready" if configured and allowed else "disabled_by_policy" if not allowed else "needs_auth"
                # Universal freshness gate: a configured connector whose last
                # successful call is older than the routine's stale window is
                # treated as stale — the run follows the no-data policy instead
                # of silently working from old data.
                if configured and allowed and stale_minutes > 0:
                    ls = last_success.get(name)
                    if ls is not None and (now() - float(ls)) > stale_minutes * 60:
                        state = "stale"
                        stale.append(key)
                states.append({"source": key, "status": state})
                if not (configured and allowed) or state == "stale":
                    missing.append(key)
            elif key.startswith("mcp:"):
                name = key.split(":", 1)[1]
                conn = next((c for c in self.engine.mcp.conns.values() if c.cfg.get("name") == name
                             and str(c.cfg.get("owner") or "") == owner), None)
                ready = bool(conn and conn.status == "connected")
                states.append({"source": key, "status": "ready" if ready else "needs_auth"})
                if not ready:
                    missing.append(key)
            else:
                states.append({"source": key, "status": "declared"})
        return {"routine_id": rid, "ok": not missing, "missing": missing, "stale": stale, "sources": states,
                "approval_boundary": r.get("approval_boundary") or "ask_for_writes",
                "no_data_policy": r.get("no_data_policy") or "report",
                "needs_retest": int(r.get("needs_retest") or 0),
                "stale_after_minutes": int(r.get("stale_after_minutes") or 0)}

    def _connector_last_success(self) -> dict:
        """Latest successful-call timestamps per connector from health telemetry."""
        out: dict[str, float] = {}
        try:
            import sqlite3
            from . import paths as _paths
            db = _paths.workspace_dir() / ".zerothebot" / "connectors" / "runtime.sqlite3"
            if not db.is_file():
                return out
            con = sqlite3.connect(str(db))
            try:
                con.row_factory = sqlite3.Row
                for r in con.execute("SELECT connector, last_success FROM connector_health"):
                    if r["last_success"]:
                        out[str(r["connector"])] = float(r["last_success"])
            finally:
                con.close()
        except Exception:
            return out
        return out

    # -- execution ----------------------------------------------------------------
    def run_now(self, rid: str, test: bool = False) -> None:
        if not self.db.one("SELECT id FROM routines WHERE id=?", (rid,)):
            raise RoutineError("No such routine.")
        threading.Thread(target=self._fire, args=[rid, True, bool(test)], daemon=True, name=f"routine-{rid}").start()

    def _fire(self, rid: str, manual: bool = False, force_dry_run: bool = False) -> None:
        r = self.db.one("SELECT * FROM routines WHERE id=?", (rid,))
        if not r or rid in self.running:
            return
        self.running.add(rid)
        run_id = new_id()
        self.db.insert("routine_runs", {"id": run_id, "routine_id": rid, "bot_id": r["bot_id"], "started_at": now(), "status": "running"})
        self.engine.events.publish("routine_run", routine_id=rid, run_id=run_id, status="running")
        status, result, error, thread_id, turn_id = "ok", "", "", "", ""
        source_blocked = False
        try:
            bot = self.engine.bots.get(r["bot_id"])
            if not bot or bot["paused"] or bot["archived"]:
                status, error = "skipped", "Bot is paused or archived."
            elif self.engine.usage.over_limit():
                status, error = "skipped", "Weekly usage limit reached."
            elif self.engine.usage.bot_over_budget(bot):
                status, error = "skipped", "This Bot's daily token budget is used up."
            elif not (preflight := self.preflight(rid)).get("ok", False):
                missing = preflight.get("missing") or []
                policy = r.get("no_data_policy") or "report"
                source_blocked = True
                status = "skipped"
                error = "Required routine sources are unavailable: " + ", ".join(str(x) for x in missing)
                if policy == "pause":
                    reason = "Auto-paused because a required source is unavailable: " + ", ".join(str(x) for x in missing)
                    self.db.update("routines", rid, {"enabled": 0, "paused_reason": reason[:500]})
                    try:
                        self.sched.remove_job(rid)
                    except Exception:
                        pass
            else:
                th = self.engine.threads.create(bot["id"], f"{r['name']} · {datetime.now().strftime('%b %d %H:%M')}", kind="routine", owner=str(bot.get("owner") or ""))
                thread_id = th["id"]
                skill_text = ""
                if r["skill"]:
                    sk = self.engine.skills.get(r["skill"])
                    if sk:
                        skill_text = f"Follow this skill:\n\n{sk['body']}\n\n"
                freshness_rule = (f"Do not use source data older than {int(r.get('stale_after_minutes') or 0)} minutes. "
                                  "If freshness cannot be checked, treat the data as stale and follow the no-data policy.\n"
                                  if int(r.get("stale_after_minutes") or 0) > 0 else "")
                task = (f"[Routine: {r['name']}] This is a scheduled run. Nobody is watching right now, so work end to end "
                        f"and keep the final report short and concrete (what you did, results, anything needing the user).\n\n"
                        f"{skill_text}{r['prompt']}\n\nSources: {r.get('source_connectors') or 'use the connected sources named in the task'}\n"
                        f"Approval boundary: {r.get('approval_boundary') or 'ask_for_writes'}\n"
                        f"If a source is missing, empty, or stale, follow this policy: {r.get('no_data_policy') or 'report'}; never use old data silently.\n"
                        f"{freshness_rule}\nLimits:\n{limits_block(r)}").strip()
                boundary = r.get("approval_boundary") or "ask_for_writes"
                reads_only = boundary == "allow_reads_only"
                res = self.engine.turns.run_sync(bot["id"], thread_id, task, trigger="routine",
                    dry_run=bool(r["dry_run"]) or force_dry_run or reads_only, approval_boundary=boundary)
                turn_id, result = res.turn_id, res.final_text
                status = {"done": "ok", "stopped": "stopped"}.get(res.status, "error")
                error = res.error
        except Exception as e:  # noqa: BLE001
            status, error = "error", f"{type(e).__name__}: {e}"
        finally:
            self.running.discard(rid)
        self.db.update("routine_runs", run_id, {"ended_at": now(), "status": status, "result": result[:8000], "error": error[:2000],
                                                "thread_id": thread_id, "turn_id": turn_id})
        # Auto-pause heuristics: repeated failures or kill condition mentioned
        try:
            blob = ((result or "") + "\n" + (error or "")).lower()
            site_changed = any(x in blob for x in ("site changed", "page changed", "element not found", "selector not found", "site_changed"))
            if site_changed and status != "ok":
                self.db.update("routines", rid, {"needs_retest": 1})
                self.engine.events.publish("routine_run", routine_id=rid, run_id=run_id, status="needs_retest")
                bot2 = self.engine.bots.get(r["bot_id"])
                if bot2:
                    self.engine.notify("routine", bot2, thread_id, f"Routine needs a re-test: {r['name']}",
                                       "The site or page this routine uses appears to have changed. Re-test the routine steps before the next scheduled run relies on them.", urgent=True)
            elif status == "ok":
                self.db.update("routines", rid, {"needs_retest": 0})
            if status == "error":
                recent = self.db.query("SELECT status FROM routine_runs WHERE routine_id=? ORDER BY started_at DESC LIMIT 3", (rid,))
                if len(recent) >= 3 and all(x.get("status") == "error" for x in recent):
                    self.db.update("routines", rid, {"enabled": 0, "paused_reason": "Auto-paused after 3 consecutive failed runs."})
                    try:
                        self.sched.remove_job(rid)
                    except Exception:
                        pass
            if (result or "").lower().find("kill condition") >= 0 or (error or "").lower().find("kill condition") >= 0:
                self.db.update("routines", rid, {"enabled": 0, "paused_reason": "Auto-paused: kill condition triggered."})
                try:
                    self.sched.remove_job(rid)
                except Exception:
                    pass
        except Exception:
            self.engine.log.exception("routine auto-pause check failed")
        self.db.update("routines", rid, {"last_run_at": now()})
        self.engine.events.publish("routine_run", routine_id=rid, run_id=run_id, status=status)
        bot = self.engine.bots.get(r["bot_id"])
        if bot and (r["notify"] == "always" or (r["notify"] == "failures" and status not in ("ok",)) or source_blocked):
            self.engine.notify("routine", bot, thread_id, f"Routine {'finished' if status == 'ok' else status}: {r['name']}",
                               (result or error)[:160], urgent=status != "ok")
