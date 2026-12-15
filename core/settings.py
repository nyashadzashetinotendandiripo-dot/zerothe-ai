"""Application settings (DB-backed) and the optional admin policy file."""
from __future__ import annotations

import copy
import json
import threading
from typing import Any

from . import paths
from .db import Database, jdump, jload

PROVIDER_PRESETS: dict[str, dict] = {
    "anthropic": {"label": "Anthropic", "kind": "anthropic", "base_url": "", "model": "claude-sonnet-5-5",
                  "vision": True, "needs_key": True},
    "openai": {"label": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-4.1",
               "vision": True, "needs_key": True},
    "openrouter": {"label": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "model": "anthropic/claude-sonnet-4.5", "vision": True, "needs_key": True},
    "groq": {"label": "Groq", "kind": "openai", "base_url": "https://api.groq.com/openai/v1",
             "model": "llama-3.3-70b-versatile", "vision": False, "needs_key": True},
    "xai": {"label": "xAI (Grok)", "kind": "openai", "base_url": "https://api.x.ai/v1",
            "model": "grok-4.7", "vision": True, "needs_key": True},
    "ollama": {"label": "Ollama (local)", "kind": "openai", "base_url": "http://localhost:11434/v1",
               "model": "llama3.1", "vision": False, "needs_key": False},
    "lmstudio": {"label": "LM Studio (local)", "kind": "openai", "base_url": "http://localhost:1234/v1",
                 "model": "local-model", "vision": False, "needs_key": False},
}

DEFAULTS: dict[str, Any] = {
    "theme": "dark",
    "providers": PROVIDER_PRESETS,
    "default_profile": "anthropic",
    "reviewer": {"profile": "", "model": ""},
    "approval": {"default_mode": "ask", "timeout_min": 1440, "routine_timeout_min": 120},
    "network": {"mode": "open", "allow": [], "deny": [], "block_private": True},
    "notifications": {"toast": True, "sound": True, "on_finish": True, "on_approval": True,
                      "min_turn_seconds": 20, "ntfy_url": "", "ntfy_topic": "",
                      "quiet_enabled": False, "quiet_start": "22:00", "quiet_end": "07:00", "dnd_until": 0},
    "usage": {"weekly_token_limit": 0, "reset_weekday": 0},
    # The normal agent path stays headless to conserve RAM.  A takeover can
    # switch this to a real visible browser on the VM's X display; the
    # persistent profile is preserved when the browser is restarted.
    "computer": {"headless": True, "visible": False, "display": ":1", "viewport_w": 1280, "viewport_h": 800, "browser": "chromium"},
    "mobile": {"enabled": True, "host": "127.0.0.1", "port": 8765},
    "proactive": {"interval_min": 180},
    "digest": {"enabled": False, "time": "18:00", "last_sent": ""},
    "pricing": {"currency": "$", "models": {}},
    "updates": {"check": True},
    "defaults": {"step_limit": 25},
    "failover": {"chain": [], "cooldown_min": 10},
    "context": {"compact_tokens": 20000, "lazy_tools": True, "lazy_top_k": 24, "max_history_tokens": 12000, "max_tokens": 4096},
    "rest_connectors": [],
    "catalog_urls": [],
}


