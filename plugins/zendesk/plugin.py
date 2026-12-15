"""Zendesk plugin: ticket search/read/update with API-token auth."""
from __future__ import annotations

import base64


def _base(api) -> str:
    sub = (api.config("subdomain") or "").strip().lower()
    if not sub:
        raise RuntimeError("Zendesk subdomain missing. Paste it in Plugins.")
    return f"https://{sub}.zendesk.com/api/v2"


def _headers(api) -> dict:
    email = (api.config("email") or "").strip()
    token = (api.config("api_token") or "").strip()
    if not email or not token:
        raise RuntimeError("Zendesk email + API token required in Plugins.")
    basic = base64.b64encode(f"{email}/token:{token}".encode()).decode()
    return {"Authorization": f"Basic {basic}", "Accept": "application/json"}


def tickets_search(ctx, args, api):
    query = str(args.get("query") or "type:ticket order_by:created_at sort:desc")[:300]
    data = api.http(ctx, "GET", f"{_base(api)}/search.json",
                    headers=_headers(api), params={"query": query, "page[size]": min(50, int(args.get("limit") or 20))})
    return {"tickets": [{"id": t.get("id"), "subject": t.get("subject"), "status": t.get("status"),
                          "priority": t.get("priority"), "requester_id": t.get("requester_id"),
                          "created_at": t.get("created_at")} for t in (data or {}).get("results") or []]}


def ticket_get(ctx, args, api):
    tid = str(args.get("ticket_id") or "").strip()
    if not tid:
        raise RuntimeError("ticket_id is required.")
    data = api.http(ctx, "GET", f"{_base(api)}/tickets/{tid}", headers=_headers(api))
    t = (data or {}).get("ticket") or {}
    comments = api.http(ctx, "GET", f"{_base(api)}/tickets/{tid}/comments", headers=_headers(api))
    return {"ticket": {"id": t.get("id"), "subject": t.get("subject"), "status": t.get("status"),
                        "description": str(t.get("description") or "")[:4000]},
            "comments": [{"author_id": c.get("author_id"), "public": c.get("public"), "body": str(c.get("body") or "")[:2000]}
                          for c in (comments or {}).get("comments") or []]}


def ticket_update(ctx, args, api):
    tid = str(args.get("ticket_id") or "").strip()
    if not tid:
        raise RuntimeError("ticket_id is required.")
    ticket: dict = {}
    if args.get("status"):
        ticket["status"] = str(args["status"])[:30]
    comment = str(args.get("comment") or "")
    if comment:
        ticket["comment"] = {"body": comment[:8000], "public": bool(args.get("comment_public"))}
    if not ticket:
        raise RuntimeError("Pass status and/or comment to update.")
    data = api.http(ctx, "PUT", f"{_base(api)}/tickets/{tid}", headers=_headers(api), json_body={"ticket": ticket})
    t = (data or {}).get("ticket") or {}
    return {"id": t.get("id") or tid, "status": t.get("status")}


def ticket_create(ctx, args, api):
    body = {"ticket": {
        "subject": str(args.get("subject") or "Support request")[:300],
        "comment": {"body": str(args.get("comment") or args.get("description") or "")[:8000], "public": bool(args.get("comment_public", True))},
        "priority": str(args.get("priority") or "normal")[:20],
    }}
    if args.get("requester_email"):
        body["ticket"]["requester"] = {"email": str(args["requester_email"])[:200]}
    data = api.http(ctx, "POST", f"{_base(api)}/tickets", headers=_headers(api), json_body=body)
    t = (data or {}).get("ticket") or {}
    return {"id": t.get("id"), "status": t.get("status")}


def register(api):
    return [
        {"name": "tickets_search", "description": "Search Zendesk tickets (Zendesk query syntax, e.g. 'type:ticket status<solved').",
         "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
         "handler": lambda ctx, a: tickets_search(ctx, a, api)},
        {"name": "ticket_get", "description": "Read one ticket with its comments.",
         "input_schema": {"type": "object", "properties": {"ticket_id": {"type": "string"}}, "required": ["ticket_id"]},
         "handler": lambda ctx, a: ticket_get(ctx, a, api)},
        {"name": "ticket_update", "description": "Update a ticket status and/or add a comment (public or internal). Approval-gated.",
         "input_schema": {"type": "object", "properties": {"ticket_id": {"type": "string"}, "status": {"type": "string"}, "comment": {"type": "string"}, "comment_public": {"type": "boolean"}}, "required": ["ticket_id"]},
         "handler": lambda ctx, a: ticket_update(ctx, a, api), "risk": "write"},
        {"name": "ticket_create", "description": "Create a Zendesk ticket. Approval-gated.",
         "input_schema": {"type": "object", "properties": {"subject": {"type": "string"}, "comment": {"type": "string"}, "priority": {"type": "string"}, "requester_email": {"type": "string"}}, "required": ["subject", "comment"]},
         "handler": lambda ctx, a: ticket_create(ctx, a, api), "risk": "write"},
    ]
