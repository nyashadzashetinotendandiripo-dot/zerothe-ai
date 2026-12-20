"""Native widgets for Intelligent-UI reply blocks (protocol in core/uiblocks.py).

The model only composes these seven components; block actions can only send a
chat reply or open a link. Anything consequential still goes through tools and
the normal approval cards.
"""
from __future__ import annotations

import ast
import operator
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QDate, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QSlider, QSizePolicy, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import theme
from .widgets import button, card, label


@dataclass
class BlockCtx:
    reply: Callable[[str], None]
    open_url: Callable[[str], None]
    api_get: Callable | None = None      # (path, ok, err) for live blocks


def _wrap(children: list[QWidget], spacing: int = 8) -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(spacing)
    for c in children:
        v.addWidget(c)
    return w


def _buttons_block(d: dict, ctx: BlockCtx) -> QWidget:
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(6)
    for i, it in enumerate((d.get("items") or [])[:6]):
        if not isinstance(it, dict) or not it.get("label"):
            continue
        text = str(it.get("reply") or it.get("label"))
        url = it.get("open") if isinstance(it.get("open"), str) else ""
        if url:
            b = button(str(it["label"]), on=lambda u=url: ctx.open_url(u))
        else:
            b = button(str(it["label"]), primary=(i == 0), on=lambda t=text: ctx.reply(t))
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        v.addWidget(b)
    return box


def _form_block(d: dict, ctx: BlockCtx) -> QWidget:
    out: list[QWidget] = []
    if d.get("title"):
        out.append(label(str(d["title"]), h2=True))
    fields: list[tuple[str, str, QWidget, Callable[[], object]]] = []
    for f in (d.get("fields") or [])[:8]:
        if not isinstance(f, dict) or not f.get("key") or not f.get("label"):
            continue
        key, kind = str(f["key"]), f.get("kind", "text")
        out.append(label(str(f["label"]), muted=True, wrap=False))
        if kind == "long":
            ed = QPlainTextEdit()
            ed.setPlaceholderText(str(f.get("placeholder") or ""))
            ed.setMaximumHeight(80)
            fields.append((key, "long", ed, ed.toPlainText))
        elif kind in ("choice", "select", "radio"):
            ed = QComboBox()
            for o in (f.get("options") or [])[:12]:
                ed.addItem(str(o))
            fields.append((key, "choice", ed, ed.currentText))
        elif kind in ("toggle", "checkbox"):
            ed = QCheckBox(str(f["label"]))
            fields.append((key, "toggle", ed, ed.isChecked))
            out.pop()   # the checkbox carries its own label
        elif kind == "date":
            ed = QDateEdit(QDate.currentDate())
            ed.setCalendarPopup(True)
            fields.append((key, "date", ed, lambda e=ed: e.date().toString(Qt.DateFormat.ISODate)))
        elif kind == "slider":
            ed = QSlider(Qt.Orientation.Horizontal)
            ed.setRange(int(f.get("min", 0)), int(f.get("max", 100)))
            ed.setValue(int(f.get("value", f.get("min", 0))))
            fields.append((key, "slider", ed, ed.value))
        else:
            ed = QLineEdit()
            ed.setPlaceholderText(str(f.get("placeholder") or ""))
            fields.append((key, "text", ed, ed.text))
        out.append(ed)  # type: ignore[arg-type]
    sub = d.get("submit") if isinstance(d.get("submit"), dict) else {}
    tmpl = str(sub.get("message") or "")
    if not tmpl:
        tmpl = "\n".join("%s: {%s}" % (k, k) for k, _, _, _ in fields)

    def send() -> None:
        vals = {k: (("yes" if v() else "no") if kind == "toggle" else str(v())) for k, kind, _, v in fields}
        try:
            msg = tmpl.format(**vals)
        except (KeyError, IndexError, ValueError):
            msg = tmpl
            for k, val in vals.items():
                msg = msg.replace("{" + k + "}", val)
        if msg.strip():
            ctx.reply(msg.strip())

    out.append(button(str(sub.get("label") or "Send"), primary=True, on=send))
    return _wrap(out)


