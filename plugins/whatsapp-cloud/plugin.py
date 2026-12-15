"""WhatsApp Cloud API plugin (official Meta WhatsApp Business Platform).

Send text messages from the registered business number. Business-initiated
conversations are billed per conversation by Meta; replies inside a 24h
customer session follow Meta's pricing rules. Sends are approval-gated.
"""
from __future__ import annotations

import re

API = "https://graph.facebook.com/v21.0"


def _cfg(api):
    pid = (api.config("phone_number_id") or "").strip()
    token = (api.config("access_token") or "").strip()
    if not pid or not token:
        raise RuntimeError("WhatsApp Cloud is not configured: paste Phone Number ID + access token in Plugins.")
    return pid, token


def _wa_id(raw: str) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if digits.startswith("0") and len(digits) == 10:
        digits = "263" + digits[1:]  # Zimbabwe local -> international
    if len(digits) < 9:
        raise RuntimeError("Pass a full phone number like 263771234567.")
    return digits


def send_text(ctx, args, api):
    pid, token = _cfg(api)
    to = _wa_id(str(args.get("to") or args.get("phone") or ""))
    text = str(args.get("text") or args.get("message") or "").strip()
    if not text:
        raise RuntimeError("Empty message.")
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            "type": "text", "text": {"body": text[:4000], "preview_url": bool(args.get("preview_url"))}}
    data = api.http(ctx, "POST", f"{API}/{pid}/messages", headers={"Authorization": f"Bearer {token}"}, json_body=body)
    msgs = (data or {}).get("messages") or []
    return {"message_id": (msgs[0] or {}).get("id"), "to": to, "status": (msgs[0] or {}).get("message_status")}


def register(api):
    return [
        {"name": "send_text", "description": "Send a WhatsApp text message from the business number to a phone (263... international format). Requires approval.",
         "input_schema": {"type": "object", "properties": {"to": {"type": "string"}, "text": {"type": "string"}}, "required": ["to", "text"]},
         "handler": lambda ctx, a: send_text(ctx, a, api), "risk": "send"},
    ]
