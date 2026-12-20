"""Android parity pages part 3: Email, Tools (image/code/collaborate),
Android Box, phone Device-Bridge queue, Connectors live catalog and the
Control Centre — desktop counterparts of rn-app/src/WebUI.js views."""
from __future__ import annotations

import base64
import json

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QTabWidget, QVBoxLayout, QWidget, QFileDialog, QInputDialog)

from .api import Api
from .pages_inbox import fill_row, make_table
from .pages_parity import DataPage, FormDialog, bot_combo, cell_text, rows_of, show_json
from .store import Store
from .widgets import button, card, label, PageHeader, page_layout

try:
    from . import theme
except Exception:  # pragma: no cover
    theme = None  # type: ignore


# --------------------------------------------------------------------- Email
class EmailPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Email", "Your IMAP inbox connection, this Bot's inbox view, and sending through a Bot."))
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        # IMAP configure tab
        t1 = QWidget()
        lv1 = QVBoxLayout(t1)
        f1 = QFormLayout()
        lv1.addLayout(f1)
        self.host = QLineEdit("imap.gmail.com")
        self.port = QLineEdit("993")
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.use_ssl = QCheckBox("Use SSL")
        self.use_ssl.setChecked(True)
        f1.addRow("Host", self.host)
        f1.addRow("Port", self.port)
        f1.addRow("Username / email", self.username)
        f1.addRow("Password / app password", self.password)
        f1.addRow("", self.use_ssl)
        self.imap_msg = label("", muted=True)
        f1.addRow("", self.imap_msg)
        bar1 = QHBoxLayout()
        bar1.addWidget(button("Save IMAP settings", primary=True, on=self.save_imap))
        bar1.addWidget(button("Poll inbox now", on=self.poll_imap))
        bar1.addWidget(button("Create approvals from inbox", on=self.create_approvals))
        bar1.addStretch(1)
        lv1.addLayout(bar1)
        lv1.addStretch(1)
        tabs.addTab(t1, "IMAP connection")

        # Bot inbox tab
        t2 = QWidget()
        v2 = QVBoxLayout(t2)
        bar2 = QHBoxLayout()
        self.bot_picker = bot_combo(store)
        bar2.addWidget(self.bot_picker)
        bar2.addWidget(button("Load inbox", primary=True, on=self.load_inbox))
        bar2.addStretch(1)
        v2.addLayout(bar2)
        self.inbox = make_table(["From", "Subject", "Date", "Snippet"], -1)
        v2.addWidget(self.inbox, 1)
        self.inbox_detail = QPlainTextEdit()
        self.inbox_detail.setReadOnly(True)
        self.inbox_detail.setMaximumHeight(150)
        v2.addWidget(self.inbox_detail)
        self.inbox.itemSelectionChanged.connect(self._inbox_detail)
        tabs.addTab(t2, "Bot inbox")

        # Send tab
        t3 = QWidget()
        f3 = QFormLayout(t3)
        self.s_bot = bot_combo(store)
        self.s_to = QLineEdit()
        self.s_subject = QLineEdit()
        self.s_body = QPlainTextEdit()
        self.s_body.setMinimumHeight(140)
        f3.addRow("Send through Bot", self.s_bot)
        f3.addRow("To", self.s_to)
        f3.addRow("Subject", self.s_subject)
        f3.addRow("Body", self.s_body)
        f3.addRow("", button("Send via Bot", primary=True, on=self.send_mail))
        tabs.addTab(t3, "Send email")

        # Templates tab
        t4 = QWidget()
        v4 = QVBoxLayout(t4)
        v4.addWidget(button("Refresh templates", icon="refresh", on=self.load_templates))
        self.templates = make_table(["Name", "Subject", "Updated"], -1)
        v4.addWidget(self.templates, 1)
        tabs.addTab(t4, "Templates")
        self._templates: list[dict] = []

    def _t(self, body):
        self.api.post("/api/email/imap/configure", body, lambda d: self.imap_msg.setText("Saved: " + str(d.get("email") or "ok")),
                      lambda e: self.imap_msg.setText(e))

    def save_imap(self) -> None:
        try:
            port = int(self.port.text().strip() or 993)
        except ValueError:
            port = 993
        self._t({"host": self.host.text().strip(), "port": port, "username": self.username.text().strip(),
                 "password": self.password.text(), "use_ssl": self.use_ssl.isChecked()})

    def poll_imap(self) -> None:
        def ok(d):
            items = rows_of(d, "items", "emails")
            self.imap_msg.setText(f"Polled: {len(items)} message(s).")
            self.inbox_detail.setPlainText(json.dumps(items, indent=2, default=str)[:8000])
        self.api.get("/api/email/imap/poll", ok, lambda e: self.imap_msg.setText(e))

    def create_approvals(self) -> None:
        def ok(d):
            self.imap_msg.setText(f"Created {d.get('count', 0)} approval(s) from your inbox — see Inbox.")
        self.api.post("/api/email/imap/create-approvals", {}, ok, lambda e: self.imap_msg.setText(e))

    def load_inbox(self) -> None:
        bid = self.bot_picker.currentData()
        if not bid:
            return
        def ok(d):
            rows = rows_of(d, "emails", "items")
            self.inbox.setRowCount(0)
            for r in rows:
                if isinstance(r, dict):
                    fill_row(self.inbox, [cell_text(r.get("from") or r.get("sender")), cell_text(r.get("subject")), cell_text(r.get("date") or r.get("created_at")), cell_text(r.get("snippet") or r.get("body"))[:160]], r)
            self.inbox.resizeRowsToContents()
            self.inbox_detail.setPlainText(f"source={d.get('source')} connected={d.get('connected')} count={d.get('count')}" + (f"\n{d.get('message')}" if d.get("message") else ""))
        self.api.get("/api/email/inbox", ok, lambda e: self.toast.emit(e, "error"), params={"bot_id": bid, "limit": 25})

    def _inbox_detail(self) -> None:
        r = self.inbox.currentRow()
        if r >= 0 and self.inbox.item(r, 0) is not None:
            d = self.inbox.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if isinstance(d, dict):
                self.inbox_detail.setPlainText(json.dumps(d, indent=2, default=str))

    def send_mail(self) -> None:
        body = {"bot_id": self.s_bot.currentData(), "to": self.s_to.text().strip(), "subject": self.s_subject.text().strip(), "body": self.s_body.toPlainText()}
        self.api.post("/api/email/send", body, lambda _d: self.toast.emit("Handed to the Bot to send (with its normal approvals).", "ok"), lambda e: self.toast.emit(e, "error"))

    def load_templates(self) -> None:
        def ok(d):
            self._templates = rows_of(d, "templates")
            self.templates.setRowCount(0)
            for r in self._templates:
                if isinstance(r, dict):
                    fill_row(self.templates, [cell_text(r.get("name") or r.get("title")), cell_text(r.get("subject")), cell_text(r.get("updated_at") or r.get("created_at"))], r)
            self.templates.resizeRowsToContents()
        self.api.get("/api/email/templates", ok, lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Tools (image / code / collaborate)
class ToolsPage(QWidget):
    toast = Signal(str, str)
    openThread = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        self._img_b64 = ""
        self._img_mime = "image/png"
        v = page_layout(self, PageHeader("Tools", "Image understanding and generation, disposable-VM code execution, and multi-Bot collaboration."))
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        # Image understand
        t = QWidget(); lv = QVBoxLayout(t)
        lv.addWidget(button("Choose image…", on=self._pick_image))
        self.img_preview = QLabel("No image chosen")
        self.img_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lv.addWidget(self.img_preview, 1)
        self.img_prompt = QLineEdit("Describe this image in detail.")
        lv.addWidget(self.img_prompt)
        self.img_result = QPlainTextEdit(); self.img_result.setReadOnly(True); self.img_result.setMaximumHeight(180)
        lv.addWidget(self.img_result)
        lv.addWidget(button("Analyze image", primary=True, on=self.analyze_image))
        tabs.addTab(t, "Understand image")

        # Image generate
        t = QWidget(); lv = QVBoxLayout(t)
        self.gen_prompt = QLineEdit()
        self.gen_prompt.setPlaceholderText("Describe the image to generate…")
        lv.addLayout(QHBoxLayout())
        row = QHBoxLayout(); row.addWidget(self.gen_prompt, 1); row.addWidget(button("Generate", primary=True, on=self.generate_image)); lv.addLayout(row)
        self.gen_result = label("", muted=True)
        lv.addWidget(self.gen_result)
        self.gen_open = button("Open full image", on=self._open_gen)
        self.gen_open.setEnabled(False)
        lv.addWidget(self.gen_open)
        lv.addStretch(1)
        tabs.addTab(t, "Generate image")

        # Code execute
        t = QWidget(); lv = QVBoxLayout(t)
        self.code = QPlainTextEdit()
        self.code.setPlainText("print('hello from the disposable VM')")
        lv.addWidget(self.code, 1)
        lv.addWidget(button("Run code", primary=True, on=self.run_code))
        self.code_out = QPlainTextEdit(); self.code_out.setReadOnly(True); self.code_out.setMaximumHeight(220)
        lv.addWidget(self.code_out)
        tabs.addTab(t, "Run code")

        # Collaborate
        t = QWidget(); lv = QVBoxLayout(t)
        lv.addWidget(label("Pick at least two Bots (planner → executor → reviewer run in order on the first three).", muted=True))
        self.bot_list = QListWidget()
        self.bot_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        for b in store.bots:
            if not b.get("archived"):
                it = QListWidgetItem(f"{b.get('emoji') or ''} {b['name']}".strip())
                it.setData(Qt.ItemDataRole.UserRole, b["id"])
                self.bot_list.addItem(it)
        lv.addWidget(self.bot_list, 1)
        self.collab_task = QLineEdit()
        self.collab_task.setPlaceholderText("Task for the team…")
        row = QHBoxLayout(); row.addWidget(self.collab_task, 1); row.addWidget(button("Start collaboration", primary=True, on=self.collaborate)); lv.addLayout(row)
        self.collab_out = QPlainTextEdit(); self.collab_out.setReadOnly(True); self.collab_out.setMaximumHeight(200)
        lv.addWidget(self.collab_out)
        tabs.addTab(t, "Collaborate")

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose image", "", "Images (*.png *.jpg *.jpeg *.webp *.gif)")
        if not path:
            return
        with open(path, "rb") as f:
            data = f.read()
        self._img_b64 = base64.b64encode(data).decode()
        ext = path.rsplit(".", 1)[-1].lower()
        self._img_mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}.get(ext, "image/png")
        pm = QPixmap()
        if pm.loadFromData(data):
            self.img_preview.setPixmap(pm.scaled(420, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def analyze_image(self) -> None:
        if not self._img_b64:
            self.img_result.setPlainText("Choose an image first.")
            return
        body = {"image_data": f"data:{self._img_mime};base64,{self._img_b64}", "prompt": self.img_prompt.text().strip() or "Describe this image in detail."}
        def ok(d):
            if d.get("ok") is False:
                self.img_result.setPlainText("Error: " + str(d.get("error") or "image understanding failed"))
            else:
                self.img_result.setPlainText(str(d.get("description") or json.dumps(d, default=str)))
        self.api.post("/api/image/understand", body, ok, lambda e: self.img_result.setPlainText(e))

    def generate_image(self) -> None:
        prompt = self.gen_prompt.text().strip()
        if not prompt:
            return
        def ok(d):
            if d.get("ok") is False or not d.get("image_url"):
                self.gen_result.setText("Generation failed: " + str(d.get("error") or "no image returned"))
                return
            self._gen_url = d["image_url"]
            self.gen_result.setText(f"Ready via {d.get('provider') or 'image model'}.")
            self.gen_open.setEnabled(True)
        self.api.post("/api/image/generate", {"prompt": prompt}, ok, lambda e: self.gen_result.setText("Generation failed: " + e))

    def _open_gen(self) -> None:
        url = getattr(self, "_gen_url", "")
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def run_code(self) -> None:
        code = self.code.toPlainText()
        def ok(d):
            out = d.get("output") or ""
            err = d.get("error") or ""
            self.code_out.setPlainText((out or "") + (("\n" + err) if err else "") + f"\n[sandbox: {d.get('sandbox') or ''} timed_out={d.get('timed_out')}]")
        self.api.post("/api/code/execute", {"code": code}, ok, lambda e: self.code_out.setPlainText(e), timeout=120)

    def collaborate(self) -> None:
        ids = [it.data(Qt.ItemDataRole.UserRole) for it in self.bot_list.selectedItems()]
        task = self.collab_task.text().strip()
        if len(ids) < 2 or not task:
            self.collab_out.setPlainText("Pick at least two Bots and enter a task.")
            return
        def ok(d):
            self.collab_out.setPlainText(json.dumps(d, indent=2, default=str))
            for a in d.get("agents") or []:
                if a.get("thread_id"):
                    self.openThread.emit(a["thread_id"], a.get("bot_id", ""))
        self.api.post("/api/agent/collaborate", {"task": task, "bot_ids": ids}, ok, lambda e: self.collab_out.setPlainText(e))


# --------------------------------------------------------------------- Android Box
class AndroidBoxPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Android Box", "Cloud Android machines: create one, start its desktop, then tap/type/scroll it like a phone."))
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh machines", icon="refresh", on=self.load_machines))
        bar.addWidget(button("Create Android Box", primary=True, on=self.create_box))
        bar.addWidget(button("Start desktop", on=self.start_desktop))
        bar.addWidget(button("Screenshot", on=self.screenshot))
        bar.addStretch(1)
        v.addLayout(bar)
        self.machines = make_table(["Machine", "State"], -1)
        v.addWidget(self.machines, 1)
        self.shot = QLabel("Screenshot appears here")
        self.shot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.shot)
        row = QHBoxLayout()
        self.adb_cmd = QLineEdit()
        self.adb_cmd.setPlaceholderText("adb command, e.g. shell getprop ro.build.version.release")
        row.addWidget(self.adb_cmd, 1)
        row.addWidget(button("Run adb", on=self.run_adb))
        v.addLayout(row)
        row2 = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Text to find / tap / wait for / app to open…")
        row2.addWidget(self.query, 1)
        for lbl, fn in [("Tap text", self.tap_text), ("Find", self.find_text), ("Wait for", self.wait_text), ("Open app", self.open_app),
                        ("Scroll ↑", lambda: self.scroll("up")), ("Scroll ↓", lambda: self.scroll("down")),
                        ("Back", lambda: self.key("back")), ("Home", lambda: self.key("home")), ("Current app", self.current_app)]:
            row2.addWidget(button(lbl, on=fn))
        v.addLayout(row2)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumHeight(220)
        v.addWidget(self.out)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load_machines()

    def _mid(self) -> str:
        r = self.machines.currentRow()
        if r >= 0 and self.machines.item(r, 0) is not None:
            d = self.machines.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if isinstance(d, dict):
                return str(d.get("id") or d.get("machineId") or d.get("machine_id") or "")
        return ""

    def load_machines(self) -> None:
        def ok(d):
            rows = rows_of(d, "machines")
            self.machines.setRowCount(0)
            for r in rows:
                if isinstance(r, dict):
                    fill_row(self.machines, [f"{r.get('name') or ''} ({r.get('id') or r.get('machineId') or ''})", cell_text(r.get("state"))], r)
            self.machines.resizeRowsToContents()
        self.api.get("/api/instabox/machines", ok, lambda e: self.toast.emit(e, "error"))

    def create_box(self) -> None:
        self.api.post("/api/instabox/machines", {"name": "zerothebot-android"}, lambda d: (self.out.setPlainText(json.dumps(d, default=str)[:4000]), self.load_machines()), lambda e: self.toast.emit(e, "error"))

    def start_desktop(self) -> None:
        mid = self._mid()
        if mid:
            self.api.post(f"/api/instabox/machines/{mid}/desktop/start", {"width": 1280, "height": 800}, lambda d: self.out.setPlainText(json.dumps(d, default=str)[:4000]), lambda e: self.toast.emit(e, "error"))

    def screenshot(self) -> None:
        mid = self._mid()
        if not mid:
            return
        def ok(d):
            b64 = d.get("screenshot") or ""
            if b64:
                pm = QPixmap()
                if pm.loadFromData(base64.b64decode(b64)):
                    self.shot.setPixmap(pm.scaledToWidth(560, Qt.TransformationMode.SmoothTransformation))
                    return
            self.out.setPlainText(json.dumps(d, default=str)[:4000])
        self.api.post(f"/api/instabox/machines/{mid}/desktop/screenshot", {}, ok, lambda e: self.toast.emit(e, "error"))

    def run_adb(self) -> None:
        mid = self._mid()
        cmd = self.adb_cmd.text().strip()
        if mid and cmd:
            self.api.post(f"/api/instabox/machines/{mid}/adb", {"cmd": cmd}, lambda d: self.out.setPlainText(json.dumps(d, indent=2, default=str)[:8000]), lambda e: self.toast.emit(e, "error"), timeout=120)

    def _android(self, path: str, body: dict) -> None:
        mid = self._mid()
        if not mid:
            self.out.setPlainText("Select a machine first.")
            return
        self.api.post(f"/api/android/{mid}/{path}", body, lambda d: self.out.setPlainText(json.dumps(d, indent=2, default=str)[:8000]), lambda e: self.out.setPlainText(e), timeout=120)

    def tap_text(self) -> None:
        self._android("tap-text", {"query": self.query.text().strip()})

    def find_text(self) -> None:
        self._android("find", {"query": self.query.text().strip()})

    def wait_text(self) -> None:
        self._android("wait-for-text", {"query": self.query.text().strip(), "timeout": 15})

    def open_app(self) -> None:
        self._android("open-app", {"app": self.query.text().strip()})

    def scroll(self, direction: str) -> None:
        self._android("scroll", {"direction": direction})

    def key(self, k: str) -> None:
        self._android("key", {"key": k})

    def current_app(self) -> None:
        self._android("current-app", {})


# --------------------------------------------------------------------- Phone control queue (Device Bridge, server side)
class DevicePage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Phone control", "Queue jobs for your paired phone. Execution happens on the phone app (Accessibility); desktop manages the queue and policy.",
                         "/api/device/status", [("Key", "k"), ("Value", "v")])
        self.toolbar.addWidget(button("Test bridge (open Settings on phone)", on=self.test_bridge))
        self.toolbar.addWidget(button("Cancel pending jobs", danger=True, on=self.cancel_jobs))
        self.toolbar.addStretch(1)
        prow = QHBoxLayout()
        self.policy = QComboBox()
        self.policy.addItems(["ask", "always", "never"])
        prow.addWidget(label("Phone job policy:", muted=True, wrap=False))
        prow.addWidget(self.policy)
        prow.addWidget(button("Save policy", on=self.save_policy))
        prow.addStretch(1)
        self.layout().insertLayout(2, prow)

    def load(self) -> None:
        def ok(d):
            self.rows = [{"k": k, "v": cell_text(v)} for k, v in d.items()]
            self._render(self.rows)
            if d.get("policy"):
                i = self.policy.findText(str(d["policy"]))
                if i >= 0:
                    self.policy.setCurrentIndex(i)
            self.detail_json(d)
        self.api.get("/api/device/status", ok, lambda e: self.toast.emit(e, "error"))

    def test_bridge(self) -> None:
        self.act_post("/api/device/jobs", {"cmd": "open_app", "args": {"app": "Settings"}, "device": "phone"}, label_done="Job queued for the phone.")

    def cancel_jobs(self) -> None:
        self.api.request("DELETE", "/api/device/jobs", lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))

    def save_policy(self) -> None:
        self.api.put("/api/device/policy", {"policy": self.policy.currentText()}, lambda d: (self.toast.emit("Policy saved.", "ok"), self.load()), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Connectors live catalog
class ConnectorsPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Connectors live", "Every app/plugin/MCP with a live endpoint, probed and classified by the server. Verify, then connect the ready ones.",
                         "/api/connectors/live", [("Kind", "kind"), ("ID", "id"), ("Status", "status"), ("Endpoint", "endpoint"), ("Reason", "reason")], keys=("entries",))
        self.toolbar.addWidget(button("Verify selected", on=self.verify))
        self.toolbar.addWidget(button("Connect selected", primary=True, on=self.connect_one))
        self.toolbar.addWidget(button("Connect all ready (40)", on=self.connect_all))
        self.toolbar.addStretch(1)

    def verify(self) -> None:
        r = self.selected()
        if r:
            self.api.post("/api/connectors/verify", {"kind": r.get("kind"), "id": r.get("id")}, lambda d: (self.detail_json(d), self.load()), lambda e: self.toast.emit(e, "error"))

    def connect_one(self) -> None:
        r = self.selected()
        if not r:
            return
        body = {"kind": r.get("kind"), "id": r.get("id")}
        if r.get("status") == "needs_credentials":
            name, ok1 = QInputDialog.getText(self, "Credentials", "Header name:")
            val, ok2 = QInputDialog.getText(self, "Credentials", "Header value:")
            if not (ok1 and ok2 and name.strip()):
                return
            body["headers"] = {name.strip(): val}
        def ok(d):
            show_json(self, "Connect result", d)
            self.load()
        self.api.post("/api/connectors/connect", body, ok, lambda e: self.toast.emit(e, "error"), timeout=120)

    def connect_all(self) -> None:
        self.api.post("/api/connectors/connect-all", {"limit": 40}, lambda d: show_json(self, "Connect all result", d), lambda e: self.toast.emit(e, "error"), timeout=300)


