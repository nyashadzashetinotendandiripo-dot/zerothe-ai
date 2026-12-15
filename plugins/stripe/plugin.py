"""Stripe plugin: balance, charges, customers, payment intents, refunds.

Uses a restricted API key (Basic auth). Reads never mutate. Refunds are
approval-gated. An invalid/expired key raises an auth error the connector
lifecycle surfaces as sign-in required.
"""
from __future__ import annotations

import base64

API = "https://api.stripe.com/v1"


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("Stripe is not configured: paste a restricted API key in Plugins.")
    basic = base64.b64encode(f"{key}:".encode()).decode()
    return {"Authorization": f"Basic {basic}"}


def balance(ctx, args, api):
    return api.http(ctx, "GET", f"{API}/balance", headers=_auth(api))


def charges_list(ctx, args, api):
    limit = max(1, min(100, int(args.get("limit") or 10)))
    data = api.http(ctx, "GET", f"{API}/charges?limit={limit}", headers=_auth(api))
    return {"charges": [{"id": c.get("id"), "amount": c.get("amount"), "currency": c.get("currency"),
                         "status": c.get("status"), "paid": c.get("paid"), "description": c.get("description"),
                         "created": c.get("created")} for c in (data or {}).get("data") or []]}


def charge_get(ctx, args, api):
    cid = str(args.get("charge_id") or "").strip()
    if not cid.startswith("ch_"):
        raise RuntimeError("Pass a charge ID starting with ch_.")
    return api.http(ctx, "GET", f"{API}/charges/{cid}", headers=_auth(api))


def customers_list(ctx, args, api):
    limit = max(1, min(100, int(args.get("limit") or 10)))
    email = str(args.get("email") or "").strip()
    query = f"email='{email}'" if email else ""
    if query:
        data = api.http(ctx, "GET", f"{API}/customers/search?query={query}&limit={limit}", headers=_auth(api))
    else:
        data = api.http(ctx, "GET", f"{API}/customers?limit={limit}", headers=_auth(api))
    return {"customers": [{"id": c.get("id"), "email": c.get("email"), "name": c.get("name"),
                           "created": c.get("created")} for c in (data or {}).get("data") or []]}


def payment_intents_list(ctx, args, api):
    limit = max(1, min(100, int(args.get("limit") or 10)))
    data = api.http(ctx, "GET", f"{API}/payment_intents?limit={limit}", headers=_auth(api))
    return {"payment_intents": [{"id": p.get("id"), "amount": p.get("amount"), "currency": p.get("currency"),
                                 "status": p.get("status")} for p in (data or {}).get("data") or []]}


def refund_create(ctx, args, api):
    cid = str(args.get("charge_id") or "").strip()
    if not cid.startswith("ch_"):
        raise RuntimeError("Pass the charge ID (ch_...) to refund.")
    body = {"charge": cid}
    if args.get("amount"):
        body["amount"] = int(args["amount"])
    if args.get("reason"):
        body["reason"] = str(args["reason"])[:200]
    return api.http(ctx, "POST", f"{API}/refunds", headers=_auth(api), json_body=body)


def payouts_list(ctx, args, api):
    limit = max(1, min(100, int(args.get("limit") or 10)))
    data = api.http(ctx, "GET", f"{API}/payouts?limit={limit}", headers=_auth(api))
    return {"payouts": [{"id": p.get("id"), "amount": p.get("amount"), "currency": p.get("currency"),
                         "status": p.get("status"), "arrival_date": p.get("arrival_date")} for p in (data or {}).get("data") or []]}


def register(api):
    return [
        {"name": "balance", "description": "Stripe account balance and pending payouts.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: balance(ctx, a, api)},
        {"name": "charges_list", "description": "Recent charges (id, amount, currency, status).",
         "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
         "handler": lambda ctx, a: charges_list(ctx, a, api)},
        {"name": "charge_get", "description": "One charge by ID.",
         "input_schema": {"type": "object", "properties": {"charge_id": {"type": "string"}}, "required": ["charge_id"]},
         "handler": lambda ctx, a: charge_get(ctx, a, api)},
        {"name": "customers_list", "description": "List/search Stripe customers (id, email, name).",
         "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}, "email": {"type": "string"}}},
         "handler": lambda ctx, a: customers_list(ctx, a, api)},
        {"name": "payment_intents_list", "description": "Recent payment intents and statuses.",
         "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
         "handler": lambda ctx, a: payment_intents_list(ctx, a, api)},
        {"name": "payouts_list", "description": "Recent payouts to the bank account.",
         "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
         "handler": lambda ctx, a: payouts_list(ctx, a, api)},
        {"name": "refund_create", "description": "Create a refund for a charge. Asks approval first; use only when the user confirmed the refund.",
         "input_schema": {"type": "object", "properties": {"charge_id": {"type": "string"}, "amount": {"type": "integer"}, "reason": {"type": "string"}}, "required": ["charge_id"]},
         "handler": lambda ctx, a: refund_create(ctx, a, api), "risk": "write"},
    ]
