"""CoinGate plugin: crypto orders (70+ coins) via API v2.

Auth: Authorization: Bearer <api_key> (sandbox keys work against
https://api-sandbox.coingate.com/api/v2). Create orders, check status.
Payouts settle per account settings (crypto wallet or bank after verification).
"""
from __future__ import annotations

LIVE = "https://api.coingate.com/v2"
SANDBOX = "https://api-sandbox.coingate.com/api/v2"


def _base(api) -> str:
    configured = (api.config("base_url") or "").strip().rstrip("/")
    if configured:
        return configured
    key = (api.config("api_key") or "").strip()
    if "sandbox" in key.lower():
        return SANDBOX
    return LIVE


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("CoinGate is not configured: paste the API key in Plugins (free signup at coingate.com).")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


def _amount(value) -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    return amount


def order_create(ctx, args, api):
    body = {
        "price_amount": _amount(args.get("amount")),
        "price_currency": str(args.get("currency") or args.get("price_currency") or "USD")[:10].upper(),
        "title": str(args.get("title") or args.get("description") or "Payment")[:200],
    }
    if args.get("description"):
        body["description"] = str(args["description"])[:2000]
    if args.get("receive_currency"):
        body["receive_currency"] = str(args["receive_currency"])[:20]
    if args.get("callback_url"):
        body["callback_url"] = str(args["callback_url"])[:500]
    if args.get("cancel_url"):
        body["cancel_url"] = str(args["cancel_url"])[:500]
    if args.get("success_url"):
        body["success_url"] = str(args["success_url"])[:500]
    data = api.http(ctx, "POST", f"{_base(api)}/orders", headers=_auth(api), json_body=body)
    d = data or {}
    return {"order_id": d.get("id"), "payment_url": d.get("payment_url"), "status": d.get("status"),
            "price_amount": d.get("price_amount"), "price_currency": d.get("price_currency"),
            "receive_currency": d.get("receive_currency")}


def order_get(ctx, args, api):
    oid = str(args.get("order_id") or args.get("id") or "").strip()
    if not oid:
        raise RuntimeError("order_id is required (from order_create).")
    data = api.http(ctx, "GET", f"{_base(api)}/orders/{oid}", headers=_auth(api))
    d = data or {}
    return {"order_id": d.get("id") or oid, "status": d.get("status"),
            "price_amount": d.get("price_amount"), "price_currency": d.get("price_currency"),
            "receive_currency": d.get("receive_currency"), "payment_url": d.get("payment_url")}


def register(api):
    return [
        {"name": "order_create", "description": "Create a CoinGate crypto order (70+ coins; customer picks). Returns payment_url + order id.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "title": {"type": "string"}, "description": {"type": "string"}, "receive_currency": {"type": "string"}, "callback_url": {"type": "string"}, "success_url": {"type": "string"}, "cancel_url": {"type": "string"}}, "required": ["amount"]},
         "handler": lambda ctx, a: order_create(ctx, a, api), "risk": "write"},
        {"name": "order_get", "description": "Check a CoinGate order payment status by order id.",
         "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
         "handler": lambda ctx, a: order_get(ctx, a, api)},
    ]