def _table_block(d: dict, ctx: BlockCtx) -> QWidget:  # noqa: ARG001
    _ = ctx
    cols = [str(c) for c in (d.get("columns") or [])[:8]]
    rows = (d.get("rows") or [])[:30]
    out: list[QWidget] = []
    if d.get("caption"):
        out.append(label(str(d["caption"]), muted=True))
    t = QTableWidget(max(0, len(rows)), max(1, len(cols)))
    t.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed)
    t.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
    t.setSortingEnabled(True)
    if cols:
        t.setHorizontalHeaderLabels(cols)
    for r, row in enumerate(rows):
        for c in range(len(cols)):
            cell = row[c] if isinstance(row, list) and c < len(row) else ""
            t.setItem(r, c, QTableWidgetItem(str(cell)))
    t.resizeColumnsToContents()
    t.horizontalHeader().setStretchLastSection(True)
    t.verticalHeader().setVisible(False)
    n = max(1, len(rows))
    t.setMinimumHeight(min(220, 44 + n * 30))
    t.setMaximumHeight(min(280, 44 + n * 30))
    filter_box = QLineEdit()
    filter_box.setPlaceholderText("Filter rows…")
    filter_box.textChanged.connect(lambda q: [t.setRowHidden(i, bool(q) and not any(q.casefold() in (t.item(i, c).text().casefold() if t.item(i, c) else "") for c in range(t.columnCount()))) for i in range(t.rowCount())])
    copy_btn = button("Copy selected / visible CSV", on=lambda: QApplication.clipboard().setText("\n".join(
        ",".join('"' + (t.item(r, c).text() if t.item(r, c) else "").replace('"', '""') + '"' for c in range(t.columnCount()))
        for r in range(t.rowCount()) if not t.isRowHidden(r) and (not t.selectedItems() or any(item.row() == r for item in t.selectedItems())))))
    out.extend([filter_box, copy_btn, t])
    return _wrap(out)


def _app_block(d: dict, ctx: BlockCtx) -> QWidget:
    out: list[QWidget] = []
    if d.get("title"):
        out.append(label(str(d["title"]), h2=True))
    if d.get("description"):
        out.append(label(str(d["description"]), muted=True))
    for item in (d.get("components") or [])[:12]:
        if isinstance(item, dict) and item.get("type") != "app":
            out.append(render_block(item, ctx))
    out.append(label("Safe preview · registered native components only", muted=True, wrap=False))
    return _wrap(out)


def _num(v: object) -> str:
    try:
        f = float(v or 0)
    except (TypeError, ValueError):
        return "—"
    a = abs(f)
    if a >= 1_000_000:
        return f"{f / 1_000_000:.2f}M"
    if a >= 1000:
        return f"{f / 1000:.1f}k"
    return ("%g" % f)


