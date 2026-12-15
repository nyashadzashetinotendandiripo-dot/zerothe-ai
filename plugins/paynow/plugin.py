"""PayNow (Zimbabwe) plugin: EcoCash / OneMoney / card payments.

Uses PayNow's classic remote-method integration API:
  POST https://www.paynow.co.zw/interface/remotemethod
  params id, reference, amount, additionalinfo, returnurl, resulturl, authToken
  authToken = UPPERCASE(SHA512(id+reference+amount+additionalinfo+returnurl+resulturl+key))
Response is a query string containing pollurl + browserurl. Polling the
pollurl tells you Paid / Delivered / Awaiting Delivery / Created status.
Merchant account + Integration ID/Key come from paynow.co.zw (no monthly
API fee; PayNow takes its transaction fee).
"""
from __future__ import annotations

import hashlib
import urllib.parse

INITIATE_URL = "https://www.paynow.co.zw/interface/remotemethod"


def _cfg(api):
    iid = (api.config("integration_id") or "").strip()
    key = (api.config("integration_key") or "").strip()
    if not iid or not key:
        raise RuntimeError("PayNow is not configured: paste Integration ID and Integration Key in Plugins.")
    return iid, key


def _hash(values, key: str) -> str:
    return hashlib.sha512(("".join(str(v) for v in values) + key).encode()).hexdigest().upper()


def _parse_query(body: str) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(body).items()}


def payment_initiate(ctx, args, api):
    iid, key = _cfg(api)
    try:
        amount_f = float(args.get("amount"))
    except (TypeError, ValueError):
        raise RuntimeError("amount must be a number.")
    if amount_f <= 0:
        raise RuntimeError("amount must be greater than zero.")
    amount = f"{amount_f:.2f}"
    reference = str(args.get("reference") or args.get("order_id") or "")[:100] or "ZTORDER"
    info = str(args.get("description") or "")[:150]
    result_url = str(api.config("result_url") or args.get("result_url") or "").strip()
    return_url = str(api.config("return_url") or args.get("return_url") or "").strip()
    if not result_url or not return_url:
        raise RuntimeError("PayNow needs Return URL and Result URL (set them in this plugin's fields or pass them in).")
    token = _hash([iid, reference, amount, info, return_url, result_url], key)
    form = urllib.parse.urlencode({
        "id": iid, "reference": reference, "amount": amount, "additionalinfo": info,
        "returnurl": return_url, "resulturl": result_url, "authToken": token,
    }).encode()
    import httpx
    resp = httpx.post(INITIATE_URL, data=form, timeout=30,
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    parsed = _parse_query(resp.text)
    if parsed.get("status", "").lower() != "ok" and "pollurl" not in parsed:
        raise RuntimeError(f"PayNow declined: {parsed.get('error') or parsed.get('status') or resp.text[:200]}")
    return {"reference": reference, "amount": amount, "browser_url": parsed.get("browserurl", ""),
            "poll_url": parsed.get("pollurl", ""), "status": parsed.get("status", "")}


def payment_poll(ctx, args, api):
    poll_url = str(args.get("poll_url") or "").strip()
    if not poll_url.startswith("https://www.paynow.co.zw/"):
        raise RuntimeError("Pass the poll_url returned by payment_initiate.")
    import httpx
    resp = httpx.post(poll_url, data=b"", timeout=30)
    parsed = _parse_query(resp.text)
    return {"status": parsed.get("status", ""), "reference": parsed.get("reference", ""),
            "amount": parsed.get("amount", ""), "paynow_reference": parsed.get("paynowreference", "")}


def register(api):
    return [
        {"name": "payment_initiate", "description": "Create a PayNow payment (EcoCash/OneMoney/card page) for an amount. Returns browser_url to send the payer and poll_url to check status.",
         "input_schema": {"type": "object", "properties": {"amount": {"type": "number"}, "reference": {"type": "string"}, "description": {"type": "string"}}, "required": ["amount"]},
         "handler": lambda ctx, a: payment_initiate(ctx, a, api), "risk": "write"},
        {"name": "payment_poll", "description": "Check a PayNow payment by its poll_url (Paid / Delivered / Awaiting Delivery / Created).",
         "input_schema": {"type": "object", "properties": {"poll_url": {"type": "string"}}, "required": ["poll_url"]},
         "handler": lambda ctx, a: payment_poll(ctx, a, api)},
    ]
