"""Linkwa (Zimbabwe) Developer API plugin.

Base URLs: production https://linkwa.co.zw/api/v1/third-party
           sandbox     https://sandbox.linkwa.co.zw/api/v1/third-party
Auth: Bearer sk_live_... / sk_sandbox_...
Docs: https://linkwa.co.zw/developer-apps/docs
Payment methods at checkout: EcoCash, OneMoney, InnBucks, Omari, SmileCash,
Visa, Mastercard. Settlement is real-time to mobile wallets/banks.
NOTE the strict anti-polling policy on /balance + /statement (5/min): this
plugin never loops those endpoints; use webhooks for payment events.
"""
from __future__ import annotations


def _base(api) -> str:
    configured = (api.config("base_url") or "").strip().rstrip("/")
    if configured:
        return configured
    key = (api.config("api_key") or "").strip()
    if key.startswith("sk_sandbox_"):
        return "https://sandbox.linkwa.co.zw/api/v1/third-party"
    return "https://linkwa.co.zw/api/v1/third-party"


def _auth(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("Linkwa is not configured: paste the API key in Plugins (sandbox key works for free testing).")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}


def _amount(value) -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount <= 0:
        raise RuntimeError("amount must be greater than zero.")
    return amount


def payment_link_create(ctx, args, api):
    body = {
        "amount": _amount(args.get("amount")),
        "currency_code": str(args.get("currency") or args.get("currency_code") or "USD")[:10].upper(),
        "payment_link_name": str(args.get("name") or args.get("payment_link_name") or "Payment")[:200],
        "description": str(args.get("description") or "")[:500],
    }
    if args.get("return_url"):
        body["return_url"] = str(args["return_url"])[:500]
    if args.get("image_url"):
        body["image_url"] = str(args["image_url"])[:500]
    if isinstance(args.get("disallowed_payment_gateways"), list):
        body["disallowed_payment_gateways"] = [str(x)[:40] for x in args["disallowed_payment_gateways"][:10]]
    phone = str(args.get("phone_number") or "")
    email = str(args.get("email") or "")
    full_name = str(args.get("full_name") or "")
    if phone or email or full_name:
        body["autofill_contact_details"] = {"full_name": full_name, "email": email, "phone_number": phone}
    data = api.http(ctx, "POST", f"{_base(api)}/payment-links", headers=_auth(api), json_body=body)
    product = (data or {}).get("product") or {}
    return {"checkout_url": product.get("checkout_url"), "external_payment_link_id": product.get("external_payment_link_id"),
            "amount": product.get("amount"), "currency": product.get("currency_code")}


def payment_status(ctx, args, api):
    short_url = str(args.get("short_url") or "").strip()
    ref = str(args.get("payment_reference") or "").strip()
    if not short_url or not ref:
        raise RuntimeError("short_url and payment_reference are required (from the return URL after checkout).")
    data = api.http(ctx, "GET", f"{_base(api)}/payment-links/{short_url}/payments/{ref}/status", headers=_auth(api))
    d = data or {}
    return {"payment_reference": d.get("payment_reference"), "status": d.get("status"),
            "amount": d.get("amount"), "currency": d.get("currency_code"), "payment_date_time": d.get("payment_date_time")}


def balance_get(ctx, args, api):
    data = api.http(ctx, "GET", f"{_base(api)}/balance", headers=_auth(api))
    return {"balances": (data or {}).get("balances") or []}


def statement_get(ctx, args, api):
    currency = str(args.get("currency") or "USD")[:10].upper()
    per_page = max(1, min(100, int(args.get("per_page") or 25)))
    data = api.http(ctx, "GET", f"{_base(api)}/statement?currency_code={currency}&per_page={per_page}", headers=_auth(api))
    rows = (data or {}).get("data") or []
    return {"statement": [{"id": r.get("id"), "type": r.get("type"), "amount": r.get("amount"),
                            "currency": r.get("currency"), "description": r.get("description"),
                            "payment_method": r.get("payment_method"), "created_date": r.get("created_date")} for r in rows],
            "total": ((data or {}).get("meta") or {}).get("total")}


