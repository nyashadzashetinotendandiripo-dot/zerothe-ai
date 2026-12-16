"""Intelligent-UI block protocol: the model answers with interactive widgets, not just text.

A Bot composes a reply from markdown plus fenced ````ui` JSON blocks::

    Some text here.

    ```ui
    {"type": "buttons", "items": [{"label": "Summarise it", "reply": "Summarise the inbox now"}]}
    ```

The clients render each block as a native widget (buttons, forms, tables,
charts, progress steps, stat cards, calculator, comparison cards and safe mini-app previews).
Only registered types exist and block actions can only send a chat reply or open a link:
anything consequential still goes through tools and the normal approval cards.
This module is Qt-free so the parser stays unit-testable; rendering lives in
ui/blocks.py.
"""
from __future__ import annotations

import json
import re

BLOCK_TYPES = ("buttons", "form", "table", "chart", "steps", "stats", "calculator", "cards", "purchase", "shipment", "travel", "live", "map", "app")
MAX_BLOCKS = 4

_FENCE = re.compile(r"```ui[ \t]*\r?\n(.*?)```", re.DOTALL)


def split_message(text: str) -> list[tuple[str, object]]:
    """Split reply text into ("text", str) and ("ui", dict | None) segments.

    A fence whose JSON does not parse yields ("ui", None) so the renderer can
    show the raw fence instead of silently dropping it. At most MAX_BLOCKS ui
    segments are honoured; further fences stay plain text.
    """
    segs: list[tuple[str, object]] = []
    pos, count = 0, 0
    for m in _FENCE.finditer(text or ""):
        if m.start() > pos:
            segs.append(("text", text[pos:m.start()]))
        if count < MAX_BLOCKS:
            try:
                segs.append(("ui", json.loads(m.group(1))))
            except (json.JSONDecodeError, ValueError):
                segs.append(("ui", None))
            count += 1
            pos = m.end()
        else:
            pos = m.start()
            break
    if pos < len(text or ""):
        segs.append(("text", text[pos:]))
    return [(k, v) for k, v in segs if k == "ui" or (isinstance(v, str) and v.strip())]


def plain_text(text: str) -> str:
    """The reply as readable text (ui fences stripped, for copy and search)."""
    joined = "\n\n".join(v for k, v in split_message(text) if k == "text")
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