# --------------------------------------------------------------------- Control Centre
class ControlCentrePage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Control Centre", "Is everything actually up: API, database, browser, computer, phone, providers and alerts."))
        self.tiles = QHBoxLayout()
        v.addLayout(self.tiles)
        self.services = make_table(["Service", "State", "Detail"], -1)
        v.addWidget(self.services, 1)
        v.addWidget(button("Refresh", icon="refresh", on=self.load))
        store.botsChanged.connect(self._agents)
        store.busyChanged.connect(self._agents)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()
        self._agents()

    def _tile(self, caption: str, value: str) -> None:
        c = card()
        cv = QVBoxLayout(c)
        cv.addWidget(label(caption, faint=True, wrap=False))
        cv.addWidget(label(value, h2=True, wrap=False))
        self.tiles.addWidget(c)

    def _agents(self) -> None:
        pass

    def load(self) -> None:
        from .widgets import clear_layout
        clear_layout(self.tiles)
        state = {}

        def finish():
            if len(state) < 4:
                return
            an = state.get("analytics") or {}
            st = state.get("status") or {}
            dev = state.get("device") or {}
            provs = state.get("providers") or []
            notifs = state.get("notifications") or []
            busy = st.get("busy") or {}
            nbots = len([b for b in self.store.bots if not b.get("archived")])
            for cap, val in [("Bots", str(nbots)), ("Task runs", str(an.get("total_turns", "—"))),
                             ("Uptime", (str(round(an.get("uptime_hours", 0))) + "h") if an.get("uptime_hours") is not None else "—"),
                             ("Tokens this week", f"{an.get('week_tokens', 0):,}"), ("Running now", str(len(busy))),
                             ("Unread alerts", str(len(notifs)))]:
                self._tile(cap, val)
            comp = st.get("computer") or {}
            brow = comp.get("browser") or {}
            rows = [
                ("API / database", "online" if an else "unknown", f"v{st.get('version', '?')} · up {round((st.get('uptime') or 0) / 3600, 1)}h"),
                ("Browser", "error" if comp.get("browser_error") else "ok", comp.get("browser_error") or str(brow)[:120]),
                ("Phone (Device Bridge)", "connected" if dev.get("connected") else "offline", f"pending {dev.get('pending', '—')} · policy {dev.get('policy', '—')}"),
                ("Providers", f"{len(provs)} configured", "not tested here — use Settings → Providers → Test"),
                ("Alerts", "none unread" if not notifs else f"{len(notifs)} unread", ""),
                ("Scheduler", "not monitored", "the server API exposes no scheduler health endpoint"),
            ]
            self.services.setRowCount(0)
            for r in rows:
                fill_row(self.services, list(r))
            self.services.resizeRowsToContents()

        def put(k, v):
            state[k] = v
            finish()
        self.api.get("/api/analytics/system", lambda d: put("analytics", d), lambda _e: put("analytics", None))
        self.api.get("/api/status", lambda d: put("status", d), lambda _e: put("status", None))
        self.api.get("/api/device/status", lambda d: put("device", d), lambda _e: put("device", None))
        self.api.get("/api/providers", lambda d: put("providers", rows_of(d)), lambda _e: put("providers", []))
        self.api.get("/api/notifications", lambda d: put("notifications", rows_of(d, "notifications")), lambda _e: put("notifications", []), params={"unread_only": 1, "limit": 100})