def payout_instruct(ctx, args, api):
    body = {
        "external_user_id": str(args.get("external_user_id") or "").strip(),
        "external_wallet_id": str(args.get("external_wallet_id") or "").strip(),
        "amount": _amount(args.get("amount")),
        "currency_code": str(args.get("currency") or args.get("currency_code") or "USD")[:10].upper(),
    }
    if not body["external_user_id"] or not body["external_wallet_id"]:
        raise RuntimeError("external_user_id and external_wallet_id are required (link the user + wallet first).")
    data = api.http(ctx, "POST", f"{_base(api)}/payouts", headers=_auth(api), json_body=body)
    payout = (data or {}).get("payout") or {}
    return {"payout_id": payout.get("payout_id"), "amount": payout.get("amount"),
            "currency": payout.get("currency"), "balance_after": (data or {}).get("balance_after")}


def user_link(ctx, args, api):
    phone = str(args.get("phone_number") or "").strip()
    if not phone:
        raise RuntimeError("phone_number is required (e.g. 263771234567).")
    body = {"first_name": str(args.get("first_name") or "")[:100], "last_name": str(args.get("last_name") or "")[:100],
            "phone_number": phone, "email": str(args.get("email") or "")[:200]}
    data = api.http(ctx, "POST", f"{_base(api)}/users", headers=_auth(api), json_body=body)
    user = (data or {}).get("user") or {}
    return {"external_user_id": user.get("external_user_id"), "phone_number": user.get("phone_number")}


def register(api):
    return [
        {"name": "payment_link_create", "description": "Create a Linkwa payment link (EcoCash/OneMoney/InnBucks/Omari/SmileCash/Visa/Mastercard checkout). Returns checkout_url.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"}, "return_url": {"type": "string"}, "phone_number": {"type": "string"}, "email": {"type": "string"}, "full_name": {"type": "string"}}, "required": ["amount", "name"]},
         "handler": lambda ctx, a: payment_link_create(ctx, a, api), "risk": "write"},
        {"name": "payment_status", "description": "Check a Linkwa payment status from its short_url + payment_reference (from the return URL).",
         "input_schema": {"type": "object", "properties": {"short_url": {"type": "string"}, "payment_reference": {"type": "string"}}, "required": ["short_url", "payment_reference"]},
         "handler": lambda ctx, a: payment_status(ctx, a, api)},
        {"name": "balance_get", "description": "Linkwa app balances by currency (rate-limited by Linkwa; prefer webhooks for events).",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: balance_get(ctx, a, api)},
        {"name": "statement_get", "description": "Recent Linkwa ledger statement entries for a currency.",
         "input_schema": {"type": "object", "properties": {"currency": {"type": "string"}, "per_page": {"type": "integer"}}},
         "handler": lambda ctx, a: statement_get(ctx, a, api)},
        {"name": "user_link", "description": "Link/create a Linkwa user by phone number; returns external_user_id for wallets/payouts.",
         "input_schema": {"type": "object", "properties": {"phone_number": {"type": "string"}, "first_name": {"type": "string"}, "last_name": {"type": "string"}, "email": {"type": "string"}}, "required": ["phone_number"]},
         "handler": lambda ctx, a: user_link(ctx, a, api), "risk": "write"},
        {"name": "payout_instruct", "description": "Instruct a Linkwa payout to a user's registered wallet. Approval-gated.",
         "input_schema": {"type": "object", "properties": {"external_user_id": {"type": "string"}, "external_wallet_id": {"type": "string"}, "amount": {"type": "number"}, "currency": {"type": "string"}}, "required": ["external_user_id", "external_wallet_id", "amount"]},
         "handler": lambda ctx, a: payout_instruct(ctx, a, api), "risk": "purchase"},
    ]