class BlockChart(QWidget):
    """Small bar/line chart painted with the current palette (like DailyBars)."""

    def __init__(self, kind: str, labels: list[str], series: list[tuple[str, list[float]]]):
        super().__init__()
        self.kind = kind if kind in ("bar", "line") else "bar"
        self.labels = labels[:12]
        self.series = [(name, [float(v) for v in vals][:12]) for name, vals in series[:3]]
        self.setMinimumHeight(150)

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = theme.palette()
        cols = [pal["accent"], pal["ok"], pal["warn"]]
        labels, series = self.labels, self.series
        n = max([len(labels)] + [len(v) for _, v in series] + [1])
        mx = max([abs(v) for _, vals in series for v in vals] + [1])
        W, H, pad_l, pad_b, pad_t = self.width(), self.height(), 44, 24, 12
        plot_w = max(10, W - pad_l - 8)
        plot_h = max(10, H - pad_t - pad_b)
        p.setPen(QColor(pal["line"]))
        for g in range(4):
            y = pad_t + plot_h * g / 3
            p.drawLine(pad_l, int(y), W - 8, int(y))
        small = max(8, theme.base_size() - 2)
        p.setPen(QColor(pal["muted"]))
        f = p.font()
        f.setPointSize(small)
        p.setFont(f)
        p.drawText(QRectF(0, pad_t - 2, pad_l - 4, 16), Qt.AlignmentFlag.AlignRight, _num(mx))
        p.drawText(QRectF(0, pad_t + plot_h - 16, pad_l - 4, 16), Qt.AlignmentFlag.AlignRight, "0")
        step = plot_w / n
        for i in range(n):
            x = pad_l + i * step
            if i < len(labels):
                p.setPen(QColor(pal["faint"]))
                p.drawText(QRectF(x, H - pad_b + 2, step, 16), Qt.AlignmentFlag.AlignCenter, str(labels[i])[:10])
            for s, (_, vals) in enumerate(series):
                if i >= len(vals):
                    continue
                h = plot_h * abs(vals[i]) / mx
                y0 = pad_t + plot_h - h
                col = QColor(cols[s % len(cols)])
                if self.kind == "bar":
                    bw = step / (len(series) + 1)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(col)
                    p.drawRoundedRect(QRectF(x + 2 + s * bw, y0, max(2, bw - 2), max(2, h)), 3, 3)
                else:
                    p.setPen(col)
                    if i + 1 < len(vals):
                        h2 = plot_h * abs(vals[i + 1]) / mx
                        p.drawLine(int(x + step / 2), int(y0), int(x + step * 1.5), int(pad_t + plot_h - h2))
                    p.setBrush(col)
                    p.drawEllipse(QRectF(x + step / 2 - 3, y0 - 3, 6, 6))


def _chart_block(d: dict, ctx: BlockCtx) -> QWidget:  # noqa: ARG001
    _ = ctx
    labels = [str(x) for x in (d.get("labels") or [])[:12]]
    series: list[tuple[str, list[float]]] = []
    for s in (d.get("series") or [])[:3]:
        if not isinstance(s, dict):
            continue
        vals = []
        for v in (s.get("values") or [])[:12]:
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                vals.append(0.0)
        series.append((str(s.get("name") or ""), vals))
    out: list[QWidget] = []
    if d.get("title"):
        out.append(label(str(d["title"]), h2=True))
    out.append(BlockChart(str(d.get("kind") or "bar"), labels, series))
    if any(name for name, _ in series):
        import html as _html

        p = theme.palette()
        cols = [p["accent"], p["ok"], p["warn"]]
        leg = QLabel("   ".join('<font color="%s">■</font> %s' % (cols[i % len(cols)], _html.escape(name))
                                for i, (name, _) in enumerate(series) if name))
        leg.setTextFormat(Qt.TextFormat.RichText)
        leg.setStyleSheet(f"color: {p['muted']}; font-size: {theme.base_size() - 1}px;")
        out.append(leg)
    return _wrap(out)


def _steps_block(d: dict, ctx: BlockCtx) -> QWidget:  # noqa: ARG001
    _ = ctx
    p = theme.palette()
    glyph = {"done": ("✓", p["ok"]), "running": ("▶", p["accent"]), "error": ("✗", p["bad"])}
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(4)
    for it in (d.get("items") or [])[:12]:
        if not isinstance(it, dict) or not it.get("label"):
            continue
        g, col = glyph.get(it.get("status"), ("○", p["faint"]))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        dot = QLabel(g)
        dot.setStyleSheet(f"color: {col}; font-size: {theme.base_size()}px;")
        dot.setFixedWidth(16)
        h.addWidget(dot)
        h.addWidget(label(str(it["label"])), 1)
        v.addWidget(row)
    return box


def _stats_block(d: dict, ctx: BlockCtx) -> QWidget:  # noqa: ARG001
    _ = ctx
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    items = [it for it in (d.get("items") or []) if isinstance(it, dict) and it.get("value")][:4]
    for it in items or [{"value": "—", "label": ""}]:
        c = card()
        l = QVBoxLayout(c)
        l.setContentsMargins(14, 10, 14, 10)
        val = label(str(it.get("value")), h1=True, wrap=False)
        l.addWidget(val)
        if it.get("label"):
            l.addWidget(label(str(it["label"]), muted=True, wrap=False))
        h.addWidget(c, 1)
    return row


