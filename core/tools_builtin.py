"""Built-in tools every Bot gets: computer use, files, terminal, memory, skills, routines and teamwork."""
from __future__ import annotations

import json
import re
import time
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from .browser import BrowserError, Screen
from .computer import ComputerError
from .netpolicy import host_of
from .search import SearchError, search_web
from . import auth as auth_mod, secrets
from .tooling import Risk, ToolContext, ToolResult, ToolSpec, b, i, obj, s, short

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Engine

PURCHASE_RE = re.compile(r"\b(buy( now)?|purchase|place (your |the |my )?order|pay( now)?|checkout|check out|subscribe|confirm (order|purchase|payment)|complete (order|purchase)|add (a )?payment|donate|upgrade plan)\b", re.I)
DELETE_RE = re.compile(r"\b(delete|remove|erase|permanently|close account|cancel (my )?(subscription|account|order|booking)|unsubscribe|deactivate|empty (trash|bin))\b", re.I)
SEND_RE = re.compile(r"\b(send|post|publish|reply|tweet|share|submit|apply|confirm|book|reserve|register|sign ?up|create account|schedule|invite|accept|approve|save( changes)?|update|upload|finish|continue to payment)\b", re.I)
LOGIN_RE = re.compile(r"(log ?in|sign ?in|password|2fa|two-factor|verification code|captcha|authenticate|session expired)", re.I)


def _fmt_elements(elements: list[dict]) -> str:
    out = []
    for e in elements:
        bits = [f"[{e['id']}] {e['tag']}" + (f"({e['type']})" if e.get("type") else (f"(role={e['role']})" if e.get("role") else ""))]
        if e.get("label"):
            bits.append(f"\"{e['label']}\"")
        if e.get("password"):
            bits.append("(password field: only the user may fill it)")
        if e.get("value"):
            bits.append(f"value=\"{e['value']}\"")
        if e.get("checked"):
            bits.append("checked")
        if e.get("href"):
            bits.append(f"-> {e['href']}")
        out.append(" ".join(bits))
    return "\n".join(out) or "(no interactive elements in view)"


