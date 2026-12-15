"""SGX Africa (SGX Pay) plugin: stablecoin payments + payouts.

Confirmed API (sgxafrica.com/docs, 2026):
  POST /v1/payments  {asset, amount, reference, customer:{email}} -> deposit address + exact amount
  POST /v1/payouts   -> send from SGX balance (~2 min)
Base URL: https://www.sgxafrica.com/v1 (sandbox keys use the sandbox host).
Auth: Authorization: Bearer <api key>. Confirmed payments arrive via signed
payment.confirmed webhooks; status can also be polled by payment id.
"""
from __future__ import annotations

API = "https://www.sgxafrica.com/v1"


def _base(api) -> str:
    return (api.config("base_url") or API).strip().rstrip("/")


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("SGX is not configured: paste the API key in Plugins (sandbox key first).")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


def _amount(value) -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    return amount


def payment_create(ctx, args, api):
    body = {
        "asset": str(args.get("asset") or "USDT").upper()[:10],
        "amount": _amount(args.get("amount")),
        "reference": str(args.get("reference") or args.get("order_id") or "")[:100],
        "customer": {"email": str(args.get("email") or args.get("customer_email") or "")[:200]},
    }
    if args.get("callback_url"):
        body["callback_url"] = str(args["callback_url"])[:500]
    data = api.http(ctx, "POST", f"{_base(api)}/payments", headers=_auth(api), json_body=body)
    d = data or {}
    return {"id": d.get("id") or d.get("payment_id") or d.get("reference"),
            "address": d.get("depositAddress") or d.get("address") or d.get("deposit_address"),
            "amount": d.get("amountRequested") or d.get("amount"),
            "amount_payable": d.get("amountPayable"), "asset": d.get("asset") or body["asset"],
            "chain": d.get("chain"), "expires_at": d.get("expiresAt"),
            "environment": d.get("environment"), "status": d.get("status"), "reference": body["reference"]}


def payment_get(ctx, args, api):
    pid = str(args.get("payment_id") or args.get("id") or "").strip()
    if not pid:
        raise RuntimeError("payment_id is required.")
    data = api.http(ctx, "GET", f"{_base(api)}/payments/{pid}", headers=_auth(api))
    d = data or {}
    return {"id": d.get("id") or pid, "status": d.get("status") or d.get("payment_status"),
            "amount": d.get("amount"), "asset": d.get("asset")}


def payout_create(ctx, args, api):
    body = {
        "asset": str(args.get("asset") or "USDT").upper()[:10],
        "amount": _amount(args.get("amount")),
        "address": str(args.get("address") or args.get("destination_address") or "").strip(),
        "reference": str(args.get("reference") or "")[:100],
    }
    if not body["address"]:
        raise RuntimeError("address (destination wallet) is required for a payout.")
    data = api.http(ctx, "POST", f"{_base(api)}/payouts", headers=_auth(api), json_body=body)
    d = data or {}
    return {"id": d.get("id") or d.get("payout_id"), "status": d.get("status"),
            "tx_hash": d.get("tx_hash") or d.get("transaction_hash"), "fee": d.get("fee")}


def register(api):
    return [
        {"name": "payment_create", "description": "Create an SGX stablecoin payment intent (USDT/USDC deposit address + exact amount) to charge a customer.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "asset": {"type": "string"}, "reference": {"type": "string"}, "email": {"type": "string"}}, "required": ["amount"]},
         "handler": lambda ctx, a: payment_create(ctx, a, api), "risk": "write"},
        {"name": "payment_get", "description": "Check an SGX payment status by payment id.",
         "input_schema": {"type": "object", "properties": {"payment_id": {"type": "string"}}, "required": ["payment_id"]},
         "handler": lambda ctx, a: payment_get(ctx, a, api)},
        {"name": "payout_create", "description": "Send a payout from your SGX balance to a wallet address (checksummed/validated by SGX). Approval-gated.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "asset": {"type": "string"}, "address": {"type": "string"}, "reference": {"type": "string"}}, "required": ["amount", "address"]},
         "handler": lambda ctx, a: payout_create(ctx, a, api), "risk": "purchase"},
    ]
