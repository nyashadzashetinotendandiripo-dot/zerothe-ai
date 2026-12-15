"""Metabase plugin (open-source BI): dashboards/questions, read-only.

Auth: X-API-Key header (Metabase API keys) or username/password session.
Base URL + credentials come from plugin config. No writes are exposed.
"""
from __future__ import annotations


def _base(api) -> str:
    url = (api.config("base_url") or "").strip().rstrip("/")
    if not url:
        raise RuntimeError("Metabase URL missing. Paste it in Plugins (e.g. https://metabase.example.com).")
    return url


def _headers(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if key:
        return {"X-API-Key": key, "Accept": "application/json"}
    username = (api.config("username") or "").strip()
    password = (api.config("password") or "").strip()
    if username and password:
        import httpx
        resp = httpx.post(f"{_base(api)}/api/session", json={"username": username, "password": password}, timeout=30)
        if resp.status_code != 200:
            raise RuntimeError("Metabase sign-in failed. Check the service account email/password.")
        token = (resp.json() or {}).get("id") or ""
        return {"X-Metabase-Session": token, "Accept": "application/json"}
    raise RuntimeError("Metabase credentials missing: paste an API key (or username+password) in Plugins.")


def dashboards_list(ctx, args, api):
    data = api.http(ctx, "GET", f"{_base(api)}/api/dashboard", headers=_headers(api),
                    params={"archived": "false"})
    items = data if isinstance(data, list) else (data or {}).get("data") or []
    return {"dashboards": [{"id": d.get("id"), "name": d.get("name")} for d in items if isinstance(d, dict)]}


def questions_list(ctx, args, api):
    data = api.http(ctx, "GET", f"{_base(api)}/api/card", headers=_headers(api),
                    params={"archived": "false"})
    items = data if isinstance(data, list) else (data or {}).get("data") or []
    name_filter = str(args.get("name") or "").lower()
    out = []
    for c in items:
        if not isinstance(c, dict):
            continue
        if name_filter and name_filter not in str(c.get("name") or "").lower():
            continue
        out.append({"id": c.get("id"), "name": c.get("name"), "database_id": c.get("database_id")})
    return {"questions": out[:50]}


def question_run(ctx, args, api):
    cid = str(args.get("card_id") or args.get("question_id") or "").strip()
    if not cid:
        raise RuntimeError("card_id is required (see questions_list).")
    body = {}
    params = args.get("parameters")
    if isinstance(params, dict) and params:
        body["parameters"] = [{"target": ["variable", ["template-tag", k]], "value": v} for k, v in list(params.items())[:10]]
    data = api.http(ctx, "POST", f"{_base(api)}/api/card/{cid}/query", headers=_headers(api), json_body=body)
    result = (data or {}).get("data") or {}
    rows = result.get("rows") or []
    cols = [c.get("display_name") or c.get("name") for c in ((result.get("cols") or [])[:8])]
    return {"card_id": cid, "columns": cols, "rows": rows[:100], "row_count": len(rows) if isinstance(rows, list) else 0,
            "status": (data or {}).get("status")}


def register(api):
    return [
        {"name": "dashboards_list", "description": "List Metabase dashboards (id + name). Read-only.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: dashboards_list(ctx, a, api)},
        {"name": "questions_list", "description": "List saved Metabase questions/cards, optionally filtered by name.",
         "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}},
         "handler": lambda ctx, a: questions_list(ctx, a, api)},
        {"name": "question_run", "description": "Run a saved Metabase question and return its rows (capped). Read-only.",
         "input_schema": {"type": "object", "properties": {"card_id": {"type": "string"}, "parameters": {"type": "object", "description": "Template parameters by tag name"}}, "required": ["card_id"]},
         "handler": lambda ctx, a: question_run(ctx, a, api)},
    ]
