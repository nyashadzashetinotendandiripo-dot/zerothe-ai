"""SQLite storage. One connection per thread, WAL mode, JSON helpers."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS bots(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, emoji TEXT DEFAULT '', avatar TEXT DEFAULT '', job TEXT DEFAULT '',
  instructions TEXT DEFAULT '', profile TEXT DEFAULT '', model TEXT DEFAULT '',
  approval_mode TEXT DEFAULT 'ask', step_limit INTEGER DEFAULT 40,
  net_mode TEXT DEFAULT 'inherit', net_allow TEXT DEFAULT '[]', net_deny TEXT DEFAULT '[]',
  grants TEXT DEFAULT '[]', proactive TEXT DEFAULT 'off', template TEXT DEFAULT '', label TEXT DEFAULT '',
  pinned INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, paused INTEGER DEFAULT 0, archived INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS threads(
  id TEXT PRIMARY KEY, bot_id TEXT, group_id TEXT, kind TEXT DEFAULT 'dm', title TEXT DEFAULT '',
  summary TEXT DEFAULT '', summary_upto INTEGER DEFAULT 0, hops INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL, archived INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_threads_bot ON threads(bot_id, updated_at);
CREATE TABLE IF NOT EXISTS groups(
  id TEXT PRIMARY KEY, name TEXT, goal TEXT DEFAULT '', lead_bot TEXT DEFAULT '', owner TEXT DEFAULT '',
  members TEXT DEFAULT '[]', roles TEXT DEFAULT '{}', thread_id TEXT, kind TEXT DEFAULT 'group', created_at REAL
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL, author TEXT, role TEXT,
  kind TEXT DEFAULT 'llm', content TEXT, anchor INTEGER, turn_id TEXT, parent_id INTEGER DEFAULT 0, created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, id);
CREATE TABLE IF NOT EXISTS reactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, author TEXT DEFAULT 'user', emoji TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_reactions_msg ON reactions(message_id);
CREATE TABLE IF NOT EXISTS turns(
  id TEXT PRIMARY KEY, bot_id TEXT, thread_id TEXT, trigger TEXT, status TEXT,
  started_at REAL, ended_at REAL, steps INTEGER DEFAULT 0, error TEXT DEFAULT '', tainted INTEGER DEFAULT 0,
  failure_code TEXT DEFAULT '', recovery_action TEXT DEFAULT '', last_checkin_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id TEXT, kind TEXT DEFAULT 'fact', text TEXT,
  source TEXT DEFAULT '', verify INTEGER DEFAULT 0, pinned INTEGER DEFAULT 0, created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_memories_bot ON memories(bot_id);
CREATE TABLE IF NOT EXISTS user_profile(
  owner TEXT PRIMARY KEY,
  name TEXT DEFAULT '',
  timezone TEXT DEFAULT '',
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, name TEXT UNIQUE, content TEXT DEFAULT '', updated_by TEXT DEFAULT '', updated_at REAL
);
CREATE TABLE IF NOT EXISTS handoffs(
  id TEXT PRIMARY KEY, from_bot TEXT, to_bot TEXT, title TEXT, brief TEXT, status TEXT DEFAULT 'open',
  thread_id TEXT, result TEXT DEFAULT '', created_at REAL, updated_at REAL, last_nudge_at REAL DEFAULT 0,
  nudges INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS followups(
  id TEXT PRIMARY KEY, bot_id TEXT, thread_id TEXT, note TEXT, due_at REAL, status TEXT DEFAULT 'open', created_at REAL
);
CREATE TABLE IF NOT EXISTS approvals(
  id TEXT PRIMARY KEY, bot_id TEXT, thread_id TEXT, turn_id TEXT, category TEXT, tool TEXT,
  summary TEXT, details TEXT DEFAULT '{}', status TEXT DEFAULT 'pending', decided_by TEXT DEFAULT '',
  reason TEXT DEFAULT '', answer TEXT DEFAULT '', created_at REAL, decided_at REAL, tainted INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, created_at);
CREATE TABLE IF NOT EXISTS approval_rules(
  id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id TEXT, category TEXT, pattern TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS device_jobs(
  id TEXT PRIMARY KEY, device TEXT DEFAULT '', bot_id TEXT, thread_id TEXT, turn_id TEXT,
  cmd TEXT, args TEXT DEFAULT '{}', status TEXT DEFAULT 'pending', result TEXT DEFAULT '',
  created_at REAL, claimed_at REAL, done_at REAL
);
CREATE INDEX IF NOT EXISTS idx_device_jobs_status ON device_jobs(status, created_at);
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, last_seen REAL DEFAULT 0, info TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS device_policies(
  owner TEXT NOT NULL, device TEXT NOT NULL DEFAULT 'phone', policy TEXT NOT NULL DEFAULT 'ask', updated_at REAL DEFAULT 0,
  PRIMARY KEY(owner, device)
);
CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, bot_id TEXT, thread_id TEXT, turn_id TEXT, tool TEXT,
  args TEXT, result TEXT, status TEXT, category TEXT, url TEXT DEFAULT '', path TEXT DEFAULT '', duration_ms INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_actions_bot ON actions(bot_id, id);
CREATE TABLE IF NOT EXISTS routines(
  id TEXT PRIMARY KEY, bot_id TEXT, name TEXT, skill TEXT DEFAULT '', prompt TEXT DEFAULT '', cron TEXT,
  enabled INTEGER DEFAULT 1, dry_run INTEGER DEFAULT 0, notify TEXT DEFAULT 'always', catch_up INTEGER DEFAULT 0,
  ceiling_items INTEGER DEFAULT 0, anomaly_pct INTEGER DEFAULT 0, kill_condition TEXT DEFAULT '',
  created_at REAL, last_run_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS routine_runs(
  id TEXT PRIMARY KEY, routine_id TEXT, bot_id TEXT, thread_id TEXT, turn_id TEXT, started_at REAL,
  ended_at REAL, status TEXT, result TEXT DEFAULT '', error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS recordings(
  id TEXT PRIMARY KEY, bot_id TEXT, name TEXT, steps TEXT DEFAULT '[]', status TEXT DEFAULT 'recording',
  skill_name TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS triggers(
  id TEXT PRIMARY KEY, bot_id TEXT, name TEXT, token TEXT UNIQUE, prompt TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1, fire_count INTEGER DEFAULT 0, created_at REAL, last_fired_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_triggers_bot ON triggers(bot_id);
CREATE TABLE IF NOT EXISTS trigger_deliveries(
  trigger_id TEXT NOT NULL, event_key TEXT NOT NULL, received_at REAL NOT NULL,
  status TEXT DEFAULT 'queued', thread_id TEXT DEFAULT '', error TEXT DEFAULT '',
  PRIMARY KEY(trigger_id,event_key)
);
CREATE INDEX IF NOT EXISTS idx_trigger_deliveries_time ON trigger_deliveries(received_at);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, bot_id TEXT, turn_id TEXT, profile TEXT, model TEXT,
  input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage(ts);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS mcp_servers(
  id TEXT PRIMARY KEY, name TEXT, transport TEXT DEFAULT 'stdio', command TEXT DEFAULT '', args TEXT DEFAULT '[]',
  env TEXT DEFAULT '{}', url TEXT DEFAULT '', headers TEXT DEFAULT '{}', enabled INTEGER DEFAULT 1, trust TEXT DEFAULT 'ask',
  auth_mode TEXT DEFAULT 'none', oauth_redirect_uri TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS plugins(
  id TEXT PRIMARY KEY, source TEXT, path TEXT, enabled INTEGER DEFAULT 1, installed_at REAL, version TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS connector_accounts(
  owner TEXT NOT NULL, connector TEXT NOT NULL, account_id TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'connecting', created_at REAL DEFAULT 0, updated_at REAL DEFAULT 0,
  PRIMARY KEY(owner, connector, account_id)
);
CREATE TABLE IF NOT EXISTS bot_mailboxes(
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, bot_id TEXT NOT NULL, inbox_id TEXT NOT NULL UNIQUE,
  email TEXT NOT NULL, webhook_id TEXT DEFAULT '', thread_id TEXT DEFAULT '', status TEXT DEFAULT 'active', created_at REAL NOT NULL,
  UNIQUE(owner,bot_id)
);
CREATE INDEX IF NOT EXISTS idx_bot_mailboxes_owner ON bot_mailboxes(owner, bot_id);
CREATE TABLE IF NOT EXISTS agentmail_events(
  event_id TEXT PRIMARY KEY, mailbox_id TEXT NOT NULL, received_at REAL NOT NULL, status TEXT DEFAULT 'accepted'
);
CREATE INDEX IF NOT EXISTS idx_agentmail_events_received ON agentmail_events(received_at);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, bot_id TEXT, thread_id TEXT, title TEXT, body TEXT,
  read INTEGER DEFAULT 0, owner TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notif_ts ON notifications(ts);
CREATE TABLE IF NOT EXISTS known_logins(domain TEXT PRIMARY KEY, added_at REAL);
CREATE TABLE IF NOT EXISTS goals(
  id TEXT PRIMARY KEY, bot_id TEXT, thread_id TEXT DEFAULT '', owner TEXT DEFAULT '',
  title TEXT, target TEXT DEFAULT '', status TEXT DEFAULT 'active', cadence_minutes INTEGER DEFAULT 360,
  next_run_at REAL DEFAULT 0, progress TEXT DEFAULT '', last_report_at REAL DEFAULT 0,
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status, next_run_at);
CREATE TABLE IF NOT EXISTS spaces(
  id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', bot_id TEXT DEFAULT '', thread_id TEXT DEFAULT '',
  title TEXT NOT NULL, description TEXT DEFAULT '', components TEXT DEFAULT '[]', pinned INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_spaces_owner_pin ON spaces(owner, pinned, updated_at);
CREATE TABLE IF NOT EXISTS push_tokens(
  token TEXT PRIMARY KEY, owner TEXT, platform TEXT DEFAULT 'android', created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS wallet_payments(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', asset TEXT DEFAULT 'USDT', network TEXT DEFAULT '',
  address TEXT DEFAULT '', expected_amount REAL DEFAULT 0, reference TEXT DEFAULT '', direction TEXT DEFAULT 'in',
  status TEXT DEFAULT 'awaiting', tx_hash TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_wallet_payments_owner_status ON wallet_payments(owner, status);
CREATE TABLE IF NOT EXISTS community_templates(
  id TEXT PRIMARY KEY, owner TEXT, name TEXT, emoji TEXT DEFAULT '🤖', job TEXT DEFAULT '',
  instructions TEXT DEFAULT '', grants TEXT DEFAULT '[]', model TEXT DEFAULT '', profile TEXT DEFAULT '',
  scope TEXT DEFAULT 'public', routines TEXT DEFAULT '[]', approval_mode TEXT DEFAULT 'ask',
  created_at REAL
);
CREATE TABLE IF NOT EXISTS swarms(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', description TEXT DEFAULT '',
  bot_ids TEXT DEFAULT '[]', strategy TEXT DEFAULT 'parallel', status TEXT DEFAULT 'active',
  created_at REAL, tasks TEXT DEFAULT '[]', results TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS swarm_tasks(
  id TEXT PRIMARY KEY, swarm_id TEXT DEFAULT '', trigger TEXT DEFAULT '', strategy TEXT DEFAULT 'parallel',
  status TEXT DEFAULT 'running', created_at REAL, results TEXT DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_swarm_tasks_swarm ON swarm_tasks(swarm_id);
CREATE TABLE IF NOT EXISTS swarm_votes(
  id TEXT PRIMARY KEY, swarm_id TEXT DEFAULT '', voter TEXT DEFAULT '', option TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS workflows(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', description TEXT DEFAULT '',
  nodes TEXT DEFAULT '[]', edges TEXT DEFAULT '[]', trigger TEXT DEFAULT 'manual', status TEXT DEFAULT 'active',
  created_at REAL, runs INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS workflow_runs(
  id TEXT PRIMARY KEY, workflow_id TEXT DEFAULT '', status TEXT DEFAULT 'running', started_at REAL,
  result TEXT DEFAULT '', trigger_type TEXT DEFAULT 'manual', ended_at REAL
);
CREATE TABLE IF NOT EXISTS webhooks(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', url TEXT DEFAULT '', events TEXT DEFAULT '[]',
  secret TEXT DEFAULT '', active INTEGER DEFAULT 1, created_at REAL, deliveries INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_webhooks_owner ON webhooks(owner);
CREATE TABLE IF NOT EXISTS email_templates(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', subject TEXT DEFAULT '',
  body TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS scheduled_jobs(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', cron TEXT DEFAULT '',
  command TEXT DEFAULT '', enabled INTEGER DEFAULT 1, created_at REAL, last_run REAL DEFAULT 0,
  thread_id TEXT DEFAULT '', run_at REAL DEFAULT 0, kind TEXT DEFAULT 'cron'
);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_bot ON scheduled_jobs(bot_id);
CREATE TABLE IF NOT EXISTS files(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', path TEXT DEFAULT '',
  size INTEGER DEFAULT 0, mime TEXT DEFAULT '', pinned INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS bot_email_aliases(
  id TEXT PRIMARY KEY, mailbox_id TEXT DEFAULT '', owner TEXT DEFAULT '', bot_id TEXT DEFAULT '',
  alias_email TEXT DEFAULT '', created_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bot_email_aliases_addr ON bot_email_aliases(owner, lower(alias_email));
CREATE TABLE IF NOT EXISTS page_presence(
  page_id TEXT DEFAULT '', email TEXT DEFAULT '', updated_at REAL DEFAULT 0,
  PRIMARY KEY(page_id, email)
);
CREATE TABLE IF NOT EXISTS pages(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', title TEXT NOT NULL,
  content TEXT DEFAULT '', content_type TEXT DEFAULT 'markdown', pinned INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_pages_owner ON pages(owner, updated_at);
CREATE TABLE IF NOT EXISTS project_tasks(
  id TEXT PRIMARY KEY, project_id TEXT DEFAULT '', owner TEXT DEFAULT '', title TEXT DEFAULT '',
  status TEXT DEFAULT 'todo', assignee TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS contacts(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', email TEXT DEFAULT '',
  phone TEXT DEFAULT '', company TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS invoices(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', client TEXT DEFAULT '', amount REAL DEFAULT 0,
  status TEXT DEFAULT 'draft', created_at REAL
);
CREATE TABLE IF NOT EXISTS purchase_orders(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', order_number TEXT DEFAULT '', supplier TEXT DEFAULT '',
  amount REAL DEFAULT 0, currency TEXT DEFAULT 'USD', status TEXT DEFAULT 'open', source_file_id TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS quotes(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', customer TEXT DEFAULT '',
  total REAL DEFAULT 0, currency TEXT DEFAULT 'USD', items TEXT DEFAULT '[]', sources TEXT DEFAULT '[]',
  expires_at TEXT DEFAULT '', status TEXT DEFAULT 'draft', created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_quotes_owner_time ON quotes(owner, created_at);
CREATE TABLE IF NOT EXISTS candidates(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', name TEXT DEFAULT '', email TEXT DEFAULT '',
  profile_url TEXT DEFAULT '', source_url TEXT DEFAULT '', evidence TEXT DEFAULT '', fit_score INTEGER DEFAULT 0,
  status TEXT DEFAULT 'review', contacted_at REAL DEFAULT 0, outcome TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_candidates_owner_email ON candidates(owner, lower(email)) WHERE email!='';
CREATE UNIQUE INDEX IF NOT EXISTS idx_candidates_owner_profile ON candidates(owner, lower(profile_url)) WHERE profile_url!='';
CREATE TABLE IF NOT EXISTS sales_leads(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', contact_name TEXT DEFAULT '', email TEXT DEFAULT '',
  company TEXT DEFAULT '', source_url TEXT DEFAULT '', signal TEXT DEFAULT '', evidence TEXT DEFAULT '', score INTEGER DEFAULT 0,
  status TEXT DEFAULT 'review', draft_id TEXT DEFAULT '', outcome TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_leads_owner_email ON sales_leads(owner, lower(email)) WHERE email!='';
CREATE TABLE IF NOT EXISTS support_cases(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', provider TEXT DEFAULT '', ticket_id TEXT DEFAULT '',
  title TEXT DEFAULT '', issue TEXT DEFAULT '', evidence TEXT DEFAULT '', draft_response TEXT DEFAULT '', status TEXT DEFAULT 'review',
  resolution TEXT DEFAULT '', knowledge_url TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_support_cases_owner_provider_ticket ON support_cases(owner, lower(provider), lower(ticket_id)) WHERE ticket_id!='';
CREATE TABLE IF NOT EXISTS purchases(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', title TEXT DEFAULT '', seller TEXT DEFAULT '',
  source_url TEXT DEFAULT '', items TEXT DEFAULT '[]', currency TEXT DEFAULT 'USD', total REAL DEFAULT 0,
  status TEXT DEFAULT 'review', order_id TEXT DEFAULT '', outcome_evidence TEXT DEFAULT '', carrier TEXT DEFAULT '',
  tracking_url TEXT DEFAULT '', eta TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS travel_plans(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', kind TEXT DEFAULT '', title TEXT DEFAULT '',
  source_url TEXT DEFAULT '', starts_at TEXT DEFAULT '', ends_at TEXT DEFAULT '', party_size INTEGER DEFAULT 1,
  currency TEXT DEFAULT 'USD', total REAL DEFAULT 0, details TEXT DEFAULT '{}', status TEXT DEFAULT 'review',
  confirmation_id TEXT DEFAULT '', outcome_evidence TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS paid_media_metrics(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', channel TEXT DEFAULT '',
  period TEXT DEFAULT '', spend REAL DEFAULT 0, currency TEXT DEFAULT 'USD', cpa REAL DEFAULT 0,
  conversions INTEGER DEFAULT 0, roas REAL DEFAULT 0, source_url TEXT DEFAULT '', evidence TEXT DEFAULT '',
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_paid_media_metrics_owner_time ON paid_media_metrics(owner, created_at);
CREATE TABLE IF NOT EXISTS paid_media_proposals(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', from_channel TEXT DEFAULT '', to_channel TEXT DEFAULT '',
  amount REAL DEFAULT 0, currency TEXT DEFAULT 'USD', rationale TEXT DEFAULT '', approval_id TEXT DEFAULT '',
  status TEXT DEFAULT 'draft', outcome_evidence TEXT DEFAULT '', created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_paid_media_proposals_owner_time ON paid_media_proposals(owner, created_at);
CREATE TABLE IF NOT EXISTS meetings(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', bot_id TEXT DEFAULT '', provider TEXT DEFAULT '', title TEXT DEFAULT '',
  join_url TEXT DEFAULT '', starts_at TEXT DEFAULT '', status TEXT DEFAULT 'requested', approval_id TEXT DEFAULT '',
  transcript_file_id TEXT DEFAULT '', summary_page_id TEXT DEFAULT '', notes TEXT DEFAULT '',
  outcome_evidence TEXT DEFAULT '', consent_recorded INTEGER DEFAULT 0, mode TEXT DEFAULT 'interactive', created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_meetings_owner_time ON meetings(owner, created_at);
CREATE TABLE IF NOT EXISTS local_computers(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', platform TEXT DEFAULT '',
  token_hash TEXT DEFAULT '', permission TEXT DEFAULT 'ask', status TEXT DEFAULT 'active',
  last_seen REAL DEFAULT 0, created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_local_computers_owner_name ON local_computers(owner, lower(name));
CREATE TABLE IF NOT EXISTS local_pair_codes(
  code TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', expires_at REAL DEFAULT 0,
  used INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS local_computer_commands(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', computer_id TEXT DEFAULT '', bot_id TEXT DEFAULT '',
  command TEXT DEFAULT '', cwd TEXT DEFAULT '', timeout_seconds INTEGER DEFAULT 60,
  status TEXT DEFAULT 'queued', exit_code INTEGER, stdout TEXT DEFAULT '', stderr TEXT DEFAULT '',
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_local_commands_queue ON local_computer_commands(computer_id, status, created_at);
CREATE TABLE IF NOT EXISTS teammate_members(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', member TEXT DEFAULT '', role TEXT DEFAULT 'collaborator',
  status TEXT DEFAULT 'active', created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_teammate_members_owner_member ON teammate_members(owner, lower(member));
CREATE TABLE IF NOT EXISTS teammate_threads(
  id TEXT PRIMARY KEY, pair_key TEXT DEFAULT '', owner TEXT DEFAULT '', member TEXT DEFAULT '',
  created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_teammate_threads_pair ON teammate_threads(pair_key);
CREATE TABLE IF NOT EXISTS teammate_messages(
  id TEXT PRIMARY KEY, thread_id TEXT DEFAULT '', author TEXT DEFAULT '', text TEXT DEFAULT '', created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_teammate_messages_thread ON teammate_messages(thread_id, created_at);
CREATE TABLE IF NOT EXISTS bot_shares(
  id TEXT PRIMARY KEY, bot_id TEXT DEFAULT '', owner TEXT DEFAULT '', member TEXT DEFAULT '',
  role TEXT DEFAULT 'collaborator', created_at REAL, updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bot_shares_bot_member ON bot_shares(bot_id, lower(member));
CREATE TABLE IF NOT EXISTS expenses(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', category TEXT DEFAULT '', amount REAL DEFAULT 0,
  description TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS time_entries(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', project_id TEXT DEFAULT '', hours REAL DEFAULT 0,
  description TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS approval_workflows(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', steps TEXT DEFAULT '[]',
  status TEXT DEFAULT 'active', created_at REAL
);
CREATE TABLE IF NOT EXISTS audit_logs(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', action TEXT DEFAULT '', target TEXT DEFAULT '',
  details TEXT DEFAULT '', ip TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS api_keys(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', name TEXT DEFAULT '', secret TEXT DEFAULT '',
  active INTEGER DEFAULT 1, created_at REAL, last_used REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS message_requests(
  request_id TEXT PRIMARY KEY, owner TEXT DEFAULT '', thread_id TEXT NOT NULL,
  response TEXT DEFAULT '{}', created_at REAL
);
CREATE TABLE IF NOT EXISTS exports(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', data TEXT DEFAULT '', created_at REAL
);
CREATE TABLE IF NOT EXISTS backups(
  id TEXT PRIMARY KEY, owner TEXT DEFAULT '', status TEXT DEFAULT 'completed', created_at REAL
);
CREATE TABLE IF NOT EXISTS engineering_bots(
  bot_id TEXT PRIMARY KEY, owner TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS engineering_tasks(
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, bot_id TEXT NOT NULL, title TEXT NOT NULL,
  workspace TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at REAL NOT NULL,
  updated_at REAL NOT NULL, last_check TEXT DEFAULT '', last_check_status TEXT DEFAULT '', last_check_output TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_engineering_tasks_owner ON engineering_tasks(owner, updated_at);
CREATE TABLE IF NOT EXISTS engineering_releases(
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, task_id TEXT NOT NULL, machine_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'published', files TEXT DEFAULT '[]', check_id TEXT DEFAULT '',
  check_status TEXT DEFAULT '', apk_sha256 TEXT DEFAULT '', apk_url TEXT DEFAULT '',
  backend_restart TEXT DEFAULT 'queued', bundle_path TEXT DEFAULT '', created_at REAL NOT NULL, details TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_engineering_releases_owner ON engineering_releases(owner, created_at);
"""


