"""NOWPayments plugin: crypto invoices + status.

Account/API key are free; a small % fee is taken per completed payment.
Sandbox keys (sandbox.nowpayments.io) are free for testing.
"""
from __future__ import annotations

API = "https://api.nowpayments.io/v1"


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("NOWPayments is not configured: paste the API key in Plugins.")
    return {"x-api-key": key, "Accept": "application/json"}


def invoice_create(ctx, args, api):
    try:
        amount = float(args.get("amount"))
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    body = {
        "price_amount": amount,
        "price_currency": str(args.get("currency") or "usd").lower()[:10],
        "order_id": str(args.get("order_id") or "")[:100],
        "order_description": str(args.get("description") or "")[:500],
    }
    if args.get("ipn_callback_url"):
        body["ipn_callback_url"] = str(args["ipn_callback_url"])[:500]
    data = api.http(ctx, "POST", f"{API}/invoice", headers=_auth(api), json_body=body)
    return {"id": (data or {}).get("id"), "invoice_url": (data or {}).get("invoice_url"),
            "status": (data or {}).get("payment_status")}


def invoice_get(ctx, args, api):
    iid = str(args.get("invoice_id") or "").strip()
    if not iid:
        raise RuntimeError("invoice_id is required.")
    data = api.http(ctx, "GET", f"{API}/invoice/{iid}", headers=_auth(api))
    return {"id": (data or {}).get("id"), "payment_status": (data or {}).get("payment_status"),
            "actually_paid": (data or {}).get("actually_paid"), "pay_currency": (data or {}).get("pay_currency")}


def currencies(ctx, args, api):
    data = api.http(ctx, "GET", f"{API}/currencies", headers=_auth(api))
    return {"currencies": (data or {}).get("selected_currencies") or (data or {}).get("currencies") or []}


def register(api):
    return [
        {"name": "invoice_create", "description": "Create a NOWPayments crypto invoice (payment page link) for an amount in a fiat currency.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "order_id": {"type": "string"}, "description": {"type": "string"}}, "required": ["amount"]},
         "handler": lambda ctx, a: invoice_create(ctx, a, api), "risk": "write"},
        {"name": "invoice_get", "description": "Check a NOWPayments invoice payment status by invoice id.",
         "input_schema": {"type": "object", "properties": {"invoice_id": {"type": "string"}}, "required": ["invoice_id"]},
         "handler": lambda ctx, a: invoice_get(ctx, a, api)},
        {"name": "currencies", "description": "List supported cryptocurrencies.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: currencies(ctx, a, api)},
    ]
