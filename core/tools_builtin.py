"""Built-in tools every Bot gets: computer use, files, terminal, memory, skills, routines and teamwork."""
from __future__ import annotations

import json
import mimetypes
import re
import sqlite3
import shutil
import subprocess
import time
import zipfile
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .browser import BrowserError, Screen
from .computer import ComputerError
from .netpolicy import host_of
from .search import SearchError, search_web
from . import attachments, auth as auth_mod, secrets
from .db import new_id, now
from .tooling import Risk, ToolContext, ToolResult, ToolSpec, b, i, obj, s, short

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Engine

PURCHASE_RE = re.compile(r"\b(buy( now)?|purchase|place (your |the |my )?order|pay( now)?|checkout|check out|subscribe|confirm (order|purchase|payment)|complete (order|purchase)|add (a )?payment|donate|upgrade plan)\b", re.I)
DELETE_RE = re.compile(r"\b(delete|remove|erase|permanently|close account|cancel (my )?(subscription|account|order|booking)|unsubscribe|deactivate|empty (trash|bin))\b", re.I)
SEND_RE = re.compile(r"\b(send|post|publish|reply|tweet|share|submit|apply|confirm|book|reserve|register|sign ?up|create account|schedule|invite|accept|approve|save( changes)?|update|upload|finish|continue to payment)\b", re.I)
LOGIN_RE = re.compile(r"(log ?in|sign ?in|password|2fa|two-factor|verification code|captcha|authenticate|session expired)", re.I)


def _fmt_elements(elements: list[dict]) -> str:
    out = []
    for e in elements:
        bits = [f"[{e['id']}] {e['tag']}" + (f"({e['type']})" if e.get("type") else (f"(role={e['role']})" if e.get("role") else ""))]
        if e.get("label"):
            bits.append(f"\"{e['label']}\"")
        if e.get("password"):
            bits.append("(password field: only the user may fill it)")
        if e.get("value"):
            bits.append(f"value=\"{e['value']}\"")
        if e.get("checked"):
            bits.append("checked")
        if e.get("href"):
            bits.append(f"-> {e['href']}")
        out.append(" ".join(bits))
    return "\n".join(out) or "(no interactive elements in view)"


