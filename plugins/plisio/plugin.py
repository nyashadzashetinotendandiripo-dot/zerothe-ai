"""Plisio plugin: crypto invoices across 100+ assets, payout to own wallet.

API (api.plisio.net/api/v1):
  POST /invoices/new    header X-API-KEY; body source_currency, source_amount,
                        order_name, order_number, cancel_url, callback_url
                        -> data.{txn_id, invoice_url, wallet_hash, psys_cid}
  GET  /invoices/{txn_id} -> status (new/completed/expired/...)
No monthly fee and no prepaid balance: Plisio takes its % per completed
invoice and settles the rest to the merchant wallet configured in Plisio.
"""
from __future__ import annotations

API = "https://api.plisio.net/api/v1"


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("Plisio is not configured: paste the API key in Plugins (free signup at plisio.net).")
    return {"X-API-KEY": key, "Accept": "application/json"}


def invoice_create(ctx, args, api):
    try:
        amount = float(args.get("amount"))
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    body = {
        "source_currency": str(args.get("currency") or args.get("source_currency") or "USD")[:10].upper(),
        "source_amount": amount,
        "order_name": str(args.get("name") or args.get("order_name") or "Payment")[:200],
        "order_number": str(args.get("order_id") or args.get("order_number") or "")[:100],
    }
    if args.get("cancel_url"):
        body["cancel_url"] = str(args["cancel_url"])[:500]
    if args.get("callback_url"):
        body["callback_url"] = str(args["callback_url"])[:500]
    if args.get("psys_cid"):
        body["psys_cid"] = str(args["psys_cid"])[:30]
    data = api.http(ctx, "POST", f"{API}/invoices/new", headers=_auth(api), json_body=body)
    d = (data or {}).get("data") or {}
    return {"txn_id": d.get("txn_id"), "invoice_url": d.get("invoice_url"),
            "wallet_hash": d.get("wallet_hash"), "psys_cid": d.get("psys_cid"),
            "source_amount": d.get("source_amount"), "source_currency": d.get("source_currency")}


def invoice_get(ctx, args, api):
    txn = str(args.get("txn_id") or args.get("invoice_id") or "").strip()
    if not txn:
        raise RuntimeError("txn_id is required (from invoice_create).")
    data = api.http(ctx, "GET", f"{API}/invoices/{txn}", headers=_auth(api))
    d = (data or {}).get("data") or {}
    return {"txn_id": d.get("txn_id") or txn, "status": d.get("status"),
            "amount": d.get("amount"), "currency": d.get("currency"),
            "psys_cid": d.get("psys_cid"), "confirmations": d.get("confirmations")}


def balance_get(ctx, args, api):
    data = api.http(ctx, "GET", f"{API}/balance", headers=_auth(api))
    return {"balances": (data or {}).get("data") or data}


def register(api):
    return [
        {"name": "invoice_create", "description": "Create a Plisio crypto invoice (100+ coins; customer picks). Returns invoice_url + txn_id. No prepaid balance needed.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "name": {"type": "string"}, "order_id": {"type": "string"}, "psys_cid": {"type": "string", "description": "Force a coin, e.g. BTC, LTC, USDT:BSC"}}, "required": ["amount"]},
         "handler": lambda ctx, a: invoice_create(ctx, a, api), "risk": "write"},
        {"name": "invoice_get", "description": "Check a Plisio invoice status by txn_id.",
         "input_schema": {"type": "object", "properties": {"txn_id": {"type": "string"}}, "required": ["txn_id"]},
         "handler": lambda ctx, a: invoice_get(ctx, a, api)},
        {"name": "balance_get", "description": "Plisio merchant balances by currency.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: balance_get(ctx, a, api)},
    ]
