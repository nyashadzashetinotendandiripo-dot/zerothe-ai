"""Shared types for tools (built-in, plugin connectors, MCP)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:  # pragma: no cover
    from .agent import AgentRun
    from .engine import Engine


@dataclass
class Risk:
    """A consequential action that needs approval (or auto review)."""
    category: str            # send | submit | purchase | delete | overwrite | command | outside_workspace | login | access | schedule | write | download
    summary: str
    details: dict = field(default_factory=dict)
    never_auto: bool = False  # categories the reviewer model may never auto-approve


@dataclass
class ToolResult:
    """Result of a tool call.

    `text` is trusted output from our own code. `data` is external content (web pages, files, emails)
    and is always wrapped as untrusted. If only `untrusted` is set, the whole `text` is treated as data.
    """
    text: str = ""
    data: str = ""
    images: list[str] = field(default_factory=list)   # file paths (images)
    files: list[dict] = field(default_factory=list)   # file attachments: [{"path","name","size","mime"}]
    ui: dict = field(default_factory=dict)             # bounded interactive result metadata (e.g. MCP App)
    is_error: bool = False
    url: str = ""
    path: str = ""
    untrusted: str = ""   # label of the external source, e.g. "web page example.com"
    failure_code: str = ""
    recovery_action: str = ""


def structured_table_fence(structured) -> str:
    """Turn tabular structured data into a bounded ```ui table fence for chat."""
    import json as _json
    rows_src = None
    if isinstance(structured, list):
        rows_src = structured
    elif isinstance(structured, dict):
        for v in structured.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                rows_src = v
                break
        # Flat scalar dicts (doc reads, error replies) are NOT tables: fencing
        # them pollutes the JSON tool result with a redundant 1-row card and
        # breaks strict JSON consumers. Only real tabular data fences.
    if not rows_src:
        return ""
    dict_rows = [r for r in rows_src if isinstance(r, dict)][:20]
    if not dict_rows:
        return ""
    columns: list[str] = []
    for r in dict_rows:
        for k in r.keys():
            if k not in columns and len(columns) < 6:
                columns.append(str(k)[:80])
    if not columns:
        return ""
    def cell(v):
        if isinstance(v, (dict, list)):
            return _json.dumps(v, ensure_ascii=False, default=str)[:200]
        return str(v)[:200]
    rows = [[cell(r.get(c, "")) for c in columns] for r in dict_rows]
    block = {"type": "table", "caption": "Connector result", "columns": columns, "rows": rows}
    return "```ui\n" + _json.dumps(block, ensure_ascii=False) + "\n```"


def failure_details(message: str, provider_kind: str = "", tool_name: str = "") -> tuple[str, str]:
    """Normalize known provider/tool failure categories to stable UI actions.

    Provider errors use their explicit category. Legacy tool adapters without a
    typed category use a conservative text fallback until they adopt the
    structured ToolResult contract.
    """
    typed = {
        "auth": ("auth_expired", "reconnect"),
        "billing": ("provider_billing", "open_usage"),
        "rate_limit": ("provider_rate_limited", "retry"),
        "network": ("network_blocked", "retry"),
        "bad_request": ("request_invalid", "review_task"),
        "size": ("context_too_large", "start_new_chat"),
        "vision": ("vision_unsupported", "review_task"),
        "server": ("provider_unavailable", "retry"),
    }
    if provider_kind in typed:
        return typed[provider_kind]
    text = str(message or "").lower()
    # Keep the user-facing task tray actionable for failures that occur after
    # a turn has started. The order matters: classify a provider/connector
    # condition before falling back to a generic retry.
    if "approval" in text and any(x in text for x in ("expired", "timed out", "no longer pending")):
        return "approval_expired", "review_task"
    if "disabled by" in text or "disabled by admin" in text or "disabled by team" in text:
        return "app_disabled", "contact_admin"
    if "routine" in text and "paused" in text:
        return "routine_paused", "open_routines"
    if any(x in text for x in ("no data", "no results", "empty source", "returned nothing")):
        return "source_no_data", "inspect_source"
    if any(x in text for x in ("site changed", "page changed", "element not found", "selector not found")):
        return "site_changed", "refresh_page"
    if "update available" in text or "computer update" in text:
        return "computer_update_available", "update_computer"
    if "recovery required" in text or "computer needs recovery" in text:
        return "computer_recovery_required", "recover_computer"
    if "connector" in text or "mcp" in text or ("plugin" in text and any(x in text for x in ("not found", "unavailable", "missing"))):
        return "connector_missing", "configure_connector"
    if "partial" in text and any(x in text for x in ("failed", "interrupted", "stopped")):
        return "task_partial", "review_task"
    if any(x in text for x in ("captcha", "two-factor", "two factor", "verification code", "human verification")):
        return "human_verification_required", "review_task"
    if any(x in text for x in ("rate limit", "too many requests", "http 429", "status 429")):
        return "provider_rate_limited", "retry"
    if any(x in text for x in ("permission denied", "forbidden", "http 403", "status 403", "insufficient scope")):
        return "permission_denied", "reconnect"
    if any(x in text for x in ("unsupported file", "file processing", "document extraction", "could not parse")):
        return "file_processing_failed", "review_task"
    if any(x in text for x in ("budget exceeded", "budget limit", "token budget")):
        return "run_budget_exhausted", "review_task"
    if any(x in text for x in ("timeout", "timed out")):
        return "browser_timeout" if any(x in (text + tool_name.lower()) for x in ("browser", "computer", "cdp")) else "execution_timeout", "retry"
    if any(x in text for x in ("browser", "computer", "cdp", "desktop")) and any(x in text for x in ("unreachable", "not running", "closed", "unavailable", "connection refused")):
        return "computer_unreachable", "open_computer"
    if any(x in text for x in ("network", "connection", "offline")):
        return "network_blocked", "retry"
    if any(x in text for x in ("credential", "oauth", "token expired", "unauthorized")):
        return "auth_expired", "reconnect"
    if any(x in text for x in ("browser", "computer", "cdp")):
        return "computer_unreachable", "open_computer"
    return "execution_failed", "retry"


@dataclass
class ToolContext:
    engine: "Engine"
    bot: dict
    thread_id: str
    turn_id: str
    run: "AgentRun"

    @property
    def stopped(self) -> bool:
        return self.run.stop.is_set()


ToolHandler = Callable[[ToolContext, dict], ToolResult]
RiskFn = Callable[[ToolContext, dict], "Risk | None"]


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: ToolHandler
    risk: RiskFn | None = None
    label: Callable[[dict], str] | None = None
    group: str = "core"        # core | computer | plugin:<id> | mcp:<id>
    read_only: bool = False
    needs_screen: bool = False  # uses the Bot's screen (one computer-use task at a time)
    timeout: float = 0.0        # hard handler timeout in seconds; 0 = engine default (300s)

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


def obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or []}


def s(desc: str, **kw: Any) -> dict:
    return {"type": "string", "description": desc, **kw}


def i(desc: str, **kw: Any) -> dict:
    return {"type": "integer", "description": desc, **kw}


def b(desc: str) -> dict:
    return {"type": "boolean", "description": desc}


def safe_name(name: str) -> str:
    """Tool names must match ^[a-zA-Z0-9_-]{1,64}$ for both major providers."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name)[:64]


def short(v: Any, n: int = 80) -> str:
    t = str(v).replace("\n", " ")
    return t if len(t) <= n else t[: n - 1] + "…"