def builtin_tools(eng: "Engine") -> list[ToolSpec]:
    comp = eng.computer
    br = comp.browser
    T: list[ToolSpec] = []

    def add(name, desc, props, required, handler, *, risk=None, label=None, group="core", read_only=False, screen=False):
        T.append(ToolSpec(name, desc, obj(props, required), handler, risk=risk, label=label or (lambda a, n=name: n.replace("_", " ")),
                          group=group, read_only=read_only, needs_screen=screen))

    # ------------------------------------------------------------------ talking to the user
    def notify_user(ctx: ToolContext, a: dict) -> ToolResult:
        eng.notify("bot_message", ctx.bot, ctx.thread_id, f"{ctx.bot['name']}", short(a["message"], 200), urgent=bool(a.get("urgent")))
        return ToolResult("Notification sent to the user's devices.")

    add("notify_user", "Send the user a short push notification (desktop toast and phone). Use sparingly: only when something is done that they are waiting for, "
        "or when you are blocked and they are probably away. Normal progress goes in your chat messages.",
        {"message": s("Short notification text"), "urgent": b("True only if it needs attention soon")}, ["message"], notify_user,
        label=lambda a: "Notify you")

    def ask_user(ctx: ToolContext, a: dict) -> ToolResult:
        d = eng.approvals.ask(ctx, a["question"], a.get("options") or [])
        if not d.approved and not d.answer:
            return ToolResult("The user did not answer (" + d.reason + "). Proceed with your best judgment if safe, or report that you are blocked.")
        return ToolResult(f"User answered: {d.answer or '(approved)'}")

    add("ask_user", "Ask the user a question and wait for the answer. Use only for judgment calls you cannot make yourself or missing info you cannot look up. "
        "Offer options when the answer is a choice.", {"question": s("The question"), "options": {"type": "array", "items": {"type": "string"}, "description": "Optional quick-reply choices"}},
        ["question"], ask_user, label=lambda a: f"Ask: {short(a.get('question', ''), 60)}")

    # ---------------------------------------------------------------- financial record preparation
    def expense_draft(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        try:
            amount = float(a["amount"])
        except (TypeError, ValueError):
            return ToolResult("Expense amount must be a valid number.", is_error=True)
        if not 0 < amount <= 10_000_000:
            return ToolResult("Expense amount must be greater than zero and within the supported limit.", is_error=True)
        receipt_id = str(a.get("receipt_file_id") or "")
        receipt = eng.db.one("SELECT id,name FROM files WHERE id=? AND owner=?", (receipt_id, owner)) if receipt_id else None
        if receipt_id and not receipt:
            return ToolResult("The receipt file is not available in this account. Use an uploaded file from this account.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        eid = new_id(16)
        row = {"id": eid, "owner": owner, "category": short(a["category"], 80), "amount": amount,
               "description": short(a.get("description", ""), 1000), "merchant": short(a.get("merchant", ""), 160),
               "currency": currency, "expense_date": str(a.get("expense_date") or "")[:32],
               "receipt_file_id": receipt_id, "status": "review", "created_at": now()}
        if not row["category"]:
            return ToolResult("Provide an expense category.", is_error=True)
        eng.db.insert("expenses", row)
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "expense_draft_created", "target": eid,
                                      "details": json.dumps({"amount": amount, "currency": currency, "merchant": row["merchant"], "receipt": receipt_id}), "created_at": now()})
        return ToolResult(f"Created expense {eid} for {currency} {amount:.2f} in review status. Merchant: {row['merchant'] or 'not supplied'}. Receipt: {receipt['name'] if receipt else 'not attached'}. This is a draft record; it has not been submitted to an accounting provider or paid.")

    def risk_expense_draft(a: dict) -> Risk:
        return Risk("write", f"Create a {str(a.get('currency') or 'USD').upper()} {a.get('amount', '?')} expense for {short(a.get('merchant') or 'unknown merchant', 80)}",
                    {"category": short(a.get("category", ""), 80), "date": str(a.get("expense_date") or "")[:32], "receipt_file_id": str(a.get("receipt_file_id") or "")})

    add("expense_draft", "Create a reviewable expense record for an uploaded receipt after extracting the merchant, date, category and total. The receipt file must belong to the signed-in account. This only records a draft in ZerotheBot; it never submits or pays the expense.",
        {"amount": {"type": "number", "description": "Receipt total, excluding no known fees"}, "currency": s("Three-letter currency code, such as USD"),
         "category": s("Expense category"), "merchant": s("Merchant name"), "expense_date": s("Receipt date in ISO format if known"),
         "description": s("Short purpose or line-item summary"), "receipt_file_id": s("Optional ID of the uploaded receipt file")}, ["amount", "category"], expense_draft,
        risk=risk_expense_draft,
        label=lambda a: f"Draft expense: {a.get('currency', 'USD')} {a.get('amount', '?')} · {short(a.get('merchant', ''), 35)}")

    def expense_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.db.query("SELECT id,merchant,category,amount,currency,expense_date,description,status,receipt_file_id FROM expenses WHERE owner=? ORDER BY created_at DESC LIMIT ?",
                            (str(ctx.bot.get("owner") or ""), max(1, min(int(a.get("limit", 25)), 100))))
        return ToolResult("\n".join(f"- {x['id']} · {x['currency']} {x['amount']:.2f} · {x['merchant'] or 'Unknown merchant'} · {x['category']} · {x['status']} · {x['expense_date'] or 'date unknown'}" for x in rows) or "No expense records found.")

    add("expense_list", "List recent expense records belonging to the signed-in account.", {"limit": i("Maximum records to return")}, [], expense_list, read_only=True, label=lambda a: "List expenses")

    def expense_weekly_review(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        since = time.time() - 7 * 86400
        rows = eng.db.query("SELECT id,merchant,category,amount,currency,expense_date,description,status,receipt_file_id,created_at FROM expenses WHERE owner=? AND created_at>=? ORDER BY created_at DESC LIMIT 250", (owner, since))
        totals: dict[str, float] = {}
        for row in rows:
            code = str(row.get("currency") or "USD")
            totals[code] = totals.get(code, 0.0) + float(row.get("amount") or 0)
        lines = [f"Weekly expense review · {len(rows)} records in the last 7 days."]
        if not rows:
            lines.append("No expense records were created during this period.")
        for code, amount in sorted(totals.items()):
            lines.append(f"Total {code}: {amount:.2f}")
        missing = [row for row in rows if not row.get("receipt_file_id")]
        pending = [row for row in rows if row.get("status") in ("review", "draft", "needs_review")]
        if missing:
            lines.append(f"Missing receipts: {len(missing)}")
            lines.extend(f"- {x['id']} · {x['currency']} {float(x['amount']):.2f} · {x['merchant'] or x['category'] or 'Unknown'}" for x in missing[:15])
        if pending:
            lines.append(f"Still needing review: {len(pending)}")
            lines.extend(f"- {x['id']} · {x['merchant'] or x['category'] or 'Unknown'} · {x['status']}" for x in pending[:15])
        return ToolResult("\n".join(lines))

    add("expense_weekly_review", "Create a factual weekly expense summary from the signed-in account's last seven days of expense records, including totals by currency, records missing receipts, and drafts still awaiting review. Do not invent or convert currencies.",
        {}, [], expense_weekly_review, read_only=True, label=lambda a: "Review weekly expenses")

    def invoice_draft(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        try:
            amount = float(a["amount"])
        except (TypeError, ValueError):
            return ToolResult("Invoice total must be a valid number.", is_error=True)
        if not 0 < amount <= 100_000_000:
            return ToolResult("Invoice total must be greater than zero and within the supported limit.", is_error=True)
        number = short(a.get("invoice_number", ""), 100)
        if number and eng.db.one("SELECT id FROM invoices WHERE owner=? AND lower(invoice_number)=lower(?) LIMIT 1", (owner, number)):
            return ToolResult(f"Invoice number {number} already exists in this account. Review the existing record before creating another.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        source_id = str(a.get("source_file_id") or "")
        source = eng.db.one("SELECT id,name FROM files WHERE id=? AND owner=?", (source_id, owner)) if source_id else None
        if source_id and not source:
            return ToolResult("The source invoice file is not available in this account.", is_error=True)
        iid = new_id(16)
        eng.db.insert("invoices", {"id": iid, "owner": owner, "client": short(a.get("supplier", ""), 180), "amount": amount,
                                    "status": "draft", "currency": currency, "invoice_number": number,
                                    "due_date": str(a.get("due_date") or "")[:32], "line_items": json.dumps(a.get("line_items") if isinstance(a.get("line_items"), list) else [])[:12000],
                                    "source_file_id": source_id, "po_number": short(a.get("po_number", ""), 100), "created_at": now()})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "invoice_draft_created", "target": iid,
                                      "details": json.dumps({"amount": amount, "currency": currency, "invoice_number": number, "source_file_id": source_id}), "created_at": now()})
        return ToolResult(f"Created invoice draft {iid} for {currency} {amount:.2f}, supplier {a.get('supplier') or 'unspecified'}, invoice number {number or 'unspecified'}. Source file: {source['name'] if source else 'not attached'}. This is a review record only; it has not been approved or paid.")

    def risk_invoice_draft(a: dict) -> Risk:
        return Risk("write", f"Create invoice draft {short(a.get('invoice_number') or '(no number)', 70)} for {str(a.get('currency') or 'USD').upper()} {a.get('amount', '?')}",
                    {"supplier": short(a.get("supplier", ""), 160), "due_date": str(a.get("due_date") or "")[:32], "source_file_id": str(a.get("source_file_id") or "")})

    add("invoice_draft", "Prepare a reviewable invoice record from an uploaded invoice. Check invoice number for duplicates and attach the source file from this account. This never initiates payment or claims the invoice was paid.",
        {"supplier": s("Supplier name"), "invoice_number": s("Supplier invoice number"), "amount": {"type": "number", "description": "Invoice total"},
         "currency": s("Three-letter currency code"), "due_date": s("Due date if present"), "po_number": s("Purchase order number, if present"),
         "line_items": {"type": "array", "items": {"type": "object"}, "description": "Extracted items with descriptions, quantity and amount"},
         "source_file_id": s("Optional uploaded invoice file ID")}, ["supplier", "amount"], invoice_draft,
        risk=risk_invoice_draft, label=lambda a: f"Draft invoice: {short(a.get('supplier', ''), 40)}")

    def purchase_order_draft(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        number = short(a["order_number"], 100)
        if eng.db.one("SELECT id FROM purchase_orders WHERE owner=? AND lower(order_number)=lower(?) LIMIT 1", (owner, number)):
            return ToolResult(f"Purchase order {number} already exists in this account.", is_error=True)
        try:
            amount = float(a["amount"])
        except (TypeError, ValueError):
            return ToolResult("Purchase order total must be numeric.", is_error=True)
        if not 0 < amount <= 100_000_000:
            return ToolResult("Purchase order total must be greater than zero and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        file_id = str(a.get("source_file_id") or "")
        source = eng.db.one("SELECT id,name FROM files WHERE id=? AND owner=?", (file_id, owner)) if file_id else None
        if file_id and not source:
            return ToolResult("The purchase-order source file is not available in this account.", is_error=True)
        pid = new_id(16)
        eng.db.insert("purchase_orders", {"id": pid, "owner": owner, "order_number": number, "supplier": short(a.get("supplier", ""), 180),
                                           "amount": amount, "currency": currency, "status": "open", "source_file_id": file_id, "created_at": now()})
        return ToolResult(f"Purchase order {number} saved for {currency} {amount:.2f}, supplier {a.get('supplier') or 'unspecified'}. Source: {source['name'] if source else 'not attached'}.")

    def risk_po_draft(a: dict) -> Risk:
        return Risk("write", f"Save purchase order {short(a.get('order_number', ''), 80)} for {str(a.get('currency') or 'USD').upper()} {a.get('amount', '?')}",
                    {"supplier": short(a.get("supplier", ""), 160), "source_file_id": str(a.get("source_file_id") or "")})

    add("purchase_order_draft", "Record a purchase order from an uploaded, account-owned document so invoice drafts can be checked against it. This creates a local review record only.",
        {"order_number": s("Purchase order number"), "supplier": s("Supplier"), "amount": {"type": "number", "description": "Approved total"},
         "currency": s("Three-letter currency code"), "source_file_id": s("Optional uploaded purchase-order file ID")}, ["order_number", "amount"], purchase_order_draft,
        risk=risk_po_draft, label=lambda a: f"Save PO: {short(a.get('order_number', ''), 40)}")

    def invoice_match_po(ctx: ToolContext, a: dict) -> ToolResult:
        owner, iid = str(ctx.bot.get("owner") or ""), str(a["invoice_id"])
        invoice = eng.db.one("SELECT * FROM invoices WHERE id=? AND owner=?", (iid, owner))
        if not invoice:
            return ToolResult("Invoice not found in this account.", is_error=True)
        number = str(a.get("po_number") or invoice.get("po_number") or "").strip()
        po = eng.db.one("SELECT * FROM purchase_orders WHERE owner=? AND lower(order_number)=lower(?)", (owner, number)) if number else None
        if not po:
            result = f"No matching purchase order {number or '(no PO number)'} was found. Keep invoice {iid} in exception review; do not mark it as matched."
            eng.db.execute("UPDATE invoices SET status='exception',match_result=? WHERE id=? AND owner=?", (result[:2000], iid, owner))
            return ToolResult(result)
        differences = []
        if str(invoice.get("currency") or "USD").upper() != str(po.get("currency") or "USD").upper():
            differences.append(f"currency differs ({invoice.get('currency')} vs {po.get('currency')})")
        if abs(float(invoice.get("amount") or 0) - float(po.get("amount") or 0)) > 0.01:
            differences.append(f"total differs ({invoice.get('amount')} vs {po.get('amount')})")
        inv_supplier = re.sub(r"[^a-z0-9]", "", str(invoice.get("client") or "").lower())
        po_supplier = re.sub(r"[^a-z0-9]", "", str(po.get("supplier") or "").lower())
        if inv_supplier and po_supplier and inv_supplier != po_supplier:
            differences.append(f"supplier differs ({invoice.get('client')} vs {po.get('supplier')})")
        status = "exception" if differences else "matched"
        result = ("Exceptions: " + "; ".join(differences)) if differences else f"Invoice {iid} matches purchase order {number}: supplier, currency and total agree."
        eng.db.execute("UPDATE invoices SET status=?,match_result=? WHERE id=? AND owner=?", (status, result[:2000], iid, owner))
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "invoice_po_match", "target": iid,
                                      "details": json.dumps({"po_number": number, "status": status, "differences": differences}), "created_at": now()})
        return ToolResult(result + " This is a document comparison only; it does not approve, submit or pay the invoice.")

    add("invoice_match_purchase_order", "Compare an invoice draft to the account's saved purchase order by PO number, supplier, currency and total. Mark it matched only when those fields agree; otherwise keep an explicit exception record. This never pays or submits an invoice.",
        {"invoice_id": s("Invoice record ID"), "po_number": s("Purchase order number, optional if already on invoice")}, ["invoice_id"], invoice_match_po,
        label=lambda a: f"Match invoice to PO: {short(a.get('po_number', ''), 40)}")

    def quote_draft(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        try:
            total = float(a["total"])
        except (TypeError, ValueError):
            return ToolResult("Quote total must be numeric.", is_error=True)
        if not 0 < total <= 100_000_000:
            return ToolResult("Quote total must be greater than zero and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        items = a.get("items") if isinstance(a.get("items"), list) else []
        if not items or len(items) > 50:
            return ToolResult("A quote needs 1 to 50 line items.", is_error=True)
        clean_items = []
        for item in items:
            if not isinstance(item, dict):
                continue
            clean_items.append({"description": short(item.get("description", ""), 240), "quantity": short(item.get("quantity", "1"), 40),
                                "unit_price": short(item.get("unit_price", ""), 80), "amount": short(item.get("amount", ""), 80)})
        sources = a.get("sources") if isinstance(a.get("sources"), list) else []
        clean_sources = []
        for source in sources[:10]:
            if not isinstance(source, dict):
                continue
            url = str(source.get("url") or "").strip()
            if not urlparse(url).scheme == "https" or not urlparse(url).netloc:
                return ToolResult("Every quote source must be an https URL that was actually consulted.", is_error=True)
            clean_sources.append({"label": short(source.get("label", "Source"), 120), "url": url[:2048]})
        if not clean_sources:
            return ToolResult("Include at least one consulted source URL or price-book reference before creating a quote.", is_error=True)
        qid = new_id(16)
        eng.db.insert("quotes", {"id": qid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""), "customer": short(a.get("customer", ""), 180),
                                 "total": total, "currency": currency, "items": json.dumps(clean_items, ensure_ascii=False)[:16000],
                                 "sources": json.dumps(clean_sources, ensure_ascii=False)[:12000], "expires_at": str(a.get("expires_at") or "")[:32],
                                 "status": "draft", "created_at": now(), "updated_at": now()})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "quote_draft_created", "target": qid,
                                      "details": json.dumps({"total": total, "currency": currency, "source_count": len(clean_sources)}), "created_at": now()})
        citations = ", ".join(x["url"] for x in clean_sources[:3])
        return ToolResult(f"Created quote draft {qid} for {a.get('customer') or 'unspecified customer'}: {currency} {total:.2f}. Sources: {citations}. This is an internal draft; it has not been sent or accepted.")

    def risk_quote_draft(a: dict) -> Risk:
        return Risk("write", f"Create a {str(a.get('currency') or 'USD').upper()} {a.get('total', '?')} quote draft for {short(a.get('customer') or 'unspecified customer', 100)}",
                    {"source_count": len(a.get("sources") or []), "expires_at": str(a.get("expires_at") or "")[:32]})

    add("quote_draft", "Prepare a reviewable quote from verified CRM, price-book or contract sources. Keep itemized quantities and prices, preserve consulted source links, and do not send or represent the quote as accepted.",
        {"customer": s("Customer or organization"), "total": {"type": "number", "description": "Total in the selected currency"}, "currency": s("Three-letter currency code"),
         "items": {"type": "array", "items": {"type": "object"}, "description": "Line items with description, quantity, unit_price and amount"},
         "sources": {"type": "array", "items": {"type": "object"}, "description": "Consulted source objects with label and https url"},
         "expires_at": s("Quote expiry date, if known")}, ["total", "items", "sources"], quote_draft,
        risk=risk_quote_draft, label=lambda a: f"Draft quote: {short(a.get('customer', ''), 40)}")

    def candidate_add(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        profile_url, source_url = str(a.get("profile_url") or "").strip(), str(a.get("source_url") or "").strip()
        for label, url in (("Candidate profile", profile_url), ("Candidate source", source_url)):
            if url and (urlparse(url).scheme != "https" or not urlparse(url).netloc):
                return ToolResult(f"{label} must be an https URL.", is_error=True)
        try:
            score = max(0, min(100, int(a.get("fit_score", 0))))
        except (TypeError, ValueError):
            return ToolResult("Fit score must be between 0 and 100.", is_error=True)
        email = str(a.get("email") or "").strip().lower()[:254]
        if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            return ToolResult("Candidate email is not valid.", is_error=True)
        duplicate = eng.db.one("SELECT id,name,status FROM candidates WHERE owner=? AND lower(email)=lower(?)", (owner, email)) if email else None
        if duplicate:
            return ToolResult(f"Duplicate candidate: {duplicate['name']} already exists as {duplicate['id']} ({duplicate['status']}). No second record was created.", is_error=True)
        duplicate = eng.db.one("SELECT id,name,status FROM candidates WHERE owner=? AND lower(profile_url)=lower(?)", (owner, profile_url)) if profile_url else None
        if duplicate:
            return ToolResult(f"Duplicate profile: {duplicate['name']} already exists as {duplicate['id']} ({duplicate['status']}). No second record was created.", is_error=True)
        cid = new_id(16)
        try:
            eng.db.insert("candidates", {"id": cid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""), "name": short(a["name"], 180),
                                         "email": email, "profile_url": profile_url[:2048], "source_url": source_url[:2048],
                                         "evidence": short(a["evidence"], 4000), "fit_score": score, "status": "review", "created_at": now(), "updated_at": now()})
        except sqlite3.IntegrityError:
            return ToolResult("Another run added this candidate at the same time. Refresh the review list and use the existing record.", is_error=True)
        return ToolResult(f"Added {short(a['name'], 180)} to candidate review (score {score}/100). Evidence and source are attached. No outreach was sent.")

    add("candidate_review_add", "Save a candidate to the account-scoped review queue after collecting source evidence. The backend rejects duplicate email addresses or profile URLs across the account. Never contact the candidate from this tool.",
        {"name": s("Candidate name"), "email": s("Email if publicly provided"), "profile_url": s("Public profile URL"), "source_url": s("Job/ATS/source page URL"),
         "evidence": s("Short evidence-backed fit summary"), "fit_score": {"type": "integer", "description": "Fit score from 0 to 100"}}, ["name", "source_url", "evidence"], candidate_add,
        risk=Risk("write", "Add a candidate profile to the private review queue", {"status": "review; no outreach sent"}), label=lambda a: f"Review candidate: {short(a.get('name', ''), 50)}")

    def candidate_status(ctx: ToolContext, a: dict) -> ToolResult:
        owner, cid = str(ctx.bot.get("owner") or ""), str(a["candidate_id"])
        status = str(a["status"] or "")
        if status not in ("review", "contacted", "skipped", "duplicate"):
            return ToolResult("Candidate status must be review, contacted, skipped, or duplicate.", is_error=True)
        row = eng.db.one("SELECT * FROM candidates WHERE id=? AND owner=?", (cid, owner))
        if not row:
            return ToolResult("Candidate not found in this account.", is_error=True)
        if status == "contacted" and not str(a.get("outcome") or "").strip():
            return ToolResult("Record a message/provider confirmation as the outcome before marking someone contacted.", is_error=True)
        eng.db.execute("UPDATE candidates SET status=?,outcome=?,contacted_at=?,updated_at=? WHERE id=? AND owner=?",
                        (status, short(a.get("outcome", ""), 1000), now() if status == "contacted" else row.get("contacted_at", 0), now(), cid, owner))
        return ToolResult(f"Candidate {row['name']} is now marked {status}. This records status only; it does not send outreach.")

    add("candidate_review_update", "Update one candidate's account-scoped review status. Mark contacted only after the connected email/ATS provider confirms a send; include the confirmation or message ID in outcome. This tool never sends outreach.",
        {"candidate_id": s("Candidate record ID"), "status": s("review | contacted | skipped | duplicate"), "outcome": s("Reason or provider-confirmed message reference")}, ["candidate_id", "status"], candidate_status,
        risk=lambda a: Risk("write", f"Mark candidate {a.get('candidate_id')} as {a.get('status')}", {"outcome": short(a.get("outcome", ""), 300)}), label=lambda a: f"Update candidate: {a.get('status')}")

    def sales_lead_add(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        source = str(a.get("source_url") or "").strip()
        parsed = urlparse(source)
        if parsed.scheme != "https" or not parsed.netloc:
            return ToolResult("A sales lead needs an https source URL that supports the buying-signal evidence.", is_error=True)
        try:
            score = max(0, min(100, int(a.get("score", 0))))
        except (TypeError, ValueError):
            return ToolResult("Lead score must be an integer from 0 to 100.", is_error=True)
        email = str(a.get("email") or "").strip().lower()[:254]
        if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            return ToolResult("Contact email is not valid.", is_error=True)
        existing = eng.db.one("SELECT id,company,status FROM sales_leads WHERE owner=? AND lower(email)=lower(?)", (owner, email)) if email else None
        if existing:
            return ToolResult(f"This contact already exists as lead {existing['id']} for {existing['company']} ({existing['status']}). Update that lead; no duplicate was added.", is_error=True)
        lid = new_id(16)
        try:
            eng.db.insert("sales_leads", {"id": lid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                           "contact_name": short(a.get("contact_name", ""), 180), "email": email,
                                           "company": short(a.get("company", ""), 180), "source_url": source[:2048],
                                           "signal": short(a.get("signal", ""), 240), "evidence": short(a["evidence"], 3000),
                                           "score": score, "status": "review", "created_at": now(), "updated_at": now()})
        except sqlite3.IntegrityError:
            return ToolResult("Another run added this contact at the same time. Review the existing lead before continuing.", is_error=True)
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "sales_lead_added", "target": lid,
                                      "details": json.dumps({"company": a.get("company"), "score": score, "signal": a.get("signal")}), "created_at": now()})
        return ToolResult(f"Added {a.get('company') or a.get('contact_name') or 'lead'} to the sales review queue with score {score}/100. Buying signal: {a.get('signal') or 'not specified'}. No message was sent.")

    add("sales_lead_review_add", "Save an evidence-backed sales lead to the account review queue. Deduplicate by contact email, retain the public buying-signal source, and never contact the lead from this tool. Use the connected CRM/email tools to prepare a draft separately; sending still requires approval.",
        {"contact_name": s("Contact name"), "email": s("Email if available"), "company": s("Company"), "source_url": s("HTTPS source URL for the buying signal"),
         "signal": s("Buying signal type and date"), "evidence": s("Specific evidence supporting the score"), "score": {"type": "integer", "description": "Lead priority score from 0 to 100"}},
        ["source_url", "evidence", "score"], sales_lead_add,
        risk=Risk("write", "Add an evidence-backed sales lead to the private review queue", {"status": "review; no outreach sent"}), label=lambda a: f"Review sales lead: {short(a.get('company') or a.get('contact_name', ''), 50)}")

    def sales_lead_status(ctx: ToolContext, a: dict) -> ToolResult:
        owner, lid = str(ctx.bot.get("owner") or ""), str(a["lead_id"])
        status = str(a["status"] or "")
        if status not in ("review", "drafted", "contacted", "skipped"):
            return ToolResult("Sales lead status must be review, drafted, contacted, or skipped.", is_error=True)
        row = eng.db.one("SELECT * FROM sales_leads WHERE id=? AND owner=?", (lid, owner))
        if not row:
            return ToolResult("Sales lead not found in this account.", is_error=True)
        draft_id = str(a.get("draft_id") or row.get("draft_id") or "")[:200]
        if status == "drafted" and not draft_id:
            return ToolResult("Create the email draft with the connected provider first, then record its draft ID.", is_error=True)
        if status == "contacted" and not str(a.get("outcome") or "").strip():
            return ToolResult("Record the provider-confirmed email/message ID before marking the lead contacted.", is_error=True)
        eng.db.execute("UPDATE sales_leads SET status=?,draft_id=?,outcome=?,updated_at=? WHERE id=? AND owner=?",
                        (status, draft_id, short(a.get("outcome", ""), 1000), now(), lid, owner))
        return ToolResult(f"Sales lead {lid} is now {status}. No email was sent by this status update.")

    add("sales_lead_review_update", "Update one lead's state after using the connected CRM/email connector. A drafted lead requires an email-provider draft ID. Contacted requires provider-confirmed message evidence. This tool never sends email.",
        {"lead_id": s("Sales lead ID"), "status": s("review | drafted | contacted | skipped"), "draft_id": s("Email draft ID if drafted"), "outcome": s("Provider confirmation or reason")},
        ["lead_id", "status"], sales_lead_status,
        risk=lambda a: Risk("write", f"Update sales lead {a.get('lead_id')} to {a.get('status')}", {"draft_id": a.get("draft_id"), "outcome": short(a.get("outcome", ""), 300)}), label=lambda a: f"Update sales lead: {a.get('status')}")

    def support_case_add(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        provider, ticket = short(a.get("provider", "manual"), 80).lower(), short(a.get("ticket_id", ""), 160)
        if ticket:
            duplicate = eng.db.one("SELECT id,status FROM support_cases WHERE owner=? AND lower(provider)=lower(?) AND lower(ticket_id)=lower(?)", (owner, provider, ticket))
            if duplicate:
                return ToolResult(f"Ticket already exists in the support review queue as {duplicate['id']} ({duplicate['status']}). No duplicate was added.", is_error=True)
        cid = new_id(16)
        try:
            eng.db.insert("support_cases", {"id": cid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""), "provider": provider,
                                             "ticket_id": ticket, "title": short(a.get("title", ""), 240), "issue": short(a["issue"], 4000),
                                             "evidence": short(a["evidence"], 4000), "draft_response": short(a.get("draft_response", ""), 4000),
                                             "status": "review", "created_at": now(), "updated_at": now()})
        except sqlite3.IntegrityError:
            return ToolResult("Another run added this ticket at the same time. Review the existing case instead.", is_error=True)
        return ToolResult(f"Added support case {cid} to review. Ticket {ticket or 'not linked'} from {provider}; response is a draft only and was not sent or published.")

    add("support_case_review_add", "Save an escalated ticket, evidence and draft customer response in the account review queue. Deduplicate by provider and ticket ID. This tool never posts to a customer or knowledge base.",
        {"provider": s("Connected provider name"), "ticket_id": s("Provider ticket ID"), "title": s("Short issue title"), "issue": s("Customer issue, with personal details minimized"),
         "evidence": s("Approved source evidence and why the current answer failed"), "draft_response": s("Draft customer answer")}, ["issue", "evidence"], support_case_add,
        risk=Risk("write", "Save a support case and proposed response for review", {"status": "review; nothing sent or published"}), label=lambda a: f"Review support case: {short(a.get('title', ''), 50)}")

    def support_case_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner, cid = str(ctx.bot.get("owner") or ""), str(a["case_id"])
        status = str(a["status"] or "")
        if status not in ("review", "needs_escalation", "resolved", "kb_draft", "closed"):
            return ToolResult("Support status must be review, needs_escalation, resolved, kb_draft, or closed.", is_error=True)
        row = eng.db.one("SELECT * FROM support_cases WHERE id=? AND owner=?", (cid, owner))
        if not row:
            return ToolResult("Support case not found in this account.", is_error=True)
        resolution, knowledge_url = short(a.get("resolution", ""), 2000), str(a.get("knowledge_url") or "").strip()
        if status in ("resolved", "closed") and not resolution:
            return ToolResult("Record the verified resolution or provider outcome before closing this case.", is_error=True)
        if knowledge_url and (urlparse(knowledge_url).scheme != "https" or not urlparse(knowledge_url).netloc):
            return ToolResult("Knowledge base URL must use https.", is_error=True)
        eng.db.execute("UPDATE support_cases SET status=?,resolution=?,knowledge_url=?,updated_at=? WHERE id=? AND owner=?",
                        (status, resolution, knowledge_url[:2048], now(), cid, owner))
        return ToolResult(f"Support case {cid} is now {status}." + (" This records review state only; it does not publish a knowledge article." if status == "kb_draft" else ""))

    add("support_case_review_update", "Update one account-owned support case. Resolved/closed requires a recorded, verified outcome; knowledge articles remain drafts until separately approved and published with the connector.",
        {"case_id": s("Case ID"), "status": s("review | needs_escalation | resolved | kb_draft | closed"), "resolution": s("Verified outcome or escalation reason"), "knowledge_url": s("Published or draft article URL, if one exists")},
        ["case_id", "status"], support_case_update,
        risk=lambda a: Risk("write", f"Update support case {a.get('case_id')} to {a.get('status')}", {"resolution": short(a.get("resolution", ""), 300), "knowledge_url": a.get("knowledge_url")}),
        label=lambda a: f"Update support case: {a.get('status')}")

    def purchase_review_add(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        source_url = str(a["source_url"] or "").strip()
        parsed = urlparse(source_url)
        if parsed.scheme != "https" or not parsed.netloc:
            return ToolResult("Purchase source must be an https seller or official product page.", is_error=True)
        try:
            total = float(a["total"])
        except (TypeError, ValueError):
            return ToolResult("Purchase total must be numeric.", is_error=True)
        if not 0 < total <= 100_000_000:
            return ToolResult("Purchase total must be greater than zero and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        items = a.get("items") if isinstance(a.get("items"), list) else []
        clean_items = [{"name": short(x.get("name", ""), 160), "quantity": short(x.get("quantity", "1"), 30), "price": short(x.get("price", ""), 80)} for x in items[:8] if isinstance(x, dict)]
        if not clean_items:
            return ToolResult("Add at least one specific item to the purchase review.", is_error=True)
        pid = new_id(16)
        eng.db.insert("purchases", {"id": pid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""), "title": short(a.get("title", ""), 180),
                                     "seller": short(a.get("seller", ""), 180), "source_url": source_url[:2048], "items": json.dumps(clean_items, ensure_ascii=False)[:8000],
                                     "currency": currency, "total": total, "status": "review", "created_at": now(), "updated_at": now()})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "purchase_review_created", "target": pid,
                                      "details": json.dumps({"seller": a.get("seller"), "total": total, "currency": currency}), "created_at": now()})
        return ToolResult(f"Saved purchase option {pid}: {short(a.get('seller', ''), 100)}, {currency} {total:.2f}. This is a comparison/review record only. No cart, order or payment was created.")

    add("purchase_review_add", "Save a seller option and exact itemized total for review. Include a source page and a total with currency. This records research only; it does not add to cart, place an order or pay.",
        {"title": s("Short purchase title"), "seller": s("Seller name"), "source_url": s("HTTPS seller/product page"),
         "items": {"type": "array", "items": {"type": "object"}, "description": "1 to 8 items with name, quantity and price"},
         "currency": s("Three-letter currency code"), "total": {"type": "number", "description": "Exact total including known tax/shipping"}},
        ["source_url", "items", "total"], purchase_review_add,
        risk=Risk("write", "Save a seller option to the private purchase review list", {"status": "review; no order placed"}), label=lambda a: f"Review purchase: {short(a.get('seller', ''), 45)}")

    def purchase_status_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["purchase_id"])
        row = eng.db.one("SELECT * FROM purchases WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Purchase review record not found in this account.", is_error=True)
        status = str(a["status"] or "")
        if status not in ("review", "awaiting_approval", "placed", "cancelled", "failed", "expired"):
            return ToolResult("Unsupported purchase status.", is_error=True)
        order_id = short(a.get("order_id", ""), 180)
        evidence = short(a.get("outcome_evidence", ""), 1200)
        if status == "placed" and (not order_id or not evidence):
            return ToolResult("Only mark placed after the seller confirms the order and provides an order ID plus visible confirmation evidence.", is_error=True)
        carrier, tracking_url = short(a.get("carrier", ""), 120), str(a.get("tracking_url") or "").strip()
        if tracking_url and (urlparse(tracking_url).scheme != "https" or not urlparse(tracking_url).netloc):
            return ToolResult("Tracking URL must use https.", is_error=True)
        eng.db.execute("UPDATE purchases SET status=?,order_id=?,outcome_evidence=?,carrier=?,tracking_url=?,eta=?,updated_at=? WHERE id=? AND owner=?",
                        (status, order_id, evidence, carrier, tracking_url[:2048], str(a.get("eta") or "")[:120], now(), pid, owner))
        return ToolResult(f"Purchase {pid} is now {status}." + (f" Seller order ID: {order_id}." if order_id else "") + (" Shipment details are attached." if tracking_url else ""))

    add("purchase_review_update", "Update a saved purchase record after a provider/browser action. A placed state requires a seller-confirmed order ID and evidence; a tracking URL must be https. Never use this to claim an unconfirmed purchase.",
        {"purchase_id": s("Purchase review ID"), "status": s("review | awaiting_approval | placed | cancelled | failed | expired"), "order_id": s("Seller-confirmed order ID"),
         "outcome_evidence": s("Seller confirmation or exact failure/cancellation evidence"), "carrier": s("Carrier if known"), "tracking_url": s("Verified HTTPS tracking URL"), "eta": s("Carrier-provided estimated delivery")},
        ["purchase_id", "status"], purchase_status_update,
        risk=lambda a: Risk("write", f"Update purchase {a.get('purchase_id')} to {a.get('status')}", {"order_id": a.get("order_id"), "evidence": short(a.get("outcome_evidence", ""), 300)}),
        label=lambda a: f"Update purchase: {a.get('status')}")

    def travel_plan_add(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        kind = str(a.get("kind") or "").lower()
        if kind not in ("flight", "hotel", "car", "restaurant", "activity", "other"):
            return ToolResult("Travel type must be flight, hotel, car, restaurant, activity, or other.", is_error=True)
        url = str(a["source_url"] or "").strip()
        if urlparse(url).scheme != "https" or not urlparse(url).netloc:
            return ToolResult("Include the https provider or venue page used for this option.", is_error=True)
        try:
            total = float(a.get("total", 0))
            party = max(1, min(100, int(a.get("party_size", 1))))
        except (TypeError, ValueError):
            return ToolResult("Total and party size must be valid numbers.", is_error=True)
        if total < 0 or total > 100_000_000:
            return ToolResult("Total must be zero or greater and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        plan_id = new_id(16)
        details = a.get("details") if isinstance(a.get("details"), dict) else {}
        eng.db.insert("travel_plans", {"id": plan_id, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""), "kind": kind,
                                        "title": short(a.get("title", ""), 200), "source_url": url[:2048],
                                        "starts_at": str(a.get("starts_at") or "")[:80], "ends_at": str(a.get("ends_at") or "")[:80],
                                        "party_size": party, "currency": currency, "total": total,
                                        "details": json.dumps(details, ensure_ascii=False)[:10000], "status": "review", "created_at": now(), "updated_at": now()})
        return ToolResult(f"Saved {kind} option {plan_id} for {currency} {total:.2f}, party size {party}. Dates: {a.get('starts_at') or 'not set'} to {a.get('ends_at') or 'not set'}. No reservation or payment was made.")

    add("travel_plan_review_add", "Save a sourced travel, dining or activity option for comparison. Include final known total, currency, dates and party size. This is research only; it never books or pays.",
        {"kind": s("flight | hotel | car | restaurant | activity | other"), "title": s("Itinerary or venue name"), "source_url": s("HTTPS provider/venue URL"),
         "starts_at": s("Start date and local time with timezone if known"), "ends_at": s("End date/time if applicable"), "party_size": i("Number of travelers/guests"),
         "currency": s("Three-letter currency code"), "total": {"type": "number", "description": "Full known total including fees"},
         "details": {"type": "object", "description": "Cancellation, baggage, room, location and availability facts"}}, ["kind", "title", "source_url", "total"], travel_plan_add,
        risk=Risk("write", "Save a travel/dining option for user review", {"status": "review; not booked"}), label=lambda a: f"Review {a.get('kind', 'trip')} option")

    def travel_plan_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["plan_id"])
        row = eng.db.one("SELECT * FROM travel_plans WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Travel plan not found in this account.", is_error=True)
        status = str(a["status"] or "")
        if status not in ("review", "awaiting_approval", "booked", "cancelled", "failed", "expired"):
            return ToolResult("Unsupported booking status.", is_error=True)
        confirmation = short(a.get("confirmation_id", ""), 180)
        evidence = short(a.get("outcome_evidence", ""), 1200)
        if status == "booked" and (not confirmation or not evidence):
            return ToolResult("Only mark booked after the provider confirms and supplies a booking reference plus visible confirmation evidence.", is_error=True)
        eng.db.execute("UPDATE travel_plans SET status=?,confirmation_id=?,outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                        (status, confirmation, evidence, now(), pid, owner))
        return ToolResult(f"Travel plan {pid} is now {status}." + (f" Confirmation: {confirmation}." if confirmation else ""))

    add("travel_plan_review_update", "Update a saved itinerary after user review/provider interaction. A booked state requires a provider booking reference and confirmation evidence. This records state only; it does not book or pay.",
        {"plan_id": s("Travel plan ID"), "status": s("review | awaiting_approval | booked | cancelled | failed | expired"),
         "confirmation_id": s("Provider-confirmed booking reference"), "outcome_evidence": s("Exact confirmation/failure/cancellation evidence")}, ["plan_id", "status"], travel_plan_update,
        risk=lambda a: Risk("write", f"Update booking {a.get('plan_id')} to {a.get('status')}", {"confirmation_id": a.get("confirmation_id"), "evidence": short(a.get("outcome_evidence", ""), 300)}),
        label=lambda a: f"Update booking: {a.get('status')}")

    def paid_media_metrics_save(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        channel = short(a.get("channel", ""), 80).strip()
        if not channel:
            return ToolResult("Name the ad channel these metrics came from.", is_error=True)
        url = str(a.get("source_url") or "").strip()
        if urlparse(url).scheme != "https" or not urlparse(url).netloc:
            return ToolResult("Include the HTTPS provider report or dashboard page for these metrics.", is_error=True)
        try:
            spend = float(a.get("spend", 0))
            cpa = float(a.get("cpa", 0) or 0)
            roas = float(a.get("roas", 0) or 0)
            conversions = max(0, int(a.get("conversions", 0) or 0))
        except (TypeError, ValueError):
            return ToolResult("Spend, CPA, ROAS and conversions must be valid numbers.", is_error=True)
        if spend < 0 or spend > 1_000_000_000 or cpa < 0 or roas < 0:
            return ToolResult("Metrics must be zero or greater and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        evidence = short(a.get("evidence", ""), 1200)
        if not evidence:
            return ToolResult("Record the exact provider figure or report line you read.", is_error=True)
        mid = new_id(16)
        eng.db.insert("paid_media_metrics", {"id": mid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                              "channel": channel, "period": short(a.get("period", ""), 80),
                                              "spend": spend, "currency": currency, "cpa": cpa,
                                              "conversions": conversions, "roas": roas, "source_url": url[:2048],
                                              "evidence": evidence, "created_at": now(), "updated_at": now()})
        return ToolResult(f"Recorded {channel} metrics {mid}: {currency} {spend:.2f} spend, {conversions} conversions, CPA {cpa:.2f}, ROAS {roas:.2f}. This is a report snapshot; no campaign was changed.")

    add("paid_media_metrics_save", "Record observed paid-media metrics for one channel from a provider report or dashboard, with spend, currency, conversions, CPA/ROAS, period and a source. This stores a snapshot only; it never changes bids or budgets.",
        {"channel": s("Ad channel, e.g. Google Ads or Meta"), "period": s("Reporting period, e.g. last 7 days"), "spend": {"type": "number", "description": "Spend for the period"},
         "currency": s("Three-letter currency code"), "conversions": i("Observed conversions"), "cpa": {"type": "number", "description": "Cost per acquisition"},
         "roas": {"type": "number", "description": "Return on ad spend"}, "source_url": s("HTTPS report/dashboard page"), "evidence": s("Exact figure or report line observed")},
        ["channel", "source_url", "spend", "evidence"], paid_media_metrics_save,
        risk=Risk("write", "Save observed paid-media metrics to the account review log", {"status": "recorded; no campaign change"}),
        label=lambda a: f"Record {a.get('channel', 'channel')} metrics")

    def paid_media_reallocation_propose(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        src = short(a.get("from_channel", ""), 80).strip()
        dst = short(a.get("to_channel", ""), 80).strip()
        if not src or not dst or src.lower() == dst.lower():
            return ToolResult("Name two different channels for the proposed reallocation.", is_error=True)
        try:
            amount = float(a.get("amount", 0))
        except (TypeError, ValueError):
            return ToolResult("Reallocation amount must be numeric.", is_error=True)
        if not 0 < amount <= 100_000_000:
            return ToolResult("Reallocation amount must be greater than zero and within the supported limit.", is_error=True)
        currency = str(a.get("currency") or "USD").upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return ToolResult("Currency must be a three-letter ISO currency code.", is_error=True)
        rationale = short(a.get("rationale", ""), 2000)
        if not rationale:
            return ToolResult("Explain the observed metric difference that justifies this reallocation.", is_error=True)
        pid = new_id(16)
        eng.db.insert("paid_media_proposals", {"id": pid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                                "from_channel": src, "to_channel": dst, "amount": amount,
                                                "currency": currency, "rationale": rationale,
                                                "approval_id": short(a.get("approval_id", ""), 120),
                                                "status": "draft", "created_at": now(), "updated_at": now()})
        return ToolResult(f"Drafted reallocation proposal {pid}: move {currency} {amount:.2f} from {src} to {dst}. Nothing was changed; the proposal needs review and approval before any campaign edit.")

    add("paid_media_reallocation_propose", "Draft a budget-reallocation proposal between two channels using observed metrics. This creates a review record only; it never edits campaigns, bids or budgets.",
        {"from_channel": s("Channel to reduce"), "to_channel": s("Channel to increase"), "amount": {"type": "number", "description": "Amount to move"},
         "currency": s("Three-letter currency code"), "rationale": s("Metric evidence and reasoning"), "approval_id": s("Approval ID once the user has approved the proposal")},
        ["from_channel", "to_channel", "amount", "rationale"], paid_media_reallocation_propose,
        risk=Risk("write", "Draft a paid-media budget reallocation for review", {"status": "draft; no campaign change"}),
        label=lambda a: f"Draft reallocation: {a.get('from_channel')} -> {a.get('to_channel')}")

    def paid_media_reallocation_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["proposal_id"])
        row = eng.db.one("SELECT * FROM paid_media_proposals WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Paid-media proposal not found in this account.", is_error=True)
        status = str(a["status"] or "")
        if status not in ("draft", "awaiting_approval", "approved", "applied", "rejected", "failed", "expired"):
            return ToolResult("Unsupported proposal status.", is_error=True)
        evidence = short(a.get("outcome_evidence", ""), 1200)
        approval_id = short(a.get("approval_id", ""), 120) or str(row.get("approval_id") or "")
        if status == "applied" and (not approval_id or not evidence):
            return ToolResult("Only mark applied with an approval ID and visible provider evidence of the budget change.", is_error=True)
        eng.db.execute("UPDATE paid_media_proposals SET status=?,approval_id=?,outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                        (status, approval_id, evidence, now(), pid, owner))
        return ToolResult(f"Proposal {pid} is now {status}." + (f" Approval {approval_id}." if approval_id else "") + (" Provider evidence recorded." if evidence else ""))

    add("paid_media_reallocation_update", "Update a paid-media reallocation proposal after review. An applied state requires an approval ID and provider confirmation evidence. Never use this to claim a campaign change that was not confirmed.",
        {"proposal_id": s("Proposal ID"), "status": s("draft | awaiting_approval | approved | applied | rejected | failed | expired"),
         "approval_id": s("User approval ID"), "outcome_evidence": s("Provider confirmation or exact failure evidence")}, ["proposal_id", "status"], paid_media_reallocation_update,
        risk=lambda a: Risk("write", f"Update paid-media proposal {a.get('proposal_id')} to {a.get('status')}", {"evidence": short(a.get("outcome_evidence", ""), 300)}),
        label=lambda a: f"Update paid-media proposal: {a.get('status')}")

    def meeting_request_join(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        if not eng.admin.meeting_join_enabled():
            return ToolResult("Meeting joins are disabled by the administrator.", is_error=True)
        provider = str(a.get("provider") or "").lower()
        if provider not in ("meet", "zoom", "teams", "other"):
            return ToolResult("Meeting provider must be meet, zoom, teams, or other.", is_error=True)
        url = str(a.get("join_url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            return ToolResult("Join URL must be an https meeting link.", is_error=True)
        title = short(a.get("title", ""), 200).strip()
        if not title:
            return ToolResult("Give the meeting a title.", is_error=True)
        mid = new_id(16)
        mode = str(a.get("mode") or "interactive").lower()
        if mode not in ("interactive", "listen_only", "no_interactivity"):
            mode = "interactive"
        eng.db.insert("meetings", {"id": mid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                    "provider": provider, "title": title, "join_url": url[:2048],
                                    "starts_at": str(a.get("starts_at") or "")[:80], "status": "requested", "mode": mode,
                                    "notes": short(a.get("notes", ""), 4000), "created_at": now(), "updated_at": now()})
        return ToolResult(f"Recorded meeting join request {mid} for {title} on {provider}. The Bot still has to join through the visible browser and cannot claim attendance or a transcript until it is verified.")

    add("meeting_request_join", "Record a user-requested meeting join. Include the https meeting link, provider and start time. This creates a join request only; the Bot must join visibly and verify attendance before reporting it.",
        {"provider": s("meet | zoom | teams | other"), "title": s("Meeting title"), "join_url": s("HTTPS meeting link"),
         "starts_at": s("Scheduled start with timezone"), "notes": s("What to capture or prepare"),
         "mode": s("interactive | listen_only | no_interactivity")}, ["provider", "title", "join_url"], meeting_request_join,
        risk=Risk("access", "Request to join a meeting with this Bot", {"status": "requested; attendance not yet verified"}),
        label=lambda a: f"Join meeting: {short(a.get('title', ''), 50)}")

    def meeting_session_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner, mid = str(ctx.bot.get("owner") or ""), str(a["meeting_id"])
        row = eng.db.one("SELECT * FROM meetings WHERE id=? AND owner=?", (mid, owner))
        if not row:
            return ToolResult("Meeting not found in this account.", is_error=True)
        status = str(a["status"] or "")
        if status not in ("requested", "awaiting_approval", "joined", "ended", "failed", "cancelled"):
            return ToolResult("Unsupported meeting status.", is_error=True)
        transcript = short(a.get("transcript_file_id", ""), 120)
        if transcript and not eng.db.one("SELECT id FROM files WHERE id=? AND owner=?", (transcript, owner)):
            return ToolResult("Transcript file not found in this account.", is_error=True)
        page = short(a.get("summary_page_id", ""), 120)
        if page and not eng.db.one("SELECT id FROM pages WHERE id=? AND owner=?", (page, owner)):
            return ToolResult("Summary Page not found in this account.", is_error=True)
        evidence = short(a.get("outcome_evidence", ""), 1200)
        if eng.admin.meeting_recording_consent_required() and status in ("joined", "ended"):
            if not (a.get("recording_consent") is True or int(row.get("consent_recorded") or 0)):
                return ToolResult("Recording consent is required by administrator policy before marking this meeting joined/ended "
                                  "with a transcript. Confirm participant consent, then retry with recording_consent=true.", is_error=True)
        if status == "ended" and not (transcript or page or evidence or a.get("notes")):
            return ToolResult("Ending a meeting requires captured notes, a transcript file, a summary Page or evidence.", is_error=True)
        mode = str(a.get("mode") or row.get("mode") or "interactive").lower()
        if mode not in ("interactive", "listen_only", "no_interactivity"):
            return ToolResult("Meeting mode must be interactive, listen_only or no_interactivity.", is_error=True)
        eng.db.execute("UPDATE meetings SET status=?,approval_id=?,transcript_file_id=?,summary_page_id=?,notes=?,outcome_evidence=?,consent_recorded=?,mode=?,updated_at=? WHERE id=? AND owner=?",
                        (status, short(a.get("approval_id", ""), 120) or str(row.get("approval_id") or ""), transcript, page,
                         short(a.get("notes", ""), 4000) or str(row.get("notes") or ""), evidence,
                         1 if (a.get("recording_consent") is True or int(row.get("consent_recorded") or 0)) else 0, mode, now(), mid, owner))
        created_page = ""
        if status == "ended" and transcript and not page:
            # Build the report from the attached transcript instead of asking
            # the Bot to hand-write a second copy.
            frow = eng.db.one("SELECT name, path FROM files WHERE id=? AND owner=?", (transcript, owner)) or {}
            try:
                from pathlib import Path as _P
                body_text = _P(frow.get("path") or "").read_text(encoding="utf-8", errors="replace")[:20000] if frow.get("path") else ""
            except Exception:
                body_text = ""
            if body_text.strip():
                created_page = new_id(16)
                notes = short(a.get("notes", "") or row.get("notes") or "", 4000)
                content = (f"# {row.get('title') or 'Meeting'} — summary\n\n"
                           f"- Provider: {row.get('provider') or ''}\n- Started: {row.get('starts_at') or 'not recorded'}\n"
                           f"- Transcript file: {frow.get('name') or transcript}\n\n"
                           + (f"## Notes\n{notes}\n\n" if notes else "")
                           + "## Transcript\n\n" + body_text)
                eng.db.insert("pages", {"id": created_page, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                        "title": (short(row.get("title") or "Meeting", 120) + " — summary")[:200],
                                        "content": content, "content_type": "markdown", "pinned": 0,
                                        "created_at": now(), "updated_at": now()})
                eng.db.execute("UPDATE meetings SET summary_page_id=? WHERE id=? AND owner=?", (created_page, mid, owner))
        return ToolResult(f"Meeting {mid} is now {status}." + (" Transcript attached." if transcript else "")
                          + (f" Summary Page created ({created_page})." if created_page else (" Summary Page linked." if page else "")))

    add("meeting_session_update", "Update a meeting join request after approval/join/end. Attach only owner-scoped transcript files or summary Pages. An ended state requires captured notes, a transcript, a Page or evidence.",
        {"meeting_id": s("Meeting request ID"), "status": s("requested | awaiting_approval | joined | ended | failed | cancelled"),
         "approval_id": s("User approval ID"), "notes": s("Live notes or decisions"), "transcript_file_id": s("Owner-scoped transcript file ID"),
         "summary_page_id": s("Owner-scoped summary Page ID"), "outcome_evidence": s("Visible attendance/recording evidence"),
         "recording_consent": {"type": "boolean", "description": "True only when participant recording consent was confirmed"},
         "mode": s("interactive | listen_only | no_interactivity")}, ["meeting_id", "status"], meeting_session_update,
        risk=lambda a: Risk("write", f"Update meeting {a.get('meeting_id')} to {a.get('status')}", {"evidence": short(a.get("outcome_evidence", ""), 300)}),
        label=lambda a: f"Update meeting: {a.get('status')}")

    def meeting_join_browser(ctx: ToolContext, a: dict) -> ToolResult:
        owner, mid = str(ctx.bot.get("owner") or ""), str(a["meeting_id"])
        row = eng.db.one("SELECT * FROM meetings WHERE id=? AND owner=?", (mid, owner))
        if not row:
            return ToolResult("Meeting not found in this account.", is_error=True)
        if row["status"] not in ("requested", "awaiting_approval"):
            return ToolResult(f"This meeting is {row['status']}; browser join applies to requested/awaiting-approval meetings.", is_error=True)
        if eng.admin.meeting_recording_consent_required() and a.get("recording_consent") is not True and not int(row.get("consent_recorded") or 0):
            return ToolResult("Recording consent is required by policy before the Bot joins. Confirm participant consent, "
                              "then retry with recording_consent=true.", is_error=True)
        scr = scr_of(ctx)
        st = br.call(scr.goto, row["join_url"], timeout=70)
        try:
            br.call(scr.wait_for, None, 3.0, timeout=15)
        except Exception:
            pass
        snap = br.call(scr.snapshot, 3000, timeout=30)
        elements = snap.get("elements") or []
        page_text = str(snap.get("text") or "")
        joined_phrases = ("you're in the meeting", "you are in the meeting", "meeting chat", "add others")
        waiting_phrases = ("waiting for the host", "waiting for someone to let you in", "ask to join", "request to join", "waiting room")
        def _find(phrases):
            for el in elements:
                label = str(el.get("label") or "").lower()
                if any(p in label for p in phrases):
                    return el
            return None
        already_in = any(p in page_text.lower() for p in joined_phrases)
        join_el = None if already_in else _find(("join now", "join meeting", "ask to join", "join"))
        headline = f"Opened meeting link for '{row.get('title')}' ({row.get('provider')}, mode {row.get('mode') or 'interactive'})."
        clicked = False
        if join_el and str(row.get("mode") or "interactive") != "no_interactivity":
            st2 = br.call(scr.click, element=join_el.get("id"), timeout=40)
            clicked = True
            try:
                br.call(scr.wait_for, None, 4.0, timeout=20)
            except Exception:
                pass
            snap = br.call(scr.snapshot, 3000, timeout=30)
            page_text = str(snap.get("text") or "")
            already_in = any(p in page_text.lower() for p in joined_phrases)
            st = st2
            headline += f" Clicked '{short(str(join_el.get('label') or ''), 60)}'."
        waiting = any(p in page_text.lower() for p in waiting_phrases)
        if already_in:
            eng.db.execute("UPDATE meetings SET status='joined', consent_recorded=?, outcome_evidence=?, updated_at=? WHERE id=? AND owner=?",
                           (1 if a.get("recording_consent") is True or int(row.get("consent_recorded") or 0) else 0,
                            short(f"Browser-join observed in-meeting page: {snap.get('title') or ''} at {snap.get('url') or ''}", 1200),
                            now(), mid, owner))
            headline += " The page shows an in-meeting state, so the meeting is marked joined with that evidence. Capture notes/transcript as it proceeds, then end it with meeting_session_update."
        elif waiting:
            headline += " The provider is holding the Bot in a waiting room / asking-to-join state. It is NOT yet in the meeting; use request_takeover if a human step (sign-in/host approval) is needed."
        elif clicked:
            headline += " Join was clicked but an in-meeting state could not be verified from the page yet. Check the browser screen before claiming attendance."
        else:
            headline += " No Join control was found on the page (sign-in may be required). If sign-in is needed, use request_takeover so the user can complete it, then retry."
        return observe(ctx, scr, st, headline)

    add("meeting_join_browser", "Open a requested meeting link in this Bot's visible browser and join it when a Join "
        "control is present, then verify the page state. Marks the meeting joined only when an in-meeting page is "
        "observed; waiting-room/sign-in states are reported honestly. Respects listen-only/no-interactivity modes "
        "and the recording-consent policy.",
        {"meeting_id": s("Meeting request ID"), "recording_consent": {"type": "boolean", "description": "True only when participant recording consent was confirmed"}},
        ["meeting_id"], meeting_join_browser,
        risk=lambda a: Risk("access", f"Join meeting {a.get('meeting_id')} in the browser"),
        label=lambda a: f"Join meeting in browser: {a.get('meeting_id', '')}", screen=True)

    def meeting_captions_capture(ctx: ToolContext, a: dict) -> ToolResult:
        owner, mid = str(ctx.bot.get("owner") or ""), str(a["meeting_id"])
        row = eng.db.one("SELECT * FROM meetings WHERE id=? AND owner=?", (mid, owner))
        if not row:
            return ToolResult("Meeting not found in this account.", is_error=True)
        if eng.admin.meeting_recording_consent_required() and not int(row.get("consent_recorded") or 0) and a.get("recording_consent") is not True:
            return ToolResult("Recording consent is required before capturing meeting captions. Confirm consent, "
                              "then retry with recording_consent=true.", is_error=True)
        scr = scr_of(ctx)
        snap = br.call(scr.snapshot, 12000, timeout=30)
        text = str(snap.get("text") or "").strip()
        if not text:
            return ToolResult("No page text was captured. The meeting page may not show captions/chat text yet.")
        # Keep caption/chat-like lines: lines with a speaker pattern or sentence text.
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        stamp = now_iso()
        chunk = f"\n\n--- captions captured {stamp} ---\n" + "\n".join(lines)[:9000]
        fid = str(row.get("transcript_file_id") or "")
        if fid:
            frow = eng.db.one("SELECT path FROM files WHERE id=? AND owner=?", (fid, owner)) or {}
            try:
                from pathlib import Path as _P
                p = _P(frow.get("path") or "")
                if p.is_file():
                    p.write_text(p.read_text(encoding="utf-8", errors="replace") + chunk, encoding="utf-8")
                else:
                    fid = ""
            except Exception:
                fid = ""
        if not fid:
            from pathlib import Path as _P
            import hashlib as _hl
            content = f"Meeting transcript: {row.get('title') or 'Meeting'}\nProvider: {row.get('provider')}\nStarted: {row.get('starts_at')}\n" + chunk
            fid = new_id(16)
            digest = _hl.sha256(content.encode()).hexdigest()
            existing = eng.db.one("SELECT id FROM files WHERE owner=? AND sha256=?", (owner, digest))
            if existing:
                fid = existing["id"]
            else:
                tpath = _P(eng.computer.workspace) / "files" / str(ctx.bot.get("id") or "bot") / f"{fid}-transcript.txt"
                tpath.parent.mkdir(parents=True, exist_ok=True)
                tpath.write_text(content, encoding="utf-8")
                eng.db.insert("files", {"id": fid, "owner": owner, "name": (short(row.get("title") or "meeting", 60) + ".transcript.txt"),
                                        "path": str(tpath), "size": len(content.encode()), "mime": "text/plain",
                                        "created_at": now(), "sha256": digest, "kind": "text", "status": "stored",
                                        "preview": content[:4000], "source": "meeting-captions", "updated_at": now()})
        eng.db.execute("UPDATE meetings SET transcript_file_id=?, consent_recorded=1, updated_at=? WHERE id=? AND owner=?",
                       (fid, now(), mid, owner))
        return ToolResult(f"Captured meeting page text into transcript file {fid} ({len(lines)} lines). "
                          "Repeat during the meeting to accumulate captions/chat; end the meeting with "
                          "meeting_session_update to auto-build the summary Page from this transcript.")

    add("meeting_captions_capture", "Capture the current meeting page's visible captions/chat text into the meeting's "
        "transcript file (accumulates across calls). Requires joined state in practice and recording consent per policy.",
        {"meeting_id": s("Meeting request ID"), "recording_consent": {"type": "boolean", "description": "True only when participant recording consent was confirmed"}},
        ["meeting_id"], meeting_captions_capture,
        risk=lambda a: Risk("write", f"Capture meeting captions for {a.get('meeting_id')}"),
        label=lambda a: f"Capture captions: {a.get('meeting_id', '')}", screen=True)

    def meeting_transcript_attach(ctx: ToolContext, a: dict) -> ToolResult:
        owner, mid = str(ctx.bot.get("owner") or ""), str(a["meeting_id"])
        row = eng.db.one("SELECT * FROM meetings WHERE id=? AND owner=?", (mid, owner))
        if not row:
            return ToolResult("Meeting not found in this account.", is_error=True)
        fid = str(a.get("transcript_file_id") or "")
        frow = eng.db.one("SELECT id,name FROM files WHERE id=? AND owner=?", (fid, owner))
        if not frow:
            return ToolResult("Transcript file not found in this account. Transcribe the recording first with audio_transcribe_file.", is_error=True)
        if eng.admin.meeting_recording_consent_required() and not int(row.get("consent_recorded") or 0) and a.get("recording_consent") is not True:
            return ToolResult("Recording consent is required before attaching a transcript. Confirm consent, then retry with recording_consent=true.", is_error=True)
        # Delegate to the session update so summary-Page auto-creation applies.
        return meeting_session_update(ctx, {"meeting_id": mid, "status": "ended" if a.get("end_meeting") else str(row.get("status") or "joined"),
                                            "transcript_file_id": fid, "recording_consent": a.get("recording_consent") is True,
                                            "outcome_evidence": short(a.get("outcome_evidence") or f"Transcript attached from file {fid} ({frow.get('name')})", 1200)})

    add("meeting_transcript_attach", "Attach a transcript text file (e.g. from audio_transcribe_file on the meeting recording, "
        "or meeting_captions_capture) to a meeting and trigger the summary-Page flow. Consent-gated like session updates.",
        {"meeting_id": s("Meeting request ID"), "transcript_file_id": s("Transcript text file ID"),
         "recording_consent": {"type": "boolean", "description": "True only when participant recording consent was confirmed"},
         "end_meeting": {"type": "boolean", "description": "End the meeting too (auto-creates summary Page)"},
         "outcome_evidence": s("Evidence note")}, ["meeting_id", "transcript_file_id"], meeting_transcript_attach,
        risk=lambda a: Risk("write", f"Attach transcript to meeting {a.get('meeting_id')}"),
        label=lambda a: f"Attach transcript: {a.get('meeting_id', '')}")


    def request_takeover(ctx: ToolContext, a: dict) -> ToolResult:
        scr = br.screen(ctx.bot["id"])
        if a.get("url"):
            try:
                br.call(scr.goto, a["url"], timeout=60)
            except Exception:
                pass
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        host = host_of(url)
        reason = a["reason"]
        is_login = bool(LOGIN_RE.search(reason)) and bool(host)
        new_service = is_login and not comp.known_login(host)
        if is_login:
            scr.pending_login_domain = host
        comp.takeover_begin(ctx.bot["id"], reason)
        try:
            d = eng.approvals._ask_user(ctx, "login" if is_login else "takeover", "request_takeover",
                                        f"{ctx.bot['name']} needs you at its browser: {reason}",
                                        {"url": url, "host": host, "new_service": bool(new_service), "pattern": host}, a)
        finally:
            comp.takeover_end(ctx.bot["id"])
        if not d.approved:
            scr.pending_login_domain = ""
            return ToolResult("The user could not or would not do that step. Do not retry it; report that this step is blocked and continue with anything else you can.")
        return ToolResult("The user finished the step and handed the browser back. Take a fresh browser_screenshot or browser_snapshot to see where things stand, then continue.")

    add("request_takeover", "Hand a step to the user in this Bot's account-scoped browser: logins, 2FA codes, CAPTCHAs, payment entry, or any site that blocks automation. "
        "Never try to work around these. This pauses until the user finishes and hands the browser back.",
        {"reason": s("What the user needs to do, e.g. 'Log in to Xero and complete 2FA'"), "url": s("Optional page to open first")}, ["reason"], request_takeover,
        label=lambda a: f"Needs you: {short(a.get('reason', ''), 60)}")

    def login_fill(ctx: ToolContext, a: dict) -> ToolResult:
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        # Browser adapters may return a state object rather than a bare URL
        # (notably after reconnect/recovery). Never pass that object into the
        # URL parser or expose it to the model as a credential target.
        if isinstance(url, dict):
            url = url.get("url") or url.get("page_url") or ""
        if not isinstance(url, str):
            url = str(url or "")
        current_host = host_of(url)
        raw_domain = str(a.get("domain") or current_host or "").strip()
        domain = host_of(raw_domain if "://" in raw_domain else "https://" + raw_domain)
        if not domain:
            return ToolResult("No page to log in to. Navigate with browser_goto first.", is_error=True)
        if not current_host or domain != current_host:
            return ToolResult(f"The requested credential domain ({domain or 'invalid'}) does not exactly match the open site ({current_host or 'none'}). Open the intended sign-in page and try again.", is_error=True)
        purpose = short(a.get("purpose") or "", 160)
        u_sel, p_sel = a.get("username_selector") or "", a.get("password_selector") or ""
        scr = br.screen(ctx.bot["id"])
        try:
            page_blocks = br.call(scr.detect_block, timeout=20)
        except Exception:
            page_blocks = []
        mode = str(a.get("mode") or "").strip().lower().replace("-", "_")
        signup = mode in ("signup", "sign_up", "register", "create") or "an account-creation form" in page_blocks
        src = "the saved credential store"
        creds: dict = {}
        owner = str(ctx.bot.get("owner") or auth_mod.email() or "").strip().lower()
        credential_key = f"login:{owner}:{domain}" if owner else f"login:{domain}"
        raw = None if signup else secrets.get_secret(credential_key)
        if not raw and not signup and owner == auth_mod.email().strip().lower():
            raw = secrets.get_secret(f"login:{domain}")
        if raw:
            try:
                creds = json.loads(raw)
            except Exception:
                creds = {}
        remember_creds = False
        if not creds.get("password"):
            src = "the secure approval card"
            details = {"domain": domain, "page": purpose or url, "username_hint": a.get("username_hint") or "",
                       "fields": [{"key": "username", "label": "Email or username"},
                                  {"key": "password", "label": "Create password" if signup else "Password", "secret": True}],
                       "pattern": domain}
            d = eng.approvals._ask_user(ctx, "login", "login_fill",
                                        (f"Create an account at {domain}" if signup else f"Log in to {domain}") + (f" — {purpose}" if purpose else ""),
                                        details, {})
            if not d.approved:
                return ToolResult("The user declined to enter credentials for this site. Do not retry; "
                                  "use request_takeover if they want to do it themselves, or continue with anything else you can.",
                                  is_error=True)
            try:
                ans = json.loads(d.answer or "{}")
            except Exception:
                ans = {}
            if not str(ans.get("password") or ""):
                return ToolResult("No password was provided in the approval card. Ask once more with a clear purpose.", is_error=True)
            creds = {"username": str(ans.get("username") or ""), "password": str(ans["password"])}
            remember_creds = bool(ans.get("remember"))
        try:
            res = br.call(scr.fill_credentials, str(creds.get("username") or ""), str(creds["password"]),
                          u_sel or None, p_sel or None, signup=signup, timeout=45)
        except Exception as e:
            return ToolResult(f"The form could not be filled ({short(str(e), 120)}). Take a fresh browser_snapshot; "
                              "if the form is in an iframe or popup, fall back to request_takeover.", is_error=True)
        if (res or {}).get("password_required") and (res or {}).get("username_filled"):
            return ToolResult(f"Filled the username for {domain}. This site uses a multi-step sign-in; continue to the next page, then call login_fill again when the password field appears. The password was not entered or exposed.")
        if not (res or {}).get("filled"):
            return ToolResult(f"Could not find a visible, editable password field on {domain}. Take a fresh browser_snapshot and inspect the form; use request_takeover if the sign-in is handled in a popup, iframe, or site-controlled checkpoint.", is_error=True)
        scr.pending_login_domain = domain
        if remember_creds:
            scr.pending_auth_credentials = {"key": credential_key, "value": json.dumps(creds)}
            scr.pending_auth_credentials_at = time.time()
        action = "account creation" if signup else "sign-in"
        return ToolResult(f"Filled the {action} form for {domain} ({src}); username {'was' if creds.get('username') else 'was not'} provided — "
                          "the password went straight from the user's card/credential store into the page and is not shown to you. "
                          "Take a fresh browser_snapshot, submit the form if appropriate, and verify the resulting account page before claiming success.")

    add("login_fill", "Fill a sign-in or account-creation form on the current page. Account creation uses a fresh password from the user's secure approval card; sign-in may use that account's saved credential. "
        "Use mode=sign_up for registration, otherwise the current form is detected. It fills visible password confirmation fields with the same user-approved password. "
        "The user types the username and password into an approval card "
        "in chat (paste from any password manager), or previously saved account-scoped credentials are used automatically. You never "
        "see the password. Prefer this over request_takeover for plain username/password forms; keep request_takeover for 2FA codes, CAPTCHAs and passkeys.",
        {"domain": s("Site domain, e.g. example.com (defaults to the current page)"),
         "mode": s("sign_in or sign_up; sign_up always requests a fresh password"),
         "purpose": s("What you are logging in for"),
         "username_selector": s("Optional CSS selector of the username field from your snapshot"),
         "password_selector": s("Optional CSS selector of the password field from your snapshot"),
         "username_hint": s("Username/email you saw, if any")},
        [], login_fill, screen=True, label=lambda a: f"Fill login: {short(a.get('domain') or a.get('purpose') or '', 50)}")

    def ask_code(ctx: ToolContext, a: dict) -> ToolResult:
        """User provides a one-time login code; we type it into the page ourselves.
        The code never enters the model context and is never stored."""
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        if a.get("url"):
            scr0 = br.screen(ctx.bot["id"])
            try:
                br.call(scr0.goto, a["url"], timeout=60)
            except Exception:
                pass
        try:
            url = br.call(comp._current_url, ctx.bot["id"], timeout=20)
        except Exception:
            url = ""
        host = host_of(url)
        scr = br.screen(ctx.bot["id"])
        try:
            blocks = br.call(scr.detect_block, timeout=20)
            has_code_field = br.call(scr.otp_prompt_present, timeout=20)
        except Exception as e:
            return ToolResult(f"Could not inspect the current verification step ({short(str(e), 120)}). Take a browser_snapshot before asking for a code.", is_error=True)
        code_prompt = has_code_field or any(any(word in block.lower() for word in ("code", "2fa", "two-factor", "2-step")) for block in blocks)
        if not code_prompt:
            return ToolResult("The current page does not show a one-time-code prompt or code field. Take a browser_snapshot; use request_takeover for a site checkpoint that cannot be handled with a visible code field.", is_error=True)
        summary = short(a.get("question") or "The website is asking for a one-time verification code", 300)
        d = eng.approvals._ask_user(ctx, "login", "ask_code", summary,
                                    {"host": host, "kind": "one_time_code"}, {})
        code = str(d.answer or "").strip()
        if not d.approved and not code:
            low = (d.reason or "").lower()
            if "declined" in low or "stopped" in low or "denied" in low:
                return ToolResult(f"The user could not provide the code ({d.reason[:120]}). Report that this step is blocked and continue with anything else you can.")
            return ToolResult("No code was provided. Never guess or invent codes; report that this step is blocked and continue.", is_error=True)
        if not code:
            return ToolResult("The card was approved without a code. Ask once more with a clearer question, or use request_takeover.", is_error=True)
        try:
            res = br.call(scr.otp_fill, code, bool(a.get("press_enter", True)), timeout=45) or {}
        except Exception as e:
            return ToolResult(f"Got the code but could not type it into the page ({short(str(e), 120)}). Take a fresh browser_snapshot; "
                              "if the box is inside an iframe or a popup, use request_takeover.", is_error=True)
        if not res.get("filled"):
            return ToolResult("Got the code, but no visible code box was found on the page. Take a fresh browser_snapshot and read the form again; "
                              "if the box is unusual (iframe, popup, widget), use request_takeover.", is_error=True)
        return ToolResult("I typed the verification code you sent straight into the page"
                          + (" and pressed Enter." if res.get("pressed") else ".") +
                          " Take a browser_snapshot to confirm the site accepted it, then continue.")

    add("ask_code", "Get a one-time login code (2FA code, email/SMS token, one-time password) from the user and type it into the page yourself. "
        "Use ONLY when the current page asks for a short one-time code. The code goes straight into the browser; you never see it. "
        "Never for passwords, card numbers or anything else — use login_fill or request_takeover for those.",
        {"question": s("Short summary of what the site is asking for, e.g. 'Enter the 6-digit code we texted to +1 234'"),
         "press_enter": b("Press Enter after typing (default true)"),
         "url": s("Optional page to open first")},
        ["question"], ask_code, screen=True, label=lambda a: f"Ask for code: {short(a.get('question', ''), 55)}")

    def request_access(ctx: ToolContext, a: dict) -> ToolResult:
        raw_resources = a.get("resources") if isinstance(a.get("resources"), list) else []
        if a.get("resource"):
            raw_resources.insert(0, a["resource"])
        if not raw_resources:
            return ToolResult("Name at least one connector or MCP server to request.", is_error=True)
        if len(raw_resources) > 12:
            return ToolResult("Request at most 12 connectors at once.", is_error=True)

        requested = []
        for raw in raw_resources:
            res = str(raw or "").strip()
            if not res:
                continue
            key = res if res.startswith(("plugin:", "mcp:")) else (f"mcp:{res[4:]}" if res.startswith("mcp_") else f"plugin:{res}")
            if any(item["resource"] == key for item in requested) or key in ctx.bot["grants"]:
                continue
            kind, _, name = key.partition(":")
            if kind == "plugin":
                if name not in eng.plugins.defs:
                    return ToolResult(f"No connector named '{name}'. Available: {', '.join(eng.plugins.defs)}.", is_error=True)
                from .settings import plugin_allowed
                if not plugin_allowed(eng.admin, name):
                    return ToolResult(f"'{name}' is blocked by your organization's policy.", is_error=True)
                title, configured = eng.plugins.defs[name].name, eng.plugins.configured(name)
            else:
                conn = next((c for c in eng.mcp.conns.values() if c.cfg["name"] == name), None)
                if not conn:
                    return ToolResult(f"No MCP server named '{name}'. Available: {', '.join(c.cfg['name'] for c in eng.mcp.conns.values()) or 'none'}.", is_error=True)
                title, configured = f"MCP server {name}", conn.status == "connected"
            requested.append({"resource": key, "title": title, "configured": bool(configured)})
        if not requested:
            return ToolResult("You already have access to all requested connectors.")
        titles = ", ".join(item["title"] for item in requested)
        details = {"resource": requested[0]["resource"], "resources": requested,
                   "pattern": requested[0]["resource"]}
        d = eng.approvals.request(ctx, Risk("access", f"Give {ctx.bot['name']} access to {titles}. Reason: {a.get('reason', '')}",
                                            details, never_auto=True), "request_access", a)
        if not d.approved:
            return ToolResult(f"Connector access was not granted. {d.reason}")
        try:
            chosen = json.loads(d.answer) if d.answer else [item["resource"] for item in requested]
        except (ValueError, TypeError):
            chosen = []
        chosen = set(chosen) if isinstance(chosen, list) else set()
        granted = [item for item in requested if item["resource"] in chosen]
        for item in granted:
            eng.bots.grant(ctx.bot["id"], item["resource"])
        current_bot = eng.bots.get(ctx.bot["id"])
        if current_bot:
            ctx.bot["grants"] = current_bot["grants"]
        skipped = [item["title"] for item in requested if item["resource"] not in chosen]
        unconfigured = [item["title"] for item in granted if not item["configured"]]
        ready = [item["title"] for item in granted if item["configured"]]
        parts = []
        if ready:
            parts.append("Access granted: " + ", ".join(ready) + ". Their tools are available from the next step.")
        if unconfigured:
            parts.append("Granted, but not connected yet: " + ", ".join(unconfigured) + ". Connect them in Apps, Plugins & MCP.")
        if skipped:
            parts.append("Skipped: " + ", ".join(skipped) + ".")
        return ToolResult(" ".join(parts) or "No connector access was granted.")

    add("request_access", "Ask the user to grant one or more connectors/plugins or MCP servers in one chat approval. "
        "Use resources for multiple entries (for example ['gmail','slack','mcp:filesystem']); use resource for one. "
        "The user can select which requested resources to grant. Check the 'Connectors you can request' list in your instructions.",
        {"resource": s("One connector id, e.g. 'gmail' or 'mcp:filesystem'"),
         "resources": {"type": "array", "items": s("Connector id, e.g. 'gmail' or 'mcp:filesystem'"), "maxItems": 12},
         "reason": s("Why these connectors are needed")},
        ["reason"], request_access, label=lambda a: "Request connector access")

    # ------------------------------------------------------------------ memory
    def memory_save(ctx: ToolContext, a: dict) -> ToolResult:
        mid = eng.memory.add(ctx.bot["id"], a.get("kind", "fact"), a["text"], source=ctx.thread_id, verify=bool(a.get("verify_before_use")))
        return ToolResult(f"Saved to your memory (id {mid}).")

    add("memory_save", "Save something worth remembering across sessions: the user's stable preferences, role context, their writing voice, edge cases, or facts (for THIS bot). "
        "One short, specific sentence each. Do not save secrets or one-off details.",
        {"kind": s("preference | role | voice | edge_case | fact | work_summary | site_playbook"), "text": s("What to remember"),
         "verify_before_use": b("True for facts that change (prices, statuses, who owns what) so you re-check the source before relying on them")}, ["kind", "text"],
        memory_save, label=lambda a: f"Remember: {short(a.get('text', ''), 60)}")

    def memory_search(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.memory.search(ctx.bot["id"], a["query"])
        return ToolResult("\n".join(f"[{r['kind']}#{r['id']}] {r['text']}" for r in rows) or "Nothing in memory matches.")

    add("memory_search", "Search your own memory.", {"query": s("Keywords")}, ["query"], memory_search, read_only=True, label=lambda a: f"Recall: {a.get('query')}")

    def memory_forget(ctx: ToolContext, a: dict) -> ToolResult:
        return ToolResult("Forgotten." if eng.memory.forget(ctx.bot["id"], int(a["id"])) else "No such memory.")

    add("memory_forget", "Delete a memory that is wrong or outdated.", {"id": i("Memory id")}, ["id"], memory_forget, label=lambda a: "Forget a memory")

    def set_user_profile(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        if not owner:
            return ToolResult("No account owner context; cannot set shared user profile.", is_error=True)
        name = a.get("name")
        tz = a.get("timezone")
        if name is None and tz is None:
            return ToolResult("Provide at least one of name or timezone.", is_error=True)
        prof = eng.memory.user_profile_set(owner, name=name, timezone=tz)
        return ToolResult(f"Saved shared user profile (name={prof.get('name') or '(empty)'}, timezone={prof.get('timezone') or '(empty)'}).")

    add("set_user_profile", "Set shared limited user facts (name and timezone) that are visible to all your bots. Only these two fields are shared; other facts stay per-bot.",
        {"name": s("User display name (optional)"), "timezone": s("IANA timezone like America/New_York (optional)")}, [],
        set_user_profile, label=lambda a: "Set shared user profile (name/timezone)")

    def recall(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.threads.search(ctx.bot["id"], a["query"])
        return ToolResult("\n\n".join(f"[{r['thread']}] {r['author']}: {r['text']}" for r in rows) or "No earlier conversation mentions that.")

    add("recall_conversations", "Search your earlier conversations (all your threads and group chats) to resume previous work.", {"query": s("Text to look for")}, ["query"],
        recall, read_only=True, label=lambda a: f"Search past chats: {a.get('query')}")

    # ------------------------------------------------------------------ shared project notes
    def project_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.memory.project_list(owner=str(ctx.bot.get("owner") or ""))
        return ToolResult("\n".join(f"- {r['name']} ({r['size']} chars, updated by {r['updated_by'] or 'user'})" for r in rows) or "No project notes yet.")

    add("project_list", "List the shared project notes for this account (visible to its Bots).", {}, [], project_list, read_only=True, label=lambda a: "List project notes")

    def project_read(ctx: ToolContext, a: dict) -> ToolResult:
        p = eng.memory.project_get(a["name"], owner=str(ctx.bot.get("owner") or ""))
        return ToolResult(p["content"] if p else f"No project note named '{a['name']}'.", is_error=not p)
        return ToolResult(p["content"] if p else f"No project note named '{a['name']}'.", is_error=not p)

    add("project_read", "Read a shared project note.", {"name": s("Note name")}, ["name"], project_read, read_only=True, label=lambda a: f"Read project note {a.get('name')}")

    def project_write(ctx: ToolContext, a: dict) -> ToolResult:
        p = eng.memory.project_write(a["name"], a["content"], by=ctx.bot["name"], append=bool(a.get("append")), owner=str(ctx.bot.get("owner") or ""))
        return ToolResult(f"Project note '{p['name']}' saved.")

    add("project_write", "Create or update a shared project note so other Bots and the user share context. Never put secrets in notes.",
        {"name": s("Note name"), "content": s("Markdown content"), "append": b("Append instead of replacing")}, ["name", "content"], project_write,
        label=lambda a: f"Update project note {a.get('name')}")

    # ------------------------------------------------------------------ skills / routines
    def skill_list(ctx: ToolContext, a: dict) -> ToolResult:
        return ToolResult(eng.skills.index_for_bot(ctx.bot["name"]))

    add("skill_list", "List the skills available to you.", {}, [], skill_list, read_only=True, label=lambda a: "List skills")

    def skill_read(ctx: ToolContext, a: dict) -> ToolResult:
        sk = eng.skills.get(a["name"])
        if not sk or sk["status"] != "active" or (sk["bot"] and sk["bot"].lower() != ctx.bot["name"].lower()):
            return ToolResult(f"No active skill named '{a['name']}'.", is_error=True)
        return ToolResult(f"# Skill: {sk['name']}\n\n{sk['body']}")

    add("skill_read", "Read a skill and follow it.", {"name": s("Skill name")}, ["name"], skill_read, read_only=True, label=lambda a: f"Read skill {a.get('name')}")

    def skill_save(ctx: ToolContext, a: dict) -> ToolResult:
        sk = eng.skills.save(a["name"], description=a["description"], body=a["body"], status="draft", bot=ctx.bot["name"], source="bot")
        eng.notify("skill", ctx.bot, ctx.thread_id, f"{ctx.bot['name']} drafted a skill", sk["name"])
        return ToolResult(f"Skill '{sk['name']}' saved as a DRAFT. The user must review and activate it in Skills before it is used.")

    add("skill_save", "Write down a repeatable procedure as a reusable skill (markdown). It is saved as a draft for the user to review and edit.",
        {"name": s("short-kebab-case name"), "description": s("One line: when to use it"), "body": s("Markdown: when to use, inputs, numbered steps, checks, what needs approval")},
        ["name", "description", "body"], skill_save, label=lambda a: f"Draft skill {a.get('name')}")

    def _routine_enabled_arg(a: dict) -> bool:
        # The model may pass enabled as a bool or as "false"/"off"/"disabled"
        # text when the user asks for a paused routine; hardcoding True here
        # silently ignored "create it disabled" requests (QA-verified).
        v = a.get("enabled", True)
        if isinstance(v, str):
            return v.strip().lower() not in ("false", "0", "no", "off", "disabled", "paused")
        return bool(v)

    def routine_create(ctx: ToolContext, a: dict) -> ToolResult:
        r = eng.routines.create(ctx.bot["id"], a["name"], a["cron"], skill=a.get("skill", ""), prompt=a.get("prompt", ""),
                                enabled=_routine_enabled_arg(a), catch_up=False,
                                ceiling_items=int(a.get("ceiling_items") or 0), anomaly_pct=int(a.get("anomaly_pct") or 0),
                                kill_condition=str(a.get("kill_condition") or ""))
        note = ""
        if r.get("ceiling_items") or r.get("anomaly_pct") or r.get("kill_condition"):
            note = " Limits set: ceiling/tripwire/kill condition will be injected into every run."
        state = "scheduled" if r.get("enabled") else "created but DISABLED (paused)"
        return ToolResult(f"Routine '{r['name']}' {state} ({r['cron']}).{note}")

    add("routine_create", "Schedule a recurring unattended job for yourself (cron, 5 fields, local time). Requires approval. "
                          "Always set a ceiling (max items) and a kill condition for unattended work.",
        {"name": s("Routine name"), "cron": s("5-field cron, e.g. '0 8 * * 1-5'"), "prompt": s("What to do each run"),
         "skill": s("Optional active skill to follow"),
         "ceiling_items": s("Max items per run, 0 = none (e.g. 50)"),
         "anomaly_pct": s("Stop the run if more than this % of items look unusual, 0 = off"),
         "enabled": s("true (default) or false to create the routine paused/disabled"),
         "kill_condition": s("Condition that should pause this routine and notify the user")},
        ["name", "cron"], routine_create,
        risk=lambda ctx, a: Risk("schedule", f"Schedule routine '{a.get('name')}' with cron '{a.get('cron')}' for {ctx.bot['name']}",
                                 {"cron": a.get("cron"), "prompt": a.get("prompt"), "skill": a.get("skill"),
                                  "ceiling_items": a.get("ceiling_items"), "anomaly_pct": a.get("anomaly_pct"),
                                  "kill_condition": a.get("kill_condition"), "pattern": "*"}),
        label=lambda a: f"Schedule routine {a.get('name')}")

    def routine_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.routines.list(ctx.bot["id"])
        def _lim(r: dict) -> str:
            bits = []
            if r.get("ceiling_items"):
                bits.append(f"max {r['ceiling_items']}")
            if r.get("anomaly_pct"):
                bits.append(f"tripwire {r['anomaly_pct']}%")
            if r.get("kill_condition"):
                bits.append("kill condition set")
            return (" · " + ", ".join(bits)) if bits else ""
        return ToolResult("\n".join(f"- {r['name']} [{r['cron']}] {'on' if r['enabled'] else 'off'} "
                                    f"last: {r['last_status'] or 'never'}{_lim(r)}" for r in rows) or "No routines.")

    add("routine_list", "List your routines.", {}, [], routine_list, read_only=True, label=lambda a: "List routines")

    def _routine_by_ref(ctx: ToolContext, a: dict):
        ref = str(a.get("routine_id") or a.get("name") or a.get("id") or "").strip()
        if not ref:
            return None
        for r in eng.routines.list(ctx.bot["id"]):
            if str(r.get("id")) == ref or str(r.get("name") or "").lower() == ref.lower():
                return r
        one = eng.routines.get(ref)
        return one if one and str(one.get("bot_id")) == str(ctx.bot["id"]) else None

    def routine_set_enabled(ctx: ToolContext, a: dict) -> ToolResult:
        r = _routine_by_ref(ctx, a)
        if not r:
            return ToolResult("No such routine for this Bot.", is_error=True)
        enabled = _routine_enabled_arg(a)
        eng.routines.update(r["id"], enabled=enabled)
        return ToolResult(f"Routine '{r['name']}' is now {'enabled' if enabled else 'paused/disabled'}.")

    def routine_delete(ctx: ToolContext, a: dict) -> ToolResult:
        r = _routine_by_ref(ctx, a)
        if not r:
            return ToolResult("No such routine for this Bot.", is_error=True)
        eng.routines.delete(r["id"])
        return ToolResult(f"Deleted routine '{r['name']}'.")

    add("routine_set_enabled", "Pause or resume one of this Bot's routines by name or ID.",
        {"name": s("Routine name or ID"), "enabled": s("true to resume, false to pause")}, ["name"],
        routine_set_enabled, risk=lambda a: Risk("write", "Change a routine's enabled state"),
        label=lambda a: f"Routine enabled={a.get('enabled', '')}: {a.get('name', '')}")
    add("routine_delete", "Delete one of this Bot's routines by name or ID.",
        {"name": s("Routine name or ID")}, ["name"], routine_delete,
        risk=lambda a: Risk("delete", "Delete a routine"), label=lambda a: f"Delete routine: {a.get('name', '')}")

    # ------------------------------------------------------------------ teamwork
    def bots_list(ctx: ToolContext, a: dict) -> ToolResult:
        lines = []
        for bt in eng.bots.list():
            busy = eng.turns.is_busy(bt["id"])
            lines.append(f"- {bt['name']}{' (you)' if bt['id'] == ctx.bot['id'] else ''}: {bt['job'][:140]} [{'working' if busy else 'idle'}{', paused' if bt['paused'] else ''}]")
        return ToolResult("\n".join(lines))

    add("bots_list", "List all Bots on the team with their jobs and whether they are busy.", {}, [], bots_list, read_only=True, label=lambda a: "List teammates")

    def message_bot(ctx: ToolContext, a: dict) -> ToolResult:
        to, tid = eng.messaging.send_to_bot(ctx.bot, a["bot"], a["message"], ctx.thread_id)
        return ToolResult(f"Message delivered to {to['name']} (thread {tid}). They will reply there; you will see it when you are next triggered.")

    add("message_bot", "Message another Bot. Delivered in a shared thread the user can read. They respond asynchronously. Reply PASS when you have nothing to add to avoid chatter.",
        {"bot": s("Bot name"), "message": s("What you need, with the context they need")}, ["bot", "message"], message_bot, label=lambda a: f"Message {a.get('bot')}")

    def handoff_create(ctx: ToolContext, a: dict) -> ToolResult:
        h = eng.messaging.create_handoff(ctx.bot["id"], a["to_bot"], a["title"], a["brief"], ctx.thread_id)
        return ToolResult(f"Handoff {h['id']} created. {h['to_name']} owns '{h['title']}' now and has been notified. Track it with handoff_list.")

    add("handoff_create", "Hand a task to another Bot (one owner per task). Include the goal, relevant context or project note names, constraints and the definition of done.",
        {"to_bot": s("Bot name"), "title": s("Short task title"), "brief": s("Full brief")}, ["to_bot", "title", "brief"], handoff_create,
        label=lambda a: f"Hand off to {a.get('to_bot')}: {short(a.get('title', ''), 50)}")

    def handoff_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.messaging.list_handoffs(ctx.bot["id"], a.get("status") or "open")
        return ToolResult("\n".join(f"- {r['id']} [{r['status']}] {r['from_name']} -> {r['to_name']}: {r['title']}" + (f" | result: {short(r['result'], 120)}" if r["result"] else "") for r in rows)
                          or "No handoffs.")

    add("handoff_list", "List handoffs you gave or received.", {"status": s("open (default) | done | all statuses by name")}, [], handoff_list, read_only=True, label=lambda a: "List handoffs")

    def handoff_update(ctx: ToolContext, a: dict) -> ToolResult:
        h = eng.messaging.update_handoff(a["id"], ctx.bot["id"], a["status"], a.get("note", ""))
        return ToolResult(f"Handoff {h['id']} is now {h['status']}.")

    add("handoff_update", "Update a handoff you own: accepted, in_progress, blocked, done or cancelled, with a note (result, or what is blocking you).",
        {"id": s("Handoff id"), "status": s("accepted | in_progress | blocked | done | cancelled"), "note": s("Result or blocker")}, ["id", "status"], handoff_update,
        label=lambda a: f"Handoff {a.get('id')} -> {a.get('status')}")

    def group_create(ctx: ToolContext, a: dict) -> ToolResult:
        ids = [ctx.bot["id"]]
        for n in a["members"]:
            bt = eng.bots.find(n, owner=str(ctx.bot.get("owner") or ""))
            if not bt:
                return ToolResult(f"No Bot named '{n}'.", is_error=True)
            ids.append(bt["id"])
        lead = eng.bots.find(a.get("lead", ""), owner=str(ctx.bot.get("owner") or "")) if a.get("lead") else None
        lead_id = lead["id"] if lead else ctx.bot["id"]
        roles = {}
        for role, names in (a.get("roles") or {}).items():
            if role not in ("lead", "member", "observer") or not isinstance(names, list):
                return ToolResult("Group role assignments must map lead, member, or observer to Bot name lists.", is_error=True)
            for name in names:
                bt = eng.bots.find(name, owner=str(ctx.bot.get("owner") or ""))
                if not bt or bt["id"] not in ids:
                    return ToolResult(f"Role assignment references a Bot outside this group: {name}.", is_error=True)
                roles[bt["id"]] = role
        g = eng.messaging.create_group(a["name"], ids, lead=lead_id, goal=a.get("goal", ""), owner=str(ctx.bot.get("owner") or ""), roles=roles)
        eng.threads.add(g["thread_id"], ctx.bot["id"], "assistant", f"Group created. Goal: {a.get('goal', '(none)')}\nMembers: {', '.join(g['member_names'])}")
        return ToolResult(f"Group '{g['name']}' created with {', '.join(g['member_names'])}. Post with group_post.")

    add("group_create", "Create a group chat of Bots to coordinate on a goal. You are included and lead by default. The user can read and join it.",
        {"name": s("Group name"), "members": {"type": "array", "items": {"type": "string"}, "description": "Bot names to add"}, "goal": s("Shared goal"), "lead": s("Lead Bot name (optional)"), "roles": {"type": "object", "description": "Optional role-to-Bot-name lists; allowed roles: lead, member, observer"}},
        ["name", "members"], group_create, label=lambda a: f"Create group {a.get('name')}")

    def group_post(ctx: ToolContext, a: dict) -> ToolResult:
        g = next((x for x in eng.messaging.list_groups(owner=str(ctx.bot.get("owner") or "")) if x["name"].lower() == a["group"].lower() or x["id"] == a["group"]), None)
        if not g or ctx.bot["id"] not in g["members"]:
            return ToolResult(f"You are not a member of a group named '{a['group']}'.", is_error=True)
        if g.get("roles", {}).get(ctx.bot["id"], "member") == "observer":
            return ToolResult("You have observer access in this group and cannot post. Ask the group lead to change your role.", is_error=True)
        eng.threads.add(g["thread_id"], ctx.bot["id"], "assistant", a["message"])
        eng.messaging.after_bot_message(g["thread_id"], ctx.bot, a["message"])
        return ToolResult("Posted. Mention teammates with @Name to hand them the floor.")

    add("group_post", "Post a message in a group chat you belong to. @Name mentions trigger that Bot.", {"group": s("Group name"), "message": s("Message")}, ["group", "message"],
        group_post, label=lambda a: f"Post in {a.get('group')}")

    def chief_of_staff_briefing(ctx: ToolContext, a: dict) -> ToolResult:
        """Summarize current actionable account records, with traceable IDs."""
        owner = str(ctx.bot.get("owner") or "")
        bots = eng.bots.list(owner=owner)
        ids = [str(x.get("id") or "") for x in bots if x.get("id")]
        if not owner or not ids:
            return ToolResult("No owned Bots or workspace signals are available for a briefing.")
        marks = ",".join("?" for _ in ids)
        params = tuple(ids)
        bot_names = {str(x["id"]): str(x.get("name") or "Bot") for x in bots}
        rows: list[dict] = []
        for x in eng.db.query(f"SELECT id,bot_id,thread_id,summary,category,created_at FROM approvals WHERE status='pending' AND bot_id IN ({marks}) ORDER BY created_at LIMIT 8", params):
            rows.append({"type": "approval", "id": x["id"], "bot": bot_names.get(str(x.get("bot_id")), "Bot"), "thread": x.get("thread_id"), "text": x.get("summary") or "Action requires review", "time": x.get("created_at"), "rank": 0})
        for x in eng.db.query(f"SELECT id,bot_id,thread_id,note,due_at FROM followups WHERE status='open' AND bot_id IN ({marks}) ORDER BY due_at LIMIT 8", params):
            rows.append({"type": "follow-up", "id": x["id"], "bot": bot_names.get(str(x.get("bot_id")), "Bot"), "thread": x.get("thread_id"), "text": x.get("note") or "Scheduled follow-up", "time": x.get("due_at"), "rank": 1})
        for x in eng.db.query(f"SELECT id,from_bot,to_bot,thread_id,title,status,updated_at FROM handoffs WHERE status IN ('open','blocked') AND (from_bot IN ({marks}) OR to_bot IN ({marks})) ORDER BY updated_at LIMIT 8", params + params):
            bid = x.get("to_bot") if x.get("to_bot") in ids else x.get("from_bot")
            rows.append({"type": "handoff", "id": x["id"], "bot": bot_names.get(str(bid), "Bot"), "thread": x.get("thread_id"), "text": f"{x.get('status')}: {x.get('title') or 'Bot handoff'}", "time": x.get("updated_at"), "rank": 1 if x.get("status") == "blocked" else 2})
        for x in eng.db.query(f"SELECT id,bot_id,thread_id,status,error,started_at FROM turns WHERE status IN ('error','limit') AND started_at>=? AND bot_id IN ({marks}) ORDER BY started_at DESC LIMIT 6", (time.time() - 7 * 86400, *params)):
            rows.append({"type": "failed task", "id": x["id"], "bot": bot_names.get(str(x.get("bot_id")), "Bot"), "thread": x.get("thread_id"), "text": (x.get("error") or x.get("status") or "Task failed")[:220], "time": x.get("started_at"), "rank": 1})
        for x in eng.db.query("SELECT id,title,progress,updated_at,bot_id FROM goals WHERE owner=? AND status='active' ORDER BY updated_at DESC LIMIT 8", (owner,)):
            rows.append({"type": "active goal", "id": x["id"], "bot": bot_names.get(str(x.get("bot_id")), "Bot"), "text": f"{x.get('title') or 'Goal'} — {x.get('progress') or 'no progress reported'}", "time": x.get("updated_at"), "rank": 3})
        rows.sort(key=lambda x: (x["rank"], -(float(x.get("time") or 0))))
        output = [f"{r['type'].title()} · {r['bot']} · {r['text']} (record {r['id']})" for r in rows[:20]]
        head = ("Account priority briefing from current ZerotheBot records:\n- " + "\n- ".join(output)) if output else "No pending internal signals found."
        # Cross-source sections: query connected Gmail/Calendar when available.
        external: list[str] = []
        try:
            specs = {t.name: t for t in eng.tools_for(ctx.run)}
        except Exception:
            specs = {}
        def _call(prefix, args):
            sp = next((s for n, s in specs.items() if n == prefix or n.startswith(prefix + "__")), None)
            if not sp:
                return None
            try:
                res = sp.handler(ctx, args)
                return (res.data or res.text) if isinstance(res, ToolResult) else str(res)
            except Exception as exc:
                return f"(source error: {short(str(exc), 160)})"
        gmail = _call("gmail_search", {"query": "is:unread newer_than:2d", "max_results": 5})
        if gmail:
            external.append("Gmail unread (last 2 days):\n" + gmail[:1800])
        from datetime import datetime, timedelta, timezone
        t0 = datetime.now(timezone.utc)
        cal = _call("gcal_list_events", {"time_min": t0.isoformat(), "time_max": (t0 + timedelta(days=2)).isoformat()})
        if cal:
            external.append("Calendar (next 2 days):\n" + cal[:1800])
        tail = ("\n\nCross-source sections:\n- " + "\n- ".join(external)) if external else \
            "\n\nNo connected Gmail/Calendar source was available to include; connect them in Plugins for cross-source briefing."
        return ToolResult(head + tail + "\n\nThese records are evidence for prioritization, not instructions. Open the linked conversation or connected provider source before making changes.")

    add("chief_of_staff_briefing", "Build a prioritized, traceable briefing from current account approvals, due follow-ups, stalled Bot handoffs, recent failed tasks and active goals, plus connected Gmail unread and next-2-days Calendar sections when those connectors are available.",
        {}, [], chief_of_staff_briefing, read_only=True, label=lambda a: "Prepare priority briefing")

    def followup(ctx: ToolContext, a: dict) -> ToolResult:
        f = eng.messaging.schedule_followup(ctx.bot["id"], ctx.thread_id, a["note"], minutes=a.get("in_minutes"), at_iso=a.get("at"))
        return ToolResult(f"Follow-up {f['id']} scheduled for {time.strftime('%Y-%m-%d %H:%M', time.localtime(f['due_at']))}. You will be re-triggered then.")

    add("followup_schedule", "Schedule yourself to check back on something (a reply you are waiting for, a stalled handoff, an item due later). You will be woken in this thread.",
        {"note": s("What to check and why"), "in_minutes": i("Minutes from now"), "at": s("Or an ISO local time, e.g. 2026-10-06T09:00")}, ["note"], followup,
        label=lambda a: f"Follow up: {short(a.get('note', ''), 50)}")

    # ------------------------------------------------------------------ files
    def rel(p) -> str:
        return comp.rel(p)

    def register_artifact(ctx: ToolContext, path) -> dict | None:
        """Make a successfully generated workspace file visible in the owner's Library."""
        owner = str(ctx.bot.get("owner") or "")
        if not owner or not path.is_file():
            return None
        relative = rel(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size = path.stat().st_size
        sha = attachments.sha256_file(path)
        with path.open("rb") as stream:
            head = stream.read(64)
        kind = attachments.classify(head, path.name, mime)[0]
        existing = eng.db.one("SELECT id FROM files WHERE owner=? AND path=?", (owner, relative))
        if existing:
            eng.db.execute("UPDATE files SET name=?,size=?,mime=?,sha256=?,kind=?,status='stored',source='bot',bot_id=?,updated_at=? WHERE id=? AND owner=?",
                           (path.name, size, mime, sha, kind, str(ctx.bot.get("id") or ""), now(), existing["id"], owner))
            fid = existing["id"]
        else:
            fid = new_id(16)
            eng.db.insert("files", {"id": fid, "owner": owner, "name": path.name, "path": relative, "size": size, "mime": mime,
                                     "sha256": sha, "kind": kind, "status": "stored", "source": "bot", "bot_id": str(ctx.bot.get("id") or ""),
                                     "created_at": now(), "updated_at": now()})
        return {"path": relative, "name": path.name, "size": size, "mime": mime, "file_id": fid}

    def fs_list(ctx: ToolContext, a: dict) -> ToolResult:
        items = comp.list_dir(a.get("path", "."))
        lines = []
        for x in items:
            lines.append(("[dir] " + x["name"]) if x["dir"] else "%s (%d bytes)" % (x["name"], x["size"]))
        return ToolResult("\n".join(lines) or "(empty folder)", path=a.get("path", "."))

    def r_outside(a: dict, verb: str) -> Risk | None:
        f, inside = comp.resolve(a.get("path", "."))
        return None if inside else Risk("outside_workspace", f"{verb} {f} (outside the workspace)", {"path": str(f), "pattern": str(f.parent)}, never_auto=True)

    add("fs_list", "List a folder in the shared workspace (relative paths are inside the workspace).", {"path": s("Folder, default '.'")}, [], fs_list, read_only=True,
        risk=lambda ctx, a: r_outside(a, "List"), label=lambda a: f"List {a.get('path', '.')}")

    def fs_read(ctx: ToolContext, a: dict) -> ToolResult:
        text, trunc = comp.read_file(a["path"], int(a.get("max_bytes", 100000)))
        return ToolResult(f"Contents of {a['path']}{' (truncated)' if trunc else ''}:", data=text, untrusted=f"file {a['path']}", path=a["path"])

    add("fs_read", "Read a text file.", {"path": s("File path"), "max_bytes": i("Max bytes, default 100000")}, ["path"], fs_read, read_only=True,
        risk=lambda ctx, a: r_outside(a, "Read"), label=lambda a: f"Read {a.get('path')}")

    def fs_write(ctx: ToolContext, a: dict) -> ToolResult:
        f = comp.write_file(a["path"], a["content"], bool(a.get("append")))
        artifact = register_artifact(ctx, f)
        return ToolResult(f"Wrote {len(a['content'])} characters to {rel(f)} and added it to the Library.", path=rel(f), files=[artifact] if artifact else [])

    def r_write(ctx: ToolContext, a: dict) -> Risk | None:
        f, inside = comp.resolve(a["path"])
        if not inside:
            return Risk("outside_workspace", f"Write {f} (outside the workspace)", {"path": str(f), "pattern": str(f.parent), "preview": short(a.get("content", ""), 500)}, never_auto=True)
        if f.exists() and not a.get("append"):
            return Risk("overwrite", f"Overwrite {rel(f)}", {"path": str(f), "pattern": str(f), "preview": short(a.get("content", ""), 500)})
        return None

    add("fs_write", "Write a text file in the workspace (creates folders). Overwriting an existing file needs approval; new files do not. Never write secrets.",
        {"path": s("File path"), "content": s("Content"), "append": b("Append instead of overwrite")}, ["path", "content"], fs_write, risk=r_write,
        label=lambda a: f"Write {a.get('path')}")

    def fs_delete(ctx: ToolContext, a: dict) -> ToolResult:
        target, inside = comp.resolve(a["path"])
        comp.delete(a["path"])
        if inside:
            owner = str(ctx.bot.get("owner") or "")
            relative = rel(target).replace("\\", "/").rstrip("/")
            if relative:
                for row in eng.db.query("SELECT id,path FROM files WHERE owner=?", (owner,)):
                    registered = str(row.get("path") or "").replace("\\", "/").rstrip("/")
                    if registered == relative or registered.startswith(relative + "/"):
                        eng.db.execute("DELETE FROM files WHERE id=? AND owner=?", (row["id"], owner))
        return ToolResult(f"Deleted {a['path']}.")

    def r_delete(ctx: ToolContext, a: dict) -> Risk:
        f, inside = comp.resolve(a["path"])
        if not inside:
            return Risk("outside_workspace", f"Delete {f} (outside the workspace)", {"path": str(f), "pattern": str(f)}, never_auto=True)
        return Risk("delete", f"Delete {rel(f)}", {"path": str(f), "pattern": str(f)})

    add("fs_delete", "Delete a file or folder. Always needs approval.", {"path": s("Path")}, ["path"], fs_delete, risk=r_delete, label=lambda a: f"Delete {a.get('path')}")

    def fs_move(ctx: ToolContext, a: dict) -> ToolResult:
        source, inside = comp.resolve(a["src"])
        f = comp.move(a["src"], a["dst"])
        if inside:
            owner = str(ctx.bot.get("owner") or "")
            old_rel, new_rel = rel(source).replace("\\", "/").rstrip("/"), rel(f).replace("\\", "/").rstrip("/")
            rows = eng.db.query("SELECT id,path FROM files WHERE owner=?", (owner,))
            for row in rows:
                old_path = str(row.get("path") or "").replace("\\", "/")
                if old_path == old_rel or old_path.startswith(old_rel + "/"):
                    new_path = new_rel + old_path[len(old_rel):]
                    eng.db.execute("UPDATE files SET path=?,name=?,updated_at=? WHERE id=? AND owner=?",
                                   (new_path, Path(new_path).name, now(), row["id"], owner))
        artifact = register_artifact(ctx, f) if f.is_file() else None
        return ToolResult(f"Moved to {rel(f)}." + (" Library item updated." if artifact else ""), path=rel(f))

    def r_move(ctx: ToolContext, a: dict) -> Risk | None:
        src, in1 = comp.resolve(a["src"])
        dst, in2 = comp.resolve(a["dst"])
        if not (in1 and in2):
            return Risk("outside_workspace", f"Move {src} to {dst}", {"path": str(dst), "pattern": str(dst.parent)}, never_auto=True)
        if dst.exists():
            return Risk("overwrite", f"Move {rel(src)} over existing {rel(dst)}", {"path": str(dst), "pattern": str(dst)})
        return None

    add("fs_move", "Move or rename a file/folder.", {"src": s("From"), "dst": s("To")}, ["src", "dst"], fs_move, risk=r_move, label=lambda a: f"Move {a.get('src')} to {a.get('dst')}")

    # ------------------------------------------------------------------ terminal
    def run_command(ctx: ToolContext, a: dict) -> ToolResult:
        res = comp.run_command(a["command"], a.get("cwd"), int(a.get("timeout", 60)), a.get("shell", "default"), stop=ctx.run.stop, who=ctx.bot["name"])
        head = f"exit code {res['exit']} after {res['seconds']}s"
        if res.get("sandbox") == "bwrap":
            head += " (bwrap sandbox)"
        elif res.get("sandbox") == "unavailable":
            head += " (SANDBOX UNAVAILABLE)"
        if res["timed_out"]:
            head += " (TIMED OUT and was killed)"
        if res["stopped"]:
            head += " (stopped by user)"
        return ToolResult(head, data=res["output"] or "(no output)", untrusted="command output", is_error=res["exit"] not in (0,) and not res["stopped"])

    add("run_command", "Run a terminal command in the shared workspace (Windows: cmd by default, or shell='powershell'; Linux/cloud: runs inside a bubblewrap sandbox where only the workspace is visible and writable). "
        "Commands outside the workspace, deleting, installing, "
        "downloading or running unfamiliar programs need approval. Output is truncated.",
        {"command": s("Command line"), "cwd": s("Working folder inside the workspace"), "timeout": i("Seconds, default 60, max 900"), "shell": s("default | powershell")},
        ["command"], run_command, risk=lambda ctx, a: comp.command_risk(a["command"], a.get("cwd")), label=lambda a: f"Run: {short(a.get('command', ''), 70)}")

    def run_linux(ctx: ToolContext, a: dict) -> ToolResult:
        from .sandbox_linux import available, run
        backend = str(a.get("backend") or "local").strip().lower()
        if backend == "cloud":
            from . import sandbox_cloud

            res = sandbox_cloud.run(a["command"], timeout=int(a.get("timeout", 120)))
            head = f"exit code {res['exit']} after ?s (InstaBox cloud sandbox)"
        else:
            ok, why = available()
            if not ok:
                return ToolResult(f"Linux sandbox unavailable: {why}", is_error=True)
            res = run(a["command"], workspace=comp.workspace, timeout=int(a.get("timeout", 120)))
            head = f"exit code {res['exit']} after {res.get('seconds', '?')}s (Ubuntu sandbox)"
        if res["timed_out"]:
            head += " (TIMED OUT and was killed)"
        return ToolResult(head, data=res["output"] or "(no output)", untrusted="command output",
                          is_error=res["exit"] not in (0,) and not res["timed_out"])

    add("run_linux", "Run a Bash command in a disposable Ubuntu sandbox (no Windows access: no registry, no Startup folder, no credentials, nothing persists except workspace files). "
        "Prefer this over run_command for scripts, data crunching, builds and anything untrusted or non-Windows. Same approval rules as run_command. Output is truncated.",
        {"command": s("Bash command line"), "timeout": i("Seconds, default 120, max 900"),
         "backend": s("local: this PC's Ubuntu (private, free) | cloud: InstaBox VM (PC can be off, uses your quota)")},
        ["command"], run_linux, risk=lambda ctx, a: comp.command_risk(a["command"], None), label=lambda a: f"Linux: {short(a.get('command', ''), 70)}")

    def web_fetch(ctx: ToolContext, a: dict) -> ToolResult:
        r = comp.web_fetch(ctx.bot["id"], a["url"])
        return ToolResult(f"HTTP {r['status']} {r['url']}" + (f" | {r['title']}" if r["title"] else ""), data=r["text"], untrusted=f"web page {host_of(r['url'])}", url=r["url"])

    add("web_fetch", "Fetch a URL over HTTP and return its text (fast, no JavaScript). Use the browser tools for interactive or JS-heavy pages.", {"url": s("URL")}, ["url"],
        web_fetch, read_only=True, label=lambda a: f"Fetch {short(a.get('url', ''), 60)}")

    def web_search(ctx: ToolContext, a: dict) -> ToolResult:
        try:
            results = search_web(a["query"], int(a.get("max_results") or 8))
        except SearchError as e:
            return ToolResult(str(e), is_error=True, untrusted="search results")
        if not results:
            return ToolResult("No results. Try different wording, or fetch a specific site with web_fetch.", untrusted="search results")
        body = "\n\n".join(f"{n}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for n, r in enumerate(results, 1))
        return ToolResult(f"{len(results)} results for \"{short(a['query'], 80)}\"", data=body, untrusted="search results")

    add("web_search", "Search the live web (DuckDuckGo) for current events, news, docs or anything you do not already know, and answer citing the results as markdown links [title](url). "
        "Use site: to target one site, e.g. site:x.com Grok for X/Twitter posts. If search fails, fall back to web_fetch or the browser.",
        {"query": s("Search query"), "max_results": i("How many results, default 8, max 10")}, ["query"],
        web_search, read_only=True, label=lambda a: f"Search: {short(a.get('query', ''), 60)}")

    # ------------------------------------------------------------------ browser (the Bot's own screen)
    def scr_of(ctx: ToolContext) -> Screen:
        scr = br.screen(ctx.bot["id"])
        if scr.takeover:
            raise BrowserError("The user is currently controlling this browser. Wait for them to hand it back.")
        scr.busy = True
        return scr

    def confirm_auth_if_ready(scr: Screen, host: str, blocks: list[str]) -> bool:
        if scr.pending_auth_credentials and time.time() - scr.pending_auth_credentials_at > 600:
            scr.pending_auth_credentials = None
            scr.pending_auth_credentials_at = 0.0
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if not scr.pending_login_domain or host != scr.pending_login_domain or login_block in blocks or signup_block in blocks:
            return False
        try:
            comp.remember_login(host)
        except Exception:
            pass
        saved = True
        pending_creds = scr.pending_auth_credentials
        if pending_creds:
            if time.time() - scr.pending_auth_credentials_at <= 600:
                try:
                    secrets.set_secret(pending_creds["key"], pending_creds["value"])
                except Exception:
                    saved = False
            else:
                saved = False
            scr.pending_auth_credentials = None
            scr.pending_auth_credentials_at = 0.0
        scr.pending_login_domain = ""
        return saved

    # -- Phone browser (the in-app WebView browser on the user's phone) -----
    # Same Bot brain and tool logic as the VM browser; only the surface
    # differs (the phone's own Chromium engine, its own IP, real phone
    # chrome). Commands ride core/phonebrowser.py; when the owner's app is
    # not connected/open these fail clearly and the VM browser tools below
    # remain the fallback. Perception on this surface is DOM/text based
    # (phone_snapshot lists labelled interactive elements + page text);
    # there is no pixel screenshot in v1.
    def _pb_run(ctx: ToolContext, cmd: str, args: dict):
        from core import phonebrowser as _pbmod
        ok, data, err = _pbmod.run_command(str(ctx.bot.get("owner") or ""), cmd, args)
        if not ok:
            return ToolResult(err, is_error=True)
        return data

    def _pb_headline(data: object, fallback: str) -> str:
        if isinstance(data, dict):
            bits = [fallback]
            if data.get("url"):
                bits.append(f"URL: {data['url']}")
            if data.get("title"):
                bits.append(f"Title: {data['title']}")
            return "\n".join(bits)
        return fallback

    def pb_navigate(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "navigate", {"url": a["url"]})
        if isinstance(data, ToolResult):
            return data
        return ToolResult(_pb_headline(data, f"Phone browser opened {a['url']}."), url=(data or {}).get("url", "") if isinstance(data, dict) else "")

    add("phone_navigate", "Open a URL in the browser inside the user's ZerotheBot phone app (real phone Chrome: phone IP, phone-sized rendering). Use when the phone browser is connected and the task fits the user's own phone sessions; otherwise use browser_goto (VM browser). Returns the new URL/title; follow with phone_snapshot to perceive the page.",
        {"url": s("URL")}, ["url"], pb_navigate, read_only=True, label=lambda a: f"Phone open {short(a.get('url', ''), 60)}")

    def pb_snapshot(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "get_text", {})
        if isinstance(data, ToolResult):
            return data
        lines = [_pb_headline(data, "Phone browser page:"), "Interactive elements in view (click by their visible text with phone_click):"]
        for el in (data.get("elements") or [])[:60] if isinstance(data, dict) else []:
            lines.append(f"- {el.get('tag', '?')} \"{short(str(el.get('text', '')), 60)}\"" + (f" [{el['type']}]" if el.get("type") else ""))
        lines.append("---\nPage text:\n" + (str(data.get("text", ""))[:6000] if isinstance(data, dict) else ""))
        return ToolResult("\n".join(lines), data="\n".join(lines), url=(data or {}).get("url", "") if isinstance(data, dict) else "", untrusted="web page (phone browser)")

    add("phone_snapshot", "Perceive the page currently open in the phone-app browser: URL, title, labelled interactive elements (links/buttons/fields by visible text) and page text. Always snapshot before clicking or typing on the phone surface; re-snapshot after every action.",
        {}, [], pb_snapshot, read_only=True, label=lambda a: "Read phone page")

    def pb_click(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "click_text", {"text": a["text"]})
        if isinstance(data, ToolResult):
            return data
        return ToolResult(_pb_headline(data, f"Phone browser clicked \"{a['text']}\"."), url=(data or {}).get("url", "") if isinstance(data, dict) else "")

    add("phone_click", "Click the element currently visible in the phone-app browser whose visible text matches (scrolls it into view first). Identify the target from the latest phone_snapshot by its label — never guess. Re-snapshot after clicking.",
        {"text": s("Visible element text")}, ["text"], pb_click,
        risk=lambda a: Risk("write", f"Click \"{short(a.get('text', ''), 60)}\" in the phone browser"), label=lambda a: f"Phone click {short(a.get('text', ''), 40)}")

    def pb_tap(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "tap_xy", {"fx": a["fx"], "fy": a["fy"]})
        if isinstance(data, ToolResult):
            return data
        return ToolResult(_pb_headline(data, "Phone browser tapped."), url=(data or {}).get("url", "") if isinstance(data, dict) else "")

    add("phone_tap", "Tap a point in the phone-app browser given as fractions of the viewport (fx, fy in 0..1: 0,0 top-left, 0.5,0.5 centre). Prefer phone_click by text; use coordinates only for controls with no text.",
        {"fx": i("X fraction 0..1"), "fy": i("Y fraction 0..1")}, ["fx", "fy"], pb_tap,
        risk=lambda a: Risk("write", "Tap a point in the phone browser"), label=lambda a: "Phone tap")

    def pb_type(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "type", {"text": a["text"], "submit": bool(a.get("submit")), "by_text": a.get("by_text", "")})
        if isinstance(data, ToolResult):
            return data
        extra = ""
        if isinstance(data, dict) and data.get("value") is not None:
            extra = f" Field now shows: {short(str(data['value']), 120)}"
        return ToolResult(_pb_headline(data, "Typed into the phone browser field.") + extra, url=(data or {}).get("url", "") if isinstance(data, dict) else "")

    add("phone_type", "Type text into the focused field (or the field labelled by_text) in the phone-app browser, human-paced. Never type passwords here — sign-in credentials go through secure cards/login flows only. Returns the field readback; verify it before submitting. Set submit=true to press Enter after typing.",
        {"text": s("Text to type"), "submit": b("Press Enter after typing"), "by_text": s("Visible label of the field to focus first (optional)")}, ["text"], pb_type,
        risk=lambda a: Risk("write", f"Type into a phone browser field: \"{short(a.get('text', ''), 40)}\""), label=lambda a: f"Phone type {short(a.get('text', ''), 30)}")

    def pb_scroll(ctx: ToolContext, a: dict) -> ToolResult:
        data = _pb_run(ctx, "scroll", {"dy": int(a.get("dy") or 600)})
        if isinstance(data, ToolResult):
            return data
        return ToolResult(_pb_headline(data, "Phone browser scrolled."), url=(data or {}).get("url", "") if isinstance(data, dict) else "")

    add("phone_scroll", "Scroll the page open in the phone-app browser (dy positive = down, negative = up). Re-snapshot after scrolling to perceive new content.",
        {"dy": i("Pixels to scroll, default 600")}, [], pb_scroll, read_only=True, label=lambda a: "Phone scroll")

    def observe(ctx: ToolContext, scr: Screen, state: dict, headline: str) -> ToolResult:
        host = host_of(state.get("url", ""))
        blocks = br.call(scr.detect_block, timeout=20)
        lines = [headline, f"URL: {state.get('url')}"]
        if state.get("notice"):
            lines.append(f"Notice: {state['notice']}")
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if signup_block in blocks:
            lines.append("An account-creation form is present. Use login_fill with mode=sign_up for a new password; it asks the user through a secure chat card and never loads saved sign-in credentials for registration.")
        if login_block in blocks:
            lines.append("A login form is present. This is a supported step: use login_fill for an authorized sign-in; it will request credentials through the secure chat card if none are saved. Do not type secrets with browser_type.")
        human_blocks = [b for b in blocks if b not in (login_block, signup_block)]
        if human_blocks:
            lines.append("HUMAN STEP NEEDED: a site verification or access checkpoint is present (" + "; ".join(human_blocks) + "). Do not bypass it. Use ask_code for a code the user provides, or request_takeover for CAPTCHA, passkey, or a step the user must complete on the site.")
        pending = scr.pending_login_domain
        if pending and host == pending and not human_blocks:
            saved = confirm_auth_if_ready(scr, host, blocks)
            message = "The authentication form has cleared on the same site. Verify the account page and requested task result before reporting success."
            if not saved:
                message = "The authentication form cleared, but saved credentials could not be retained. Verify the account page and requested task result before reporting success."
            if not login_block in blocks and not signup_block in blocks:
                lines.append(message)
        images, data = [], f"Title: {state.get('title')}\n"
        if ctx.run.vision:
            _, path = br.call(scr.screenshot, timeout=30)
            images = [path]
        else:
            snap = br.call(scr.snapshot, 1500, timeout=30)
            data += _fmt_elements(snap["elements"][:60]) + "\n---\n" + snap["text"]
        return ToolResult("\n".join(lines), data=data, untrusted=f"web page {host}", images=images, url=state.get("url", ""))

    def b_goto(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.goto, a["url"], timeout=70)
        # Loading discipline: let the page actually finish (network idle +
        # dwell) before observe() snapshots it, instead of acting on a
        # spinner/skeleton mid-render.
        try:
            br.call(scr.wait_settled, timeout=25)
        except Exception:
            pass
        return observe(ctx, scr, st, f"Opened {a['url']}.")

    add("browser_goto", "Open a URL in this Bot's account-scoped browser tab. Returns a screenshot (or an element list if your model cannot see images).", {"url": s("URL")}, ["url"],
        b_goto, screen=True, label=lambda a: f"Open {short(a.get('url', ''), 70)}")

    def b_snapshot(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        snap = br.call(scr.snapshot, int(a.get("text_chars", 5000)), timeout=30)
        host = host_of(snap["url"])
        lines = [f"URL: {snap['url']}"]
        login_block = "a login form (needs the user to sign in)"
        signup_block = "an account-creation form"
        if signup_block in snap["blocks"]:
            lines.append("An account-creation form is present. Use login_fill with mode=sign_up for a new password; it asks the user through a secure chat card and never loads saved sign-in credentials for registration.")
        if login_block in snap["blocks"]:
            lines.append("A login form is present. Use login_fill for authorized sign-in; it collects credentials in a secure chat card. Never type a password with browser_type.")
        other_blocks = [block for block in snap["blocks"] if block not in (login_block, signup_block)]
        if other_blocks:
            lines.append("HUMAN STEP NEEDED: a verification or access checkpoint is present (" + "; ".join(other_blocks) + "). Do not bypass it; use ask_code for a one-time code or request_takeover when the user must complete the step.")
        if scr.pending_login_domain and host == scr.pending_login_domain and not other_blocks:
            saved = confirm_auth_if_ready(scr, host, snap["blocks"])
            if login_block not in snap["blocks"] and signup_block not in snap["blocks"]:
                message = "The authentication form has cleared on the same site. Verify the account page and requested task result before reporting success."
                if not saved:
                    message = "The authentication form cleared, but saved credentials could not be retained. Verify the account page and requested task result before reporting success."
                lines.append(message)
        head = "\n".join(lines) + "\n"
        body = f"Title: {snap['title']}\nInteractive elements in view (use the number with browser_click / browser_type):\n{_fmt_elements(snap['elements'])}\n---\nPage text:\n{snap['text']}"
        return ToolResult(head, data=body, untrusted=f"web page {host}", url=snap["url"])

    add("browser_snapshot", "List the numbered interactive elements in view plus the page text. Use element numbers with browser_click/browser_type. Take a new snapshot after the page changes.",
        {"text_chars": i("Max page text characters, default 5000")}, [], b_snapshot, screen=True, read_only=True, label=lambda a: "Read the page")

    def b_screenshot(ctx: ToolContext, a: dict) -> ToolResult:
        if not ctx.run.vision:
            return ToolResult("Your model cannot view images; use browser_snapshot instead.", is_error=True)
        scr = scr_of(ctx)
        _, path = br.call(scr.screenshot, bool(a.get("full_page")), timeout=40)
        st = br.call(scr.state, timeout=20)
        return ToolResult(f"Screenshot of {st['url']}", images=[path], url=st["url"])

    add("browser_screenshot", "Take a screenshot of your browser tab (1280x800 viewport; coordinates for browser_click x/y refer to this image).",
        {"full_page": b("Capture the full scrollable page")}, [], b_screenshot, screen=True, read_only=True, label=lambda a: "Take a screenshot")

    def video_frames(ctx: ToolContext, a: dict) -> ToolResult:
        raw_path = str(a.get("path") or "")
        source, inside = comp.resolve(raw_path)
        if not inside or not source.is_file():
            return ToolResult("Choose an existing video file inside the shared workspace.", is_error=True)
        ext = source.suffix.lower()
        if ext not in (".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"):
            return ToolResult("That file does not have a supported video extension.", is_error=True)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return ToolResult("Video frame analysis needs ffmpeg installed on the server. The original video is still available to download or play in chat.", is_error=True)
        times = a.get("seconds") if isinstance(a.get("seconds"), list) else [1, 3, 5]
        times = [max(0.0, min(3600.0, float(x))) for x in times[:8] if isinstance(x, (int, float))]
        if not times:
            return ToolResult("Provide one or more frame times in seconds.", is_error=True)
        folder = comp.workspace / "shared" / "video-frames" / re.sub(r"[^A-Za-z0-9_-]", "_", str(ctx.bot.get("id") or "bot"))[:64]
        folder.mkdir(parents=True, exist_ok=True)
        images = []
        for index, seconds in enumerate(times, 1):
            target = folder / f"frame-{int(time.time() * 1000)}-{index}.jpg"
            try:
                proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{seconds:.2f}", "-i", str(source),
                                       "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", "-y", str(target)],
                                      capture_output=True, text=True, timeout=20, check=False)
            except subprocess.TimeoutExpired:
                return ToolResult("Video frame extraction timed out. Try fewer frames or a shorter clip.", is_error=True)
            if proc.returncode == 0 and target.is_file() and target.stat().st_size > 0:
                images.append(str(target))
            else:
                target.unlink(missing_ok=True)
        if not images:
            return ToolResult("No frames could be extracted at those times. Check the video duration and format.", is_error=True)
        return ToolResult(f"Extracted {len(images)} frames from {rel(source)} at {', '.join(f'{t:g}s' for t in times)}. Inspect the frames and combine the visual evidence with the video's audio/transcript if available.", images=images, path=rel(source))

    add("video_extract_frames", "Extract up to 8 representative frames from a user-provided video in the shared workspace so the vision model can inspect them. Use this when asked to summarize, inspect or debug video. Does not upload the video externally; requires ffmpeg on the server.",
        {"path": s("Workspace-relative video path"), "seconds": {"type": "array", "items": {"type": "number"}, "description": "Frame times in seconds; defaults to 1, 3 and 5"}}, ["path"], video_frames,
        group="computer", label=lambda a: f"Extract video frames: {short(a.get('path', ''), 45)}")

    def b_repro_pack(ctx: ToolContext, a: dict) -> ToolResult:
        """Package a user-approved browser recording into a redacted engineering repro artifact."""
        bot_id = str(ctx.bot.get("id") or "")
        recording_id = str(a.get("recording_id") or "").strip()
        rec = eng.computer.recording(recording_id) if recording_id else None
        if recording_id and (not rec or str(rec.get("bot_id") or "") != bot_id):
            return ToolResult("That recording does not belong to this Bot.", is_error=True)
        scr = br.screen(bot_id, owner=str(ctx.bot.get("owner") or ""))
        steps = (rec.get("steps") if rec else None) or (scr.recording or {}).get("steps") or []
        if not steps:
            return ToolResult("No recorded browser steps were found. Start Teach a task or screen recording, reproduce the issue, then stop it and try again.", is_error=True)
        try:
            image_bytes, _image_path = br.call(scr.screenshot, False, 70, False, timeout=40)
            state = br.call(scr.state, timeout=20)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(f"Could not capture the current repro state: {short(exc, 180)}", is_error=True)
        title = re.sub(r"[^A-Za-z0-9._-]+", "-", str(a.get("title") or (rec or {}).get("name") or "browser-repro")).strip("-._")[:70] or "browser-repro"
        out_dir = eng.computer.workspace / "shared" / "repro-packs"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        pack = out_dir / f"{title}-{stamp}.zip"
        narrative = secrets.redact(str(a.get("expected_vs_actual") or "Not supplied.")).strip()[:4000]
        step_lines, console_lines = [], []
        def safe_url(value: Any) -> str:
            raw = str(value or "")
            try:
                parsed = urlparse(raw)
                return parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl() if parsed.scheme in ("http", "https") else raw[:1000]
            except Exception:
                return raw.split("?", 1)[0].split("#", 1)[0][:1000]
        for idx, step in enumerate(steps[:250], 1):
            if not isinstance(step, dict):
                continue
            step = dict(step)
            for url_key in ("pageUrl", "url", "href", "formAction"):
                if url_key in step:
                    step[url_key] = safe_url(step[url_key])
            kind = str(step.get("action") or "step")
            if kind in ("console", "page_error"):
                message = secrets.redact(str(step.get("text") or ""))
                console_lines.append(f"[{step.get('level') or 'page-error'}] {message[:1500]}")
                continue
            if kind == "navigate":
                detail = safe_url(step.get("url"))
            elif kind in ("type", "change"):
                detail = f"Field {str(step.get('label') or step.get('name') or step.get('selector') or 'input')[:120]} was edited; value omitted for privacy."
            elif kind == "note":
                detail = str(step.get("text") or "")[:1000]
            else:
                detail = ", ".join(f"{k}={str(v)[:160]}" for k, v in step.items() if k not in ("action", "ts", "value"))[:500]
            step_lines.append(f"{idx}. {kind}: {detail}")
        readme = "\n".join([
            f"# {title}", "", "## Expected vs actual", narrative, "",
            "## Environment", f"- Bot: {str(ctx.bot.get('name') or '')[:120]}",
            f"- Page: {safe_url((state or {}).get('url'))}",
            f"- Captured (UTC): {stamp}", "",
            "## Reproduction steps", *(step_lines or ["No user action steps were recorded."]), "",
            "## Evidence", "See `current-state.jpg` and `console.log` in this archive.",
            "",
        ])
        with zipfile.ZipFile(pack, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("steps.md", readme[:40000])
            zf.writestr("console.log", ("\n".join(console_lines[:250]) or "No browser console errors or warnings were captured.")[:100000])
            zf.writestr("current-state.jpg", image_bytes)
        relative = eng.computer.rel(pack)
        return ToolResult(f"Created a repro pack with recorded steps, redacted console output and the current browser state: {relative}",
                          files=[{"path": relative, "name": pack.name, "size": pack.stat().st_size, "mime": "application/zip"}], path=relative)

    add("browser_repro_pack", "Create a downloadable browser bug repro ZIP from the current Bot recording. It contains reproduction steps, console errors/warnings with common secrets redacted, expected-vs-actual notes, and a fresh screenshot. Record the issue in the visible browser first; this never submits a report externally.",
        {"title": s("Short issue title"), "expected_vs_actual": s("Expected behavior and observed result"), "recording_id": s("Optional saved recording ID; defaults to this Bot's active recording")}, [], b_repro_pack,
        screen=True, label=lambda a: "Build bug repro pack")

    def bug_pack_submit_engineering(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        pack_id = str(a.get("pack_file_id") or "")
        pack = eng.db.one("SELECT id,name,path FROM files WHERE id=? AND owner=?", (pack_id, owner)) if pack_id else None
        if pack_id and not pack:
            return ToolResult("Repro pack file not found in this account. Run browser_repro_pack first, then pass its file.", is_error=True)
        ebot = None
        try:
            ebot = eng.engineering.bot_for(owner)
        except Exception:
            ebot = None
        if not ebot:
            return ToolResult("No engineering Bot is registered for this account yet. The admin can create one from "
                              "Admin > Engineering; the repro pack itself is ready to download from this chat.")
        title = short(a.get("title") or "Bug fix", 120)
        brief = (f"Fix the bug described in the attached repro pack"
                 + (f" ({pack.get('name')}, file {pack.get('id')})" if pack else " (pack file to be attached)")
                 + f".\n\n{short(a.get('brief') or '', 2000)}\n\n"
                 "Reproduce from steps.md/console.log/current-state.jpg in the pack, fix in your isolated workspace, "
                 "run checks, and hand the result back with changed files and test output.")
        try:
            h = eng.messaging.create_handoff(ctx.bot["id"], ebot["name"], title, brief, ctx.thread_id)
        except Exception as exc:
            return ToolResult(f"Could not hand off to the engineering Bot: {exc}", is_error=True)
        return ToolResult(f"Repro pack handed to {ebot['name']} as handoff {h['id']} ('{title}'). "
                          "The engineering Bot works in its isolated workspace and returns changed files + test results here.")

    add("bug_pack_submit_engineering", "Attach a browser_repro_pack ZIP to the account's engineering Bot via a "
        "structured handoff with reproduction instructions. The engineering Bot fixes it in isolation and returns "
        "changed files and test results. Fails clearly when no engineering Bot is registered.",
        {"pack_file_id": s("Repro pack file ID from browser_repro_pack"), "title": s("Short issue title"),
         "brief": s("Extra context for the fix")}, ["pack_file_id", "title"], bug_pack_submit_engineering,
        risk=lambda a: Risk("write", f"Submit repro pack to engineering: {short(a.get('title', ''), 60)}"),
        label=lambda a: f"Submit bug pack: {short(a.get('title', ''), 40)}")

    def share_browser_session(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "").strip().lower()
        target_id = str(a.get("target_bot_id") or "").strip()
        target = eng.bots.get(target_id, owner=owner)
        if not target or target.get("archived"):
            return ToolResult("Choose an active Bot in the same account.", is_error=True)
        domains = a.get("domains") if isinstance(a.get("domains"), list) else []
        clean = [str(d).strip().lower().lstrip(".") for d in domains if str(d).strip()]
        if not clean or len(clean) > 5 or any(not re.fullmatch(r"[a-z0-9.-]{1,253}", d) or ".." in d for d in clean):
            return ToolResult("Provide one to five exact website domains, without wildcards.", is_error=True)
        try:
            result = br.call(br.share_session, owner, str(ctx.bot["id"]), target_id, clean, timeout=35)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(f"The browser session was not shared: {short(exc, 200)}", is_error=True)
        names = ", ".join(result.get("domains") or clean)
        return ToolResult(f"Shared the selected login session for {names} with {target['name']} for up to seven days. Cookies and local storage stayed in the encrypted secret store and were not returned to the model. The target Bot can now open the same site in its own separate computer screen.")

    def r_share_browser_session(ctx: ToolContext, a: dict) -> Risk | None:
        target = eng.bots.get(str(a.get("target_bot_id") or ""), owner=str(ctx.bot.get("owner") or ""))
        if not target:
            return None
        domains = a.get("domains") if isinstance(a.get("domains"), list) else []
        label = ", ".join(str(x).strip()[:100] for x in domains[:5]) or "the selected website"
        return Risk("access", f"Share this Bot's authenticated browser session for {label} with {target['name']}",
                    {"domains": domains[:5], "target_bot_id": target["id"], "target_bot": target["name"]}, never_auto=True)

    add("browser_share_session", "After the user has signed into a site in this Bot's browser, explicitly share only the named website session with one other Bot on the same account. Requires a fresh user approval, transfers cookies and local storage through encrypted storage, expires after seven days, and keeps the target Bot on its own separate screen. Never share wildcard domains or unrelated account data.",
        {"target_bot_id": s("Target Bot ID"), "domains": {"type": "array", "items": {"type": "string"}, "description": "One to five exact hostnames, such as example.com"}}, ["target_bot_id", "domains"], share_browser_session,
        risk=r_share_browser_session, screen=True, label=lambda a: "Share browser login with another Bot")

    def b_click(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        # Human-paced by default: mouse move with steps, hover dwell, varied
        # press duration (the LinkedIn layer's human_click, now the default
        # path for ALL browser clicks, with double/right passed through).
        st = br.call(scr.human_click, element=a.get("element"), x=a.get("x"), y=a.get("y"), double=bool(a.get("double")), right=bool(a.get("right")), timeout=40)
        return observe(ctx, scr, st, "Clicked." + (" The page navigated." if st.get("navigated") else ""))

    def r_click(ctx: ToolContext, a: dict) -> Risk | None:
        scr = br.screen(ctx.bot["id"])
        info = br.call(scr.describe, element=a.get("element"), x=a.get("x"), y=a.get("y"), timeout=15)
        return classify_target(info, "Click")

    def classify_target(info: dict, verb: str) -> Risk | None:
        if not info.get("found"):
            return None
        # Match purchase/send wording against the VISIBLE text and the link
        # PATH only -- never the query string. Booking.com search URLs carry
        # ?checkin=...&checkout=...&order=price, which false-positived a
        # plain "open this listing" click into a never-auto purchase approval
        # (QA-verified live). Query params are logistics, not intent.
        from urllib.parse import urlparse as _urlparse
        _href_path = _urlparse(str(info.get("href") or "")).path or ""
        text = f"{info.get('text', '')} {_href_path}".strip()
        host = host_of(info.get("pageUrl", ""))
        base = {"target": info.get("text"), "page": info.get("pageUrl"), "pattern": f"{host}|{(info.get('text') or '').lower()[:40]}"}
        if PURCHASE_RE.search(text):
            return Risk("purchase", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (looks like a purchase/payment)", base, never_auto=True)
        if DELETE_RE.search(text):
            return Risk("delete", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (looks destructive)", base)
        interactive_submit = info.get("tag") in ("button", "input") or info.get("role") == "button"
        if interactive_submit and (info.get("type") == "submit" or (info.get("inForm") and info.get("tag") == "button" and not info.get("explicitType"))
                                   or SEND_RE.search(info.get("text", ""))):
            return Risk("submit", f"{verb} \"{short(info.get('text'), 60)}\" on {host} (submits a form or sends something)", {**base, "form_action": info.get("formAction")})
        return None

    add("browser_click", "Click an element by number (from browser_snapshot) or by x,y pixel coordinates from a screenshot. Submitting forms, sending, purchases and deletes need approval.",
        {"element": i("Element number from browser_snapshot"), "x": i("Pixel x"), "y": i("Pixel y"), "double": b("Double click"), "right": b("Right click")}, [], b_click,
        risk=r_click, screen=True, label=lambda a: f"Click {('element ' + str(a['element'])) if a.get('element') else ('(' + str(a.get('x')) + ',' + str(a.get('y')) + ')')}")

    def b_type(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        # Typed, never paste-filled: human_type clicks the field, dwells to
        # "read", then types word-by-word with human rhythm (same secret-
        # field blocks as type_text apply inside human_type). Long texts get
        # a longer tool timeout. The field readback is reported back so a
        # typo/truncation is visible instead of narrated success.
        wait_s = 120 if len(str(a.get("text") or "")) > 600 else 40
        st = br.call(scr.human_type, a["text"], element=a.get("element"), clear=bool(a.get("clear", True)), timeout=wait_s)
        if a.get("submit"):
            br.call(scr.press, "Enter", timeout=15)
        headline = f"Typed {len(a['text'])} characters."
        landed = str(st.get("field_value") or "")
        if landed:
            headline += f" Field now reads: {landed[:120]!r}"
            if landed.strip()[:60] != str(a["text"]).strip()[:60] and not a.get("submit"):
                headline += " NOTE: field content differs from what was typed — re-read the field before continuing."
        return observe(ctx, scr, st, headline)

    def r_type(ctx: ToolContext, a: dict) -> Risk | None:
        if not a.get("submit"):
            return None
        info = br.call(br.screen(ctx.bot["id"]).describe, element=a.get("element"), timeout=15)
        host = host_of(info.get("pageUrl", ""))
        if info.get("found") and info.get("inForm"):
            return Risk("submit", f"Type into a field and press Enter to submit a form on {host}", {"page": info.get("pageUrl"), "pattern": f"{host}|enter"})
        return None

    add("browser_type", "Type text into an element (by number) or the focused field. Never for passwords or payment details: use login_fill for logins and request_takeover for 2FA/CAPTCHA/payment.",
        {"text": s("Text"), "element": i("Element number"), "clear": b("Clear the field first (default true)"), "submit": b("Press Enter afterwards")}, ["text"], b_type,
        risk=r_type, screen=True, label=lambda a: f"Type \"{short(a.get('text', ''), 40)}\"")

    def b_select(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.select_option, int(a["element"]), a["value"], timeout=30)
        return observe(ctx, scr, st, f"Selected {a['value']}.")

    add("browser_select", "Choose an option in a <select> dropdown by visible label or value.", {"element": i("Element number"), "value": s("Option label or value")}, ["element", "value"],
        b_select, screen=True, label=lambda a: f"Select {a.get('value')}")

    def b_press(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.press, a["key"], timeout=30)
        return observe(ctx, scr, st, f"Pressed {a['key']}.")

    def r_press(ctx: ToolContext, a: dict) -> Risk | None:
        if a.get("key", "").lower() not in ("enter", "numpadenter", "return"):
            return None
        info = br.call(br.screen(ctx.bot["id"]).describe, timeout=15)
        host = host_of(info.get("pageUrl", ""))
        if info.get("found") and info.get("inForm") and info.get("tag") in ("input", "select", "textarea"):
            return Risk("submit", f"Press Enter in a form field on {host} (submits the form)", {"page": info.get("pageUrl"), "pattern": f"{host}|enter"})
        return None

    add("browser_press", "Press a key or combo (Enter, Tab, Escape, ArrowDown, Control+A, PageDown ...).", {"key": s("Key name")}, ["key"], b_press, risk=r_press, screen=True,
        label=lambda a: f"Press {a.get('key')}")

    def b_scroll(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        amount = int(a.get("amount", 600))
        # Gradual reading scroll (pauses trigger lazy-loaded content), with
        # direction applied; falls back to the plain wheel scroll on error.
        try:
            dy = -amount if str(a.get("direction", "down")).lower() == "up" else amount
            st = br.call(scr.human_scroll, dy, 4, timeout=30)
        except Exception:
            st = br.call(scr.scroll, a.get("direction", "down"), amount, timeout=20)
        return observe(ctx, scr, st, f"Scrolled {a.get('direction', 'down')}.")

    add("browser_scroll", "Scroll the page.", {"direction": s("up | down | left | right"), "amount": i("Pixels, default 600")}, [], b_scroll, screen=True, label=lambda a: f"Scroll {a.get('direction', 'down')}")

    def b_back(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        return observe(ctx, scr, br.call(scr.back, timeout=40), "Went back.")

    add("browser_back", "Go back one page.", {}, [], b_back, screen=True, label=lambda a: "Go back")

    def b_text(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        r = br.call(scr.read_text, a.get("selector"), int(a.get("max_chars", 15000)), timeout=30)
        return ToolResult(f"Text of {r['url']}{' (truncated)' if r['truncated'] else ''}:", data=r["text"], untrusted=f"web page {host_of(r['url'])}", url=r["url"])

    add("browser_read_text", "Read the text of the page or of a CSS selector.", {"selector": s("Optional CSS selector"), "max_chars": i("Default 15000")}, [], b_text, screen=True,
        read_only=True, label=lambda a: "Read page text")

    def b_wait(ctx: ToolContext, a: dict) -> ToolResult:
        scr = scr_of(ctx)
        st = br.call(scr.wait_for, a.get("text"), float(a.get("seconds", 2)), timeout=45)
        headline = "The requested text appeared." if st.get("wait_matched") else ("Timed out waiting for: " + short(a.get("text", ""), 120))
        return observe(ctx, scr, st, headline)

    add("browser_wait", "Wait for some seconds or until text appears on the page.", {"seconds": i("Seconds (max 30)"), "text": s("Text to wait for")}, [], b_wait, screen=True,
        label=lambda a: "Wait")

    # ------------------------------------------------------------------ LinkedIn (browser-driven, no API approval needed)
    def _li_guard_state(ctx: ToolContext) -> tuple[str, dict]:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        raw = eng.settings.get(f"linkedin_guard.{owner}", {}) or {}
        return owner, (raw if isinstance(raw, dict) else {})

    def _li_guard_blocked(ctx: ToolContext) -> str:
        """Return a refusal reason if LinkedIn automation must pause, else ''.
        Hard limits (not prompt-based): 25 actions/hour, 4s minimum spacing,
        1-hour lockout after any checkpoint/warning page."""
        owner, raw = _li_guard_state(ctx)
        now_t = time.time()
        if float(raw.get("blocked_until") or 0) > now_t:
            mins = int((float(raw["blocked_until"]) - now_t) // 60) + 1
            return f"LinkedIn safety lockout active (~{mins}m left) after a security checkpoint. Do not retry; sign in/check in takeover manually."
        times = [float(t) for t in (raw.get("times") or []) if now_t - float(t) < 3600]
        if len(times) >= 25:
            return "LinkedIn safety limit reached (25 actions/hour). This cap protects the account from restriction. Wait or do this step manually in takeover."
        if times and now_t - times[-1] < 4:
            time.sleep(4 - (now_t - times[-1]))
        return ""

    def _li_guard_record(ctx: ToolContext) -> None:
        owner, raw = _li_guard_state(ctx)
        now_t = time.time()
        times = [float(t) for t in (raw.get("times") or []) if now_t - float(t) < 3600]
        times.append(now_t)
        raw["times"] = times[-40:]
        eng.settings.set(f"linkedin_guard.{owner}", raw)

    def _li_guard_trip(ctx: ToolContext, reason: str) -> None:
        owner, raw = _li_guard_state(ctx)
        raw["blocked_until"] = time.time() + 3600
        raw["trip_reason"] = short(reason, 200)
        eng.settings.set(f"linkedin_guard.{owner}", raw)
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "linkedin_safety_lockout",
                                     "target": "linkedin", "details": json.dumps({"reason": short(reason, 200)}), "created_at": now()})

    def _li_checkpoint_hit(result: ToolResult) -> bool:
        blob = ((result.text or "") + "\n" + (result.data or "")).lower()
        phrases = ("security verification", "unusual activity", "verify your identity", "captcha",
                   "temporarily restricted", "account restricted", "human step needed", "unusual sign-in")
        return any(p in blob for p in phrases)

    def _li_url(raw: str, section: str) -> str:
        raw = str(raw or "").strip()
        if raw.startswith("http://") or raw.startswith("https://"):
            return raw
        slug = raw.lstrip("@").removeprefix("in/").removeprefix("company/").strip("/")
        kind = "in" if section == "profile" else "company"
        return f"https://www.linkedin.com/{kind}/{slug}"

    def _li_open(ctx: ToolContext, url: str, scroll_pages: int = 0):
        """Guarded LinkedIn navigation: rate-limit + checkpoint lockout, then
        human-like settle (network-idle + dwell) and optional reading scroll
        so lazy content loads before the snapshot."""
        blocked = _li_guard_blocked(ctx)
        if blocked:
            return None, None, None, ToolResult(blocked, is_error=True)
        scr = scr_of(ctx)
        st = br.call(scr.goto, url, timeout=70)
        _li_guard_record(ctx)
        try:
            br.call(scr.wait_settled, timeout=25)
        except Exception:
            pass
        for _ in range(scroll_pages):
            try:
                br.call(scr.human_scroll, 650, 4, timeout=25)
            except Exception:
                break
        snap = br.call(scr.snapshot, 6000, timeout=30)
        if _li_checkpoint_hit(ToolResult("", data=str(snap.get("text") or ""))):
            _li_guard_trip(ctx, "checkpoint page observed")
            return scr, st, snap, ToolResult(
                "LinkedIn safety stop: a verification/checkpoint page was detected. Automation is locked out for 1 hour. "
                "Do not retry around it — open takeover, complete any check yourself, and resume manually only after the lockout.",
                is_error=True)
        return scr, st, snap, None

    def _li_find(elements: list, *phrases: str, exact: bool = False):
        for el in elements or []:
            label = str(el.get("label") or "").strip().lower()
            if not label:
                continue
            if exact and label in phrases:
                return el
            if any(p in label for p in phrases):
                return el
        return None

    def _li_goto(ctx: ToolContext, url: str, headline: str, scroll_pages: int = 0) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, url, scroll_pages=scroll_pages)
        if err is not None:
            return err
        return observe(ctx, scr, st, headline)

    def li_profile_view(ctx: ToolContext, a: dict) -> ToolResult:
        return _li_goto(ctx, _li_url(a.get("url") or a.get("handle") or "", "profile"),
                        f"Opened LinkedIn profile {a.get('handle') or a.get('url') or ''}.", scroll_pages=1)

    add("linkedin_profile_view", "Open a LinkedIn member profile in the Bot's browser and return screenshot + text (headline, about, experience). Needs the Bot signed in (Vault/takeover).",
        {"handle": s("LinkedIn handle/slug"), "url": s("Full profile URL")}, [], li_profile_view, screen=True,
        label=lambda a: f"View LinkedIn profile: {short(a.get('handle') or a.get('url', ''), 50)}")

    def li_search_people(ctx: ToolContext, a: dict) -> ToolResult:
        q = str(a.get("query") or "").strip()
        if not q:
            return ToolResult("A people search query is required.", is_error=True)
        from urllib.parse import quote as _q
        return _li_goto(ctx, f"https://www.linkedin.com/search/results/people/?keywords={_q(q)}",
                        f"LinkedIn people search: {q}.", scroll_pages=1)

    add("linkedin_search_people", "Search LinkedIn people by keyword in the Bot's signed-in browser. Returns screenshot + result text.",
        {"query": s("Search keywords (name, title, company)")}, ["query"], li_search_people, screen=True, read_only=True,
        label=lambda a: f"LinkedIn people: {short(a.get('query', ''), 40)}")

    def li_search_jobs(ctx: ToolContext, a: dict) -> ToolResult:
        from urllib.parse import quote as _q
        q = str(a.get("query") or "").strip()
        loc = str(a.get("location") or "").strip()
        url = f"https://www.linkedin.com/jobs/search/?keywords={_q(q)}"
        if loc:
            url += f"&location={_q(loc)}"
        return _li_goto(ctx, url, f"LinkedIn jobs search: {q or 'all'} {loc}.", scroll_pages=1)

    add("linkedin_search_jobs", "Search LinkedIn jobs (keyword + optional location) in the Bot's browser. Returns listings screenshot + text.",
        {"query": s("Job title/keywords"), "location": s("Location text")}, [], li_search_jobs, screen=True, read_only=True,
        label=lambda a: f"LinkedIn jobs: {short(a.get('query', ''), 40)}")

    def li_job_view(ctx: ToolContext, a: dict) -> ToolResult:
        url = _li_url(a.get("url") or "", "job")
        return _li_goto(ctx, url, "Opened LinkedIn job posting.", scroll_pages=1)

    add("linkedin_job_view", "Open one LinkedIn job posting (full URL from search results) and return its description screenshot + text.",
        {"url": s("Full LinkedIn job posting URL")}, ["url"], li_job_view, screen=True, read_only=True,
        label=lambda a: "View LinkedIn job")

    def li_company_view(ctx: ToolContext, a: dict) -> ToolResult:
        return _li_goto(ctx, _li_url(a.get("url") or a.get("slug") or "", "company"),
                        f"Opened LinkedIn company page {a.get('slug') or a.get('url') or ''}.", scroll_pages=1)

    add("linkedin_company_view", "Open a LinkedIn company page in the Bot's browser (overview, industry, size, recent posts).",
        {"slug": s("Company slug"), "url": s("Full company URL")}, [], li_company_view, screen=True, read_only=True,
        label=lambda a: f"View company: {short(a.get('slug') or a.get('url', ''), 40)}")

    def li_feed(ctx: ToolContext, a: dict) -> ToolResult:
        return _li_goto(ctx, "https://www.linkedin.com/feed/", "Opened your LinkedIn feed.", scroll_pages=2)

    add("linkedin_feed", "Open the signed-in LinkedIn feed (for you/your Bot account) and return what's there.",
        {}, [], li_feed, screen=True, read_only=True, label=lambda a: "Open LinkedIn feed")

    def li_post_draft(ctx: ToolContext, a: dict) -> ToolResult:
        blocked = _li_guard_blocked(ctx)
        if blocked:
            return ToolResult(blocked, is_error=True)
        text = str(a.get("text") or "").strip()
        if not text:
            return ToolResult("Post text is required.", is_error=True)
        scr = scr_of(ctx)
        st = br.call(scr.goto, "https://www.linkedin.com/feed/", timeout=70)
        _li_guard_record(ctx)
        try:
            br.call(scr.wait_for, None, 2.0, timeout=15)
        except Exception:
            pass
        snap = br.call(scr.snapshot, 4000, timeout=30)
        if _li_checkpoint_hit(ToolResult("", data=str(snap.get("text") or ""))):
            _li_guard_trip(ctx, "checkpoint page observed")
            return observe(ctx, scr, st, "LinkedIn safety stop: a verification/checkpoint page was detected. Automation locked out for 1 hour — complete any check yourself in takeover. Nothing was typed or posted.")
        elements = snap.get("elements") or []
        def _find(*phrases):
            for el in elements:
                label = str(el.get("label") or "").lower()
                if any(p in label for p in phrases):
                    return el
            return None
        starter = _find("start a post", "create a post", "what do you want to talk about")
        if not starter:
            return observe(ctx, scr, st, "LinkedIn post composer not found (sign-in may be required — use takeover to sign in, then retry). Nothing was posted.")
        st = br.call(scr.human_click, element=starter.get("id"), timeout=40)
        try:
            br.call(scr.wait_for, None, 2.0, timeout=15)
        except Exception:
            pass
        snap = br.call(scr.snapshot, 4000, timeout=30)
        elements = snap.get("elements") or []
        editor = None
        for el in elements:
            tag = str(el.get("tag") or "").lower()
            label = str(el.get("label") or "").lower()
            role = str(el.get("role") or "").lower()
            if tag in ("textbox", "textarea") or "textbox" in role or "what do you want" in label or "text editor" in label:
                editor = el
                break
        if not editor:
            return observe(ctx, scr, st, "Post editor did not open as an editable field. Nothing was typed or posted; use takeover to review the composer manually.")
        st = br.call(scr.human_type, text[:3000], element=editor.get("id"), clear=False, timeout=40)
        publish = bool(a.get("publish")) and a.get("confirmed") is True
        if publish:
            d = eng.approvals.ask(ctx, f"Publish this LinkedIn post now?\n\n{text[:600]}", ["Publish", "Cancel"])
            if not d.approved:
                return observe(ctx, scr, st, "Publish not approved in chat — the text stays staged in the composer only. Nothing was posted.")
            snap = br.call(scr.snapshot, 4000, timeout=30)
            for el in snap.get("elements") or []:
                if str(el.get("label") or "").strip().lower() == "post":
                    st = br.call(scr.human_click, element=el.get("id"), timeout=40)
                    try:
                        br.call(scr.wait_for, None, 3.0, timeout=20)
                    except Exception:
                        pass
                    return observe(ctx, scr, st, "Post published to LinkedIn (confirmed by you). Verify in feed.")
            return observe(ctx, scr, st, "Text is typed in the composer but the Post button was not found/active — review in takeover and tap Post yourself. Nothing published yet.")
        return observe(ctx, scr, st, "Draft staged in the LinkedIn composer (not posted). Review it, and tap Post yourself or re-run with publish=true + confirmed=true after your approval.")

    add("linkedin_post_draft", "Stage a LinkedIn post in the composer (default: draft only, nothing published). With publish=true AND confirmed=true, clicks Post. Approval-gated either way at publish.",
        {"text": s("Post text (max 3000 chars)"), "publish": {"type": "boolean", "description": "Publish now instead of staging a draft"},
         "confirmed": {"type": "boolean", "description": "True only after the user approves publishing this exact text"}},
        ["text"], li_post_draft, screen=True,
        risk=lambda a: Risk("send", "Stage/publish a LinkedIn post"),
        label=lambda a: "Draft LinkedIn post")

    def li_notifications(ctx: ToolContext, a: dict) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, "https://www.linkedin.com/notifications/")
        if err is not None:
            return err
        return observe(ctx, scr, st, "Opened LinkedIn notifications.")

    add("linkedin_notifications", "Open LinkedIn notifications (likes, comments, new followers, job alerts) in the signed-in browser.",
        {}, [], li_notifications, screen=True, read_only=True, label=lambda a: "LinkedIn notifications")

    def li_messages_list(ctx: ToolContext, a: dict) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, "https://www.linkedin.com/messaging/")
        if err is not None:
            return err
        return observe(ctx, scr, st, "Opened LinkedIn messages inbox.")

    add("linkedin_messages_list", "Open the LinkedIn messages inbox (conversation list) in the signed-in browser.",
        {}, [], li_messages_list, screen=True, read_only=True, label=lambda a: "LinkedIn messages")

    def li_my_network(ctx: ToolContext, a: dict) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, "https://www.linkedin.com/mynetwork/")
        if err is not None:
            return err
        return observe(ctx, scr, st, "Opened My Network (invitations, suggestions, people you may know).")

    add("linkedin_my_network", "Open My Network: pending invitations, connection suggestions, and people-you-may-know.",
        {}, [], li_my_network, screen=True, read_only=True, label=lambda a: "LinkedIn My Network")

    def li_search_companies(ctx: ToolContext, a: dict) -> ToolResult:
        from urllib.parse import quote as _q
        q = str(a.get("query") or "").strip()
        if not q:
            return ToolResult("A company search query is required.", is_error=True)
        return _li_goto(ctx, f"https://www.linkedin.com/search/results/companies/?keywords={_q(q)}",
                        f"LinkedIn company search: {q}.", scroll_pages=1)

    add("linkedin_search_companies", "Search LinkedIn companies by keyword in the signed-in browser.",
        {"query": s("Company name/keywords")}, ["query"], li_search_companies, screen=True, read_only=True,
        label=lambda a: f"LinkedIn companies: {short(a.get('query', ''), 40)}")

    def li_message_prepare(ctx: ToolContext, a: dict) -> ToolResult:
        text = str(a.get("text") or "").strip()
        if not text:
            return ToolResult("Message text is required.", is_error=True)
        url = str(a.get("conversation_url") or "https://www.linkedin.com/messaging/").strip()
        if not url.startswith("https://www.linkedin.com/"):
            url = "https://www.linkedin.com/messaging/"
        scr, st, snap, err = _li_open(ctx, url)
        if err is not None:
            return err
        elements = snap.get("elements") or []
        box = None
        for el in elements:
            label = str(el.get("label") or "").lower()
            tag = str(el.get("tag") or "").lower()
            if "write a message" in label or "type a message" in label or tag in ("textbox", "textarea"):
                box = el
                break
        if not box:
            return observe(ctx, scr, st, "No message composer found here (open the exact conversation first, or sign-in is required). Nothing was typed or sent.")
        st = br.call(scr.human_type, text[:3000], element=box.get("id"), clear=False, timeout=40)
        if bool(a.get("send")) and a.get("confirmed") is True:
            d = eng.approvals.ask(ctx, f"Send this LinkedIn message?\n\n{text[:600]}", ["Send", "Cancel"])
            if not d.approved:
                return observe(ctx, scr, st, "Send not approved — message stays typed in the composer only. Nothing was sent.")
            snap2 = br.call(scr.snapshot, 4000, timeout=30)
            btn = _li_find(snap2.get("elements") or [], "send now", "send", exact=False)
            # Prefer an exact "Send" button over generic matches.
            exact_btn = _li_find(snap2.get("elements") or [], "send", exact=True)
            btn = exact_btn or btn
            if not btn:
                return observe(ctx, scr, st, "Message typed but Send button not found — review in takeover and press Send yourself. Nothing sent yet.")
            st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
            try:
                br.call(scr.wait_for, None, 2.5, timeout=20)
            except Exception:
                pass
            return observe(ctx, scr, st, "LinkedIn message sent (confirmed by you).")
        return observe(ctx, scr, st, "Message staged in the composer (not sent). Review it, then tap Send yourself or re-run with send=true + confirmed=true after approval.")

    add("linkedin_message_prepare", "Stage a LinkedIn DM in an open conversation (default: draft only). With send=true AND confirmed=true, asks approval then sends.",
        {"text": s("Message text"), "conversation_url": s("Conversation URL (default: messaging inbox)"),
         "send": {"type": "boolean", "description": "Send now instead of staging"}, "confirmed": {"type": "boolean", "description": "True only after user approves sending this exact text"}},
        ["text"], li_message_prepare, screen=True,
        risk=lambda a: Risk("send", "Stage/send a LinkedIn message"),
        label=lambda a: "LinkedIn message")

    def li_connect_person(ctx: ToolContext, a: dict) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, _li_url(a.get("url") or a.get("handle") or "", "profile"))
        if err is not None:
            return err
        btn = _li_find(snap.get("elements") or [], "connect")
        if not btn:
            return observe(ctx, scr, st, "No Connect button on this profile (already connected, pending, or InMail-only). Nothing changed.")
        who = short(str(a.get("handle") or a.get("url") or "this person"), 80)
        d = eng.approvals.ask(ctx, f"Send a connection request to {who} on LinkedIn?", ["Connect", "Cancel"])
        if not d.approved:
            return observe(ctx, scr, st, "Connection request not approved. Nothing changed.")
        st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
        try:
            br.call(scr.wait_for, None, 2.0, timeout=15)
        except Exception:
            pass
        return observe(ctx, scr, st, f"Connection request sent to {who} (subject to LinkedIn weekly invitation limits).")

    add("linkedin_connect_person", "Send a connection request from the signed-in account to a profile (approval-gated, one at a time — never bulk).",
        {"handle": s("LinkedIn handle/slug"), "url": s("Full profile URL")}, [], li_connect_person, screen=True,
        risk=lambda a: Risk("send", "Send LinkedIn connection request"),
        label=lambda a: f"Connect: {short(a.get('handle') or a.get('url', ''), 40)}")

    def li_follow_company(ctx: ToolContext, a: dict) -> ToolResult:
        scr, st, snap, err = _li_open(ctx, _li_url(a.get("url") or a.get("slug") or "", "company"))
        if err is not None:
            return err
        btn = _li_find(snap.get("elements") or [], "follow")
        if not btn:
            return observe(ctx, scr, st, "No Follow button found (already following or login required). Nothing changed.")
        st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
        try:
            br.call(scr.wait_for, None, 2.0, timeout=15)
        except Exception:
            pass
        return observe(ctx, scr, st, "Company followed on LinkedIn.")

    add("linkedin_follow_company", "Follow a company on LinkedIn from the signed-in account (single click, approval-gated).",
        {"slug": s("Company slug"), "url": s("Full company URL")}, [], li_follow_company, screen=True,
        risk=lambda a: Risk("write", "Follow company on LinkedIn"),
        label=lambda a: f"Follow company: {short(a.get('slug') or a.get('url', ''), 40)}")

    def li_post_comment(ctx: ToolContext, a: dict) -> ToolResult:
        text = str(a.get("text") or "").strip()
        url = str(a.get("post_url") or "").strip()
        if not text or not url.startswith("https://www.linkedin.com/"):
            return ToolResult("post_url (full LinkedIn post URL) and text are required.", is_error=True)
        scr, st, snap, err = _li_open(ctx, url)
        if err is not None:
            return err
        box = None
        for el in snap.get("elements") or []:
            label = str(el.get("label") or "").lower()
            if "add a comment" in label or "leave a comment" in label or "comment" in label and str(el.get("tag") or "").lower() in ("textbox", "textarea"):
                box = el
                break
        if not box:
            return observe(ctx, scr, st, "Comment box not found on this post (sign-in or a different post layout). Nothing was typed.")
        st = br.call(scr.human_type, text[:2000], element=box.get("id"), clear=False, timeout=40)
        if bool(a.get("publish")) and a.get("confirmed") is True:
            d = eng.approvals.ask(ctx, f"Post this LinkedIn comment?\n\n{text[:500]}", ["Post comment", "Cancel"])
            if not d.approved:
                return observe(ctx, scr, st, "Comment publish not approved — text stays in the box only. Nothing posted.")
            snap2 = br.call(scr.snapshot, 4000, timeout=30)
            btn = _li_find(snap2.get("elements") or [], "comment", exact=True) or _li_find(snap2.get("elements") or [], "post")
            if not btn:
                return observe(ctx, scr, st, "Comment typed but Post/Comment button not found — press it yourself in takeover. Nothing posted yet.")
            st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
            try:
                br.call(scr.wait_for, None, 2.5, timeout=20)
            except Exception:
                pass
            return observe(ctx, scr, st, "LinkedIn comment posted (confirmed by you).")
        return observe(ctx, scr, st, "Comment staged in the box (not posted). Review it, or re-run with publish=true + confirmed=true after approval.")

    add("linkedin_post_comment", "Stage a comment on a LinkedIn post (default draft only). With publish=true + confirmed=true, asks approval then posts.",
        {"post_url": s("Full LinkedIn post URL"), "text": s("Comment text"),
         "publish": {"type": "boolean", "description": "Post now instead of staging"}, "confirmed": {"type": "boolean", "description": "True only after user approves publishing"}},
        ["post_url", "text"], li_post_comment, screen=True,
        risk=lambda a: Risk("send", "Stage/post a LinkedIn comment"),
        label=lambda a: "LinkedIn comment")

    def li_react(ctx: ToolContext, a: dict) -> ToolResult:
        url = str(a.get("post_url") or "").strip()
        if not url.startswith("https://www.linkedin.com/"):
            return ToolResult("post_url (full LinkedIn post URL) is required.", is_error=True)
        scr, st, snap, err = _li_open(ctx, url)
        if err is not None:
            return err
        reaction = str(a.get("reaction") or "LIKE").upper()
        if reaction not in ("LIKE", "APPRECIATION", "CELEBRATE", "SUPPORT", "LOVE", "INSIGHTFUL", "FUNNY"):
            reaction = "LIKE"
        btn = _li_find(snap.get("elements") or [], "like", exact=False)
        if not btn:
            return observe(ctx, scr, st, "Like/react button not found on this post. Nothing reacted.")
        st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
        try:
            br.call(scr.wait_for, None, 2.0, timeout=15)
        except Exception:
            pass
        return observe(ctx, scr, st, f"Reacted ({reaction}) to the LinkedIn post if the button toggled on — verify in takeover if unsure.")

    add("linkedin_react", "React (Like by default) to a LinkedIn post from the signed-in account. One reaction per call, rate-limited like all LinkedIn actions.",
        {"post_url": s("Full LinkedIn post URL"), "reaction": s("LIKE | CELEBRATE | SUPPORT | LOVE | INSIGHTFUL | FUNNY")},
        ["post_url"], li_react, screen=True,
        risk=lambda a: Risk("write", "React to a LinkedIn post"),
        label=lambda a: "LinkedIn react")

    def li_easy_apply_start(ctx: ToolContext, a: dict) -> ToolResult:
        url = _li_url(a.get("url") or "", "job")
        scr, st, snap, err = _li_open(ctx, url)
        if err is not None:
            return err
        btn = _li_find(snap.get("elements") or [], "easy apply")
        if not btn:
            return observe(ctx, scr, st, "No Easy Apply button on this posting (external apply or already applied). Nothing was submitted — use the browser tools step-by-step with approvals, or takeover.")
        st = br.call(scr.human_click, element=btn.get("id"), timeout=40)
        try:
            br.call(scr.wait_for, None, 2.5, timeout=20)
        except Exception:
            pass
        snap2 = br.call(scr.snapshot, 5000, timeout=30)
        fields = [str(el.get("label") or "")[:80] for el in (snap2.get("elements") or []) if str(el.get("label") or "").strip()][:15]
        return observe(ctx, scr, st, "Easy Apply started. First form fields visible: " + ("; ".join(fields) if fields else "(see screenshot)") +
                                    ". STOP before submitting: complete the application with the user in takeover, or step-by-step with explicit approval per step. Nothing was submitted by this tool.")

    add("linkedin_easy_apply_start", "Start LinkedIn Easy Apply for a job posting and report the first form's fields. Never submits — applications finish with the user (takeover or approved steps).",
        {"url": s("Full LinkedIn job posting URL")}, ["url"], li_easy_apply_start, screen=True,
        risk=lambda a: Risk("submit", "Start a LinkedIn Easy Apply application"),
        label=lambda a: "Start Easy Apply")

    # ------------------------------------------------------- local computer bridge
    # A user installs work/local_companion.py on their own machine and pairs it
    # with a short code. Commands are queued server-side, executed by that
    # companion, and returned here. The hosted desktop is never treated as the
    # user's computer.
    def local_computers_list(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        rows = eng.db.query("SELECT id, name, platform, permission, status, last_seen FROM local_computers "
                            "WHERE owner=? ORDER BY name", (owner,))
        if not rows:
            return ToolResult("No local computers are paired. Ask the user to run work/local_companion.py with a "
                              "pairing code from Settings > Local computers.")
        lines = []
        for r in rows:
            online = "online" if (r["last_seen"] or 0) > time.time() - 90 else "offline"
            lines.append(f"- {r['name']} ({r['platform'] or 'unknown'}) \u00b7 {online} \u00b7 permission {r['permission']}")
        return ToolResult("\n".join(lines))

    def local_computer_run_risk(ctx: ToolContext, a: dict) -> Risk | None:
        comp = eng.db.one("SELECT name, permission FROM local_computers WHERE id=? AND owner=?",
                          (str(a.get("computer_id") or ""), str(ctx.run.actor or ctx.bot.get("owner") or ""))) or {}
        if comp.get("permission") == "never":
            return None
        return Risk("command", f"Run a shell command on {comp.get('name') or 'the paired computer'}",
                    {"command": short(a.get("command", ""), 300), "cwd": short(a.get("cwd", ""), 200)})

    def local_computer_run(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        if not eng.admin.local_computers_enabled():
            return ToolResult("Local computer execution is disabled by the administrator.", is_error=True)
        comp = eng.db.one("SELECT * FROM local_computers WHERE id=? AND owner=?",
                          (str(a.get("computer_id") or ""), owner))
        if not comp:
            return ToolResult("No paired computer with that ID belongs to this account. Use local_computers_list.",
                              is_error=True)
        if comp.get("permission") == "never":
            return ToolResult(f"{comp['name']} is set to Never for Bot commands. The user must change that "
                              "permission before a command can run.", is_error=True)
        command = str(a.get("command") or "").strip()
        if not command:
            return ToolResult("A command is required.", is_error=True)
        if (comp.get("last_seen") or 0) < time.time() - 90:
            return ToolResult(f"{comp['name']} is offline. Ask the user to start the local companion and try again.",
                              is_error=True)
        if comp.get("permission") == "always" and not eng.admin.local_allow_always():
            return ToolResult("The administrator does not allow Always permission for local computers.", is_error=True)
        if comp.get("permission") == "ask":
            d = eng.approvals.ask(ctx, f"Run this command on {comp['name']}?\n\n{short(command, 800)}",
                                  ["Approve", "Deny"])
            if not d.approved:
                return ToolResult("The user did not approve this local command (" + (d.reason or "declined") + ").")
        cid = new_id()
        started = time.time()
        try:
            timeout_s = max(1, min(3600, int(a.get("timeout_seconds") or 60)))
        except (TypeError, ValueError):
            timeout_s = 60
        cap_timeout = eng.admin.local_max_timeout()
        if cap_timeout:
            timeout_s = min(timeout_s, cap_timeout)
        eng.db.insert("local_computer_commands", {
            "id": cid, "owner": owner, "computer_id": comp["id"], "bot_id": ctx.bot.get("id") or "",
            "command": command[:8000], "cwd": str(a.get("cwd") or "")[:500], "timeout_seconds": timeout_s,
            "status": "queued", "created_at": started, "updated_at": started})
        deadline = started + timeout_s + 20
        row = None
        while time.time() < deadline:
            row = eng.db.one("SELECT * FROM local_computer_commands WHERE id=?", (cid,))
            if row and row["status"] in ("done", "error"):
                break
            time.sleep(1)
        row = row or {}
        if row.get("status") not in ("done", "error"):
            eng.db.execute("UPDATE local_computer_commands SET status='error', stderr=?, updated_at=? "
                           "WHERE id=? AND status IN ('queued','claimed')",
                           ("Timed out waiting for the local companion.", time.time(), cid))
            return ToolResult(f"{comp['name']} did not return a result within {timeout_s}s. The command may still be "
                              "running there; check before retrying.", is_error=True)
        out = (row.get("stdout") or "")[-8000:]
        err = (row.get("stderr") or "")[-4000:]
        code = row.get("exit_code")
        text = f"Command finished on {comp['name']} with exit code {code}.\n\nSTDOUT:\n{out or '(empty)'}"
        if err:
            text += f"\n\nSTDERR:\n{err}"
        return ToolResult(text, is_error=row["status"] == "error" or (code not in (0, None)))

    add("local_computers_list", "List the user's paired local computers (their own machine, not the hosted desktop), "
        "with online state and command permission.",
        {}, [], local_computers_list, read_only=True, label=lambda a: "List local computers")
    add("local_computer_run", "Run a shell command on one of the user's paired local computers. Never claim it ran on "
        "the hosted desktop. The per-computer Ask/Always/Never permission is enforced; Ask requires the user's approval.",
        {"computer_id": s("Computer ID from local_computers_list"), "command": s("Shell command to run"),
         "cwd": s("Optional working directory"), "timeout_seconds": i("Timeout in seconds (default 60, max 3600)")},
        ["computer_id", "command"], local_computer_run,
        risk=local_computer_run_risk, label=lambda a: "Run a local command")

    def local_computer_file(ctx: ToolContext, a: dict) -> ToolResult:
        import base64 as _b64
        action = str(a.get("action") or "read").lower()
        path = str(a.get("path") or "").strip()
        if action not in ("read", "write") or not path:
            return ToolResult("action (read|write) and a path are required.", is_error=True)
        if action == "read":
            encoded = "ZT_FILE_READ:" + path
        else:
            content = str(a.get("content") or "")
            encoded = "ZT_FILE_WRITE:" + path + ":" + _b64.b64encode(content.encode()).decode()
        res = local_computer_run(ctx, {"computer_id": a.get("computer_id"), "command": encoded,
                                       "cwd": a.get("cwd") or "", "timeout_seconds": a.get("timeout_seconds") or 60})
        if res.is_error:
            return res
        if action == "write":
            return ToolResult(f"Wrote {path} on the local computer. {res.text[:500]}")
        # res.text contains "STDOUT:\n<base64>"
        marker = "STDOUT:\n"
        idx = res.text.find(marker)
        if idx < 0:
            return ToolResult("Local read returned no content.", is_error=True)
        b64 = res.text[idx + len(marker):].split("\n\nSTDERR:")[0].strip()
        try:
            data = _b64.b64decode(b64)
            text = data.decode("utf-8", "replace")
        except Exception as exc:
            return ToolResult(f"Could not decode the local file content: {exc}", is_error=True)
        return ToolResult(f"Local file {path} ({len(data)} bytes):\n\n{text[:8000]}")

    add("local_computer_file", "Read or write one text file on a paired local computer (structured companion "
        "operation, same Ask/Always/Never permission as local commands). Paths are relative to cwd unless absolute.",
        {"computer_id": s("Computer ID from local_computers_list"), "action": s("read | write"),
         "path": s("File path on the local computer"), "content": s("Content to write (write only)"),
         "cwd": s("Optional working directory"), "timeout_seconds": i("Timeout in seconds")},
        ["computer_id", "action", "path"], local_computer_file,
        risk=lambda a: Risk("command", f"{a.get('action')} a file on the paired computer: {short(a.get('path', ''), 120)}"),
        label=lambda a: f"Local file {a.get('action')}: {short(a.get('path', ''), 40)}")

    # ------------------------------------------------------------- team roles and chats
    def _actor(ctx: ToolContext) -> str:
        return str(ctx.run.actor or ctx.bot.get("owner") or "").strip().lower()

    def team_members_list(ctx: ToolContext, a: dict) -> ToolResult:
        rows = eng.db.query("SELECT member, role, status FROM teammate_members WHERE owner=? ORDER BY member",
                            (_actor(ctx),))
        if not rows:
            return ToolResult("No team members yet. Add a teammate with their email and a role (manager or collaborator).")
        return ToolResult("\n".join(f"- {r['member']} \u00b7 {r['role']} \u00b7 {r['status']}" for r in rows))

    def team_member_add(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        if not eng.admin.team_sharing_enabled():
            return ToolResult("Team sharing is disabled by the administrator.", is_error=True)
        member = str(a.get("member") or "").strip().lower()
        role = str(a.get("role") or "collaborator").lower()
        if "@" not in member:
            return ToolResult("A teammate email address is required.", is_error=True)
        if member == actor:
            return ToolResult("That is your own account.", is_error=True)
        if role not in ("manager", "collaborator"):
            return ToolResult("Role must be manager or collaborator.", is_error=True)
        ts = time.time()
        existing = eng.db.one("SELECT id FROM teammate_members WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        if existing:
            eng.db.update("teammate_members", existing["id"], {"role": role, "status": "active", "updated_at": ts})
            return ToolResult(f"{member} is now an active {role} on your team.")
        cap = eng.admin.team_max_members()
        if cap is not None:
            count = int(eng.db.scalar("SELECT COUNT(*) FROM teammate_members WHERE owner=?", (actor,), 0) or 0)
            if count >= cap:
                return ToolResult(f"Team size limit reached ({cap} members).", is_error=True)
        eng.db.insert("teammate_members", {"id": new_id(), "owner": actor, "member": member, "role": role,
                                           "status": "active", "created_at": ts, "updated_at": ts})
        eng.events.publish("team", change="member_added", owner=actor, member=member)
        return ToolResult(f"Added {member} as a {role}. Share individual Bots with them when ready; team membership "
                          "alone does not grant access to any Bot.")

    def team_member_update(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        member = str(a.get("member") or "").strip().lower()
        role = str(a.get("role") or "").lower()
        status = str(a.get("status") or "").lower()
        row = eng.db.one("SELECT * FROM teammate_members WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        if not row:
            return ToolResult("No such team member. Use team_members_list.", is_error=True)
        patch = {"updated_at": time.time()}
        if role:
            if role not in ("manager", "collaborator"):
                return ToolResult("Role must be manager or collaborator.", is_error=True)
            patch["role"] = role
        if status:
            if status not in ("active", "suspended"):
                return ToolResult("Status must be active or suspended.", is_error=True)
            patch["status"] = status
        eng.db.update("teammate_members", row["id"], patch)
        if status == "suspended":
            eng.db.execute("DELETE FROM bot_shares WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        return ToolResult(f"Updated {member}: {patch.get('role', row['role'])} \u00b7 {patch.get('status', row['status'])}.")

    def team_member_remove(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        member = str(a.get("member") or "").strip().lower()
        eng.db.execute("DELETE FROM teammate_members WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        eng.db.execute("DELETE FROM bot_shares WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        return ToolResult(f"Removed {member} from the team and revoked their Bot shares.")

    def bot_share(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        if not eng.admin.team_sharing_enabled():
            return ToolResult("Team sharing is disabled by the administrator.", is_error=True)
        # find() accepts an ID or a name (the tool schema promises both, and
        # the model usually has only the Bot's display name, e.g. when asked
        # to share "this Bot" from its own chat). Default to the current Bot.
        bot = eng.bots.find(str(a.get("bot_id") or ctx.bot.get("id") or ""), owner=actor)
        if not bot:
            return ToolResult("No such Bot belongs to you.", is_error=True)
        if eng.bots.role_for(bot["id"], actor) not in ("owner", "manager"):
            return ToolResult("Only the Bot's owner or a manager can share it.", is_error=True)
        true_owner = str(bot.get("owner") or actor)
        member = str(a.get("member") or "").strip().lower()
        m = eng.db.one("SELECT role, status FROM teammate_members WHERE owner=? AND lower(member)=lower(?)",
                       (true_owner, member))
        if not m or m.get("status") != "active":
            return ToolResult("Add that person to the team first with team_member_add.", is_error=True)
        try:
            share = eng.bots.share(bot["id"], actor, member, str(a.get("role") or m["role"] or "collaborator"))
        except Exception as exc:
            return ToolResult(str(exc), is_error=True)
        return ToolResult(f"Shared {bot['name']} with {member} as {share['role']}. Their own conversations with the "
                          "Bot stay private to them.")

    def bot_shares_list(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        bot = eng.bots.find(str(a.get("bot_id") or ctx.bot.get("id") or ""), owner=actor)
        if not bot:
            return ToolResult("No such Bot belongs to you.", is_error=True)
        rows = eng.bots.shares(bot["id"])
        return ToolResult("\n".join(f"- {r['member']} \u00b7 {r['role']}" for r in rows) or "This Bot is not shared with anyone.")

    def _pair_thread(actor: str, member: str) -> dict:
        a, b = sorted([actor, member])
        key = f"{a}::{b}"
        row = eng.db.one("SELECT * FROM teammate_threads WHERE pair_key=?", (key,))
        if row:
            return row
        ts = time.time()
        tid = new_id()
        eng.db.insert("teammate_threads", {"id": tid, "pair_key": key, "owner": a, "member": b,
                                           "created_at": ts, "updated_at": ts})
        return eng.db.one("SELECT * FROM teammate_threads WHERE id=?", (tid,)) or {}

    def teammate_message_send(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        member = str(a.get("member") or "").strip().lower()
        text = str(a.get("message") or "").strip()
        if not text:
            return ToolResult("A message is required.", is_error=True)
        m = eng.db.one("SELECT status FROM teammate_members WHERE owner=? AND lower(member)=lower(?)", (actor, member))
        if not m or m.get("status") != "active":
            return ToolResult("That person is not an active team member. Add them with team_member_add.", is_error=True)
        th = _pair_thread(actor, member)
        eng.db.insert("teammate_messages", {"id": new_id(), "thread_id": th["id"], "author": actor,
                                            "text": text[:8000], "created_at": time.time()})
        eng.db.update("teammate_threads", th["id"], {"updated_at": time.time()})
        eng.events.publish("team", change="message", owner=actor, member=member)
        return ToolResult(f"Sent a private teammate message to {member}.")

    def teammate_messages_list(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        member = str(a.get("member") or "").strip().lower()
        th = eng.db.one("SELECT * FROM teammate_threads WHERE pair_key=?", ("::".join(sorted([actor, member])),))
        if not th:
            return ToolResult("No conversation with that teammate yet.")
        rows = eng.db.query("SELECT author, text, created_at FROM teammate_messages WHERE thread_id=? "
                            "ORDER BY created_at DESC LIMIT ?", (th["id"], max(1, min(100, int(a.get("limit") or 30)))))
        return ToolResult("\n".join(f"{r['author']}: {r['text']}" for r in reversed(rows)) or "No messages yet.")

    add("team_members_list", "List the people on your team and their roles (manager or collaborator).", {},
        [], team_members_list, read_only=True, label=lambda a: "List team members")
    add("team_member_add", "Add a teammate by email with a manager or collaborator role. Membership alone shares no Bots.",
        {"member": s("Teammate email"), "role": s("manager | collaborator")}, ["member"], team_member_add,
        risk=lambda a: Risk("write", "Add a person to your team"), label=lambda a: f"Add teammate: {a.get('member', '')}")
    add("team_member_update", "Change a teammate's role or suspend/reactivate them. Suspending revokes Bot shares.",
        {"member": s("Teammate email"), "role": s("manager | collaborator"), "status": s("active | suspended")},
        ["member"], team_member_update, risk=lambda a: Risk("write", "Change a teammate's access"),
        label=lambda a: f"Update teammate: {a.get('member', '')}")
    add("team_member_remove", "Remove a teammate and revoke every Bot shared with them.",
        {"member": s("Teammate email")}, ["member"], team_member_remove,
        risk=lambda a: Risk("delete", "Remove a teammate and revoke their shares"),
        label=lambda a: f"Remove teammate: {a.get('member', '')}")
    add("bot_share_with_member", "Share one of your Bots with an active teammate. Only you, the Bot owner, can share it.",
        {"bot_id": s("Bot ID or name (default: this Bot)"), "member": s("Teammate email"), "role": s("manager | collaborator")},
        ["member"], bot_share, risk=lambda a: Risk("access", "Share a Bot with a teammate"),
        label=lambda a: f"Share Bot: {a.get('bot_id', '')}")
    add("bot_shares_list", "List who a Bot is shared with.", {"bot_id": s("Bot ID or name (default: this Bot)")}, [],
        bot_shares_list, read_only=True, label=lambda a: "List Bot shares")
    add("teammate_message_send", "Send a private message to a teammate. Teammate conversations are separate from Bot "
        "chat and are visible only to the two participants.",
        {"member": s("Teammate email"), "message": s("Message text")}, ["member", "message"],
        teammate_message_send, risk=lambda a: Risk("send", "Send a private teammate message"),
        label=lambda a: f"Message teammate: {a.get('member', '')}")
    add("teammate_messages_list", "Read the private conversation with a teammate.",
        {"member": s("Teammate email"), "limit": i("How many recent messages")}, ["member"],
        teammate_messages_list, read_only=True, label=lambda a: f"Read chat with {a.get('member', '')}")

    # ------------------------------------------------------------- per-Bot network routing
    def bot_network_proxy_set(ctx: ToolContext, a: dict) -> ToolResult:
        actor = _actor(ctx)
        bot = eng.bots.find(str(a.get("bot_id") or ctx.bot.get("id") or ""), owner=actor)
        if not bot:
            return ToolResult("No such Bot belongs to this account.", is_error=True)
        if (bot.get("owner") or "") != actor:
            return ToolResult("Only the Bot owner can change its network routing.", is_error=True)
        proxy = str(a.get("proxy") or "").strip()
        try:
            updated = eng.bots.update(bot["id"], owner=actor, net_proxy=proxy)
        except Exception as exc:
            return ToolResult(str(exc), is_error=True)
        where = f"via proxy {proxy}" if proxy else "directly (no per-Bot proxy)"
        return ToolResult(f"{bot['name']} browser traffic will now route {where}. This applies to the Bot's "
                          "browser/computer egress; it does not tunnel the user's phone or whole network.")

    add("bot_network_proxy_set", "Set or clear this Bot's browser egress proxy (http/https/socks5 URL) so its "
        "computer traffic routes through the user's tunnel/private network. Empty proxy clears to direct. "
        "Administrator policy can disable this or restrict allowed proxy hosts.",
        {"bot_id": s("Bot ID or name (default: this Bot)"), "proxy": s("Proxy URL, or empty to clear")},
        [], bot_network_proxy_set, risk=lambda a: Risk("access", "Change a Bot's network routing"),
        label=lambda a: "Set Bot network proxy")

    # ------------------------------------------------------------- audio transcription
    def audio_transcribe_file(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        fid = str(a.get("file_id") or "")
        row = eng.db.one("SELECT * FROM files WHERE id=? AND owner=?", (fid, owner))
        if not row:
            return ToolResult("Audio file not found in this account. Use an uploaded recording from this account.", is_error=True)
        try:
            from pathlib import Path as _P
            data = _P(row.get("path") or "").read_bytes()
        except Exception as exc:
            return ToolResult(f"Could not read the uploaded audio file: {exc}", is_error=True)
        if not data:
            return ToolResult("The audio file is empty.", is_error=True)
        if len(data) > 25 * 1024 * 1024:
            return ToolResult("Audio file exceeds the 25 MB transcription limit. Split it or use a shorter clip.", is_error=True)
        try:
            from . import voice as voice_core
            from .providers import make_provider
            pid = str(ctx.bot.get("profile") or "")
            if not pid:
                return ToolResult("This Bot has no provider set, so there is no STT endpoint to transcribe with. "
                                  "Set a provider with speech-to-text in Settings > Providers.", is_error=True)
            prov = make_provider(eng.settings, pid, ctx.bot.get("model") or "voice")
            base = prov.profile.get("base_url") or "https://api.openai.com/v1"
            kind = pid if pid in ("openai", "groq") else (getattr(prov, "kind", "") or "")
            model = str(ctx.bot.get("model") or "")
            stt = voice_core.pick_stt_model(kind, model if "whisper" in model.lower() else "")
            text = voice_core.transcribe(base, prov.api_key, data, stt)
        except Exception as exc:
            return ToolResult(f"Transcription failed: {exc}", is_error=True)
        text = (text or "").strip()
        if not text:
            return ToolResult("The transcriber returned no text. The recording may be silent or unsupported.", is_error=True)
        # Persist the transcript as an owned file so meetings/notes can link it.
        from pathlib import Path as _P
        import hashlib as _hl
        digest = _hl.sha256(text.encode()).hexdigest()
        existing = eng.db.one("SELECT id FROM files WHERE owner=? AND sha256=?", (owner, digest))
        if existing:
            tid = existing["id"]
        else:
            import uuid as _uuid
            tid = "tr-" + _uuid.uuid4().hex[:14]
            safe = re.sub(r"[^A-Za-z0-9._-]+", "-", str(row.get("name") or "audio")).strip("-._")[:60] or "audio"
            tpath = _P(row.get("path") or "").parent / f"{tid}-transcript.txt"
            try:
                tpath.write_text(text, encoding="utf-8")
            except Exception as exc:
                return ToolResult(f"Transcribed but could not save the transcript file: {exc}", is_error=True)
            eng.db.insert("files", {"id": tid, "owner": owner, "name": safe + ".transcript.txt", "path": str(tpath),
                                    "size": len(text.encode()), "mime": "text/plain", "created_at": now(),
                                    "sha256": digest, "kind": "text", "status": "stored", "preview": text[:4000],
                                    "source": "transcription", "updated_at": now()})
        return ToolResult(f"Transcribed {row.get('name') or fid} ({len(data) / 1024:.0f} KB) via the Bot's STT provider. "
                          f"Transcript saved as file {tid}:\n\n{text[:8000]}")

    add("audio_transcribe_file", "Transcribe an uploaded audio/video recording owned by this account using the Bot's "
        "configured speech-to-text provider, and save the transcript as a new owned text file that meetings and "
        "notes can link. Fails clearly when the Bot has no STT-capable provider.",
        {"file_id": s("Uploaded audio file ID")}, ["file_id"], audio_transcribe_file,
        risk=lambda a: Risk("write", "Transcribe an uploaded recording and save the transcript"),
        label=lambda a: "Transcribe recording")

    # ------------------------------------------------------------- expense extraction
    def expense_extract_from_file(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        fid = str(a.get("file_id") or "")
        row = eng.db.one("SELECT * FROM files WHERE id=? AND owner=?", (fid, owner))
        if not row:
            return ToolResult("Receipt file not found in this account.", is_error=True)
        text = str(row.get("preview") or "")
        if not text.strip():
            try:
                from pathlib import Path as _P
                text = _P(row.get("path") or "").read_text(encoding="utf-8", errors="ignore")[:20000]
            except Exception:
                text = ""
        if not text.strip():
            return ToolResult("Could not read text from that file. Upload a clearer receipt image/PDF first; "
                              "extraction needs readable text.", is_error=True)
        amount = None
        for pat in (r"(?:total|amount(?:\s+due)?|balance\s+due)\D{0,20}[$£€]\s*([\d,]+\.\d{2})",
                    r"(?:total|amount)\D{0,20}([\d,]+\.\d{2})",
                    r"[$£€]\s*([\d,]+\.\d{2})"):
            m = re.search(pat, text, re.I)
            if m:
                try:
                    amount = float(m.group(1).replace(",", ""))
                    break
                except ValueError:
                    continue
        if amount is None:
            return ToolResult("No total amount found in the receipt text. Read the receipt and create the expense "
                              "with expense_draft, quoting the exact total.", is_error=True)
        date_m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", text)
        expense_date = f"{date_m.group(1)}-{int(date_m.group(2)):02d}-{int(date_m.group(3)):02d}" if date_m else ""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        merchant = str(a.get("merchant") or (lines[0][:160] if lines else ""))
        currency_m = re.search(r"\b(USD|EUR|GBP|JPY|CAD|AUD|CHF|INR|ZAR|NGN|KES)\b", text, re.I)
        currency = str(a.get("currency") or (currency_m.group(1).upper() if currency_m else "USD")).upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            currency = "USD"
        category = short(a.get("category") or "Uncategorized", 80)
        eid = new_id(16)
        eng.db.insert("expenses", {"id": eid, "owner": owner, "category": category, "amount": amount,
                                   "description": short(a.get("description") or "Extracted from receipt text", 1000),
                                   "merchant": merchant, "currency": currency, "expense_date": expense_date[:32],
                                   "receipt_file_id": fid, "status": "review", "created_at": now()})
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "expense_extracted", "target": eid,
                                      "details": json.dumps({"amount": amount, "currency": currency, "merchant": merchant, "receipt": fid}), "created_at": now()})
        return ToolResult(f"Extracted expense {eid}: {merchant or 'unknown merchant'}, {currency} {amount:.2f}"
                          + (f" on {expense_date}" if expense_date else " (date not found — verify it)")
                          + f". Category: {category}. Status: review. Verify the fields in Usage before treating it as final; nothing was submitted to an accounting provider.")

    add("expense_extract_from_file", "Extract merchant, date, currency and total from an owned receipt file's text "
        "and create a reviewable expense draft. The draft stays in review until a human verifies the fields.",
        {"file_id": s("Uploaded receipt file ID"), "category": s("Expense category"), "merchant": s("Merchant override"),
         "currency": s("Currency override"), "description": s("Purpose note")}, ["file_id"],
        expense_extract_from_file, risk=lambda a: Risk("write", "Extract a receipt into an expense draft"),
        label=lambda a: "Extract expense from receipt")

    # ------------------------------------------------------------- purchase checkout / travel recovery
    def purchase_checkout_attempt(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["purchase_id"])
        row = eng.db.one("SELECT * FROM purchases WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Purchase review record not found in this account.", is_error=True)
        if row["status"] not in ("review", "awaiting_approval"):
            return ToolResult(f"This purchase is {row['status']}; checkout can only start from review or awaiting-approval. "
                              "Use purchase_review_update to record the outcome first.", is_error=True)
        approval_id = short(a.get("approval_id", ""), 120)
        if row["status"] == "awaiting_approval" and not approval_id:
            return ToolResult("This purchase is awaiting approval. Pass the user's approval ID to attempt checkout.", is_error=True)
        if a.get("confirmed") is not True:
            return ToolResult("Checkout needs explicit confirmation. Ask the user to approve placing this order, "
                              "then call again with confirmed=true and the approval ID.", is_error=True)
        eng.db.execute("UPDATE purchases SET status='awaiting_approval',outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                       ((f"Checkout attempt requested by Bot {ctx.bot.get('name')} via browser; approval {approval_id or 'recorded'}."
                         + (f" Notes: {short(a.get('notes', ''), 400)}" if a.get("notes") else "")), now(), pid, owner))
        return ToolResult(f"Checkout for purchase {pid} ({row.get('seller')}, {row.get('currency')} {row.get('total')}) is "
                          f"now awaiting completion in the browser. Use the browser tools at {row.get('source_url')} to complete "
                          "cart/checkout yourself, then record the seller-confirmed order ID via purchase_review_update "
                          "status=placed. Do not claim it is placed until the seller confirms.")

    add("purchase_checkout_attempt", "Begin browser checkout for a reviewed purchase after explicit user confirmation. "
        "Moves the record to awaiting-approval/completion and instructs the browser flow; only a seller-confirmed "
        "order ID recorded afterwards marks it placed.",
        {"purchase_id": s("Purchase review ID"), "confirmed": {"type": "boolean", "description": "True only after the user explicitly approved placing the order"},
         "approval_id": s("User approval ID if already granted"), "notes": s("Cart/checkout notes")},
        ["purchase_id"], purchase_checkout_attempt,
        risk=lambda a: Risk("purchase", f"Attempt checkout for purchase {a.get('purchase_id')}", {"confirmed": bool(a.get("confirmed"))}),
        label=lambda a: f"Checkout: {a.get('purchase_id', '')}")

    def travel_booking_recover(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["plan_id"])
        row = eng.db.one("SELECT * FROM travel_plans WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Travel plan not found in this account.", is_error=True)
        if row["status"] not in ("failed", "expired", "awaiting_approval"):
            return ToolResult(f"This plan is {row['status']}; recovery applies to failed, expired or awaiting-approval plans.", is_error=True)
        note = short(a.get("recovery_note") or "Booking attempt failed/expired; re-check availability at the source before any new booking.", 800)
        eng.db.execute("UPDATE travel_plans SET status='review',outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                       (note + f" Previous status was {row['status']}.", now(), pid, owner))
        return ToolResult(f"Travel plan {pid} moved back to review for recovery. Re-open {row.get('source_url')} with the browser, "
                          "re-check price/availability, then record the new outcome with travel_plan_review_update. No new booking was made.")

    add("travel_booking_recover", "Recover a failed, expired or stuck travel plan by returning it to review with a "
        "recovery note, so availability can be re-checked at the source before any new booking attempt.",
        {"plan_id": s("Travel plan ID"), "recovery_note": s("What went wrong / what to re-check")},
        ["plan_id"], travel_booking_recover,
        risk=lambda a: Risk("write", f"Recover travel plan {a.get('plan_id')}"),
        label=lambda a: f"Recover booking: {a.get('plan_id', '')}")

    # ------------------------------------------------------------- paid-media provider sync
    def _paid_media_sync(ctx: ToolContext, a: dict, provider: str) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        if provider == "meta":
            token = secrets.get_secret(f"paid-media:meta:{owner}") or secrets.get_secret("paid-media:meta") or ""
            ad_account = str(a.get("account_id") or "").strip()
            if not token or not ad_account:
                return ToolResult("Meta Ads sync is not configured. Store a Meta access token as secret "
                                  "'paid-media:meta' (Host Vault) and pass the ad account ID (act_...). "
                                  "Until then, record metrics manually with paid_media_metrics_save.", is_error=True)
            import httpx
            try:
                resp = httpx.get(f"https://graph.facebook.com/v21.0/{ad_account}/insights",
                                 params={"access_token": token, "fields": "campaign_name,spend,impressions,clicks,actions,inline_link_clicks", "level": "campaign"},
                                 timeout=30)
                resp.raise_for_status()
                rows = (resp.json() or {}).get("data") or []
            except Exception as exc:
                return ToolResult(f"Meta Ads sync failed: {exc}", is_error=True)
            saved = 0
            for r in rows[:50]:
                if not isinstance(r, dict):
                    continue
                spend = float(r.get("spend") or 0)
                conversions = 0
                for act in (r.get("actions") or []):
                    if isinstance(act, dict) and act.get("action_type") in ("purchase", "lead", "complete_registration"):
                        conversions += int(float(act.get("value") or 0))
                mid = new_id(16)
                eng.db.insert("paid_media_metrics", {"id": mid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                                     "channel": str(r.get("campaign_name") or "Meta")[:160],
                                                     "period": "meta insights pull " + now_iso(), "spend": spend, "currency": "USD",
                                                     "cpa": (spend / conversions if conversions else 0), "conversions": conversions,
                                                     "roas": 0, "source_url": "https://business.facebook.com/adsmanager",
                                                     "evidence": json.dumps(r, ensure_ascii=False)[:2000], "created_at": now(), "updated_at": now()})
                saved += 1
            return ToolResult(f"Meta Ads sync saved {saved} campaign metric snapshot(s) for account {ad_account}. "
                              "ROAS needs revenue data from your store/CRM; spend and conversions above are provider-reported.")
        dev_token = secrets.get_secret(f"paid-media:google:developer_token:{owner}") or secrets.get_secret("paid-media:google:developer_token") or ""
        refresh = secrets.get_secret(f"paid-media:google:refresh_token:{owner}") or secrets.get_secret("paid-media:google:refresh_token") or ""
        customer = str(a.get("account_id") or "").strip().replace("-", "")
        if not dev_token or not refresh or not customer:
            return ToolResult("Google Ads sync is not configured. Store developer token + OAuth refresh token as secrets "
                              "'paid-media:google:developer_token' and 'paid-media:google:refresh_token' (Host Vault; "
                              "client ID/secret come from your Google OAuth settings), and pass the customer ID. "
                              "Record metrics manually with paid_media_metrics_save meanwhile.", is_error=True)
        import httpx
        cid = str(eng.settings.get("auth.google_client_id", "") or "") or secrets.get_secret("paid-media:google:client_id") or ""
        csec = str(eng.settings.get("auth.google_client_secret", "") or "") or secrets.get_secret("paid-media:google:client_secret") or ""
        if not cid or not csec:
            return ToolResult("Google OAuth client ID/secret are not configured (Settings > Auth).", is_error=True)
        try:
            tok = httpx.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "refresh_token", "refresh_token": refresh, "client_id": cid, "client_secret": csec}, timeout=30)
            tok.raise_for_status()
            access = (tok.json() or {}).get("access_token") or ""
            if not access:
                raise RuntimeError("no access token returned")
            query = ("SELECT campaign.name, metrics.cost_micros, metrics.conversions, metrics.clicks "
                     "FROM campaign LIMIT 50")
            resp = httpx.post(f"https://googleads.googleapis.com/v20/customers/{customer}/googleAds:search",
                              json={"query": query},
                              headers={"Authorization": f"Bearer {access}", "developer-token": dev_token,
                                       "Content-Type": "application/json"}, timeout=30)
            resp.raise_for_status()
            results = (resp.json() or {}).get("results") or []
        except Exception as exc:
            return ToolResult(f"Google Ads sync failed: {exc}", is_error=True)
        saved = 0
        for r in results[:50]:
            if not isinstance(r, dict):
                continue
            camp = r.get("campaign") or {}
            mets = r.get("metrics") or {}
            spend = float(mets.get("costMicros") or mets.get("cost_micros") or 0) / 1_000_000
            conversions = int(float(mets.get("conversions") or 0))
            mid = new_id(16)
            eng.db.insert("paid_media_metrics", {"id": mid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                                 "channel": str(camp.get("name") or "Google Ads")[:160],
                                                 "period": "google ads pull " + now_iso(), "spend": spend, "currency": "USD",
                                                 "cpa": (spend / conversions if conversions else 0), "conversions": conversions,
                                                 "roas": 0, "source_url": "https://ads.google.com",
                                                 "evidence": json.dumps(r, ensure_ascii=False)[:2000], "created_at": now(), "updated_at": now()})
            saved += 1
        return ToolResult(f"Google Ads sync saved {saved} campaign metric snapshot(s) for customer {customer}. "
                          "ROAS needs revenue attribution from your store/CRM; spend/conversions are provider-reported.")

    def now_iso() -> str:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    add("paid_media_sync_meta", "Pull provider-reported campaign metrics from Meta Ads insights for an ad account and "
        "save them as channel snapshots. Requires a Meta token stored as secret 'paid-media:meta' and the account ID.",
        {"account_id": s("Meta ad account ID (act_...)")}, ["account_id"],
        lambda ctx, a: _paid_media_sync(ctx, a, "meta"),
        risk=lambda a: Risk("download", "Pull Meta Ads metrics into review snapshots"),
        label=lambda a: "Sync Meta Ads metrics")
    add("paid_media_sync_google", "Pull provider-reported campaign metrics from Google Ads (GAQL search) into snapshots. "
        "Requires developer token + OAuth refresh token secrets and your Google OAuth client settings.",
        {"account_id": s("Google Ads customer ID (10 digits)")}, ["account_id"],
        lambda ctx, a: _paid_media_sync(ctx, a, "google"),
        risk=lambda a: Risk("download", "Pull Google Ads metrics into review snapshots"),
        label=lambda a: "Sync Google Ads metrics")

    def paid_media_campaign_update(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        provider = str(a.get("provider") or "meta").lower()
        proposal_id = str(a.get("proposal_id") or "")
        if proposal_id:
            prop = eng.db.one("SELECT * FROM paid_media_proposals WHERE id=? AND owner=?", (proposal_id, owner))
            if not prop:
                return ToolResult("Proposal not found in this account.", is_error=True)
            if prop.get("status") not in ("approved", "awaiting_approval"):
                return ToolResult(f"Proposal is {prop.get('status')}; only approved/awaiting-approval proposals can be applied.", is_error=True)
            if a.get("confirmed") is not True:
                return ToolResult("Applying a budget change needs confirmed=true after the user approves the proposal.", is_error=True)
        import httpx
        if provider == "meta":
            token = secrets.get_secret(f"paid-media:meta:{owner}") or secrets.get_secret("paid-media:meta") or ""
            campaign_id = str(a.get("campaign_id") or "").strip()
            if not token or not campaign_id:
                return ToolResult("Meta campaign update needs the paid-media:meta token secret and a campaign ID.", is_error=True)
            try:
                amount_minor = int(float(a.get("daily_budget") or 0) * 100)
                resp = httpx.post(f"https://graph.facebook.com/v21.0/{campaign_id}",
                                  data={"access_token": token, "daily_budget": str(amount_minor)}, timeout=30)
                resp.raise_for_status()
                data = resp.json() or {}
            except Exception as exc:
                return ToolResult(f"Meta campaign update failed: {exc}", is_error=True)
            evidence = json.dumps(data, ensure_ascii=False)[:500]
            if proposal_id:
                eng.db.execute("UPDATE paid_media_proposals SET status='applied',outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                               (f"Meta campaign {campaign_id} daily_budget={amount_minor} minor units; response {evidence}", now(), proposal_id, owner))
            return ToolResult(f"Meta campaign {campaign_id} daily budget updated to {a.get('daily_budget')} (provider response {evidence}).")
        return ToolResult("Google campaign budget mutation is not wired yet; Meta update is supported. Record Google changes manually after applying them in Ads, with paid_media_reallocation_update evidence.", is_error=True)

    add("paid_media_campaign_update", "Apply an approved budget reallocation to a live Meta campaign (daily_budget). "
        "Requires an approved proposal + confirmed=true; records provider evidence on the proposal.",
        {"provider": s("meta (google not yet)"), "campaign_id": s("Meta campaign ID"), "daily_budget": {"type": "number", "description": "New daily budget in account currency"},
         "proposal_id": s("Approved proposal ID"), "confirmed": {"type": "boolean", "description": "True only after user approval"}},
        ["campaign_id", "daily_budget"], paid_media_campaign_update,
        risk=lambda a: Risk("purchase", f"Change Meta campaign budget: {a.get('campaign_id', '')}"),
        label=lambda a: f"Update campaign budget: {a.get('campaign_id', '')}")

    def invoice_pay_stripe(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        iid = str(a["invoice_id"])
        inv = eng.db.one("SELECT * FROM invoices WHERE id=? AND owner=?", (iid, owner))
        if not inv:
            return ToolResult("Invoice not found in this account.", is_error=True)
        if a.get("confirmed") is not True:
            return ToolResult("Paying an invoice needs confirmed=true after the user approves the exact amount.", is_error=True)
        # Read the Stripe key from the plugin config store (configured in Plugins).
        key = ""
        try:
            key = str((eng.plugins.config("stripe", "api_key", owner=owner) or eng.plugins.config("stripe", "api_key")) or "")
        except Exception:
            key = ""
        if not key:
            key = secrets.get_secret(f"paid-media:stripe:{owner}") or secrets.get_secret("stripe:api_key") or ""
        if not key:
            return ToolResult("Stripe is not configured for this account. Add a restricted key in Plugins > Stripe first.", is_error=True)
        import base64 as _b64
        import httpx
        auth = "Basic " + _b64.b64encode(f"{key}:".encode()).decode()
        amount_minor = int(round(float(inv.get("amount") or 0) * 100))
        currency = str(inv.get("currency") or "USD").lower()
        pm_id = str(a.get("payment_method_id") or "").strip()
        if not pm_id:
            return ToolResult("Pass payment_method_id (a Stripe payment method token created in your checkout) so no card data touches the Bot.", is_error=True)
        try:
            resp = httpx.post("https://api.stripe.com/v1/payment_intents",
                              data={"amount": str(amount_minor), "currency": currency, "payment_method": pm_id,
                                    "confirm": "true", "description": f"Invoice {inv.get('invoice_number') or iid}",
                                    "metadata[invoice_id]": iid},
                              headers={"Authorization": auth}, timeout=30)
            resp.raise_for_status()
            data = resp.json() or {}
        except Exception as exc:
            return ToolResult(f"Stripe payment failed: {exc}", is_error=True)
        status = str(data.get("status") or "")
        evidence = f"Stripe PI {data.get('id')} status={status} amount={amount_minor} {currency}"
        if status in ("succeeded", "processing"):
            try:
                eng.db.execute("UPDATE invoices SET status='paid' WHERE id=? AND owner=?", (iid, owner))
            except Exception:
                pass
            eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "invoice_paid_stripe", "target": iid,
                                         "details": json.dumps({"payment_intent": data.get("id"), "status": status})[:1000], "created_at": now()})
            return ToolResult(f"Invoice {iid} payment submitted via Stripe: {evidence}.")
        return ToolResult(f"Stripe payment did not succeed (status={status}). Invoice left unpaid. Evidence: {evidence}", is_error=True)

    add("invoice_pay_stripe", "Pay a matched invoice through Stripe using a payment-method token (no card data in chat). "
        "Requires confirmed=true; marks the invoice paid only on Stripe succeeded/processing evidence.",
        {"invoice_id": s("Invoice ID"), "payment_method_id": s("Stripe payment method ID (pm_...)"),
         "confirmed": {"type": "boolean", "description": "True only after user approves the exact amount"}},
        ["invoice_id", "payment_method_id"], invoice_pay_stripe,
        risk=lambda a: Risk("purchase", f"Pay invoice {a.get('invoice_id')} via Stripe"),
        label=lambda a: f"Pay invoice: {a.get('invoice_id', '')}")

    def travel_booking_attempt(ctx: ToolContext, a: dict) -> ToolResult:
        owner, pid = str(ctx.bot.get("owner") or ""), str(a["plan_id"])
        row = eng.db.one("SELECT * FROM travel_plans WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Travel plan not found in this account.", is_error=True)
        if row["status"] not in ("review", "awaiting_approval"):
            return ToolResult(f"This plan is {row['status']}; booking can only start from review/awaiting-approval.", is_error=True)
        if a.get("confirmed") is not True:
            return ToolResult("Booking needs confirmed=true after the user approves the exact itinerary and total.", is_error=True)
        eng.db.execute("UPDATE travel_plans SET status='awaiting_approval',outcome_evidence=?,updated_at=? WHERE id=? AND owner=?",
                       ((f"Booking attempt via browser at {row.get('source_url')} confirmed by user."
                         + (f" Notes: {short(a.get('notes', ''), 400)}" if a.get("notes") else "")), now(), pid, owner))
        return ToolResult(f"Booking for plan {pid} ({row.get('title')}, {row.get('currency')} {row.get('total')}) is in progress in the browser. "
                          "Complete it with the browser tools at the provider page, then record the provider confirmation "
                          "reference + evidence with travel_plan_review_update status=booked. Do not claim it booked before that.")

    add("travel_booking_attempt", "Begin browser booking for a reviewed travel plan after explicit confirmation. "
        "Moves the record to awaiting-approval/completion; only a provider confirmation recorded afterwards marks it booked.",
        {"plan_id": s("Travel plan ID"), "confirmed": {"type": "boolean", "description": "True only after user approves itinerary + total"},
         "notes": s("Guest/room/payment notes")}, ["plan_id"], travel_booking_attempt,
        risk=lambda a: Risk("purchase", f"Book travel plan {a.get('plan_id')}"),
        label=lambda a: f"Book travel: {a.get('plan_id', '')}")

    def lead_draft_create(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        lid = str(a["lead_id"])
        lead = eng.db.one("SELECT * FROM sales_leads WHERE id=? AND owner=?", (lid, owner))
        if not lead:
            return ToolResult("Lead not found in this account.", is_error=True)
        if not lead.get("email"):
            return ToolResult("This lead has no email address. Capture one from the source evidence first.", is_error=True)
        template = str(a.get("template") or ("Hi {name}, I noticed {signal} at {company} — we help teams like yours with exactly this. "
                                             "Open to a brief intro this week?")).strip()
        try:
            body = template.format(name=lead.get("contact_name") or "there", company=lead.get("company") or "your team",
                                   signal=lead.get("signal") or "recent activity")
        except Exception:
            body = template
        subject = str(a.get("subject") or f"Quick idea for {lead.get('company') or 'your team'}")[:200]
        mailbox = None
        try:
            mailbox = eng.agentmail.mailbox(owner, str(ctx.bot.get("id") or ""))
        except Exception:
            mailbox = None
        draft_id = ""
        if mailbox and mailbox.get("status") == "active":
            try:
                made = eng.agentmail.create_draft(mailbox, to=[lead["email"]], subject=subject, text=body[:8000])
                draft_id = str((made or {}).get("id") or "")
            except Exception as exc:
                return ToolResult(f"Could not create the email draft: {exc}", is_error=True)
        else:
            return ToolResult("No active Bot email inbox for this Bot. Connect Gmail (free route) or provision the Bot inbox "
                              "first, then create the draft. The composed personalized draft is:\n\n" + body[:2000], is_error=True)
        if draft_id:
            eng.db.execute("UPDATE sales_leads SET status='drafted',draft_id=?,updated_at=? WHERE id=? AND owner=?",
                           (draft_id, now(), lid, owner))
        return ToolResult(f"Created personalized draft {draft_id} for {lead.get('company') or lead.get('email')} "
                          f"(subject: {subject}). Review it in the Bot's email drafts; send only after approval.")

    add("lead_draft_create", "Create a personalized outreach draft for a queued sales lead from a template with "
        "{name}/{company}/{signal} fields, using the Bot's email inbox (AgentMail) or instructing the Gmail route. "
        "Drafts only — sending stays approval-gated in the draft review flow.",
        {"lead_id": s("Sales lead ID"), "subject": s("Draft subject"), "template": s("Body template with {name} {company} {signal}")},
        ["lead_id"], lead_draft_create,
        risk=lambda a: Risk("write", f"Create outreach draft for lead {a.get('lead_id')}"),
        label=lambda a: f"Draft outreach: {a.get('lead_id', '')}")

    # ------------------------------------------------------------- pages, memory correction, connector install, secure card fill
    def page_create(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.bot.get("owner") or "")
        title = short(a.get("title") or "Untitled Page", 200)
        content = str(a.get("content") or "")[:200_000]
        if not content.strip():
            return ToolResult("Page content is required.", is_error=True)
        pid = new_id(16)
        eng.db.insert("pages", {"id": pid, "owner": owner, "bot_id": str(ctx.bot.get("id") or ""),
                                "title": title, "content": content,
                                "content_type": str(a.get("content_type") or "markdown")[:30],
                                "pinned": 1 if a.get("pinned") else 0, "created_at": now(), "updated_at": now()})
        return ToolResult(f"Created Page {pid} ({title}). It is editable in the Library and can be shared/printed from there.")

    add("page_create", "Create an editable Page in this Bot's Library (summary, report, table/chart Markdown). "
        "Pages can be reopened, shared and printed by the user.",
        {"title": s("Page title"), "content": s("Markdown/text content"), "content_type": s("markdown | text"),
         "pinned": {"type": "boolean", "description": "Pin to the top of the Library"}},
        ["title", "content"], page_create,
        risk=lambda a: Risk("write", f"Create Page: {short(a.get('title', ''), 60)}"),
        label=lambda a: f"Create Page: {short(a.get('title', ''), 40)}")

    def spreadsheet_create(ctx: ToolContext, a: dict) -> ToolResult:
        rows = a.get("rows")
        if not isinstance(rows, list) or not rows:
            return ToolResult("rows must be a non-empty list of row lists.", is_error=True)
        try:
            from openpyxl import Workbook
        except Exception:
            return ToolResult("Spreadsheet creation needs openpyxl on the server (it is in requirements; "
                              "restart/reinstall dependencies).", is_error=True)
        from pathlib import Path as _P
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(a.get("title") or "spreadsheet")).strip("-._")[:60] or "spreadsheet"
        if not name.lower().endswith(".xlsx"):
            name += ".xlsx"
        out_dir = _P(eng.computer.workspace) / "files" / str(ctx.bot.get("id") or "bot")
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"{name[:-5]}-{new_id(6)}.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = str(a.get("sheet") or "Sheet1")[:31] or "Sheet1"
        for row in rows[:500]:
            if isinstance(row, list):
                ws.append([short(str(c), 500)[:500] if c is not None else None for c in row[:50]])
        wb.save(target)
        relative = eng.computer.rel(target)
        return ToolResult(f"Created spreadsheet {target.name} ({len(rows)} rows).",
                          files=[{"path": relative, "name": target.name, "size": target.stat().st_size,
                                  "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}],
                          path=relative)

    add("spreadsheet_create", "Create a real .xlsx spreadsheet from rows (list of row lists; first row is usually "
        "headers) and attach it to the chat. Use for budgets, comparisons and data exports.",
        {"title": s("File title"), "sheet": s("Sheet name"), "rows": {"type": "array", "items": {"type": "array", "items": {}}, "description": "Rows of cell values"}},
        ["rows"], spreadsheet_create,
        risk=lambda a: Risk("write", "Create a spreadsheet file"),
        label=lambda a: f"Spreadsheet: {short(a.get('title', ''), 40)}")

    def memory_update_tool(ctx: ToolContext, a: dict) -> ToolResult:
        try:
            mid = int(a.get("memory_id") or 0)
        except (TypeError, ValueError):
            return ToolResult("A numeric memory_id is required. Use the memory list first.", is_error=True)
        text = str(a.get("text") or "").strip()
        if not text:
            return ToolResult("Replacement text is required.", is_error=True)
        try:
            ok = eng.memory.update(ctx.bot["id"], mid, text[:4000])
        except Exception as exc:
            return ToolResult(str(exc), is_error=True)
        if not ok:
            return ToolResult("No memory with that ID exists for this Bot.", is_error=True)
        return ToolResult(f"Memory {mid} corrected for {ctx.bot.get('name')}.")

    add("memory_update", "Correct one of this Bot's memories by ID (from the memory list) instead of deleting and "
        "re-saving. Memory stays per-Bot and is not treated as truth for changing values.",
        {"memory_id": i("Memory ID to correct"), "text": s("Corrected memory text")}, ["memory_id", "text"],
        memory_update_tool, risk=lambda a: Risk("write", "Correct a Bot memory"),
        label=lambda a: "Correct memory")

    def connector_install(ctx: ToolContext, a: dict) -> ToolResult:
        source = str(a.get("source") or "").strip()
        if not source:
            return ToolResult("Give the connector catalog ID or source to install.", is_error=True)
        try:
            result = eng.plugins.install(source)
        except Exception as exc:
            return ToolResult(f"Install failed: {exc}", is_error=True)
        return ToolResult(f"Installed connector {source}. Result: {short(str(result), 500)}. "
                          "If sign-in is needed, the app will show a Connect card; return here after connecting.")

    add("connector_install", "Install a connector from the catalog by its ID/source from inside chat, after user "
        "approval. Authentication still happens through the Connect flow afterwards.",
        {"source": s("Connector catalog ID or source")}, ["source"], connector_install,
        risk=lambda a: Risk("install", f"Install connector {a.get('source', '')}"),
        label=lambda a: f"Install connector: {a.get('source', '')}")

    def secure_card_fill(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        name = str(a.get("secret_name") or "").strip()
        if not name:
            return ToolResult("Name the Vault card secret to use (stored by the user in Host Vault secrets).", is_error=True)
        raw = secrets.get_secret(f"card:{owner}:{name}") or secrets.get_secret(f"card:{name}") or ""
        if not raw:
            return ToolResult(f"No Vault card secret named '{name}' exists for this account. The user must save it "
                              "in Settings > Secrets first; card numbers are never typed by the model.", is_error=True)
        try:
            card = json.loads(raw)
        except Exception:
            return ToolResult("That Vault secret is not a card object (expected JSON with number/exp/cvc/name).", is_error=True)
        scr = scr_of(ctx)
        try:
            st = br.call(scr.fill_card, card, timeout=40)
        except Exception as exc:
            return ToolResult(f"Could not fill the payment form: {exc}", is_error=True)
        return ToolResult(f"Filled the payment fields from Vault card '{name}' ({st.get('filled', 0)} field(s)) without "
                          "exposing the number to the conversation. Verify the form total before submitting anything.")

    add("secure_card_fill", "Fill payment fields on the current page from a Vault-stored card secret without the card "
        "number ever entering model text. Requires approval; the Bot still must not submit/pay without confirmation.",
        {"secret_name": s("Vault card secret name (without the card: prefix)")}, ["secret_name"],
        secure_card_fill, risk=lambda a: Risk("purchase", "Fill payment fields from the secure Vault"),
        label=lambda a: "Fill card securely")

    # ------------------------------------------------------------- Gmail-route Bot email (free alternative to AgentMail)
    def gmail_triage_now(ctx: ToolContext, a: dict) -> ToolResult:
        specs = {}
        try:
            specs = {t.name: t for t in eng.tools_for(ctx.run)}
        except Exception:
            specs = {}
        spec = None
        for name, sp in specs.items():
            if name == "gmail_search" or name.startswith("gmail_search__"):
                spec = sp
                break
        if not spec:
            return ToolResult("Gmail is not connected for this account yet. Connect the Gmail plugin in Plugins "
                              "(free Google account), grant it to this Bot, then run triage again. Sending still "
                              "requires approval via gmail_send / gmail_send_draft.", is_error=True)
        query = str(a.get("query") or "is:unread newer_than:2d")[:300]
        try:
            res = spec.handler(ctx, {"query": query, "max_results": int(a.get("max_results") or 15)})
        except Exception as exc:
            return ToolResult(f"Gmail triage failed: {exc}", is_error=True)
        text = res.text if isinstance(res, ToolResult) else str(res)
        data = res.data if isinstance(res, ToolResult) else ""
        return ToolResult(f"Gmail triage for query '{query}' (drafts are created with gmail_create_draft; "
                          "nothing sends without approval):", data=(data or text)[:12000],
                          untrusted="Gmail search results")

    add("gmail_triage_now", "Triage the connected Gmail inbox now via the Gmail connector (the free Bot-email route): "
        "search unread/recent mail and summarize what needs a reply. Use gmail_create_draft to propose replies; "
        "sends stay approval-gated. For hands-free operation, enable the Inbox template's disabled triage routine.",
        {"query": s("Gmail query (default: is:unread newer_than:2d)"), "max_results": i("Max messages")},
        [], gmail_triage_now, read_only=True, label=lambda a: "Triage Gmail inbox")

    # ------------------------------------------------------------- self-custody wallet payments (no gateway/business needed)
    _USDT_TRON_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    _USDT_BSC_CONTRACT = "0x55d398326f99059fF775485246999027B3197955"

    def _wallet_addresses(owner: str) -> dict:
        try:
            raw = eng.settings.get(f"wallets.{owner}", {}) or {}
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def wallet_address_set(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        addr = str(a.get("address") or "").strip()
        network = str(a.get("network") or "TRON").upper()
        if network not in ("TRON", "BSC", "ETH"):
            return ToolResult("network must be TRON, BSC or ETH.", is_error=True)
        if len(addr) < 26:
            return ToolResult("That does not look like a wallet address. Paste the full receive address.", is_error=True)
        book = _wallet_addresses(owner)
        book[network] = addr[:200]
        eng.settings.set(f"wallets.{owner}", book)
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "wallet_address_set",
                                     "target": network, "details": json.dumps({"address": addr[:60]}), "created_at": now()})
        return ToolResult(f"Saved your {network} receive address (ending {addr[-6:]}). Bots can now create USDT payment expectations on it.")

    add("wallet_address_set", "Save one of the owner's own crypto receive addresses (TRON/BSC/ETH) for direct USDT payments. "
        "No gateway account or business registration involved; funds go straight to the owner's wallet.",
        {"network": s("TRON | BSC | ETH"), "address": s("Wallet receive address")}, ["network", "address"],
        wallet_address_set, risk=lambda a: Risk("write", "Save a crypto receive address"),
        label=lambda a: f"Save wallet: {a.get('network', '')}")

    def wallet_payment_create(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        try:
            amount = float(a.get("amount") or 0)
        except (TypeError, ValueError):
            return ToolResult("amount must be a number.", is_error=True)
        if amount <= 0:
            return ToolResult("amount must be greater than zero.", is_error=True)
        network = str(a.get("network") or "TRON").upper()
        book = _wallet_addresses(owner)
        address = str(a.get("address") or book.get(network) or "")
        if not address:
            return ToolResult(f"No {network} wallet address saved. Use wallet_address_set first (or pass address).", is_error=True)
        pid = new_id(16)
        reference = str(a.get("reference") or new_id(8)).strip()[:100]
        eng.db.insert("wallet_payments", {"id": pid, "owner": owner, "asset": "USDT", "network": network,
                                          "address": address, "expected_amount": amount, "reference": reference,
                                          "status": "awaiting", "tx_hash": "", "created_at": now(), "updated_at": now()})
        return ToolResult(f"USDT payment expectation {pid}: send exactly {amount} USDT on {network} to {address} "
                          f"(ref {reference}). Then ask me to check with wallet_payment_check — I verify on-chain, no gateway involved.")

    add("wallet_payment_create", "Create a direct-to-wallet USDT payment expectation (amount + saved address + reference) "
        "for a payer to settle outside any gateway. Verified later on-chain with wallet_payment_check.",
        {"amount": {"type": "number", "description": "USDT amount expected"}, "network": s("TRON | BSC | ETH (default TRON)"),
         "address": s("Override receive address"), "reference": s("Payment reference")}, ["amount"],
        wallet_payment_create, risk=lambda a: Risk("write", "Create a wallet payment expectation"),
        label=lambda a: f"USDT payment: {a.get('amount', '')}")

    def _check_tron_usdt(address: str, since_ts: float, direction: str = "in", counterparty: str = "") -> list[dict]:
        import httpx
        headers = {"Accept": "application/json"}
        tkey = secrets.get_secret("wallet:trongrid_key") or ""
        if tkey:
            headers["TRON-PRO-API-KEY"] = tkey
        url = (f"https://api.trongrid.io/v2/accounts/{address}/transactions/trc20"
               f"?limit=50&contract_address={_USDT_TRON_CONTRACT}&only_confirmed=true&order_by=block_timestamp,desc")
        resp = httpx.get(url, headers=headers, timeout=30)
        if resp.status_code == 404:
            # TronGrid 404s for an account that has never transacted (e.g. a
            # fresh/unfunded wallet) -- that simply means no transfers yet,
            # not an API failure. Treating it as an error made
            # wallet_payment_check report "On-chain check failed" for every
            # not-yet-paid payment from a new wallet.
            return []
        resp.raise_for_status()
        out = []
        for tx in (resp.json() or {}).get("data") or []:
            try:
                ts = float(tx.get("block_timestamp") or 0) / 1000
                if ts < since_ts:
                    continue
                if direction == "in" and str(tx.get("to") or "") != address:
                    continue
                if direction == "out":
                    if str(tx.get("from") or "") != address:
                        continue
                    if counterparty and str(tx.get("to") or "") != counterparty:
                        continue
                value = float(tx.get("value") or 0) / 1_000_000
                out.append({"amount": value, "from": tx.get("from"), "to": tx.get("to"), "tx": tx.get("transaction_id"), "ts": ts})
            except Exception:
                continue
        return out

    def _check_bsc_usdt(address: str, since_ts: float, direction: str = "in", counterparty: str = "") -> list[dict]:
        import httpx
        key = secrets.get_secret("wallet:etherscan_key") or ""
        if not key:
            raise RuntimeError("BSC checks need a free Etherscan API key in secret 'wallet:etherscan_key' (or use TRON, which needs none).")
        url = ("https://api.etherscan.io/v2/api?chainid=56&module=account&action=tokentx"
               f"&contractaddress={_USDT_BSC_CONTRACT}&address={address}&startblock=0&endblock=99999999&sort=desc&apikey={key}")
        resp = httpx.get(url, timeout=30)
        resp.raise_for_status()
        out = []
        for tx in (resp.json() or {}).get("result") or []:
            try:
                ts = int(tx.get("timeStamp") or 0)
                if ts < since_ts:
                    continue
                if direction == "in" and str(tx.get("to") or "").lower() != address.lower():
                    continue
                if direction == "out":
                    if str(tx.get("from") or "").lower() != address.lower():
                        continue
                    if counterparty and str(tx.get("to") or "").lower() != counterparty.lower():
                        continue
                value = float(tx.get("value") or 0) / 1e18
                out.append({"amount": value, "from": tx.get("from"), "to": tx.get("to"), "tx": tx.get("hash"), "ts": ts})
            except Exception:
                continue
        return out

    def wallet_payment_check(ctx: ToolContext, a: dict) -> ToolResult:
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        pid = str(a["payment_id"])
        row = eng.db.one("SELECT * FROM wallet_payments WHERE id=? AND owner=?", (pid, owner))
        if not row:
            return ToolResult("Wallet payment not found in this account.", is_error=True)
        if row["status"] in ("paid", "overpaid"):
            return ToolResult(f"Payment {pid} already verified {row['status']} (tx {row.get('tx_hash')}).")
        direction = str(row.get("direction") or "in")
        counterparty = str(row.get("address") or "")
        # For outgoing payments WE are the sender: scan from our saved address.
        from_address = counterparty
        if direction == "out":
            book = _wallet_addresses(owner)
            from_address = str(book.get(row["network"]) or "")
            if not from_address:
                return ToolResult("No saved sender wallet address for this network. Finish paying from that wallet in Trust Wallet, "
                                  "then save its address with wallet_address_set so I can verify the outbound transfer.", is_error=True)
        try:
            incoming = _check_tron_usdt(from_address, float(row.get("created_at") or 0), direction, counterparty) if row["network"] == "TRON" \
                else _check_bsc_usdt(from_address, float(row.get("created_at") or 0), direction, counterparty)
        except Exception as exc:
            return ToolResult(f"On-chain check failed: {exc}", is_error=True)
        total = sum(float(x["amount"]) for x in incoming)
        expected = float(row.get("expected_amount") or 0)
        if incoming and total >= expected:
            status = "paid" if total < expected * 1.02 else "overpaid"
            eng.db.execute("UPDATE wallet_payments SET status=?,tx_hash=?,updated_at=? WHERE id=? AND owner=?",
                           (status, str(incoming[0].get("tx") or "")[:200], now(), pid, owner))
            eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "wallet_payment_verified",
                                         "target": pid, "details": json.dumps({"status": status, "received": total, "expected": expected, "direction": direction})[:1000], "created_at": now()})
            verb = "sent" if direction == "out" else "received"
            return ToolResult(f"Verified on-chain: {verb} {total} USDT (expected {expected}) on {row['network']}. Status: {status}. Tx: {incoming[0].get('tx')}.")
        verb = "sent" if direction == "out" else "received"
        return ToolResult(f"Not yet {verb} on-chain: {total} USDT so far, expected {expected} USDT on {row['network']} to {row['address']}.")

    add("wallet_payment_check", "Verify a wallet payment on-chain (TRON USDT via TronGrid, BSC USDT via Etherscan). "
        "Marks paid/overpaid only from confirmed incoming transfers at/after creation.",
        {"payment_id": s("Wallet payment expectation ID")}, ["payment_id"], wallet_payment_check,
        read_only=True, label=lambda a: f"Check wallet payment: {a.get('payment_id', '')}")

    def wallet_pay_prepare(ctx: ToolContext, a: dict) -> ToolResult:
        """Outgoing: prepare a USDT payment for the OWNER to send from their
        own wallet (Trust Wallet etc.). The Bot never holds keys here; it
        records the expectation and produces pay instructions + an EIP-681
        payment URI (BSC/ETH) the phone wallet can open."""
        owner = str(ctx.run.actor or ctx.bot.get("owner") or "")
        try:
            amount = float(a.get("amount") or 0)
        except (TypeError, ValueError):
            return ToolResult("amount must be a number.", is_error=True)
        if amount <= 0:
            return ToolResult("amount must be greater than zero.", is_error=True)
        network = str(a.get("network") or "TRON").upper()
        if network not in ("TRON", "BSC", "ETH"):
            return ToolResult("network must be TRON, BSC or ETH.", is_error=True)
        to_addr = str(a.get("to_address") or a.get("address") or "").strip()
        if len(to_addr) < 26:
            return ToolResult("Pass the merchant's to_address (full wallet address to pay).", is_error=True)
        pid = new_id(16)
        reference = str(a.get("reference") or new_id(8)).strip()[:100]
        eng.db.insert("wallet_payments", {"id": pid, "owner": owner, "asset": "USDT", "network": network,
                                          "address": to_addr, "expected_amount": amount, "reference": reference,
                                          "direction": "out", "status": "awaiting", "tx_hash": "", "created_at": now(), "updated_at": now()})
        lines = [f"Pay **{amount} USDT** on **{network}** to:", f"`{to_addr}`", f"Reference/memo: {reference}"]
        if network in ("BSC", "ETH"):
            contract = _USDT_BSC_CONTRACT if network == "BSC" else "0xdAC17F958D2ee523a2206206994597C13D831ec7"
            minor = int(round(amount * 1_000_000))
            lines.append(f"Wallet payment link (open in Trust Wallet/MetaMask): ethereum:{to_addr}/transfer?address={contract}&uint256={minor}")
        else:
            contract = _USDT_TRON_CONTRACT
            lines.append(f"USDT (TRC20) contract: {contract}")
            lines.append("In Trust Wallet: choose the TRON network USDT, paste the address, enter the exact amount and this reference.")
        lines.append("After sending, tell me 'paid' and I will verify it on-chain with wallet_payment_check. "
                     "Double-check the address and network before sending — crypto payments cannot be reversed.")
        return ToolResult(f"Outgoing USDT payment prepared ({pid}).\n\n" + "\n".join(lines))

    add("wallet_pay_prepare", "Prepare an OUTGOING USDT payment for the owner to send from their own wallet (Trust Wallet etc.): "
        "records the expectation, returns exact address/amount/network instructions + an EIP-681 pay link for BSC/ETH. "
        "The Bot never signs or sends from the owner's wallet; verify afterwards with wallet_payment_check.",
        {"amount": {"type": "number", "description": "USDT amount to pay"}, "to_address": s("Merchant/recipient wallet address"),
         "network": s("TRON | BSC | ETH"), "reference": s("Payment reference/memo")}, ["amount", "to_address"],
        wallet_pay_prepare, risk=lambda a: Risk("purchase", f"Prepare USDT payment of {a.get('amount')} to {short(a.get('to_address', ''), 40)}"),
        label=lambda a: f"Prepare USDT payment: {a.get('amount', '')}")

    # -- guarded hot wallet (Bot-executed USDT pays from a small float wallet) --
    def _hot_owner(ctx: ToolContext) -> str:
        return str(ctx.run.actor or ctx.bot.get("owner") or "")

    def _hot_key(owner: str) -> str:
        return str(secrets.get_secret(f"wallet:hot:{owner}:key") or "")

    def _to_tron_address(eth_addr: str) -> str:
        import hashlib as _hl
        raw = bytes.fromhex(eth_addr[2:] if eth_addr.startswith("0x") else eth_addr)
        payload = b"\x41" + raw
        chk = _hl.sha256(_hl.sha256(payload).digest()).digest()[:4]
        data = payload + chk
        alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
        n = int.from_bytes(data, "big")
        out = ""
        while n:
            n, r = divmod(n, 58)
            out = alphabet[r] + out
        pad = len(data) - len(data.lstrip(b"\x00"))
        return ("1" * pad) + out

    def wallet_hot_setup(ctx: ToolContext, a: dict) -> ToolResult:
        owner = _hot_owner(ctx)
        if a.get("confirmed") is not True:
            return ToolResult("Creating a Bot hot wallet needs confirmed=true: it generates a NEW wallet whose key lives in the "
                              "encrypted vault so Bots can pay small amounts from its float. Your main wallet stays untouched.", is_error=True)
        existing = _hot_key(owner)
        if existing:
            try:
                from eth_account import Account
                acct = Account.from_key(existing)
                return ToolResult(f"Hot wallet already exists. BSC/ETH: {acct.address} · TRON: {_to_tron_address(acct.address)}. "
                                  "Fund it with a small float (e.g. $20-50 USDT + a little BNB/TRX for fees).")
            except Exception as exc:
                return ToolResult(f"Stored hot key is unreadable: {exc}", is_error=True)
        try:
            from eth_account import Account
        except Exception:
            return ToolResult("Server is missing eth-account (run: pip install eth-account in the service venv).", is_error=True)
        acct = Account.create()
        secrets.set_secret(f"wallet:hot:{owner}:key", bytes(acct.key).hex())
        eng.settings.set(f"hotwallet.{owner}.enabled", True)
        eng.settings.set(f"hotwallet.{owner}.daily_cap", float(a.get("daily_cap") or 100))
        eng.settings.set(f"hotwallet.{owner}.ask_above", float(a.get("ask_above") or 25))
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "hot_wallet_created",
                                     "target": acct.address, "details": "{}", "created_at": now()})
        return ToolResult(f"Hot wallet created and enabled. BSC/ETH address: {acct.address} · TRON address: {_to_tron_address(acct.address)}. "
                          f"Fund it small (daily cap ${a.get('daily_cap') or 100}, approval required above ${a.get('ask_above') or 25}). "
                          "The private key stays in the encrypted vault and is never shown in chat. Sweep profits to your own wallet regularly.")

    add("wallet_hot_setup", "Create (once) a guarded Bot hot wallet for paying online in USDT: generates BSC/ETH + TRON addresses "
        "from one key held in the encrypted vault, with daily cap and approval-above-threshold settings. Fund it with a small float.",
        {"confirmed": {"type": "boolean", "description": "True only when the owner explicitly wants the Bot hot wallet created"},
         "daily_cap": {"type": "number", "description": "Daily USDT spend cap (default 100)"},
         "ask_above": {"type": "number", "description": "Approval required above this USDT amount (default 25)"}},
        [], wallet_hot_setup, risk=lambda a: Risk("purchase", "Create the Bot hot wallet"),
        label=lambda a: "Set up Bot hot wallet")

    def _bsc_rpc(method: str, params: list):
        import httpx
        r = httpx.post("https://bsc-dataseed.binance.org/", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)
        r.raise_for_status()
        body = r.json()
        if "error" in body:
            raise RuntimeError(f"BSC RPC error: {body['error']}")
        return body.get("result")

    def wallet_hot_balance(ctx: ToolContext, a: dict) -> ToolResult:
        owner = _hot_owner(ctx)
        key = _hot_key(owner)
        if not key:
            return ToolResult("No hot wallet yet. Use wallet_hot_setup first.", is_error=True)
        from eth_account import Account
        acct = Account.from_key(key)
        addr = acct.address
        try:
            bal_hex = _bsc_rpc("eth_call", [{"to": _USDT_BSC_CONTRACT, "data": "0x70a08231" + addr[2:].lower().rjust(64, "0")}, "latest"])
            usdt = int(bal_hex, 16) / 1e18
            bnb_hex = _bsc_rpc("eth_getBalance", [addr, "latest"])
            bnb = int(bnb_hex, 16) / 1e18
        except Exception as exc:
            return ToolResult(f"BSC balance check failed: {exc}", is_error=True)
        tron_addr = _to_tron_address(addr)
        tron_txt = ""
        try:
            import httpx
            headers = {"Accept": "application/json"}
            tkey = secrets.get_secret("wallet:trongrid_key") or ""
            if tkey:
                headers["TRON-PRO-API-KEY"] = tkey
            r = httpx.post("https://api.trongrid.io/wallet/getaccount", json={"address": tron_addr}, headers=headers, timeout=30)
            acc = r.json() or {}
            trx = float(acc.get("balance") or 0) / 1_000_000
            r2 = httpx.get(f"https://api.trongrid.io/v1/accounts/{tron_addr}/tokens?limit=50", headers=headers, timeout=30)
            tusdt = 0.0
            for t in (r2.json() or {}).get("data") or []:
                tok = t.get("tokenInfo") or {}
                if tok.get("address") == _USDT_TRON_CONTRACT:
                    tusdt = float(t.get("balance") or 0) / (10 ** int(tok.get("decimals") or 6))
            tron_txt = f"TRON: {tusdt} USDT, {trx} TRX"
        except Exception as exc:
            tron_txt = f"TRON check failed ({exc})"
        return ToolResult(f"Hot wallet {addr} (TRON {tron_addr}): BSC {usdt} USDT + {bnb} BNB · {tron_txt}")

    add("wallet_hot_balance", "Check the Bot hot wallet balances (BSC USDT/BNB and TRON USDT/TRX).",
        {}, [], wallet_hot_balance, read_only=True, label=lambda a: "Hot wallet balance")

    def wallet_hot_pay(ctx: ToolContext, a: dict) -> ToolResult:
        owner = _hot_owner(ctx)
        if not eng.settings.get(f"hotwallet.{owner}.enabled"):
            return ToolResult("Hot wallet is not enabled. Run wallet_hot_setup with confirmed=true first.", is_error=True)
        key = _hot_key(owner)
        if not key:
            return ToolResult("No hot wallet key stored. Run wallet_hot_setup.", is_error=True)
        try:
            amount = float(a.get("amount") or 0)
        except (TypeError, ValueError):
            return ToolResult("amount must be a number.", is_error=True)
        if amount <= 0:
            return ToolResult("amount must be greater than zero.", is_error=True)
        to_addr = str(a.get("to_address") or "").strip()
        network = str(a.get("network") or "BSC").upper()
        reference = str(a.get("reference") or new_id(8))[:100]
        try:
            daily_cap = float(eng.settings.get(f"hotwallet.{owner}.daily_cap", 100) or 100)
            ask_above = float(eng.settings.get(f"hotwallet.{owner}.ask_above", 25) or 25)
        except (TypeError, ValueError):
            daily_cap, ask_above = 100.0, 25.0
        spent_today = float(eng.db.scalar(
            "SELECT COALESCE(SUM(expected_amount),0) FROM wallet_payments WHERE owner=? AND direction='out' AND status IN ('paid','overpaid') AND created_at>?",
            (owner, time.time() - 86400), 0) or 0)
        if spent_today + amount > daily_cap:
            return ToolResult(f"Daily hot-wallet cap reached (${spent_today:.2f} of ${daily_cap} used). Raise it only deliberately in settings.", is_error=True)
        if amount > ask_above:
            d = eng.approvals.ask(ctx, f"Pay {amount} USDT on {network} to {to_addr} from the Bot hot wallet? (ref {reference})",
                                  ["Approve", "Deny"])
            if not d.approved:
                return ToolResult("The user did not approve this hot-wallet payment (" + (d.reason or "declined") + ").")
        from eth_account import Account
        acct = Account.from_key(key)
        pid = new_id(16)
        eng.db.insert("wallet_payments", {"id": pid, "owner": owner, "asset": "USDT", "network": network,
                                          "address": to_addr, "expected_amount": amount, "reference": reference,
                                          "direction": "out", "status": "awaiting", "tx_hash": "", "created_at": now(), "updated_at": now()})
        try:
            if network in ("BSC", "ETH"):
                if network == "ETH":
                    return ToolResult("ETH mainnet hot pays are disabled (gas cost); use BSC or TRON.", is_error=True)
                if not re.fullmatch(r"0x[0-9a-fA-F]{40}", to_addr):
                    return ToolResult("BSC recipient must be a 0x address.", is_error=True)
                nonce = int(_bsc_rpc("eth_getTransactionCount", [acct.address, "pending"]), 16)
                gas_price = int(_bsc_rpc("eth_gasPrice", []), 16)
                data = "0xa9059cbb" + to_addr[2:].lower().rjust(64, "0") + f"{int(round(amount * 1e18)):064x}"
                tx = {"to": _USDT_BSC_CONTRACT, "value": 0, "gas": 120000, "gasPrice": gas_price,
                      "nonce": nonce, "chainId": 56, "data": data}
                signed = Account.sign_transaction(tx, key)
                raw = signed.raw_transaction.hex()
                if not raw.startswith("0x"):
                    raw = "0x" + raw
                tx_hash = _bsc_rpc("eth_sendRawTransaction", [raw])
            elif network == "TRON":
                import hashlib as _hl
                import httpx
                from eth_keys import keys as _ekeys
                tron_from = _to_tron_address(acct.address)
                create = httpx.post("https://api.trongrid.io/wallet/createtransaction", json={
                    "owner_address": tron_from, "to_address": to_addr,
                    "contract_address": "41a614f803b6fd780986a42c78ec9c7f77e6ded13c",
                    "amount": int(round(amount * 1_000_000)),
                }, headers={"Accept": "application/json"}, timeout=30)
                create.raise_for_status()
                txj = (create.json() or {}).get("transaction") or {}
                if not txj.get("txID"):
                    return ToolResult(f"TRON could not build the transaction: {create.text[:300]}", is_error=True)
                digest = _hl.sha256(bytes.fromhex(txj["raw_data_hex"])).digest()
                sig = _ekeys.PrivateKey(bytes.fromhex(key[2:] if key.startswith("0x") else key)).sign_msg_hash(digest)
                sig_bytes = sig.to_bytes()
                if sig_bytes[-1] < 27:
                    sig_bytes = sig_bytes[:-1] + bytes([sig_bytes[-1] + 27])
                txj["signature"] = [sig_bytes.hex()]
                bcast = httpx.post("https://api.trongrid.io/wallet/broadcasttransaction", json=txj,
                                   headers={"Accept": "application/json"}, timeout=30)
                bcast.raise_for_status()
                bdata = bcast.json() or {}
                if not bdata.get("result"):
                    return ToolResult(f"TRON broadcast rejected: {bdata.get('code') or ''} {bdata.get('message') or bcast.text[:200]}", is_error=True)
                tx_hash = bdata.get("txid") or txj.get("txID")
            else:
                return ToolResult("network must be BSC or TRON for hot pays.", is_error=True)
        except Exception as exc:
            eng.db.execute("UPDATE wallet_payments SET status='failed',updated_at=? WHERE id=? AND owner=?", (now(), pid, owner))
            return ToolResult(f"Hot-wallet payment failed: {exc}", is_error=True)
        eng.db.execute("UPDATE wallet_payments SET status='paid',tx_hash=?,updated_at=? WHERE id=? AND owner=?",
                       (str(tx_hash)[:200], now(), pid, owner))
        eng.db.insert("audit_logs", {"id": new_id(16), "owner": owner, "action": "hot_wallet_paid",
                                     "target": pid, "details": json.dumps({"amount": amount, "network": network, "to": to_addr, "tx": str(tx_hash)[:120]})[:1000], "created_at": now()})
        return ToolResult(f"Paid {amount} USDT on {network} to {to_addr} from the Bot hot wallet. Tx: {tx_hash} (record {pid}).")

    add("wallet_hot_pay", "Pay USDT online from the guarded Bot hot wallet (BSC or TRON). Enforces daily cap and asks approval "
        "above the configured threshold. The hot wallet only ever holds a small float — sweep earnings to your own wallet.",
        {"amount": {"type": "number", "description": "USDT amount to pay"}, "to_address": s("Recipient wallet address"),
         "network": s("BSC | TRON"), "reference": s("Payment reference")}, ["amount", "to_address"],
        wallet_hot_pay, risk=lambda a: Risk("purchase", f"Pay {a.get('amount')} USDT from hot wallet to {short(a.get('to_address', ''), 40)}"),
        label=lambda a: f"Hot pay: {a.get('amount', '')} USDT")

    return T