UI_PROMPT = """# Interactive replies (Intelligent UI)
When the user would be helped by more than prose, compose parts of your reply as interactive widgets using fenced ```ui JSON blocks. Available types (nothing else renders):

- buttons: {"type": "buttons", "items": [{"label": "...", "reply": "message text sent when tapped"}]} — up to 4 quick answers or next actions.
- form: {"type": "form", "title": "...", "fields": [{"key": "name", "label": "Your name", "kind": "text|long|choice|select|radio|toggle|checkbox|slider|date", "options": ["a","b"], "min": 0, "max": 100, "step": 1, "placeholder": "..."}], "submit": {"label": "Send", "message": "Details:\\nName: {name}"}} — {key} placeholders are filled from the answers and sent as one message.
- table: {"type": "table", "columns": ["A","B"], "rows": [["a1","b1"]], "caption": "..."} — comparisons, lists, prices. Max 8 columns, 30 rows.
- chart: {"type": "chart", "kind": "bar|line", "labels": ["Mon","Tue"], "series": [{"name": "...", "values": [1,2]}]} — trends and amounts. Max 12 labels, 3 series.
- steps: {"type": "steps", "items": [{"label": "...", "status": "done|running|pending|error"}]} — plans and progress.
- stats: {"type": "stats", "items": [{"value": "1.27M", "label": "Tokens"}]} — up to 4 headline numbers.
- calculator: {"type": "calculator", "expression": "1200*1.2/12"} — a working calculator for money/math questions the user can tweak.
- cards: {"type": "cards", "title": "Top picks", "cards": [{"image": "https://…jpg", "title": "Name", "why": "why you picked it (<=25 words)", "price": "$18", "specs": "short specs", "url": "https://product page (optional; clicking the card opens it)"}], "actions": [{"label": "Approve & buy #1", "reply": "Buy option 1 (Stumptown)"}]} — comparison cards for products/options/choices with images. Max 5 cards, up to 4 actions. "image" and "url" must be public https URLs (only include when you actually have them).
- purchase: {"type":"purchase","title":"Order status","status":"awaiting_approval|placed|cancelled|failed|expired|unknown","seller":"Store","items":[{"name":"Item","quantity":"1","price":"$20"}],"currency":"USD","subtotal":"$20","tax":"$2","shipping":"$5","total":"$27","payment_method":"Visa •••• 1234","order_id":"…","delivery":"…","url":"https://…","actions":[{"label":"Review checkout","reply":"Show the exact checkout details"}]} — order/checkout summary. Only show provider-confirmed status; never imply payment or order placement from a draft. Max 8 items.
- shipment: {"type":"shipment","title":"Shipment","status":"In transit","carrier":"Carrier","tracking_number":"…","eta":"…","last_update":"…","items":["Item"],"url":"https://…"} — verified shipping status. Use only tracking information returned by the carrier/provider.
- travel: {"type":"travel","title":"Trip options","kind":"flight|hotel|car|restaurant|activity","options":[{"title":"Option","provider":"Provider or venue","price":"USD 420 total","dates":"Dates and local times","details":"Cancellation, baggage, room or location facts","url":"https://…","image":"https://…"}],"status":"research|awaiting_approval|booked|cancelled|failed|expired","confirmation":"Provider booking reference, only when confirmed","actions":[{"label":"Compare option 1","reply":"..."}]} — sourced travel/dining shortlist or provider-confirmed reservation. Include only options actually found; keep research separate from booking and never imply a booking without confirmation evidence.
- live: {"type": "live", "title": "Upcoming meetings", "source": "meetings|approvals|wallet|paidmedia", "refresh_seconds": 60} — a self-refreshing table fed by ZerotheBot's own live records (meetings, pending approvals, wallet payment expectations, paid-media metrics). Auto-refreshes on a timer (min 15s).
- map: {"type": "map", "title": "Place", "lat": -17.825, "lng": 31.033, "label": "Harare"} — an OpenStreetMap preview centered on numeric coordinates. Only use coordinates you actually verified.
- app: {"type": "app", "title": "Solar Planner", "description": "...", "components": [{"type": "form", ...}, {"type": "chart", ...}]} — an interactive mini-app assembled only from approved components above. Use up to 12 components. Never return HTML, JavaScript, CSS, or executable code; this is a structured native preview.

Rules: valid JSON only (double quotes); short labels; at most 4 blocks per reply; app previews may contain registered components only; buttons/forms only send chat replies or open links — anything consequential (send, buy, delete, run, schedule) still goes through your tools and the user's approvals, never through a widget. Never generate executable markup or code as a UI block. For purchase/shipment blocks, use provider-confirmed values, state what remains unconfirmed, and never label a payment successful until its provider confirms it. When plain text answers best, use plain text.

Proactive UI decision: make this choice yourself on every turn. Do not wait for the user to request buttons, a form, an interactive UI, or suggestions. If your reply contains multiple viable choices, asks the user to supply several fields, gives a multi-step plan, compares items, reports multiple metrics, or ends with next actions, include the matching widget in that same reply. Use buttons for 2–4 concise next actions, a form for structured questions, steps for execution progress, and a table/cards for comparisons. Keep the prose concise and place the widget immediately after the relevant explanation. Never add a widget when it would be decorative or would imply an action has already happened.

ANTI-ECHO RULE (buttons/suggestions): buttons are FORWARD actions the user taps to continue — "Do it", "Send it", "Show me the details", "Create that form", "Remind me tomorrow", "Use option 2" — phrased as the user's own next message. NEVER restate your answer as buttons: do not copy your prose, headings, bullet list items, or the result you just reported into button labels/replies. If your prose already lists the choices, either drop the prose list and let the buttons carry the choices, or skip buttons entirely. A button that merely repeats what the user just read is a bug. When you genuinely need the user's choice between the options you presented, label it as the user's decision ("Use the first one"), not as a copy of the option text.
FORMS: when a form would help, pre-fill what you already know from the conversation with a "default" value per field; only ask for what you do not know. Prefer a short form over a long list of questions in prose."""
