"""OxaPay plugin: crypto invoices across 100+ assets, payout to own wallet.

API: POST https://api.oxapay.com/v1/payments/invoice
Headers: Authorization: Bearer <api_key>
Body: {amount, currency, order_id, description, callback_url, return_url}
Response data: {track_id, payment_url, ...}
Status: GET https://api.oxapay.com/v1/payments/{track_id}
No monthly fee / no prepaid balance: % fee per completed payment.
"""
from __future__ import annotations

API = "https://api.oxapay.com/v1"


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("OxaPay is not configured: paste the API key in Plugins (free signup at oxapay.com).")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


def invoice_create(ctx, args, api):
    try:
        amount = float(args.get("amount"))
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    body = {
        "amount": amount,
        "currency": str(args.get("currency") or "usd")[:10].lower(),
        "order_id": str(args.get("order_id") or "")[:100],
        "description": str(args.get("description") or "")[:500],
        "fee_paid_by_payer": 1 if args.get("fee_paid_by_payer") else 0,
    }
    if args.get("callback_url"):
        body["callback_url"] = str(args["callback_url"])[:500]
    if args.get("return_url"):
        body["return_url"] = str(args["return_url"])[:500]
    data = api.http(ctx, "POST", f"{API}/payments/invoice", headers=_auth(api), json_body=body)
    d = (data or {}).get("data") or data or {}
    return {"track_id": d.get("track_id"), "payment_url": d.get("payment_url"),
            "amount": d.get("amount"), "currency": d.get("currency"), "fee_paid_by_payer": body["fee_paid_by_payer"]}


def invoice_get(ctx, args, api):
    track = str(args.get("track_id") or args.get("invoice_id") or "").strip()
    if not track:
        raise RuntimeError("track_id is required (from invoice_create).")
    data = api.http(ctx, "GET", f"{API}/payments/{track}", headers=_auth(api))
    d = (data or {}).get("data") or data or {}
    return {"track_id": d.get("track_id") or track, "status": d.get("status"),
            "amount": d.get("amount"), "currency": d.get("currency"), "fee_paid_by_payer": d.get("fee_paid_by_payer")}


def register(api):
    return [
        {"name": "invoice_create", "description": "Create an OxaPay crypto invoice (100+ coins; customer picks). Returns payment_url + track_id. No prepaid balance needed.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "order_id": {"type": "string"}, "description": {"type": "string"}, "callback_url": {"type": "string"}, "return_url": {"type": "string"}, "fee_paid_by_payer": {"type": "boolean"}}, "required": ["amount"]},
         "handler": lambda ctx, a: invoice_create(ctx, a, api), "risk": "write"},
        {"name": "invoice_get", "description": "Check an OxaPay invoice status by track_id.",
         "input_schema": {"type": "object", "properties": {"track_id": {"type": "string"}}, "required": ["track_id"]},
         "handler": lambda ctx, a: invoice_get(ctx, a, api)},
    ]