# columns added after the first release: applied to existing databases when they are opened
MIGRATIONS = [("bots", "daily_token_limit", "INTEGER DEFAULT 0"),
              ("turns", "failure_code", "TEXT DEFAULT ''"),
              ("turns", "recovery_action", "TEXT DEFAULT ''"),
              ("turns", "last_checkin_at", "REAL DEFAULT 0"),
              ("engineering_releases", "bundle_path", "TEXT DEFAULT ''"),
              ("engineering_tasks", "last_check_output", "TEXT DEFAULT ''"),
              ("triggers", "provider", "TEXT DEFAULT 'token'"),
              ("bots", "avatar", "TEXT DEFAULT ''"),
              ("bots", "label", "TEXT DEFAULT ''"),
              ("bots", "pinned", "INTEGER DEFAULT 0"),
              ("bots", "hidden", "INTEGER DEFAULT 0"),
              ("bots", "owner", "TEXT DEFAULT ''"),
              ("threads", "owner", "TEXT DEFAULT ''"),
              ("threads", "mcp_context", "TEXT DEFAULT ''"),
              ("device_jobs", "owner", "TEXT DEFAULT ''"),
              ("groups", "owner", "TEXT DEFAULT ''"),
              ("groups", "roles", "TEXT DEFAULT '{}'"),
              ("usage", "owner", "TEXT DEFAULT ''"),
              ("mcp_servers", "owner", "TEXT DEFAULT ''"),
              ("mcp_servers", "auth_mode", "TEXT DEFAULT 'none'"),
              ("mcp_servers", "oauth_redirect_uri", "TEXT DEFAULT ''"),
              ("messages", "parent_id", "INTEGER DEFAULT 0"),
              ("routines", "ceiling_items", "INTEGER DEFAULT 0"),
              ("routines", "anomaly_pct", "INTEGER DEFAULT 0"),
              ("routines", "kill_condition", "TEXT DEFAULT ''"),
              ("approvals", "escalated", "INTEGER DEFAULT 0"),
              ("projects", "owner", "TEXT DEFAULT ''"),
              ("projects", "description", "TEXT DEFAULT ''"),
              ("projects", "status", "TEXT DEFAULT 'active'"),
              ("projects", "created_at", "REAL DEFAULT 0"),
              ("notifications", "owner", "TEXT DEFAULT ''"),
              ("engineering_tasks", "thread_id", "TEXT DEFAULT ''"),
              ("files", "sha256", "TEXT DEFAULT ''"),
              ("files", "pinned", "INTEGER DEFAULT 0"),
              ("files", "bot_id", "TEXT DEFAULT ''"),
              ("files", "kind", "TEXT DEFAULT 'binary'"),
              ("files", "status", "TEXT DEFAULT 'stored'"),
              ("files", "preview", "TEXT DEFAULT ''"),
              ("files", "processing_error", "TEXT DEFAULT ''"),
              ("files", "source", "TEXT DEFAULT 'upload'"),
              ("files", "updated_at", "REAL DEFAULT 0"),
              ("invoices", "currency", "TEXT DEFAULT 'USD'"),
              ("invoices", "invoice_number", "TEXT DEFAULT ''"),
              ("invoices", "due_date", "TEXT DEFAULT ''"),
              ("invoices", "line_items", "TEXT DEFAULT '[]'"),
              ("invoices", "source_file_id", "TEXT DEFAULT ''"),
              ("invoices", "po_number", "TEXT DEFAULT ''"),
              ("invoices", "match_result", "TEXT DEFAULT ''"),
              ("expenses", "merchant", "TEXT DEFAULT ''"),
              ("expenses", "currency", "TEXT DEFAULT 'USD'"),
              ("expenses", "expense_date", "TEXT DEFAULT ''"),
              ("expenses", "receipt_file_id", "TEXT DEFAULT ''"),
              ("expenses", "status", "TEXT DEFAULT 'review'"),
              ("scheduled_jobs", "thread_id", "TEXT DEFAULT ''"),
              ("scheduled_jobs", "run_at", "REAL DEFAULT 0"),
              ("scheduled_jobs", "kind", "TEXT DEFAULT 'cron'" ),
              ("routines", "paused_reason", "TEXT DEFAULT ''"),
              ("routines", "timezone", "TEXT DEFAULT ''"),
              ("routines", "source_connectors", "TEXT DEFAULT '[]'"),
              ("routines", "approval_boundary", "TEXT DEFAULT 'ask_for_writes'"),
              ("routines", "no_data_policy", "TEXT DEFAULT 'report'"),
              ("routines", "stale_after_minutes", "INTEGER DEFAULT 0"),
              ("bots", "net_proxy", "TEXT DEFAULT ''"),
             ("routines", "needs_retest", "INTEGER DEFAULT 0"),
             ("pages", "share_token_hash", "TEXT DEFAULT ''"),
             ("meetings", "consent_recorded", "INTEGER DEFAULT 0"),
             ("community_templates", "scope", "TEXT DEFAULT 'public'"),
             ("community_templates", "routines", "TEXT DEFAULT '[]'"),
             ("community_templates", "approval_mode", "TEXT DEFAULT 'ask'"),
             ("meetings", "mode", "TEXT DEFAULT 'interactive'"),
             ("projects", "owner", "TEXT DEFAULT ''"),
             ("projects", "description", "TEXT DEFAULT ''"),
             ("projects", "status", "TEXT DEFAULT ''"),
             ("projects", "created_at", "REAL DEFAULT 0"),
             ("wallet_payments", "direction", "TEXT DEFAULT 'in'"),
             ("workflow_runs", "ended_at", "REAL"),
              ("pages", "version", "INTEGER DEFAULT 1")]