def safe_eval(src: str) -> float:
    """Evaluate a plain arithmetic expression (numbers, + - * / // % ** and parens)."""
    import operator as _op

    ops = {ast.Add: _op.add, ast.Sub: _op.sub, ast.Mult: _op.mul, ast.Div: _op.truediv,
           ast.FloorDiv: _op.floordiv, ast.Mod: _op.mod, ast.Pow: _op.pow}

    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            return ops[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        raise ValueError("numbers and + - * / // % ** only")

    return ev(ast.parse((src or "").strip().replace("×", "*").replace("÷", "/").replace(",", ""), mode="eval"))


def _calc_block(d: dict, ctx: BlockCtx) -> QWidget:
    p = theme.palette()
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(6)
    if d.get("title"):
        v.addWidget(label(str(d["title"]), h2=True))
    ed = QLineEdit(str(d.get("expression") or ""))
    ed.setPlaceholderText("e.g. 1200*1.2/12")
    res = QLabel("—")
    res.setStyleSheet(f"color: {p['text']}; font-size: {theme.base_size() + 4}px; font-weight: 700;")
    res.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    v.addWidget(ed)
    v.addWidget(res)

    def recalc() -> None:
        try:
            res.setText(("%g" % safe_eval(ed.text())))
        except Exception:  # noqa: BLE001 (blank input, divide by zero, junk)
            res.setText("—")

    ed.textChanged.connect(lambda _t: recalc())
    recalc()
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    h.addWidget(button("Send result", primary=True, on=lambda: ctx.reply(f"{ed.text()} = {res.text()}") if res.text() != "—" else None))
    h.addStretch(1)
    v.addWidget(row)
    return box


_PURCHASE_STATUS = {"awaiting_approval": ("Needs approval", "warn"), "placed": ("Placed", "ok"),
                    "cancelled": ("Cancelled", "muted"), "failed": ("Failed", "bad"),
                    "expired": ("Expired", "bad"), "unknown": ("Status unconfirmed", "muted")}
_TRAVEL_STATUS = {"research": ("Options to review", "accent"), "awaiting_approval": ("Needs approval", "warn"),
                  "booked": ("Provider confirmed", "ok"), "cancelled": ("Cancelled", "muted"),
                  "failed": ("Booking failed", "bad"), "expired": ("Expired", "bad")}


def _kv_row(cap: str, val: object) -> QWidget:
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(label(str(cap), muted=True, wrap=False), 1)
    h.addWidget(label(str(val), muted=True, wrap=False))
    return row


def _status_label(text: str, tone: str) -> QLabel:
    p = theme.palette()
    w = QLabel(text)
    w.setStyleSheet(f"color: {p.get(tone, p['muted'])}; font-weight: 700;")
    return w


def _actions(out: list, actions: object, ctx: BlockCtx, limit: int = 4) -> None:
    for i, a in enumerate([x for x in (actions or [])[:limit] if isinstance(x, dict) and x.get("label")]):
        url = str(a.get("open") or "")
        text = str(a.get("reply") or a["label"])
        if url.startswith("http"):
            out.append(button(str(a["label"]), primary=(i == 0), on=lambda u=url: ctx.open_url(u)))
        else:
            out.append(button(str(a["label"]), primary=(i == 0), on=lambda t=text: ctx.reply(t)))


def _cards_block(d: dict, ctx: BlockCtx) -> QWidget:
    out: list[QWidget] = []
    if d.get("title"):
        out.append(label(str(d["title"]), h2=True))
    cards = [c for c in (d.get("cards") or [])[:5] if isinstance(c, dict) and c.get("title")]
    for c in cards:
        box = card()
        v = QVBoxLayout(box)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(3)
        v.addWidget(label(str(c["title"]), h2=True))
        if c.get("price"):
            v.addWidget(label(str(c["price"])))
        if c.get("why"):
            v.addWidget(label(str(c["why"]), muted=True))
        if c.get("specs"):
            v.addWidget(label(str(c["specs"]), muted=True))
        url = str(c.get("url") or "")
        if url.startswith("https://"):
            v.addWidget(button("Open product page", on=lambda u=url: ctx.open_url(u)))
        out.append(box)
    if not cards:
        out.append(label("No cards.", muted=True))
    _actions(out, d.get("actions"), ctx)
    return _wrap(out)


def _purchase_block(d: dict, ctx: BlockCtx) -> QWidget:
    box = card()
    v = QVBoxLayout(box)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(4)
    head = QWidget()
    h = QHBoxLayout(head)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(label(str(d.get("title") or "Purchase status"), h2=True), 1)
    text, tone = _PURCHASE_STATUS.get(str(d.get("status")), _PURCHASE_STATUS["unknown"])
    h.addWidget(_status_label(text, tone))
    v.addWidget(head)
    if d.get("seller"):
        v.addWidget(label(str(d["seller"]) + (f" · Order {d['order_id']}" if d.get("order_id") else ""), muted=True))
    for item in (d.get("items") or [])[:8]:
        if isinstance(item, dict):
            nm = ((str(item.get("quantity")) + " × ") if item.get("quantity") else "") + str(item.get("name") or "")
            v.addWidget(_kv_row(nm, item.get("price") or ""))
    for cap, val in (("Subtotal", d.get("subtotal")), ("Tax", d.get("tax")), ("Shipping", d.get("shipping"))):
        if val:
            v.addWidget(_kv_row(cap, val))
    if d.get("total"):
        v.addWidget(label(f"Total {d.get('currency') or ''}: {d['total']}", h2=True))
    if d.get("payment_method"):
        v.addWidget(label("Payment method: " + str(d["payment_method"]), muted=True))
    if d.get("delivery"):
        v.addWidget(label("Delivery: " + str(d["delivery"]), muted=True))
    url = str(d.get("url") or "")
    if url.startswith("http"):
        v.addWidget(button("Open seller or order details", on=lambda: ctx.open_url(url)))
    if d.get("status") == "unknown":
        v.addWidget(label("The provider has not confirmed the final order state.", muted=True))
    acts: list[QWidget] = []
    _actions(acts, d.get("actions"), ctx, limit=3)
    for a in acts:
        v.addWidget(a)
    return box


def _shipment_block(d: dict, ctx: BlockCtx) -> QWidget:
    box = card()
    v = QVBoxLayout(box)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(4)
    v.addWidget(label(str(d.get("title") or "Shipment"), h2=True))
    v.addWidget(label(f"{d.get('carrier') or 'Carrier'} · {d.get('status') or 'Status unconfirmed'}", muted=True))
    if d.get("tracking_number"):
        v.addWidget(label("Tracking: " + str(d["tracking_number"])))
    if d.get("eta"):
        v.addWidget(label("Estimated delivery: " + str(d["eta"]), muted=True))
    if d.get("last_update"):
        v.addWidget(label("Last update: " + str(d["last_update"]), muted=True))
    items = [str(x) for x in (d.get("items") or [])[:8]]
    if items:
        v.addWidget(label("Items: " + ", ".join(items), muted=True))
    url = str(d.get("url") or "")
    if url.startswith("http"):
        v.addWidget(button("Track shipment", on=lambda: ctx.open_url(url)))
    return box


def _travel_block(d: dict, ctx: BlockCtx) -> QWidget:
    box = card()
    v = QVBoxLayout(box)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(5)
    opts = [o for o in (d.get("options") or [])[:5] if isinstance(o, dict)]
    head = QWidget()
    h = QHBoxLayout(head)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(label(str(d.get("title") or "Travel options"), h2=True), 1)
    text, tone = _TRAVEL_STATUS.get(str(d.get("status")), _TRAVEL_STATUS["research"])
    h.addWidget(_status_label(text, tone))
    v.addWidget(head)
    v.addWidget(label(f"{str(d.get('kind') or 'trip').capitalize()} · {len(opts)} sourced option{'s' if len(opts) != 1 else ''}", muted=True))
    for i, o in enumerate(opts):
        v.addWidget(label(str(o.get("title") or f"Option {i + 1}")))
        if o.get("provider"):
            v.addWidget(label(str(o["provider"]), muted=True))
        if o.get("price"):
            v.addWidget(label(str(o["price"])))
        if o.get("dates"):
            v.addWidget(label(str(o["dates"]), muted=True))
        if o.get("details"):
            v.addWidget(label(str(o["details"]), muted=True))
        url = str(o.get("url") or "")
        if url.startswith("http"):
            v.addWidget(button("Open provider details", on=lambda u=url: ctx.open_url(u)))
    if not opts:
        v.addWidget(label("No sourced options were included.", muted=True))
    if d.get("confirmation"):
        v.addWidget(label("Provider confirmation: " + str(d["confirmation"])))
    if d.get("status") != "booked":
        v.addWidget(label("Options are research only until the provider confirms a reservation.", muted=True))
    acts: list[QWidget] = []
    _actions(acts, d.get("actions"), ctx, limit=3)
    for a in acts:
        v.addWidget(a)
    return box


def _live_block(d: dict, ctx: BlockCtx) -> QWidget:  # noqa: C901
    source = str(d.get("source") or "meetings")
    try:
        refresh = max(15, min(600, int(d.get("refresh_seconds") or 60)))
    except (TypeError, ValueError):
        refresh = 60
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(6)
    if d.get("title"):
        v.addWidget(label(str(d["title"]), h2=True))
    holder = QWidget()
    hv = QVBoxLayout(holder)
    hv.setContentsMargins(0, 0, 0, 0)
    v.addWidget(holder)
    status = label("Loading…", muted=True)
    v.addWidget(status)

    def load() -> None:
        if ctx.api_get is None:
            status.setText("Live data needs a server connection.")
            return

        def ok(data: dict) -> None:
            status.setText("")
            while hv.count():
                it = hv.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.deleteLater()
            hv.addWidget(_table_block({"caption": str(d.get("title") or "Live") + f" · refreshes {refresh}s",
                                       "columns": data.get("columns") or [], "rows": data.get("rows") or []}, ctx))

        def err(e: str) -> None:
            status.setText("Live data unavailable: " + e)

        ctx.api_get("/api/live-data?kind=" + source, ok, err)

    timer = QTimer(box)
    timer.timeout.connect(load)
    timer.start(refresh * 1000)
    load()
    return box


def _map_block(d: dict, ctx: BlockCtx) -> QWidget:
    try:
        lat, lng = float(d.get("lat")), float(d.get("lng"))
    except (TypeError, ValueError):
        return label("Map needs a latitude and longitude.", muted=True)
    if abs(lat) > 90 or abs(lng) > 180:
        return label("Map coordinates are out of range.", muted=True)
    box = card()
    v = QVBoxLayout(box)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(4)
    if d.get("title"):
        v.addWidget(label(str(d["title"]), h2=True))
    v.addWidget(label(f"{lat:.4f}, {lng:.4f}" + (f" · {d['label']}" if d.get("label") else "")))
    v.addWidget(button("Open in OpenStreetMap", primary=True,
                       on=lambda: ctx.open_url(f"https://www.openstreetmap.org/?mlat={lat}&mlon={lng}#map=15/{lat}/{lng}")))
    v.addWidget(label("© OpenStreetMap", muted=True, wrap=False))
    return box


_RENDER = {"buttons": _buttons_block, "form": _form_block, "table": _table_block, "chart": _chart_block,
           "steps": _steps_block, "stats": _stats_block, "calculator": _calc_block, "app": _app_block,
           "cards": _cards_block, "purchase": _purchase_block, "shipment": _shipment_block,
           "travel": _travel_block, "live": _live_block, "map": _map_block}


def render_block(data: object, ctx: BlockCtx) -> QWidget:
    """Render one parsed ```ui block (unknown shapes become a quiet note, never a crash)."""
    if isinstance(data, dict) and data.get("type") in _RENDER:
        try:
            w = _RENDER[data["type"]](data, ctx)
            if w is not None:
                return w
        except Exception:  # noqa: BLE001 (a malformed block must not break the message)
            pass
        return label("That interactive block didn't render — ask the Bot to try again.", faint=True)
    return label("Unsupported block type — ask the Bot to use text, buttons, a form, a table, a chart, steps, stats, a calculator or cards.", faint=True)
