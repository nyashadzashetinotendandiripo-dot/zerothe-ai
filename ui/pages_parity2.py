"""Android parity pages part 2: Library/Pages, Home Connection, Memory hub,
Analytics, Audit log, Notifications, Search everything, Approval Centre,
Ideas and Finance — desktop counterparts of rn-app/src/WebUI.js views."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QTabWidget, QVBoxLayout, QWidget)

from .api import Api
from .pages_inbox import fill_row, fmt_time, make_table
from .pages_parity import DataPage, FormDialog, bot_combo, cell_text, rows_of, show_json
from .store import Store
from .widgets import button, card, chip, label, PageHeader, page_layout, set_chip


# --------------------------------------------------------------------- Library + Pages
class LibraryPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Library", "Pages, files and links your Bots keep. Open a page to edit it like a shared doc.",
                         "/api/library", [("Title", "title"), ("Kind", "kind"), ("Bot", "bot_name"), ("Pinned", "pinned"), ("Updated", "updated_at")], keys=("items",))
        self.toolbar.addWidget(button("＋ Page", primary=True, on=self.new_page))
        self.toolbar.addWidget(button("Open", on=self.open_item))
        self.toolbar.addWidget(button("Pin / unpin", on=self.toggle_pin))
        self.toolbar.addStretch(1)
        self.bot_filter = bot_combo(store, allow_none=True)
        self.toolbar.addWidget(self.bot_filter)
        self.bot_filter.currentIndexChanged.connect(lambda _i: self.load())

    def load(self) -> None:
        bid = self.bot_filter.currentData() if hasattr(self, "bot_filter") else ""
        def ok(d) -> None:
            self.rows = rows_of(d, "items")
            self._render(self.rows)
        self.api.get("/api/library", ok, lambda e: self.toast.emit(e, "error"), params={"bot_id": bid} if bid else {})

    def new_page(self) -> None:
        bid = self.bot_filter.currentData() if hasattr(self, "bot_filter") else ""
        self.act_post("/api/pages", {"title": "Untitled Page", "content": "", "bot_id": bid or ""},
                      lambda d: (self.load(), self.open_page(d.get("id"))), label_done="Page created.")

    def toggle_pin(self) -> None:
        r = self.selected()
        if not r:
            return
        if r.get("kind") == "page" and (r.get("page_id") or r.get("id")):
            pid = r.get("page_id") or r.get("id")
            self.api.get(f"/api/pages/{pid}", lambda d: self.act_put(f"/api/pages/{pid}", {"title": d.get("title", ""), "content": d.get("content", ""), "pinned": not bool(d.get("pinned")), "expected_version": d.get("version")}), lambda e: self.toast.emit(e, "error"))
        elif r.get("id"):
            self.act_put(f"/api/files/{r['id']}/pin", {"pinned": not bool(r.get("pinned"))})

    def open_item(self) -> None:
        r = self.selected()
        if not r:
            return
        if r.get("kind") == "page" or r.get("page_id"):
            self.open_page(r.get("page_id") or r.get("id"))
        elif r.get("url"):
            QDesktopServices.openUrl(QUrl(str(r["url"])))
        elif r.get("path"):
            self.openPage.emit("files")

    def open_page(self, pid) -> None:
        if not pid:
            return
        def ok(d: dict) -> None:
            dlg = QDialog(self)
            dlg.setWindowTitle("Page")
            dlg.resize(760, 560)
            v = QVBoxLayout(dlg)
            title = QLineEdit(d.get("title", ""))
            v.addWidget(title)
            body = QPlainTextEdit(d.get("content", ""))
            v.addWidget(body, 1)
            self._page_editors = label("", muted=True)
            v.addWidget(self._page_editors)
            bar = QHBoxLayout()
            def save():
                self.api.put(f"/api/pages/{pid}", {"title": title.text(), "content": body.toPlainText(), "expected_version": d.get("version")},
                             lambda x: (self.toast.emit("Saved.", "ok"), self.load()), lambda e: self.toast.emit(e, "error"))
            def share():
                self.api.post(f"/api/pages/{pid}/share", {}, lambda x: show_json(dlg, "Share link", x), lambda e: self.toast.emit(e, "error"))
            def revoke():
                self.api.delete(f"/api/pages/{pid}/share", lambda _x: self.toast.emit("Share link revoked.", "ok"), lambda e: self.toast.emit(e, "error"))
            def export():
                path, _ = QFileDialog.getSaveFileName(dlg, "Export page", (title.text() or "page") + ".md", "Markdown (*.md)")
                if path:
                    def okb(data: bytes) -> None:
                        with open(path, "wb") as f:
                            f.write(data)
                        self.toast.emit("Exported.", "ok")
                    self.api.request("GET", f"/api/pages/{pid}/export", okb, lambda e: self.toast.emit(e, "error"), raw=True)
            def delete_page():
                if QMessageBox.question(dlg, "Delete page", "Delete this page?") == QMessageBox.StandardButton.Yes:
                    self.api.delete(f"/api/pages/{pid}", lambda _x: (dlg.accept(), self.load()), lambda e: self.toast.emit(e, "error"))
            bar.addWidget(button("Save", primary=True, on=save))
            bar.addWidget(button("Share link…", on=share))
            bar.addWidget(button("Revoke share", on=revoke))
            bar.addWidget(button("Export .md…", on=export))
            bar.addWidget(button("Delete", danger=True, on=delete_page))
            bar.addStretch(1)
            v.addLayout(bar)
            dlg.exec()
        self.api.get(f"/api/pages/{pid}", ok, lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Connection
class HomeConnectionPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        self.local = str(getattr(getattr(api, "conn", None), "mode", "local")) == "local"
        self._busy = False
        title = "Connection" if self.local else "Home connection"
        desc = ("This desktop runs on this PC and uses this PC's internet directly. No phone app or tunnel is needed."
                if self.local else
                "Whether your Bots' browsers exit via the phone's home internet or the cloud server. The tunnel runs on the phone; this page shows its live status and per-Bot proxy overrides.")
        v = page_layout(self, PageHeader(title, desc))
        self.status_card = card()
        sv = QVBoxLayout(self.status_card)
        sv.setContentsMargins(20, 18, 20, 18)
        top = QHBoxLayout()
        top.addWidget(label("Your Bots currently exit via", h2=True))
        top.addStretch(1)
        self.live_chip = chip("Checking...", "warn")
        top.addWidget(self.live_chip)
        sv.addLayout(top)
        self.exit_label = label("Checking...", h2=True)
        sv.addWidget(self.exit_label)
        self.exit_detail = label("", muted=True)
        sv.addWidget(self.exit_detail)
        self.last_checked = label("", muted=True)
        sv.addWidget(self.last_checked)
        if not self.local:
            how = card()
            hv = QVBoxLayout(how)
            hv.setContentsMargins(14, 12, 14, 12)
            hv.addWidget(label("How to turn it on (desktop can't turn this on)", h2=True))
            hv.addWidget(label("1. Open the ZerotheBot app on your phone.\n2. Turn Home Connection ON and keep the phone online (allow unrestricted battery).\n3. Wait until the phone shows connected/live.\n4. Come back here and press Refresh status.\n\nIf the phone is connected but this stays offline, the tunnel did not reach the VM.", muted=True))
            sv.addWidget(how)
        row = QHBoxLayout()
        self.refresh_btn = button("Refresh status", icon="refresh", primary=True, on=self.refresh)
        row.addWidget(self.refresh_btn)
        row.addWidget(button("Test current exit", icon="play", on=self.test_current_exit))
        row.addStretch(1)
        sv.addLayout(row)
        v.addWidget(self.status_card)

        adv = card()
        av = QVBoxLayout(adv)
        av.setContentsMargins(20, 18, 20, 18)
        av.addWidget(label("Advanced: this Bot's own proxy", h2=True))
        av.addWidget(label("Optional. Use your own SOCKS5/HTTP proxy (e.g. an always-on home device or VPN). Templates {session}, {country} and {owner} are expanded by the server.", muted=True))
        self.bot_picker = bot_combo(store)
        self.bot_picker.currentIndexChanged.connect(lambda _i: self._load_proxy())
        av.addWidget(self.bot_picker)
        self.proxy_text = QLineEdit()
        self.proxy_text.setPlaceholderText("socks5://home:YOUR_SECRET@100.x.x.x:1080")
        av.addWidget(self.proxy_text)
        self.proxy_result = label("", muted=True)
        av.addWidget(self.proxy_result)
        prow = QHBoxLayout()
        prow.addWidget(button("Save for this Bot", primary=True, on=self.save_proxy))
        prow.addWidget(button("Test connection", on=self.test_proxy))
        prow.addStretch(1)
        av.addLayout(prow)
        v.addWidget(adv)
        v.addStretch(1)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._timer.start(8000)
        self.refresh()
        self._load_proxy()

    def hideEvent(self, e) -> None:
        self._timer.stop()
        super().hideEvent(e)

    def _stamp(self) -> None:
        import datetime as _dt
        self.last_checked.setText("Last checked: " + _dt.datetime.now().strftime("%H:%M:%S"))

    def refresh(self) -> None:
        if not self.isVisible() or self._busy:
            return
        self._busy = True
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("Checking...")
        def done() -> None:
            self._busy = False
            self.refresh_btn.setEnabled(True)
            self.refresh_btn.setText("Refresh status")
        def ok(d: dict) -> None:
            done()
            klass = str(d.get("classification") or "")
            parts = [x for x in [d.get("ip"), (d.get("city") or "") + (", " + d["country"] if d.get("country") else ""), d.get("isp")] if x]
            detail = " | ".join(str(x) for x in parts)
            if klass:
                detail = detail + ("  |  " if detail else "") + klass
            self.exit_detail.setText(detail)
            self._stamp()
            if self.local:
                good = klass in ("residential", "mobile")
                self.exit_label.setText("This PC's internet" if good else (d.get("label") or ("Direct connection" if d.get("ip") else "Exit check unavailable")))
                set_chip(self.live_chip, "Direct" if good else "Check exit", "ok" if good else "warn")
            else:
                live = bool(d.get("live"))
                self.exit_label.setText(d.get("label") or ("Connected" if live else "Cloud server (home line offline)"))
                set_chip(self.live_chip, "Live" if live else "Offline", "ok" if live else "bad")
        def err(e: str) -> None:
            done()
            self.exit_label.setText("Status unavailable: " + e)
            set_chip(self.live_chip, "Unavailable", "warn")
            self._stamp()
        self.api.get("/api/network/exit" if self.local else "/api/egress/status", ok, err)

    def test_current_exit(self) -> None:
        self.proxy_result.setText("Testing current exit...")
        def ok(r: dict) -> None:
            parts = [r.get("ip"), r.get("city"), r.get("country"), r.get("isp"), r.get("classification")]
            self.proxy_result.setText(" | ".join(str(x) for x in parts if x) or str(r))
        def err(e: str) -> None:
            self.proxy_result.setText("Test failed: " + e)
        if self.local:
            self.api.get("/api/network/exit", ok, err)
            return
        bid = self.bot_picker.currentData()
        if not bid:
            self.toast.emit("Pick a Bot to test.", "warn")
            return
        if not self.proxy_text.text().strip():
            self.proxy_result.setText("No proxy typed. This Bot exits via the server; use Refresh status above.")
            return
        self.api.post(f"/api/bots/{bid}/network/test-proxy", {"proxy": self.proxy_text.text().strip()}, ok, err)

    def _load_proxy(self) -> None:
        bid = self.bot_picker.currentData()
        if bid:
            self.api.get(f"/api/bots/{bid}", lambda b: self.proxy_text.setText(b.get("net_proxy") or ""), lambda _e: None)

    def save_proxy(self) -> None:
        bid = self.bot_picker.currentData()
        if bid:
            self.api.put(f"/api/bots/{bid}", {"net_proxy": self.proxy_text.text().strip()},
                         lambda _b: self.toast.emit("Saved. New browser sessions for this Bot use that connection.", "ok"),
                         lambda e: self.toast.emit(e, "error"))

    def test_proxy(self) -> None:
        bid = self.bot_picker.currentData()
        if not bid:
            return
        body = {"proxy": self.proxy_text.text().strip()} if self.proxy_text.text().strip() else {}
        def ok(r: dict) -> None:
            if r.get("classification") == "error" or (r.get("detail") and not r.get("ip")):
                self.proxy_result.setText("Test failed: " + str(r.get("detail") or r.get("classification") or ""))
            else:
                parts = [r.get("ip"), r.get("city"), r.get("country"), r.get("isp"), r.get("classification")]
                self.proxy_result.setText(" | ".join(str(x) for x in parts if x))
        self.api.post(f"/api/bots/{bid}/network/test-proxy", body, ok, lambda e: self.proxy_result.setText("Test failed: " + e))


# --------------------------------------------------------------------- Memory hub
class MemoryPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Memory", "Search and manage what each Bot remembers, across all its chats.",
                         "", [("Kind", "kind"), ("Memory", "text"), ("Pinned", "pinned"), ("Source", "source")], keys=("memories",))
        self.bot_picker = bot_combo(store)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search memories…")
        self.query.returnPressed.connect(self.load)
        self.stats_label = label("", muted=True, wrap=False)
        self.toolbar.addWidget(self.bot_picker)
        self.toolbar.addWidget(self.query, 1)
        self.toolbar.addWidget(self.stats_label)
        self.toolbar.addWidget(button("Add…", primary=True, on=self.add_memory))
        self.toolbar.addWidget(button("Edit…", on=self.edit_memory))
        self.toolbar.addWidget(button("Pin / unpin", on=self.toggle_pin))
        self.toolbar.addWidget(button("Delete", danger=True, on=self.delete_memory))
        self.toolbar.addStretch(1)
        self.bot_picker.currentIndexChanged.connect(lambda _i: self.load())

    def load(self) -> None:
        bid = self.bot_picker.currentData()
        if not bid:
            self._render([])
            return
        q = self.query.text().strip()
        self.api.get(f"/api/bots/{bid}/memory/search", lambda d: self._render(rows_of(d, "memories")), lambda e: self.toast.emit(e, "error"), params={"q": q})
        self.api.get(f"/api/bots/{bid}/memory/stats", lambda d: self.stats_label.setText(f"{d.get('total', 0)} memories" + ((" · " + ", ".join(f"{k['kind']}: {k['c']}" for k in d.get("kinds", []))) if d.get("kinds") else "")), lambda _e: None)

    def add_memory(self) -> None:
        bid = self.bot_picker.currentData()
        if not bid:
            return
        fields = [("kind", "Kind", "combo", {"options": [("Fact", "fact"), ("Preference", "preference"), ("Context", "context"), ("File", "file")]}), ("text", "Memory", "multi", {})]
        d = FormDialog(self.api, self.store, "Add memory", fields, {"kind": "fact"}, self)
        if d.exec():
            b = d.body()
            self.act_post(f"/api/bots/{bid}/memory/bulk", {"items": [{"text": b["text"], "kind": b["kind"]}]}, label_done="Memory added.")

    def edit_memory(self) -> None:
        bid = self.bot_picker.currentData()
        r = self.selected()
        if bid and r:
            fields = [("kind", "Kind", "combo", {"options": [("Fact", "fact"), ("Preference", "preference"), ("Context", "context"), ("File", "file")]}), ("text", "Memory", "multi", {})]
            d = FormDialog(self.api, self.store, "Edit memory", fields, r, self)
            if d.exec():
                self.act_put(f"/api/bots/{bid}/memory/{r['id']}", d.body())

    def toggle_pin(self) -> None:
        bid = self.bot_picker.currentData()
        r = self.selected()
        if bid and r:
            self.act_put(f"/api/bots/{bid}/memory/{r['id']}", {"pinned": not bool(r.get("pinned"))})

    def delete_memory(self) -> None:
        bid = self.bot_picker.currentData()
        r = self.selected()
        if bid and r and self.confirm("Delete this memory?"):
            self.api.delete(f"/api/bots/{bid}/memory/{r['id']}", lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Analytics
class AnalyticsPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Analytics", "Turns, success rate, steps and token use per Bot, plus system totals.",
                         "/api/analytics/bots", [("Bot", "name"), ("Turns", "total_turns"), ("Success rate", "success_rate"), ("Steps", "total_steps"), ("Tokens", "total_tokens")], keys=("bots",))
        self.toolbar.addWidget(button("System totals", on=self.system_totals))
        self.toolbar.addStretch(1)

    def system_totals(self) -> None:
        self.api.get("/api/analytics/system", lambda d: show_json(self, "System totals", d), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Audit log
class AuditPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        self._all: list[dict] = []
        v = page_layout(self, PageHeader("Audit log", "Approvals, tool actions and system events in one timeline."))
        bar = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search action, target, details…")
        self.q.textChanged.connect(self._render)
        self.cat = QComboBox()
        self.cat.addItems(["All", "Approvals", "Tools", "Files", "Handoffs", "System"])
        self.cat.currentIndexChanged.connect(lambda _i: self._render())
        self.days = QComboBox()
        self.days.addItems(["All time", "Last day", "Last 7 days", "Last 30 days"])
        self.days.currentIndexChanged.connect(lambda _i: self._render())
        bar.addWidget(button("Refresh", icon="refresh", on=self.load))
        bar.addWidget(self.q, 1)
        bar.addWidget(self.cat)
        bar.addWidget(self.days)
        v.addLayout(bar)
        self.table = make_table(["When", "Bot", "Action", "Target", "Status", "Details"], 4)
        v.addWidget(self.table, 1)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()

    def load(self) -> None:
        got = {"n": 0}
        rows: list[dict] = []

        def finish():
            got["n"] += 1
            if got["n"] >= 3:
                self._all = rows
                self._render()

        def ok_audit(d):
            for r in rows_of(d, "audit_logs"):
                rows.append({"ts": r.get("created_at") or 0, "bot_id": "", "action": r.get("action", ""), "target": r.get("target", ""), "status": "", "details": r.get("details", ""), "src": "system"})
            finish()
        def ok_actions(d):
            for r in rows_of(d):
                rows.append({"ts": r.get("ts") or 0, "bot_id": r.get("bot_id", ""), "action": r.get("tool", ""), "target": r.get("path") or r.get("url", ""), "status": r.get("status", ""), "details": r.get("result") or r.get("args", ""), "src": "tools"})
            finish()
        def ok_apps(d):
            for r in rows_of(d):
                rows.append({"ts": r.get("decided_at") or r.get("created_at") or 0, "bot_id": r.get("bot_id", ""), "action": r.get("summary") or r.get("tool", ""), "target": r.get("title", ""), "status": r.get("status", ""), "details": r.get("reason") or r.get("answer", ""), "src": "approvals"})
            finish()
        self.api.get("/api/audit/logs", ok_audit, lambda _e: finish(), params={"limit": 200})
        self.api.get("/api/actions", ok_actions, lambda _e: finish(), params={"limit": 300})
        self.api.get("/api/approvals", ok_apps, lambda _e: finish(), params={"status": "all", "limit": 200})

    def _render(self, *_a) -> None:
        q = self.q.text().strip().lower()
        cat = self.cat.currentText().lower()
        days = [0, 1, 7, 30][self.days.currentIndex()]
        cutoff = time.time() - days * 86400 if days else 0
        self.table.setRowCount(0)
        for r in sorted(self._all, key=lambda x: x.get("ts") or 0, reverse=True):
            hay = f"{r.get('action')} {r.get('target')} {r.get('details')}".lower()
            if q and q not in hay:
                continue
            if cat != "all":
                want = {"approvals": "approvals", "tools": "tools", "files": "files", "handoffs": "handoffs", "system": "system"}[cat]
                if want in ("files", "handoffs"):
                    if want not in hay:
                        continue
                elif r.get("src") != want:
                    continue
            if cutoff and (r.get("ts") or 0) < cutoff:
                continue
            fill_row(self.table, [fmt_time(r.get("ts") or 0), self.store.bot_name(r.get("bot_id", "")) if r.get("bot_id") else "—", cell_text(r.get("action")), cell_text(r.get("target")), cell_text(r.get("status")), cell_text(r.get("details"))[:200]], r)
        self.table.resizeRowsToContents()


# --------------------------------------------------------------------- Notifications
class NotificationsPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Notifications", "Everything your Bots have told you, newest first.",
                         "/api/notifications?limit=100", [("When", "created_at"), ("Bot", "bot_name"), ("Title", "title"), ("Body", "body"), ("Read", "read")], keys=("notifications",))
        self.toolbar.addWidget(button("Mark all read", on=self.mark_all))
        self.toolbar.addWidget(button("Open", on=self.open_selected))
        self.toolbar.addStretch(1)
        self.table.itemDoubleClicked.connect(lambda _r, _c: self.open_selected())

    def mark_all(self) -> None:
        self.act_post("/api/notifications/read", {}, label_done="All marked read.")

    def open_selected(self) -> None:
        r = self.selected()
        if r:
            if not r.get("read"):
                self.api.post(f"/api/notifications/{r['id']}/read", {}, lambda _d: self.load())
            if r.get("thread_id"):
                self.openThread.emit(r["thread_id"], r.get("bot_id", ""))


# --------------------------------------------------------------------- Search everything
class SearchPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Search everything", "Messages and conversations from every Bot, in one search.",
                         "", [("Type", "type"), ("Title", "title"), ("Snippet", "snippet"), ("Bot", "bot_name"), ("When", "created_at")], keys=("results",))
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search across all Bots…")
        self.query.returnPressed.connect(self.load)
        self.toolbar.addWidget(self.query, 1)
        self.toolbar.addWidget(button("Open result", on=self.open_result))
        self.toolbar.addStretch(1)
        self.table.itemDoubleClicked.connect(lambda _r, _c: self.open_result())

    def load(self) -> None:
        q = self.query.text().strip()
        if len(q) < 2:
            self._render([])
            return
        self.api.get("/api/search/global", lambda d: self._render(rows_of(d, "results")), lambda e: self.toast.emit(e, "error"),
                     params={"q": q, "kinds": "messages,conversations", "limit": 40})

    def open_result(self) -> None:
        r = self.selected()
        if r and r.get("thread_id"):
            self.openThread.emit(r["thread_id"], r.get("bot_id", ""))


# --------------------------------------------------------------------- Approval centre
class ApprovalCenterPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Approval centre", "Pending actions with merchant, price and item details, in one list.",
                         "/api/approvals/center", [("Bot", "bot_name"), ("Category", "category"), ("Summary", "summary"), ("Merchant", "merchant"), ("Price", "price"), ("When", "created_at")], keys=("approvals",))
        self.toolbar.addWidget(button("Allow once", primary=True, on=self.decide_once))
        self.toolbar.addWidget(button("Deny", danger=True, on=self.deny))
        self.toolbar.addWidget(button("Open in chat", on=self.open_chat))
        self.toolbar.addStretch(1)

    def _decide(self, approve: bool) -> None:
        r = self.selected()
        if r:
            self.act_post(f"/api/approvals/{r['id']}/decide", {"approve": approve, "remember": False, "note": ""}, label_done="Decided.")

    def decide_once(self) -> None:
        r = self.selected()
        if r and r.get("category") == "access" and len(r.get("resources") or []) > 1:
            self.open_chat()
            return
        self._decide(True)

    def deny(self) -> None:
        self._decide(False)

    def open_chat(self) -> None:
        r = self.selected()
        if r and r.get("thread_id"):
            self.openThread.emit(r["thread_id"], r.get("bot_id", ""))


# --------------------------------------------------------------------- Ideas
class IdeasPage(QWidget):
    openPage = Signal(str)
    newBot = Signal()
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Ideas", "Sensible next connections based on what you have — and haven't — set up."))
        self.box = QVBoxLayout()
        v.addLayout(self.box)
        v.addStretch(1)
        v.addWidget(button("Refresh", icon="refresh", on=self.load))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()

    def _card(self, title: str, desc: str, btn: str, go) -> None:
        c = card("hover")
        h = QHBoxLayout(c)
        h.setContentsMargins(16, 14, 16, 14)
        col = QVBoxLayout()
        col.addWidget(label(title, h2=True, wrap=False))
        col.addWidget(label(desc, muted=True))
        h.addLayout(col, 1)
        h.addWidget(button(btn, primary=True, on=go))
        self.box.addWidget(c)

    def load(self) -> None:
        from .widgets import clear_layout
        clear_layout(self.box)
        def ok_plugins(plugins):
            pls = rows_of(plugins, "plugins")
            gmail = next((p for p in pls if p.get("id") == "gmail"), None)
            if gmail is not None and not gmail.get("connected"):
                self._card("Connect Gmail", "Let your Bots search, draft and (with approval) send mail.", "Connect", lambda: self.openPage.emit("plugins"))
            if not self.store.bots:
                self._card("Create your first Bot", "Describe its job in one sentence; setup continues in chat.", "New Bot", lambda: self.newBot.emit())
            def ok_mcp(mcps):
                if not rows_of(mcps):
                    self._card("Add an MCP server", "Give your Bots tools from any MCP server by URL or package.", "Open Plugins", lambda: self.openPage.emit("plugins"))
                shown = 0
                for p in pls:
                    if shown >= 3:
                        break
                    if not p.get("connected") and p.get("id") != "gmail":
                        self._card(f"Connect {p.get('name', p.get('id', ''))}", (p.get("description") or "")[:160], "Connect", lambda: self.openPage.emit("plugins"))
                        shown += 1
                if not (gmail and not gmail.get("connected")) and self.store.bots and rows_of(mcps) and not shown:
                    self._card("You're all set up", "Everything you have connected looks good. New ideas appear here as you add Bots and tools.", "Open Plugins", lambda: self.openPage.emit("plugins"))
            self.api.get("/api/mcp", ok_mcp, lambda _e: ok_mcp([]))
        self.api.get("/api/plugins", ok_plugins, lambda _e: ok_plugins([]))


# --------------------------------------------------------------------- Finance / wallet summary
class FinancePage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Finance", "Your plan, weekly token use and what each Bot and model costs.",
                         "/api/usage", [("Bot", "name"), ("Input tokens", "input_tokens"), ("Output tokens", "output_tokens"), ("Turns", "turns")], keys=("per_bot",))
        self.summary = label("", muted=True)
        self.toolbar.addWidget(self.summary)
        self.toolbar.addStretch(1)

    def load(self) -> None:
        def ok(d: dict) -> None:
            self._render(rows_of(d, "per_bot"))
            cost = d.get("cost") or {}
            self.summary.setText(f"Plan usage this week: {d.get('total', 0):,} tokens" +
                                 (f" of {d.get('limit'):,}" if d.get("limit") else "") +
                                 f" · cost {cost.get('currency', '$')}{cost.get('total', 0)}" +
                                 (f" · today {cost.get('currency', '$')}{cost.get('today', 0)}" if cost.get("today") is not None else ""))
            self.detail_json({"cost": cost, "per_model": d.get("per_model"), "daily": d.get("daily"), "unpriced": d.get("unpriced")})
        self.api.get("/api/usage", ok, lambda e: self.toast.emit(e, "error"))
        self.api.get("/api/me", lambda m: self.summary.setText(self.summary.text() + f"  ·  {m.get('plan_label') or m.get('plan') or ''} ({m.get('email') or ''})".strip()), lambda _e: None)
