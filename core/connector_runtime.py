"""Small, account-scoped runtime store shared by browser connectors.

It deliberately lives outside the provider plugins so idempotency, health,
session state and webhook de-duplication behave the same for every connector.
The store is local to an account workspace and contains no credentials.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path


def _db(workspace) -> Path:
    root = Path(workspace) / ".zerothebot" / "connectors"
    root.mkdir(parents=True, exist_ok=True)
    return root / "runtime.sqlite3"


def _conn(workspace):
    c = sqlite3.connect(str(_db(workspace)), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS operations(
      namespace TEXT NOT NULL, op_key TEXT NOT NULL, status TEXT NOT NULL,
      result TEXT DEFAULT '{}', created_at REAL NOT NULL, updated_at REAL NOT NULL,
      PRIMARY KEY(namespace, op_key));
    CREATE TABLE IF NOT EXISTS connector_health(
      connector TEXT PRIMARY KEY, state TEXT DEFAULT 'unknown', latency_ms REAL DEFAULT 0,
      successes INTEGER DEFAULT 0, failures INTEGER DEFAULT 0, result_count INTEGER DEFAULT 0,
      last_success REAL DEFAULT 0, last_error TEXT DEFAULT '', updated_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS connector_sessions(
      connector TEXT PRIMARY KEY, account TEXT DEFAULT '', state TEXT DEFAULT 'unknown',
      last_seen REAL DEFAULT 0, last_error TEXT DEFAULT '', updated_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS connector_events(
      namespace TEXT NOT NULL, event_id TEXT NOT NULL, payload TEXT DEFAULT '{}', received_at REAL NOT NULL,
      PRIMARY KEY(namespace, event_id));
    CREATE TABLE IF NOT EXISTS application_states(
      operation_key TEXT PRIMARY KEY, state TEXT NOT NULL, details TEXT DEFAULT '{}', updated_at REAL NOT NULL);
    """)
    return c


def _json(value) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, separators=(",", ":"))


def operation_key(namespace: str, *parts) -> str:
    raw = "\x1f".join(str(x or "").strip().lower() for x in parts)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


def claim_operation(workspace, namespace: str, key: str, *, stale_after: int = 900) -> tuple[bool, dict]:
    """Atomically claim an operation; returns (claimed, existing_record)."""
    now = time.time()
    c = _conn(workspace)
    try:
        row = c.execute("SELECT * FROM operations WHERE namespace=? AND op_key=?", (namespace, key)).fetchone()
        if row:
            existing = dict(row)
            if existing["status"] == "in_progress" and now - float(existing["updated_at"] or 0) > stale_after:
                c.execute("UPDATE operations SET updated_at=? WHERE namespace=? AND op_key=?", (now, namespace, key))
                c.commit()
                return True, existing
            return False, existing
        c.execute("INSERT INTO operations(namespace,op_key,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                  (namespace, key, "in_progress", now, now))
        c.commit()
        return True, {}
    finally:
        c.close()


def finish_operation(workspace, namespace: str, key: str, status: str, result=None) -> None:
    c = _conn(workspace)
    try:
        c.execute("UPDATE operations SET status=?, result=?, updated_at=? WHERE namespace=? AND op_key=?",
                  (status, _json(result), time.time(), namespace, key))
        c.commit()
    finally:
        c.close()


def get_operation(workspace, namespace: str, key: str) -> dict:
    c = _conn(workspace)
    try:
        row = c.execute("SELECT * FROM operations WHERE namespace=? AND op_key=?", (namespace, key)).fetchone()
        return dict(row) if row else {}
    finally:
        c.close()


def record_health(workspace, connector: str, *, ok: bool, latency_ms: float = 0,
                  result_count: int = 0, error: str = "") -> dict:
    c = _conn(workspace)
    now = time.time()
    try:
        old = c.execute("SELECT * FROM connector_health WHERE connector=?", (connector,)).fetchone()
        row = dict(old) if old else {"successes": 0, "failures": 0, "latency_ms": 0}
        if ok:
            row["state"] = "healthy"
            row["successes"] = int(row.get("successes", 0) or 0) + 1
            row["last_success"] = now
            row["result_count"] = int(result_count or 0)
            row["last_error"] = ""
        else:
            row["state"] = "degraded"
            row["failures"] = int(row.get("failures", 0) or 0) + 1
            row["last_error"] = str(error or "provider failed")[:240]
        old_latency = float(row.get("latency_ms", 0) or 0)
        row["latency_ms"] = round((old_latency * 0.8) + (float(latency_ms or 0) * 0.2), 2)
        c.execute("""INSERT INTO connector_health(connector,state,latency_ms,successes,failures,result_count,last_success,last_error,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(connector) DO UPDATE SET state=excluded.state,latency_ms=excluded.latency_ms,
                     successes=excluded.successes,failures=excluded.failures,result_count=excluded.result_count,
                     last_success=excluded.last_success,last_error=excluded.last_error,updated_at=excluded.updated_at""",
                  (connector, row.get("state", "unknown"), row["latency_ms"], row.get("successes", 0),
                   row.get("failures", 0), row.get("result_count", 0), row.get("last_success", 0),
                   row.get("last_error", ""), now))
        c.commit()
        return row
    finally:
        c.close()


def set_session(workspace, connector: str, state: str, *, account: str = "", error: str = "") -> None:
    c = _conn(workspace)
    try:
        now = time.time()
        c.execute("""INSERT INTO connector_sessions(connector,account,state,last_seen,last_error,updated_at)
                     VALUES(?,?,?,?,?,?) ON CONFLICT(connector) DO UPDATE SET account=excluded.account,
                     state=excluded.state,last_seen=excluded.last_seen,last_error=excluded.last_error,updated_at=excluded.updated_at""",
                  (connector, account[:120], state, now, error[:240], now))
        c.commit()
    finally:
        c.close()


def get_session(workspace, connector: str) -> dict:
    c = _conn(workspace)
    try:
        row = c.execute("SELECT * FROM connector_sessions WHERE connector=?", (connector,)).fetchone()
        return dict(row) if row else {}
    finally:
        c.close()


def record_event(workspace, namespace: str, event_id: str, payload=None) -> bool:
    """Insert a webhook/event once. Returns False for a duplicate delivery."""
    if not event_id:
        return False
    c = _conn(workspace)
    try:
        try:
            c.execute("INSERT INTO connector_events(namespace,event_id,payload,received_at) VALUES(?,?,?,?)",
                      (namespace, event_id, _json(payload), time.time()))
            c.commit()
            return True
        except sqlite3.IntegrityError:
            return False
    finally:
        c.close()


def set_application_state(workspace, key: str, state: str, details=None) -> None:
    c = _conn(workspace)
    try:
        c.execute("""INSERT INTO application_states(operation_key,state,details,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(operation_key) DO UPDATE SET state=excluded.state,details=excluded.details,updated_at=excluded.updated_at""",
                  (key, state, _json(details), time.time()))
        c.commit()
    finally:
        c.close()


def get_application_state(workspace, key: str) -> dict:
    c = _conn(workspace)
    try:
        row = c.execute("SELECT * FROM application_states WHERE operation_key=?", (key,)).fetchone()
        return dict(row) if row else {}
    finally:
        c.close()


def prune(workspace, *, older_than_days: int = 90) -> int:
    cutoff = time.time() - max(1, int(older_than_days)) * 86400
    c = _conn(workspace)
    try:
        total = 0
        for table, column in (("operations", "updated_at"), ("connector_events", "received_at"), ("application_states", "updated_at")):
            cur = c.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
            total += cur.rowcount
        c.commit()
        return total
    finally:
        c.close()