def new_id(n: int = 12) -> str:
    return uuid.uuid4().hex[:n]


def now() -> float:
    return time.time()


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self._write_lock:
            self.conn.executescript(SCHEMA)
            for table, col, decl in MIGRATIONS:
                have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_files_owner_sha ON files(owner, sha256)")
            self.conn.execute("UPDATE notifications SET owner=COALESCE((SELECT owner FROM bots WHERE bots.id=notifications.bot_id),'') WHERE owner='' AND bot_id!=''")
            self.conn.commit()

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=OFF")
            self._local.conn = c
        return c

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Run a write statement; returns lastrowid."""
        with self._write_lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur.lastrowid or 0

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._write_lock:
            self.conn.executemany(sql, [tuple(r) for r in rows])
            self.conn.commit()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        cur = self.conn.execute(sql, tuple(params))
        return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        cur = self.conn.execute(sql, tuple(params))
        r = cur.fetchone()
        return dict(r) if r else None

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return r[0] if r and r[0] is not None else default

    def insert(self, table: str, row: dict) -> int:
        cols = ",".join(row.keys())
        marks = ",".join("?" for _ in row)
        return self.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", list(row.values()))

    def update(self, table: str, row_id: Any, row: dict, key: str = "id") -> None:
        if not row:
            return
        sets = ",".join(f"{k}=?" for k in row)
        self.execute(f"UPDATE {table} SET {sets} WHERE {key}=?", [*row.values(), row_id])

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None


def jdump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def jload(s: Any, default: Any = None) -> Any:
    if s is None or s == "":
        return default
    if not isinstance(s, (str, bytes)):
        return s
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return default