class Settings:
    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.RLock()
        self._cache: dict[str, Any] = {}
        for r in db.query("SELECT key, value FROM settings"):
            self._cache[r["key"]] = jload(r["value"])

    def get(self, key: str, default: Any = None) -> Any:
        """Dotted lookup, e.g. get('network.mode'). Falls back to built-in defaults."""
        head, _, rest = key.partition(".")
        with self._lock:
            if head in self._cache:
                val = copy.deepcopy(self._cache[head])
            elif head in DEFAULTS:
                val = copy.deepcopy(DEFAULTS[head])
            else:
                return default
        if isinstance(val, dict) and head in DEFAULTS and isinstance(DEFAULTS[head], dict) and head != "providers":
            merged = copy.deepcopy(DEFAULTS[head])
            merged.update(val)
            val = merged
        if not rest:
            return val
        for part in rest.split("."):
            if isinstance(val, dict) and part in val:
                val = val[part]
            else:
                return default
        return val

    def set(self, key: str, value: Any) -> None:
        head, _, rest = key.partition(".")
        with self._lock:
            if rest:
                cur = self.get(head, {})
                if not isinstance(cur, dict):
                    cur = {}
                node = cur
                parts = rest.split(".")
                for p in parts[:-1]:
                    node = node.setdefault(p, {})
                node[parts[-1]] = value
                value, key = cur, head
            self._cache[key] = value
            self.db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (key, jdump(value)))

    def update(self, values: dict[str, Any]) -> None:
        for k, v in values.items():
            self.set(k, v)

    def all(self) -> dict[str, Any]:
        keys = set(DEFAULTS) | set(self._cache)
        return {k: self.get(k) for k in sorted(keys)}

    # -- provider profiles -------------------------------------------------
    def profiles(self) -> dict[str, dict]:
        profs = self.get("providers", {}) or {}
        out = {}
        for pid, p in {**PROVIDER_PRESETS, **profs}.items():
            base = copy.deepcopy(PROVIDER_PRESETS.get(pid, {}))
            base.update(p or {})
            out[pid] = base
        return out

    def profile(self, pid: str | None) -> dict:
        profs = self.profiles()
        pid = pid or self.get("default_profile", "anthropic")
        p = profs.get(pid) or profs.get(self.get("default_profile", "anthropic")) or next(iter(profs.values()))
        p = dict(p)
        p["id"] = pid if pid in profs else self.get("default_profile", "anthropic")
        return p