def builtin_tools(eng: "Engine") -> list[ToolSpec]:
    comp = eng.computer
    br = comp.browser
    T: list[ToolSpec] = []

    def add(name, desc, props, required, handler, *, risk=None, label=None, group="core", read_only=False, screen=False):
        T.append(ToolSpec(name, desc, obj(props, required), handler, risk=risk, label=label or (lambda a, n=name: n.replace("_", " ")),
                          group=group, read_only=read_only, needs_screen=screen))

    # ------------------------------------------------------------------ talking to the user
    def notify_user(ctx: ToolContext, a: dict) -> ToolResult:
        eng.notify("bot_message", ctx.bot, ctx.thread_id, f"{ctx.bot['name']}", short(a["message"], 200), urgent=bool(a.get("urgent")))
        return ToolResult("Notification sent to the user's devices.")

    add("notify_user", "Send the user a short push notification (desktop toast and phone). Use sparingly: only when something is done that they are waiting for, "
        "or when you are blocked and they are probably away. Normal progress goes in your chat messages.",
        {"message": s("Short notification text"), "urgent": b("True only if it needs attention soon")}, ["message"], notify_user,
        label=lambda a: "Notify you")

    def ask_user(ctx: ToolContext, a: dict) -> ToolResult:
        d = eng.approvals.ask(ctx, a["question"], a.get("options") or [])
        if not d.approved and not d.answer:
            return ToolResult("The user did not answer (" + d.reason + "). Proceed with your best judgment if safe, or report that you are blocked.")
        return ToolResult(f"User answered: {d.answer or '(approved)'}")

    add("ask_user", "Ask the user a question and wait for the answer. Use only for judgment calls you cannot make yourself or missing info you cannot look up. "
        "Offer options when the answer is a choice.", {"question": s("The question"), "options": {"type": "array", "items": {"type": "string"}, "description": "Optional quick-reply choices"}},
        ["question"], ask_user, label=lambda a: f"Ask: {short(a.get('question', ''), 60)}")

    def request_takeover(ctx: ToolContext, a: dict) -> ToolResult:
        scr = br.screen(ctx.bot["id"])
        if a.get("url"):
            try:
                br.call(scr.goto, a["url"], timeout=60)
            except Exception:
                pass
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        host = host_of(url)
        reason = a["reason"]
        is_login = bool(LOGIN_RE.search(reason)) and bool(host)
        new_service = is_login and not comp.known_login(host)
        if is_login:
            scr.pending_login_domain = host
        comp.takeover_begin(ctx.bot["id"], reason)
        try:
            d = eng.approvals._ask_user(ctx, "login" if is_login else "takeover", "request_takeover",
                                        f"{ctx.bot['name']} needs you at its browser: {reason}",
                                        {"url": url, "host": host, "new_service": bool(new_service), "pattern": host}, a)
        finally:
            comp.takeover_end(ctx.bot["id"])
        if not d.approved:
            scr.pending_login_domain = ""
            return ToolResult("The user could not or would not do that step. Do not retry it; report that this step is blocked and continue with anything else you can.")
        return ToolResult("The user finished the step and handed the browser back. Take a fresh browser_screenshot or browser_snapshot to see where things stand, then continue.")

    add("request_takeover", "Hand a step to the user in this Bot's account-scoped browser: logins, 2FA codes, CAPTCHAs, payment entry, or any site that blocks automation. "
        "Never try to work around these. This pauses until the user finishes and hands the browser back.",
        {"reason": s("What the user needs to do, e.g. 'Log in to Xero and complete 2FA'"), "url": s("Optional page to open first")}, ["reason"], request_takeover,
        label=lambda a: f"Needs you: {short(a.get('reason', ''), 60)}")

    def login_fill(ctx: ToolContext, a: dict) -> ToolResult:
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        # Browser adapters may return a state object rather than a bare URL
        # (notably after reconnect/recovery). Never pass that object into the
        # URL parser or expose it to the model as a credential target.
        if isinstance(url, dict):
            url = url.get("url") or url.get("page_url") or ""
        if not isinstance(url, str):
            url = str(url or "")
        current_host = host_of(url)
        raw_domain = str(a.get("domain") or current_host or "").strip()
        domain = host_of(raw_domain if "://" in raw_domain else "https://" + raw_domain)
        if not domain:
            return ToolResult("No page to log in to. Navigate with browser_goto first.", is_error=True)
        if not current_host or domain != current_host:
            return ToolResult(f"The requested credential domain ({domain or 'invalid'}) does not exactly match the open site ({current_host or 'none'}). Open the intended sign-in page and try again.", is_error=True)
        purpose = short(a.get("purpose") or "", 160)
        u_sel, p_sel = a.get("username_selector") or "", a.get("password_selector") or ""
        scr = br.screen(ctx.bot["id"])
        try:
            page_blocks = br.call(scr.detect_block, timeout=20)
        except Exception:
            page_blocks = []
        mode = str(a.get("mode") or "").strip().lower().replace("-", "_")
        signup = mode in ("signup", "sign_up", "register", "create") or "an account-creation form" in page_blocks
        src = "the saved credential store"
        creds: dict = {}
        owner = str(ctx.bot.get("owner") or auth_mod.email() or "").strip().lower()
        credential_key = f"login:{owner}:{domain}"
        raw = None if signup else secrets.get_secret(credential_key)
        if not raw and not signup and owner == auth_mod.email().strip().lower():
            raw = secrets.get_secret(f"login:{domain}")
        if raw:
            try:
                creds = json.loads(raw)
            except Exception:
                creds = {}
        remember_creds = False
        if not creds.get("password"):
            src = "the secure approval card"
            details = {"domain": domain, "page": purpose or url, "username_hint": a.get("username_hint") or "",
                       "fields": [{"key": "username", "label": "Email or username"},
                                  {"key": "password", "label": "Create password" if signup else "Password", "secret": True}],
                       "pattern": domain}
            d = eng.approvals._ask_user(ctx, "login", "login_fill",
                                        (f"Create an account at {domain}" if signup else f"Log in to {domain}") + (f" — {purpose}" if purpose else ""),
                                        details, {})
            if not d.approved:
                return ToolResult("The user declined to enter credentials for this site. Do not retry; "
                                  "use request_takeover if they want to do it themselves, or continue with anything else you can.",
                                  is_error=True)
            try:
                ans = json.loads(d.answer or "{}")
            except Exception:
                ans = {}
            if not str(ans.get("password") or ""):
                return ToolResult("No password was provided in the approval card. Ask once more with a clear purpose.", is_error=True)
            creds = {"username": str(ans.get("username") or ""), "password": str(ans["password"])}
            remember_creds = bool(ans.get("remember"))
        try:
            res = br.call(scr.fill_credentials, str(creds.get("username") or ""), str(creds["password"]),
                          u_sel or None, p_sel or None, signup=signup, timeout=45)
        except Exception as e:
            return ToolResult(f"The form could not be filled ({short(str(e), 120)}). Take a fresh browser_snapshot; "
                              "if the form is in an iframe or popup, fall back to request_takeover.", is_error=True)
        if (res or {}).get("password_required") and (res or {}).get("username_filled"):
            return ToolResult(f"Filled the username for {domain}. This site uses a multi-step sign-in; continue to the next page, then call login_fill again when the password field appears. The password was not entered or exposed.")
        if not (res or {}).get("filled"):
            return ToolResult(f"Could not find a visible, editable password field on {domain}. Take a fresh browser_snapshot and inspect the form; use request_takeover if the sign-in is handled in a popup, iframe, or site-controlled checkpoint.", is_error=True)
        scr.pending_login_domain = domain
        if remember_creds:
            scr.pending_auth_credentials = {"key": credential_key, "value": json.dumps(creds)}
            scr.pending_auth_credentials_at = time.time()
        action = "account creation" if signup else "sign-in"
        return ToolResult(f"Filled the {action} form for {domain} ({src}); username {'was' if creds.get('username') else 'was not'} provided — "
                          "the password went straight from the user's card/credential store into the page and is not shown to you. "
                          "Take a fresh browser_snapshot, submit the form if appropriate, and verify the resulting account page before claiming success.")

    add("login_fill", "Fill a sign-in or account-creation form on the current page. Account creation uses a fresh password from the user's secure approval card; sign-in may use that account's saved credential. "
        "Use mode=sign_up for registration, otherwise the current form is detected. It fills visible password confirmation fields with the same user-approved password. "
        "The user types the username and password into an approval card "
        "in chat (paste from any password manager), or previously saved account-scoped credentials are used automatically. You never "
        "see the password. Prefer this over request_takeover for plain username/password forms; keep request_takeover for 2FA codes, CAPTCHAs and passkeys.",
        {"domain": s("Site domain, e.g. example.com (defaults to the current page)"),
         "mode": s("sign_in or sign_up; sign_up always requests a fresh password"),
         "purpose": s("What you are logging in for"),
         "username_selector": s("Optional CSS selector of the username field from your snapshot"),
         "password_selector": s("Optional CSS selector of the password field from your snapshot"),
         "username_hint": s("Username/email you saw, if any")},
        [], login_fill, screen=True, label=lambda a: f"Fill login: {short(a.get('domain') or a.get('purpose') or '', 50)}")

    def ask_code(ctx: ToolContext, a: dict) -> ToolResult:
        """User provides a one-time login code; we type it into the page ourselves.
        The code never enters the model context and is never stored."""
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        if a.get("url"):
            scr0 = br.screen(ctx.bot["id"])
            try:
                br.call(scr0.goto, a["url"], timeout=60)
            except Exception:
                pass
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        host = host_of(url)
        scr = br.screen(ctx.bot["id"])
        try:
            blocks = br.call(scr.detect_block, timeout=20)
            has_code_field = br.call(scr.otp_prompt_present, timeout=20)
        except Exception as e:
            return ToolResult(f"Could not inspect the current verification step ({short(str(e), 120)}). Take a browser_snapshot before asking for a code.", is_error=True)
        code_prompt = has_code_field or any(any(word in block.lower() for word in ("code", "2fa", "two-factor", "2-step")) for block in blocks)
        if not code_prompt:
            return ToolResult("The current page does not show a one-time-code prompt or code field. Take a browser_snapshot; use request_takeover for a site checkpoint that cannot be handled with a visible code field.", is_error=True)
        summary = short(a.get("question") or "The website is asking for a one-time verification code", 300)
        d = eng.approvals._ask_user(ctx, "login", "ask_code", summary,
                                    {"host": host, "kind": "one_time_code"}, {})
        code = str(d.answer or "").strip()
        if not d.approved and not code:
            low = (d.reason or "").lower()
            if "declined" in low or "stopped" in low or "denied" in low:
                return ToolResult(f"The user could not provide the code ({d.reason[:120]}). Report that this step is blocked and continue with anything else you can.")
            return ToolResult("No code was provided. Never guess or invent codes; report that this step is blocked and continue.", is_error=True)
        if not code:
            return ToolResult("The card was approved without a code. Ask once more with a clearer question, or use request_takeover.", is_error=True)
        try:
            res = br.call(scr.otp_fill, code, bool(a.get("press_enter", True)), timeout=45) or {}
        except Exception as e:
            return ToolResult(f"Got the code but could not type it into the page ({short(str(e), 120)}). Take a fresh browser_snapshot; "
                              "if the box is inside an iframe or a popup, use request_takeover.", is_error=True)
        if not res.get("filled"):
            return ToolResult("Got the code, but no visible code box was found on the page. Take a fresh browser_snapshot and read the form again; "
                              "if the box is unusual (iframe, popup, widget), use request_takeover.", is_error=True)
        return ToolResult("I typed the verification code you sent straight into the page"
                          + (" and pressed Enter." if res.get("pressed") else ".") +
                          " Take a browser_snapshot to confirm the site accepted it, then continue.")

    add("ask_code", "Get a one-time login code (2FA code, email/SMS token, one-time password) from the user and type it into the page yourself. "
        "Use ONLY when the current page asks for a short one-time code. The code goes straight into the browser; you never see it. "
        "Never for passwords, card numbers or anything else — use login_fill or request_takeover for those.",
        {"question": s("Short summary of what the site is asking for, e.g. 'Enter the 6-digit code we texted to +1 234'"),
         "press_enter": b("Press Enter after typing (default true)"),
         "url": s("Optional page to open first")},
        ["question"], ask_code, screen=True, label=lambda a: f"Ask for code: {short(a.get('question', ''), 55)}")

    def request_access(ctx: ToolContext, a: dict) -> ToolResult:
        raw_resources = a.get("resources") if isinstance(a.get("resources"), list) else []
        if a.get("resource"):
            raw_resources.insert(0, a["resource"])
        if not raw_resources:
            return ToolResult("Name at least one connector or MCP server to request.", is_error=True)
        if len(raw_resources) > 12:
            return ToolResult("Request at most 12 connectors at once.", is_error=True)

        requested = []
        for raw in raw_resources:
            res = str(raw or "").strip()
            if not res:
                continue
            key = res if res.startswith(("plugin:", "mcp:")) else (f"mcp:{res[4:]}" if res.startswith("mcp_") else f"plugin:{res}")
            if any(item["resource"] == key for item in requested) or key in ctx.bot["grants"]:
                continue
            kind, _, name = key.partition(":")
            if kind == "plugin":
                if name not in eng.plugins.defs:
                    return ToolResult(f"No connector named '{name}'. Available: {', '.join(eng.plugins.defs)}.", is_error=True)
                from .settings import plugin_allowed
                if not plugin_allowed(eng.admin, name):
                    return ToolResult(f"'{name}' is blocked by your organization's policy.", is_error=True)
                title, configured = eng.plugins.defs[name].name, eng.plugins.configured(name)
            else:
                conn = next((c for c in eng.mcp.conns.values() if c.cfg["name"] == name), None)
                if not conn:
                    return ToolResult(f"No MCP server named '{name}'. Available: {', '.join(c.cfg['name'] for c in eng.mcp.conns.values()) or 'none'}.", is_error=True)
                title, configured = f"MCP server {name}", conn.status == "connected"
            requested.append({"resource": key, "title": title, "configured": bool(configured)})
        if not requested:
            return ToolResult("You already have access to all requested connectors.")
        titles = ", ".join(item["title"] for item in requested)
        details = {"resource": requested[0]["resource"], "resources": requested,
                   "pattern": requested[0]["resource"]}
        d = eng.approvals.request(ctx, Risk("access", f"Give {ctx.bot['name']} access to {titles}. Reason: {a.get('reason', '')}",
                                            details, never_auto=True), "request_access", a)
        if not d.approved:
            return ToolResult(f"Connector access was not granted. {d.reason}")
        try:
            chosen = json.loads(d.answer) if d.answer else [item["resource"] for item in requested]
        except (ValueError, TypeError):
            chosen = []
        chosen = set(chosen) if isinstance(chosen, list) else set()
        granted = [item for item in requested if item["resource"] in chosen]
        for item in granted:
            eng.bots.grant(ctx.bot["id"], item["resource"])
        current_bot = eng.bots.get(ctx.bot["id"])
        if current_bot:
            ctx.bot["grants"] = current_bot["grants"]
        skipped = [item["title"] for item in requested if item["resource"] not in chosen]
        unconfigured = [item["title"] for item in granted if not item["configured"]]
        ready = [item["title"] for item in granted if item["configured"]]
        parts = []
        if ready:
            parts.append("Access granted: " + ", ".join(ready) + ". Their tools are available from the next step.")
        if unconfigured:
            parts.append("Granted, but not connected yet: " + ", ".join(unconfigured) + ". Connect them in Apps, Plugins & MCP.")
        if skipped:
            parts.append("Skipped: " + ", ".join(skipped) + ".")
        return ToolResult(" ".join(parts) or "No connector access was granted.")

    add("request_access", "Ask the user to grant one or more connectors/plugins or MCP servers in one chat approval. "
        "Use resources for multiple entries (for example ['gmail','slack','mcp:filesystem']); use resource for one. "
        "The user can select which requested resources to grant. Check the 'Connectors you can request' list in your instructions.",
        {"resource": s("One connector id, e.g. 'gmail' or 'mcp:filesystem'"),
         "resources": {"type": "array", "items": s("Connector id, e.g. 'gmail' or 'mcp:filesystem'"), "maxItems": 12},
         "reason": s("Why these connectors are needed")},
        ["reason"], request_access, label=lambda a: "Request connector access")

    # ------------------------------------------------------------------ memory
    def memory_save(ctx: ToolContext, a: dict) -> ToolResult:
        mid = eng.memory.add(ctx.bot["id"], a.get("kind", "fact"), a["text"], source=ctx.thread_id, verify=bool(a.get("verify_before_use")))
        return ToolResult(f"Saved to your memory (id {mid}).")

    add("memory_save", "Save something worth remembering across sessions: the user's stable preferences, role context, their writing voice, edge cases, or facts (for THIS bot). "
        "One short, specific sentence each. Do not save secrets or one-off details.",
        {"kind": s("preference | role | voice | edge_case | fact | work_summary"), "text": s("What to remember"),
         "verify_before_use": b("True for facts that change (prices, statuses, who owns what) so you re-check the source before relying on them")}, ["kind", "text"],
        memory_save, label=lambda a: f"Remember: {short(a.get('text', ''), 60)}")

    def memory_search(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.memory.search(ctx.bot["id"], a["query"])
        return ToolResult("\n".join(f"[{r['kind']}#{r['id']}] {r['text']}" for r in rows) or "Nothing in memory matches.")

    add("memory_search", "Search your own memory.", {"query": s("Keywords")}, ["query"], memory_search, read_only=True, label=lambda a: f"Recall: {a.get('query')}")

    def memory_forget(ctx: ToolContext, a: dict) -> ToolResult:
        return ToolResult("Forgotten." if eng.memory.forget(ctx.bot["id"], int(a["id"])) else "No such memory.")

    add("memory_forget", "Delete a memory that is wrong or outdated.", {"id": i("Memory id")}, ["id"], memory_forget, label=lambda a: "Forget a memory")

    def set_user_profile(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        if not owner:
            return ToolResult("No account owner context; cannot set shared user profile.", is_error=True)
        name = a.get("name")
        tz = a.get("timezone")
        if name is None and tz is None:
            return ToolResult("Provide at least one of name or timezone.", is_error=True)
        prof = eng.memory.user_profile_set(owner, name=name, timezone=tz)
        return ToolResult(f"Saved shared user profile (name={prof.get('name') or '(empty)'}, timezone={prof.get('timezone') or '(empty)'}).")

    add("set_user_profile", "Set shared limited user facts (name and timezone) that are visible to all your bots. Only these two fields are shared; other facts stay per-bot.",
        {"name": s("User display name (optional)"), "timezone": s("IANA timezone like America/New_York (optional)")}, [],
        set_user_profile, label=lambda a: "Set shared user profile (name/timezone)")

    def recall(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.threads.search(ctx.bot["id"], a["query"])
        return ToolResult("\n\n".join(f"[{r['thread']}] {r['author']}: {r['text']}" for r in rows) or "No earlier conversation mentions that.")

    add("recall_conversations", "Search your earlier conversations (all your threads and group chats) to resume previous work.", {"query": s("Text to look for")}, ["query"],
        recall, read_only=True, label=lambda a: f"Search past chats: {a.get('query')}")

    # ------------------------------------------------------------------ shared project notes
    def project_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.memory.project_list()
        return ToolResult("\n".join(f"- {r['name']} ({r['size']} chars, updated by {r['updated_by'] or 'user'})" for r in rows) or "No project notes yet.")

    add("project_list", "List the shared project notes (visible to every Bot).", {}, [], project_list, read_only=True, label=lambda a: "List project notes")

    def project_read(ctx: ToolContext, a: dict) -> ToolResult:
        p = eng.memory.project_get(a["name"])
        return ToolResult(p["content"] if p else f"No project note named '{a['name']}'.", is_error=not p)

    add("project_read", "Read a shared project note.", {"name": s("Note name")}, ["name"], project_read, read_only=True, label=lambda a: f"Read project note {a.get('name')}")

    def project_write(ctx: ToolContext, a: dict) -> ToolResult:
        p = eng.memory.project_write(a["name"], a["content"], by=ctx.bot["name"], append=bool(a.get("append")))
        return ToolResult(f"Project note '{p['name']}' saved.")

    add("project_write", "Create or update a shared project note so other Bots and the user share context. Never put secrets in notes.",
        {"name": s("Note name"), "content": s("Markdown content"), "append": b("Append instead of replacing")}, ["name", "content"], project_write,
        label=lambda a: f"Update project note {a.get('name')}")

    # ------------------------------------------------------------------ skills / routines
    def skill_list(ctx: ToolContext, a: dict) -> ToolResult:
        return ToolResult(eng.skills.index_for_bot(ctx.bot["name"]))

    add("skill_list", "List the skills available to you.", {}, [], skill_list, read_only=True, label=lambda a: "List skills")

    def skill_read(ctx: ToolContext, a: dict) -> ToolResult:
        sk = eng.skills.get(a["name"])
        if not sk or sk["status"] != "active" or (sk["bot"] and sk["bot"].lower() != ctx.bot["name"].lower()):
            return ToolResult(f"No active skill named '{a['name']}'.", is_error=True)
        return ToolResult(f"# Skill: {sk['name']}\n\n{sk['body']}")

    add("skill_read", "Read a skill and follow it.", {"name": s("Skill name")}, ["name"], skill_read, read_only=True, label=lambda a: f"Read skill {a.get('name')}")

    def skill_save(ctx: ToolContext, a: dict) -> ToolResult:
        sk = eng.skills.save(a["name"], description=a["description"], body=a["body"], status="draft", bot=ctx.bot["name"], source="bot")
        eng.notify("skill", ctx.bot, ctx.thread_id, f"{ctx.bot['name']} drafted a skill", sk["name"])
        return ToolResult(f"Skill '{sk['name']}' saved as a DRAFT. The user must review and activate it in Skills before it is used.")

    add("skill_save", "Write down a repeatable procedure as a reusable skill (markdown). It is saved as a draft for the user to review and edit.",
        {"name": s("short-kebab-case name"), "description": s("One line: when to use it"), "body": s("Markdown: when to use, inputs, numbered steps, checks, what needs approval")},
        ["name", "description", "body"], skill_save, label=lambda a: f"Draft skill {a.get('name')}")

    def routine_create(ctx: ToolContext, a: dict) -> ToolResult:
        r = eng.routines.create(ctx.bot["id"], a["name"], a["cron"], skill=a.get("skill", ""), prompt=a.get("prompt", ""),
                                enabled=True, catch_up=False,
                                ceiling_items=int(a.get("ceiling_items") or 0), anomaly_pct=int(a.get("anomaly_pct") or 0),
                                kill_condition=str(a.get("kill_condition") or ""))
        note = ""
        if r.get("ceiling_items") or r.get("anomaly_pct") or r.get("kill_condition"):
            note = " Limits set: ceiling/tripwire/kill condition will be injected into every run."
        return ToolResult(f"Routine '{r['name']}' scheduled ({r['cron']}).{note}")

    add("routine_create", "Schedule a recurring unattended job for yourself (cron, 5 fields, local time). Requires approval. "
                          "Always set a ceiling (max items) and a kill condition for unattended work.",
        {"name": s("Routine name"), "cron": s("5-field cron, e.g. '0 8 * * 1-5'"), "prompt": s("What to do each run"),
         "skill": s("Optional active skill to follow"),
         "ceiling_items": s("Max items per run, 0 = none (e.g. 50)"),
         "anomaly_pct": s("Stop the run if more than this % of items look unusual, 0 = off"),
         "kill_condition": s("Condition that should pause this routine and notify the user")},
        ["name", "cron"], routine_create,
        risk=lambda ctx, a: Risk("schedule", f"Schedule routine '{a.get('name')}' with cron '{a.get('cron')}' for {ctx.bot['name']}",
                                 {"cron": a.get("cron"), "prompt": a.get("prompt"), "skill": a.get("skill"),
                                  "ceiling_items": a.get("ceiling_items"), "anomaly_pct": a.get("anomaly_pct"),
                                  "kill_condition": a.get("kill_condition"), "pattern": "*"}),
        label=lambda a: f"Schedule routine {a.get('name')}")

    def routine_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.routines.list(ctx.bot["id"])
        def _lim(r: dict) -> str:
            bits = []
            if r.get("ceiling_items"):
                bits.append(f"max {r['ceiling_items']}")
            if r.get("anomaly_pct"):
                bits.append(f"tripwire {r['anomaly_pct']}%")
            if r.get("kill_condition"):
                bits.append("kill condition set")
            return (" · " + ", ".join(bits)) if bits else ""
        return ToolResult("\n".join(f"- {r['name']} [{r['cron']}] {'on' if r['enabled'] else 'off'} "
                                    f"last: {r['last_status'] or 'never'}{_lim(r)}" for r in rows) or "No routines.")

    add("routine_list", "List your routines.", {}, [], routine_list, read_only=True, label=lambda a: "List routines")

    # ------------------------------------------------------------------ teamwork
    def bots_list(ctx: ToolContext, a: dict) -> ToolResult:
        lines = []
        for bt in eng.bots.list():
            busy = eng.turns.is_busy(bt["id"])
            lines.append(f"- {bt['name']}{' (you)' if bt['id'] == ctx.bot['id'] else ''}: {bt['job'][:140]} [{'working' if busy else 'idle'}{', paused' if bt['paused'] else ''}]")
        return ToolResult("\n".join(lines))

    add("bots_list", "List all Bots on the team with their jobs and whether they are busy.", {}, [], bots_list, read_only=True, label=lambda a: "List teammates")

    def message_bot(ctx: ToolContext, a: dict) -> ToolResult:
        to, tid = eng.messaging.send_to_bot(ctx.bot, a["bot"], a["message"], ctx.thread_id)
        return ToolResult(f"Message delivered to {to['name']} (thread {tid}). They will reply there; you will see it when you are next triggered.")

    add("message_bot", "Message another Bot. Delivered in a shared thread the user can read. They respond asynchronously. Reply PASS when you have nothing to add to avoid chatter.",
        {"bot": s("Bot name"), "message": s("What you need, with the context they need")}, ["bot", "message"], message_bot, label=lambda a: f"Message {a.get('bot')}")

    def handoff_create(ctx: ToolContext, a: dict) -> ToolResult:
        h = eng.messaging.create_handoff(ctx.bot["id"], a["to_bot"], a["title"], a["brief"], ctx.thread_id)
        return ToolResult(f"Handoff {h['id']} created. {h['to_name']} owns '{h['title']}' now and has been notified. Track it with handoff_list.")

    add("handoff_create", "Hand a task to another Bot (one owner per task). Include the goal, relevant context or project note names, constraints and the definition of done.",
        {"to_bot": s("Bot name"), "title": s("Short task title"), "brief": s("Full brief")}, ["to_bot", "title", "brief"], handoff_create,
        label=lambda a: f"Hand off to {a.get('to_bot')}: {short(a.get('title', ''), 50)}")

    def handoff_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.messaging.list_handoffs(ctx.bot["id"], a.get("status") or "open")
        return ToolResult("\n".join(f"- {r['id']} [{r['status']}] {r['from_name']} -> {r['to_name']}: {r['title']}" + (f" | result: {short(r['result'], 120)}" if r["result"] else "") for r in rows)
                          or "No handoffs.")

    add("handoff_list", "List handoffs you gave or received.", {"status": s("open (default) | done | all statuses by name")}, [], handoff_list, read_only=True, label=lambda a: "List handoffs")

    def handoff_update(ctx: ToolContext, a: dict) -> ToolResult:
        h = eng.messaging.update_handoff(a["id"], ctx.bot["id"], a["status"], a.get("note", ""))
        return ToolResult(f"Handoff {h['id']} is now {h['status']}.")

    add("handoff_update", "Update a handoff you own: accepted, in_progress, blocked, done or cancelled, with a note (result, or what is blocking you).",
        {"id": s("Handoff id"), "status": s("accepted | in_progress | blocked | done | cancelled"), "note": s("Result or blocker")}, ["id", "status"], handoff_update,
        label=lambda a: f"Handoff {a.get('id')} -> {a.get('status')}")

    def group_create(ctx: ToolContext, a: dict) -> ToolResult:
        ids = [ctx.bot["id"]]
        for n in a["members"]:
            bt = eng.bots.find(n)
            if not bt:
                return ToolResult(f"No Bot named '{n}'.", is_error=True)
            ids.append(bt["id"])
        lead = eng.bots.find(a.get("lead", "")) if a.get("lead") else None
        g = eng.messaging.create_group(a["name"], ids, lead=lead["id"] if lead else ctx.bot["id"], goal=a.get("goal", ""))
        eng.threads.add(g["thread_id"], ctx.bot["id"], "assistant", f"Group created. Goal: {a.get('goal', '(none)')}\nMembers: {', '.join(g['member_names'])}")
        return ToolResult(f"Group '{g['name']}' created with {', '.join(g['member_names'])}. Post with group_post.")

    add("group_create", "Create a group chat of Bots to coordinate on a goal. You are included and lead by default. The user can read and join it.",
        {"name": s("Group name"), "members": {"type": "array", "items": {"type": "string"}, "description": "Bot names to add"}, "goal": s("Shared goal"), "lead": s("Lead Bot name (optional)")},
        ["name", "members"], group_create, label=lambda a: f"Create group {a.get('name')}")

    def group_post(ctx: ToolContext, a: dict) -> ToolResult:
        g = next((x for x in eng.messaging.list_groups() if x["name"].lower() == a["group"].lower() or x["id"] == a["group"]), None)
        if not g or ctx.bot["id"] not in g["members"]:
            return ToolResult(f"You are not a member of a group named '{a['group']}'.", is_error=True)
        eng.threads.add(g["thread_id"], ctx.bot["id"], "assistant", a["message"])
        eng.messaging.after_bot_message(g["thread_id"], ctx.bot, a["message"])
        return ToolResult("Posted. Mention teammates with @Name to hand them the floor.")

    add("group_post", "Post a message in a group chat you belong to. @Name mentions trigger that Bot.", {"group": s("Group name"), "message": s("Message")}, ["group", "message"],
        group_post, label=lambda a: f"Post in {a.get('group')}")

    def followup(ctx: ToolContext, a: dict) -> ToolResult:
        f = eng.messaging.schedule_followup(ctx.bot["id"], ctx.thread_id, a["note"], minutes=a.get("in_minutes"), at_iso=a.get("at"))
        return ToolResult(f"Follow-up {f['id']} scheduled for {time.strftime('%Y-%m-%d %H:%M', time.localtime(f['due_at']))}. You will be re-triggered then.")

    add("followup_schedule", "Schedule yourself to check back on something (a reply you are waiting for, a stalled handoff, an item due later). You will be woken in this thread.",
        {"note": s("What to check and why"), "in_minutes": i("Minutes from now"), "at": s("Or an ISO local time, e.g. 2026-10-06T09:00")}, ["note"], followup,
        label=lambda a: f"Follow up: {short(a.get('note', ''), 50)}")

    # ------------------------------------------------------------------ files
    def rel(p) -> str:
        return comp.rel(p)

    def fs_list(ctx: ToolContext, a: dict) -> ToolResult:
        items = comp.list_dir(a.get("path", "."))
        lines = []
        for x in items:
            lines.append(("[dir] " + x["name"]) if x["dir"] else "%s (%d bytes)" % (x["name"], x["size"]))
        return ToolResult("\n".join(lines) or "(empty folder)", path=a.get("path", "."))

    def r_outside(a: dict, verb: str) -> Risk | None:
        f, inside = comp.resolve(a.get("path", "."))
        return None if inside else Risk("outside_workspace", f"{verb} {f} (outside the workspace)", {"path": str(f), "pattern": str(f.parent)}, never_auto=True)

    add("fs_list", "List a folder in the shared workspace (relative paths are inside the workspace).", {"path": s("Folder, default '.'")}, [], fs_list, read_only=True,
        risk=lambda ctx, a: r_outside(a, "List"), label=lambda a: f"List {a.get('path', '.')}")

    def fs_read(ctx: ToolContext, a: dict) -> ToolResult:
        text, trunc = comp.read_file(a["path"], int(a.get("max_bytes", 100000)))
        return ToolResult(f"Contents of {a['path']}{' (truncated)' if trunc else ''}:", data=text, untrusted=f"file {a['path']}", path=a["path"])

    add("fs_read", "Read a text file.", {"path": s("File path"), "max_bytes": i("Max bytes, default 100000")}, ["path"], fs_read, read_only=True,
        risk=lambda ctx, a: r_outside(a, "Read"), label=lambda a: f"Read {a.get('path')}")

    def fs_write(ctx: ToolContext, a: dict) -> ToolResult:
        f = comp.write_file(a["path"], a["content"], bool(a.get("append")))
        return ToolResult(f"Wrote {len(a['content'])} characters to {rel(f)}.", path=str(f))

    def r_write(ctx: ToolContext, a: dict) -> Risk | None:
        f, inside = comp.resolve(a["path"])
        if not inside:
            return Risk("outside_workspace", f"Write {f} (outside the workspace)", {"path": str(f), "pattern": str(f.parent), "preview": short(a.get("content", ""), 500)}, never_auto=True)
        if f.exists() and not a.get("append"):
            return Risk("overwrite", f"Overwrite {rel(f)}", {"path": str(f), "pattern": str(f), "preview": short(a.get("content", ""), 500)})
        return None

    add("fs_write", "Write a text file in the workspace (creates folders). Overwriting an existing file needs approval; new files do not. Never write secrets.",
        {"path": s("File path"), "content": s("Content"), "append": b("Append instead of overwrite")}, ["path", "content"], fs_write, risk=r_write,
        label=lambda a: f"Write {a.get('path')}")

    def fs_delete(ctx: ToolContext, a: dict) -> ToolResult:
        comp.delete(a["path"])
        return ToolResult(f"Deleted {a['path']}.")

    def r_delete(ctx: ToolContext, a: dict) -> Risk:
        f, inside = comp.resolve(a["path"])
        if not inside:
            return Risk("outside_workspace", f"Delete {f} (outside the workspace)", {"path": str(f), "pattern": str(f)}, never_auto=True)
        return Risk("delete", f"Delete {rel(f)}", {"path": str(f), "pattern": str(f)})

    add("fs_delete", "Delete a file or folder. Always needs approval.", {"path": s("Path")}, ["path"], fs_delete, risk=r_delete, label=lambda a: f"Delete {a.get('path')}")

    def fs_move(ctx: ToolContext, a: dict) -> ToolResult:
        f = comp.move(a["src"], a["dst"])
        return ToolResult(f"Moved to {rel(f)}.")

    def r_move(ctx: ToolContext, a: dict) -> Risk | None:
        src, in1 = comp.resolve(a["src"])
        dst, in2 = comp.resolve(a["dst"])
        if not (in1 and in2):
            return Risk("outside_workspace", f"Move {src} to {dst}", {"path": str(dst), "pattern": str(dst.parent)}, never_auto=True)
        if dst.exists():
            return Risk("overwrite", f"Move {rel(src)} over existing {rel(dst)}", {"path": str(dst), "pattern": str(dst)})
        return None

    add("fs_move", "Move or rename a file/folder.", {"src": s("From"), "dst": s("To")}, ["src", "dst"], fs_move, risk=r_move, label=lambda a: f"Move {a.get('src')} to {a.get('dst')}")

    # ------------------------------------------------------------------ terminal
    def run_command(ctx: ToolContext, a: dict) -> ToolResult:
        res = comp.run_command(a["command"], a.get("cwd"), int(a.get("timeout", 60)), a.get("shell", "default"), stop=ctx.run.stop, who=ctx.bot["name"])
        head = f"exit code {res['exit']} after {res['seconds']}s"
        if res.get("sandbox") == "bwrap":
            head += " (bwrap sandbox)"
        elif res.get("sandbox") == "unavailable":
            head += " (SANDBOX UNAVAILABLE)"
        if res["timed_out"]:
            head += " (TIMED OUT and was killed)"
        if res["stopped"]:
            head += " (stopped by user)"
        return ToolResult(head, data=res["output"] or "(no output)", untrusted="command output", is_error=res["exit"] not in (0,) and not res["stopped"])

    add("run_command", "Run a terminal command in the shared workspace (Windows: cmd by default, or shell='powershell'; Linux/cloud: runs inside a bubblewrap sandbox where only the workspace is visible and writable). "
        "Commands outside the workspace, deleting, installing, "
        "downloading or running unfamiliar programs need approval. Output is truncated.",
        {"command": s("Command line"), "cwd": s("Working folder inside the workspace"), "timeout": i("Seconds, default 60, max 900"), "shell": s("default | powershell")},
        ["command"], run_command, risk=lambda ctx, a: comp.command_risk(a["command"], a.get("cwd")), label=lambda a: f"Run: {short(a.get('command', ''), 70)}")

    def run_linux(ctx: ToolContext, a: dict) -> ToolResult:
        from .sandbox_linux import available, run
        backend = str(a.get("backend") or "local").strip().lower()
        if backend == "cloud":
            from . import sandbox_cloud

            res = sandbox_cloud.run(a["command"], timeout=int(a.get("timeout", 120)))
            head = f"exit code {res['exit']} after ?s (InstaBox cloud sandbox)"
        else:
            ok, why = available()
            if not ok:
                return ToolResult(f"Linux sandbox unavailable: {why}", is_error=True)
            res = run(a["command"], workspace=comp.workspace, timeout=int(a.get("timeout", 120)))
            head = f"exit code {res['exit']} after {res.get('seconds', '?')}s (Ubuntu sandbox)"
        if res["timed_out"]:
            head += " (TIMED OUT and was killed)"
        return ToolResult(head, data=res["output"] or "(no output)", untrusted="command output",
                          is_error=res["exit"] not in (0,) and not res["timed_out"])

    add("run_linux", "Run a Bash command in a disposable Ubuntu sandbox (no Windows access: no registry, no Startup folder, no credentials, nothing persists except workspace files). "
        "Prefer this over run_command for scripts, data crunching, builds and anything untrusted or non-Windows. Same approval rules as run_command. Output is truncated.",
        {"command": s("Bash command line"), "timeout": i("Seconds, default 120, max 900"),
         "backend": s("local: this PC's Ubuntu (private, free) | cloud: InstaBox VM (PC can be off, uses your quota)")},
        ["command"], run_linux, risk=lambda ctx, a: comp.command_risk(a["command"], None), label=lambda a: f"Linux: {short(a.get('command', ''), 70)}")

    def web_fetch(ctx: ToolContext, a: dict) -> ToolResult:
        r = comp.web_fetch(ctx.bot["id"], a["url"])
        return ToolResult(f"HTTP {r['status']} {r['url']}" + (f" | {r['title']}" if r["title"] else ""), data=r["text"], untrusted=f"web page {host_of(r['url'])}", url=r["url"])

    add("web_fetch", "Fetch a URL over HTTP and return its text (fast, no JavaScript). Use the browser tools for interactive or JS-heavy pages.", {"url": s("URL")}, ["url"],
        web_fetch, read_only=True, label=lambda a: f"Fetch {short(a.get('url', ''), 60)}")

    def web_search(ctx: ToolContext, a: dict) -> ToolResult:
        try:
            results = search_web(a["query"], int(a.get("max_results") or 8))
        except SearchError as e:
            return ToolResult(str(e), is_error=True, untrusted="search results")
        if not results:
            return ToolResult("No results. Try different wording, or fetch a specific site with web_fetch.", untrusted="search results")
        body = "\n\n".join(f"{n}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for n, r in enumerate(results, 1))
        return ToolResult(f"{len(results)} results for \"{short(a['query'], 80)}\"", data=body, untrusted="search results")

    add("web_search", "Search the live web (DuckDuckGo) for current events, news, docs or anything you do not already know, and answer citing the results as markdown links [title](url). "
        "Use site: to target one site, e.g. site:x.com Grok for X/Twitter posts. If search fails, fall back to web_fetch or the browser.",
        {"query": s("Search query"), "max_results": i("How many results, default 8, max 10")}, ["query"],
        web_search, read_only=True, label=lambda a: f"Search: {short(a.get('query', ''), 60)}")

    # ------------------------------------------------------------------ browser (the Bot's own screen)
    def scr_of(ctx: ToolContext) -> Screen:
        scr = br.screen(ctx.bot["id"])
        if scr.takeover:
            raise BrowserError("The user is currently controlling this browser. Wait for them to hand it back.")
        scr.busy = True
        return scr

    def confirm_auth_if_ready(scr: Screen, host: str, blocks: list[str]) -> bool:
        if scr.pending_auth_credentials and time.time() - scr.pending_auth_credentials_at > 600:
            scr.pending_auth_credentials = None
            scr.pending_auth_credentials_at = 0.0
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if not scr.pending_login_domain or host != scr.pending_login_domain or login_block in blocks or signup_block in blocks:
            return False
        try:
            comp.remember_login(host)
        except Exception:
            pass
        saved = True
        pending_creds = scr.pending_auth_credentials
        if pending_creds:
            if time.time() - scr.pending_auth_credentials_at <= 600:
                try:
                    secrets.set_secret(pending_creds["key"], pending_creds["value"])
                except Exception:
                    saved = False
            else:
                saved = False
            scr.pending_auth_credentials = None
            scr.pending_auth_credentials_at = 0.0
        scr.pending_login_domain = ""
        return saved

    def observe(ctx: ToolContext, scr: Screen, state: dict, headline: str) -> ToolResult:
        host = host_of(state.get("url", ""))
        blocks = br.call(scr.detect_block, timeout=20)
        lines = [headline, f"URL: {state.get('url')}"]
        if state.get("notice"):
            lines.append(f"Notice: {state['notice']}")
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if signup_block in blocks:
            lines.append("An account-creation form is present. Use login_fill with mode=sign_up for a new password; it asks the user through a secure chat card and never loads saved sign-in credentials for registration.")
        if login_block in blocks:
            lines.append("A login form is present. This is a supported step: use login_fill for an authorized sign-in; it will request credentials through the secure chat card if none are saved. Do not type secrets with browser_type.")
        human_blocks = [b for b in blocks if b not in (login_block, signup_block)]
        if human_blocks:
            lines.append("HUMAN STEP NEEDED: a site verification or access checkpoint is present (" + "; ".join(human_blocks) + "). Do not bypass it. Use ask_code for a code the user provides, or request_takeover for CAPTCHA, passkey, or a step the user must complete on the site.")
        pending = scr.pending_login_domain
        if pending and host == pending and not human_blocks:
            saved = confirm_auth_if_ready(scr, host, blocks)
            message = "The authentication form has cleared on the same site. Verify the account page and requested task result before reporting success."
            if not saved:
                message = "The authentication form cleared, but saved credentials could not be retained. Verify the account page and requested task result before reporting success."
            if not login_block in blocks and not signup_block in blocks:
                lines.append(message)
        images, data = [], f"Title: {state.get('title')}\n"
        if ctx.run.vision:
            _, path = br.call(scr.screenshot, timeout=30)
            images = [path]
        else:
            snap = br.call(scr.snapshot, 1500, timeout=30)
            data += _fmt_elements(snap["elements"][:60]) + "\n---\n" + snap["text"]
        return ToolResult("\n".join(lines), data=data, untrusted=f"web page {host}", images=images, url=state.get("url", ""))

    def b_goto(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.goto, a["url"], timeout=70)
        return observe(ctx, scr, st, f"Opened {a['url']}.")

    add("browser_goto", "Open a URL in this Bot's account-scoped browser tab. Returns a screenshot (or an element list if your model cannot see images).", {"url": s("URL")}, ["url"],
        b_goto, screen=True, label=lambda a: f"Open {short(a.get('url', ''), 70)}")

    def b_snapshot(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        snap = br.call(scr.snapshot, int(a.get("text_chars", 5000)), timeout=30)
        host = host_of(snap["url"])
        lines = [f"URL: {snap['url']}"]
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if signup_block in snap["blocks"]:
            lines.append("An account-creation form is present. Use login_fill with mode=sign_up for a new password; it asks the user through a secure chat card and never loads saved sign-in credentials for registration.")
        if login_block in snap["blocks"]:
            lines.append("A login form is present. Use login_fill for authorized sign-in; it collects credentials in a secure chat card. Never type a password with browser_type.")
        other_blocks = [block for block in snap["blocks"] if block not in (login_block, signup_block)]
        if other_blocks:
            lines.append("HUMAN STEP NEEDED: a verification or access checkpoint is present (" + "; ".join(other_blocks) + "). Do not bypass it; use ask_code for a one-time code or request_takeover when the user must complete the step.")
        if scr.pending_login_domain and host == scr.pending_login_domain and not other_blocks:
            saved = confirm_auth_if_ready(scr, host, snap["blocks"])
            if login_block not in snap["blocks"] and signup_block not in snap["blocks"]:
                message = "The authentication form has cleared on the same site. Verify the account page and requested task result before reporting success."
                if not saved:
                    message = "The authentication form cleared, but saved credentials could not be retained. Verify the account page and requested task result before reporting success."
                lines.append(message)
        head = "\n".join(lines) + "\n"
        body = f"Title: {snap['title']}\nInteractive elements in view (use the number with browser_click / browser_type):\n{_fmt_elements(snap['elements'])}\n---\nPage text:\n{snap['text']}"
        return ToolResult(head, data=body, untrusted=f"web page {host}", url=snap["url"])

    add("browser_snapshot", "List the numbered interactive elements in view plus the page text. Use element numbers with browser_click/browser_type. Take a new snapshot after the page changes.",
        {"text_chars": i("Max page text characters, default 5000")}, [], b_snapshot, screen=True, read_only=True, label=lambda a: "Read the page")

    def b_screenshot(ctx: ToolContext, a: dict) -> ToolResult:
        if not ctx.run.vision:
            return ToolResult("Your model cannot view images; use browser_snapshot instead.", is_error=True)
        scr = scr_of(ctx)
        _, path = br.call(scr.screenshot, bool(a.get("full_page")), timeout=40)
        st = br.call(scr.state, timeout=20)
        return ToolResult(f"Screenshot of {st['url']}", images=[path], url=st["url"])

    add("browser_screenshot", "Take a screenshot of your browser tab (1280x800 viewport; coordinates for browser_click x/y refer to this image).",
        {"full_page": b("Capture the full scrollable page")}, [], b_screenshot, screen=True, read_only=True, label=lambda a: "Take a screenshot")

    def b_click(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.click, element=a.get("element"), x=a.get("x"), y=a.get("y"), double=bool(a.get("double")), right=bool(a.get("right")), timeout=40)
        return observe(ctx, scr, st, "Clicked." + (" The page navigated." if st.get("navigated") else ""))

    def r_click(ctx: ToolContext, a: dict) -> Risk | None:
        scr = br.screen(ctx.bot["id"])
        info = br.call(scr.describe, element=a.get("element"), x=a.get("x"), y=a.get("y"), timeout=15)
        return classify_target(info, "Click")

    def classify_target(info: dict, verb: str) -> Risk | None:
        if not info.get("found"):
            return None
        text = f"{info.get('text', '')} {info.get('href', '')}".strip()
        host = host_of(info.get("pageUrl", ""))
        base = {"target": info.get("text"), "page": info.get("pageUrl"), "pattern": f"{host}|{(info.get('text') or '').lower()[:40]}"}
        if PURCHASE_RE.search(text):
            return Risk("purchase", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (looks like a purchase/payment)", base, never_auto=True)
        if DELETE_RE.search(text):
            return Risk("delete", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (looks destructive)", base)
        interactive_submit = info.get("tag") in ("button", "input") or info.get("role") == "button"
        if interactive_submit and (info.get("type") == "submit" or (info.get("inForm") and info.get("tag") == "button" and not info.get("explicitType"))
                                   or SEND_RE.search(info.get("text", ""))):
            return Risk("submit", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (submits a form or sends something)", {**base, "form_action": info.get("formAction")})
        return None

    add("browser_click", "Click an element by number (from browser_snapshot) or by x,y pixel coordinates from a screenshot. Submitting forms, sending, purchases and deletes need approval.",
        {"element": i("Element number from browser_snapshot"), "x": i("Pixel x"), "y": i("Pixel y"), "double": b("Double click"), "right": b("Right click")}, [], b_click,
        risk=r_click, screen=True, label=lambda a: f"Click {('element ' + str(a['element'])) if a.get('element') else ('(' + str(a.get('x')) + ',' + str(a.get('y')) + ')')}")

    def b_type(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.type_text, a["text"], element=a.get("element"), clear=bool(a.get("clear", True)), submit=bool(a.get("submit")), timeout=40)
        return observe(ctx, scr, st, f"Typed {len(a['text'])} characters.")

    def r_type(ctx: ToolContext, a: dict) -> Risk | None:
        if not a.get("submit"):
            return None
        info = br.call(br.screen(ctx.bot["id"]).describe, element=a.get("element"), timeout=15)
        host = host_of(info.get("pageUrl", ""))
        if info.get("found") and info.get("inForm"):
            return Risk("submit", f"Type into a field and press Enter to submit a form on {host}", {"page": info.get("pageUrl"), "pattern": f"{host}|enter"})
        return None

    add("browser_type", "Type text into an element (by number) or the focused field. Never for passwords or payment details: use login_fill for logins and request_takeover for 2FA/CAPTCHA/payment.",
        {"text": s("Text"), "element": i("Element number"), "clear": b("Clear the field first (default true)"), "submit": b("Press Enter afterwards")}, ["text"], b_type,
        risk=r_type, screen=True, label=lambda a: f"Type \"{short(a.get('text', ''), 40)}\"")

    def b_select(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.select_option, int(a["element"]), a["value"], timeout=30)
        return observe(ctx, scr, st, f"Selected {a['value']}.")

    add("browser_select", "Choose an option in a <select> dropdown by visible label or value.", {"element": i("Element number"), "value": s("Option label or value")}, ["element", "value"],
        b_select, screen=True, label=lambda a: f"Select {a.get('value')}")

    def b_press(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.press, a["key"], timeout=30)
        return observe(ctx, scr, st, f"Pressed {a['key']}.")

    def r_press(ctx: ToolContext, a: dict) -> Risk | None:
        if a.get("key", "").lower() not in ("enter", "numpadenter", "return"):
            return None
        info = br.call(br.screen(ctx.bot["id"]).describe, timeout=15)
        host = host_of(info.get("pageUrl", ""))
        if info.get("found") and info.get("inForm") and info.get("tag") in ("input", "select", "textarea"):
            return Risk("submit", f"Press Enter in a form field on {host} (submits the form)", {"page": info.get("pageUrl"), "pattern": f"{host}|enter"})
        return None

    add("browser_press", "Press a key or combo (Enter, Tab, Escape, ArrowDown, Control+A, PageDown ...).", {"key": s("Key name")}, ["key"], b_press, risk=r_press, screen=True,
        label=lambda a: f"Press {a.get('key')}")

    def b_scroll(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.scroll, a.get("direction", "down"), int(a.get("amount", 600)), timeout=20)
        return observe(ctx, scr, st, f"Scrolled {a.get('direction', 'down')}.")

    add("browser_scroll", "Scroll the page.", {"direction": s("up | down | left | right"), "amount": i("Pixels, default 600")}, [], b_scroll, screen=True, label=lambda a: f"Scroll {a.get('direction', 'down')}")

    def b_back(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        return observe(ctx, scr, br.call(scr.back, timeout=40), "Went back.")

    add("browser_back", "Go back one page.", {}, [], b_back, screen=True, label=lambda a: "Go back")

    def b_text(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        r = br.call(scr.read_text, a.get("selector"), int(a.get("max_chars", 15000)), timeout=30)
        return ToolResult(f"Text of {r['url']}{' (truncated)' if r['truncated'] else ''}:", data=r["text"], untrusted=f"web page {host_of(r['url'])}", url=r["url"])

    add("browser_read_text", "Read the text of the page or of a CSS selector.", {"selector": s("Optional CSS selector"), "max_chars": i("Default 15000")}, [], b_text, screen=True,
        read_only=True, label=lambda a: "Read page text")

    def b_wait(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.wait_for, a.get("text"), float(a.get("seconds", 2)), timeout=45)
        headline = "The requested text appeared." if st.get("wait_matched") else ("Timed out waiting for: " + short(a.get("text", ""), 120))
        return observe(ctx, scr, st, headline)

    add("browser_wait", "Wait for some seconds or until text appears on the page.", {"seconds": i("Seconds (max 30)"), "text": s("Text to wait for")}, [], b_wait, screen=True,
        label=lambda a: "Wait")

    return T