class Admin:
    """Deployment presets plus account-admin policy overrides.

    The file remains the system administrator's hard ceiling. App-admin
    overrides can tighten that ceiling, but cannot widen an explicit file
    allowlist or turn off a restriction configured there.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings
        self.path = None
        self.data: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        self.path, self.data = None, {}
        for p in paths.admin_policy_paths():
            try:
                if p.is_file():
                    self.data = json.loads(p.read_text(encoding="utf-8"))
                    self.path = str(p)
                    break
            except (OSError, ValueError):
                continue
        override = self.settings.get("admin.policy_override", {}) if self.settings else {}
        if not isinstance(override, dict) or not override:
            return
        self._apply_override(override)

    def _apply_override(self, override: dict[str, Any]) -> None:
        """Merge app-managed policy without weakening deployment-file limits."""
        for key in ("allowed_plugins", "allowed_mcp_servers", "allowed_providers"):
            value = override.get(key)
            if not isinstance(value, list):
                continue
            base = self.data.get(key)
            clean = list(dict.fromkeys(str(x) for x in value if isinstance(x, str) and x.strip()))
            self.data[key] = sorted(set(clean) & set(base)) if isinstance(base, list) else clean
        for key in ("allow_plugin_install", "allow_remote_mode"):
            if key in override:
                self.data[key] = bool(self.data.get(key, True)) and bool(override[key])
        approval = override.get("approval_defaults")
        if isinstance(approval, dict):
            base = self.data.get("approval_defaults") or {}
            merged = dict(base)
            requested_mode = approval.get("default_mode")
            # Ask is stricter than Auto Review. A saved admin choice is a
            # platform-wide lock; a machine-level lock remains authoritative,
            # except that the app admin may tighten Auto Review to Ask.
            base_mode = base.get("mode") or base.get("default_mode")
            if base.get("locked"):
                effective_mode = "ask" if requested_mode == "ask" else base_mode
                if effective_mode:
                    merged["mode"] = effective_mode
            elif requested_mode in ("ask", "auto_review"):
                merged["mode"] = requested_mode
                merged["locked"] = True
            if "always_ask_categories" in approval:
                merged["always_ask_categories"] = approval.get("always_ask_categories") or []
            if "always_ask_categories" in merged:
                merged["always_ask_categories"] = sorted(set(merged.get("always_ask_categories") or []) |
                                                          set((base.get("always_ask_categories") or [])))
            self.data["approval_defaults"] = merged
        for key in ("max_steps", "weekly_token_limit"):
            value = override.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                base = self.data.get(key)
                self.data[key] = min(value, base) if isinstance(base, int) and base > 0 else value
        network = override.get("network_policy")
        if isinstance(network, dict):
            base = self.data.get("network_policy") or {}
            out = dict(base)
            mode = str(network.get("mode") or base.get("mode") or "open")
            out["mode"] = "allowlist" if "allowlist" in (mode, str(base.get("mode") or "open")) else "open"
            out["allow"] = sorted(set(network.get("allow") or []) & set(base.get("allow") or [])) if base.get("mode") == "allowlist" else list(network.get("allow") or [])
            out["deny"] = sorted(set(network.get("deny") or []) | set(base.get("deny") or []))
            out["block_private"] = bool(network.get("block_private", True)) or bool(base.get("block_private", True))
            out["locked"] = bool(network.get("locked")) or bool(base.get("locked"))
            if "proxy_enabled" in network:
                out["proxy_enabled"] = bool(base.get("proxy_enabled", True)) and bool(network["proxy_enabled"])
            if isinstance(network.get("proxy_allow"), list):
                clean = [str(x).lower().strip() for x in network["proxy_allow"] if isinstance(x, str) and x.strip()]
                base_allow = base.get("proxy_allow")
                out["proxy_allow"] = sorted(set(clean) & set(str(x).lower() for x in base_allow)) if isinstance(base_allow, list) else clean
            self.data["network_policy"] = out
        team = override.get("team_policy")
        if isinstance(team, dict):
            base = self.data.get("team_policy") or {}
            out = dict(base)
            if "sharing_enabled" in team:
                out["sharing_enabled"] = bool(base.get("sharing_enabled", True)) and bool(team["sharing_enabled"])
            if isinstance(team.get("max_members"), int) and not isinstance(team.get("max_members"), bool) and team["max_members"] > 0:
                base_max = base.get("max_members")
                out["max_members"] = min(team["max_members"], base_max) if isinstance(base_max, int) and base_max > 0 else int(team["max_members"])
            if team.get("default_role") in ("manager", "collaborator"):
                out["default_role"] = team["default_role"]
            self.data["team_policy"] = out
        meeting = override.get("meeting_policy")
        if isinstance(meeting, dict):
            base = self.data.get("meeting_policy") or {}
            out = dict(base)
            if "join_enabled" in meeting:
                out["join_enabled"] = bool(base.get("join_enabled", True)) and bool(meeting["join_enabled"])
            if "recording_consent_required" in meeting:
                # Consent requirement can only be tightened on, never off against the file ceiling.
                out["recording_consent_required"] = bool(meeting["recording_consent_required"]) or bool(base.get("recording_consent_required", True))
            self.data["meeting_policy"] = out
        localp = override.get("local_policy")
        if isinstance(localp, dict):
            base = self.data.get("local_policy") or {}
            out = dict(base)
            if "enabled" in localp:
                out["enabled"] = bool(base.get("enabled", True)) and bool(localp["enabled"])
            if "allow_always" in localp:
                out["allow_always"] = bool(base.get("allow_always", True)) and bool(localp["allow_always"])
            if isinstance(localp.get("max_timeout_seconds"), int) and not isinstance(localp.get("max_timeout_seconds"), bool) and localp["max_timeout_seconds"] > 0:
                base_max = base.get("max_timeout_seconds")
                out["max_timeout_seconds"] = min(localp["max_timeout_seconds"], base_max) if isinstance(base_max, int) and base_max > 0 else int(localp["max_timeout_seconds"])
            self.data["local_policy"] = out
        for section, flags in (("email_policy", ("enabled",)),
                               ("sharing_policy", ("page_sharing_enabled", "template_sharing_enabled")),
                               ("engineering_policy", ("cloud_agent_enabled",)),
                               ("sudo_policy", ("allowed",))):
            value = override.get(section)
            if isinstance(value, dict):
                base = self.data.get(section) or {}
                out = dict(base)
                for flag in flags:
                    if flag in value:
                        out[flag] = bool(base.get(flag, True)) and bool(value[flag])
                self.data[section] = out

    @property
    def active(self) -> bool:
        return bool(self.data)

    def network(self) -> dict | None:
        return self.data.get("network_policy")

    def approval(self) -> dict:
        return self.data.get("approval_defaults") or {}

    def always_ask(self) -> set[str]:
        return set(self.approval().get("always_ask_categories") or [])

    def allowed_plugins(self) -> list[str] | None:
        v = self.data.get("allowed_plugins")
        return list(v) if isinstance(v, list) else None

    def allowed_mcp(self) -> list[str] | None:
        v = self.data.get("allowed_mcp_servers")
        return list(v) if isinstance(v, list) else None

    def allowed_providers(self) -> list[str] | None:
        v = self.data.get("allowed_providers")
        return list(v) if isinstance(v, list) else None

    def plugin_install_allowed(self) -> bool:
        return bool(self.data.get("allow_plugin_install", True))

    def remote_mode_allowed(self) -> bool:
        return bool(self.data.get("allow_remote_mode", True))

    def max_steps(self) -> int | None:
        v = self.data.get("max_steps")
        return int(v) if v else None

    def weekly_token_limit(self) -> int | None:
        v = self.data.get("weekly_token_limit")
        return int(v) if v else None

    def team_policy(self) -> dict:
        return self.data.get("team_policy") or {}

    def team_sharing_enabled(self) -> bool:
        return bool(self.team_policy().get("sharing_enabled", True))

    def team_max_members(self) -> int | None:
        v = self.team_policy().get("max_members")
        return int(v) if isinstance(v, int) and v > 0 else None

    def meeting_policy(self) -> dict:
        return self.data.get("meeting_policy") or {}

    def meeting_join_enabled(self) -> bool:
        return bool(self.meeting_policy().get("join_enabled", True))

    def meeting_recording_consent_required(self) -> bool:
        return bool(self.meeting_policy().get("recording_consent_required", True))

    def local_policy(self) -> dict:
        return self.data.get("local_policy") or {}

    def local_computers_enabled(self) -> bool:
        return bool(self.local_policy().get("enabled", True))

    def local_allow_always(self) -> bool:
        return bool(self.local_policy().get("allow_always", True))

    def local_max_timeout(self) -> int | None:
        v = self.local_policy().get("max_timeout_seconds")
        return int(v) if isinstance(v, int) and v > 0 else None

    def agent_email_enabled(self) -> bool:
        return bool((self.data.get("email_policy") or {}).get("enabled", True))

    def page_sharing_enabled(self) -> bool:
        return bool((self.data.get("sharing_policy") or {}).get("page_sharing_enabled", True))

    def template_sharing_enabled(self) -> bool:
        return bool((self.data.get("sharing_policy") or {}).get("template_sharing_enabled", True))

    def cloud_agent_enabled(self) -> bool:
        return bool((self.data.get("engineering_policy") or {}).get("cloud_agent_enabled", True))

    def sudo_allowed(self) -> bool:
        return bool((self.data.get("sudo_policy") or {}).get("allowed", True))

    def proxy_enabled(self) -> bool:
        net = self.network() or {}
        return bool(net.get("proxy_enabled", True))

    def proxy_host_allowed(self, hostname: str) -> bool:
        net = self.network() or {}
        allow = net.get("proxy_allow")
        if not isinstance(allow, list) or not allow:
            return True
        host = (hostname or "").lower().rstrip(".")
        return any(host == str(p).lower().rstrip(".") or host.endswith("." + str(p).lower().rstrip(".").lstrip("*."))
                   for p in allow)

    def summary(self) -> dict:
        return {"active": self.active, "path": self.path, "policy": self.data}


def plugin_allowed(admin: Admin, plugin_id: str) -> bool:
    allowed = admin.allowed_plugins()
    return allowed is None or plugin_id in allowed
