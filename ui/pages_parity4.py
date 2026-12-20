"""Android parity pages part 4: Server (host), Account & API keys & Plan,
and Admin centre — desktop counterparts of rn-app/src/ServerScreen.js and
the account/admin views in WebUI.js."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget)

from .api import Api
from .pages_inbox import fill_row, make_table
from .pages_parity import DataPage, FormDialog, bot_combo, cell_text, rows_of, show_json
from .store import Store
from .widgets import button, label, PageHeader, page_layout


# --------------------------------------------------------------------- Server / host
class ServerPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Server", "The machine your Bots live on: health, governance, backups, ports, secrets, shell and template upgrades."))
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        # Health
        t = QWidget(); lv = QVBoxLayout(t)
        self.health = QPlainTextEdit(); self.health.setReadOnly(True)
        lv.addWidget(self.health, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh health", icon="refresh", on=self.load_health))
        bar.addWidget(button("Wake machine", on=lambda: self.api.post("/api/host/wake", {}, lambda d: (self.toast.emit("Wake requested.", "ok"), self.load_health()), lambda e: self.toast.emit(e, "error"))))
        bar.addWidget(button("Watch screen", on=self.watch_screen))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Health")

        # Governance
        t = QWidget(); lv = QVBoxLayout(t)
        lv.addWidget(label("Deployment policy override (JSON). Saving replaces the whole override — re-send untouched sections. Restart may be required for some policies.", muted=True))
        self.policy = QPlainTextEdit(); self.policy.setReadOnly(False)
        lv.addWidget(self.policy, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Reload policy", icon="refresh", on=self.load_policy))
        bar.addWidget(button("Save policy", primary=True, on=self.save_policy))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Governance")

        # Backups / snapshots
        t = QWidget(); lv = QVBoxLayout(t)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh", icon="refresh", on=self.load_snaps))
        bar.addWidget(button("Save snapshot…", primary=True, on=self.save_snap))
        bar.addWidget(button("Restore…", on=self.restore_snap))
        bar.addWidget(button("Copy machine…", on=self.fork_machine))
        bar.addWidget(button("Delete snapshot", danger=True, on=self.delete_snap))
        bar.addStretch(1)
        lv.addLayout(bar)
        self.snaps = make_table(["Snapshot", "Status", "Created", "Size", "Template"], -1)
        lv.addWidget(self.snaps, 1)
        tabs.addTab(t, "Backups")

        # Ports
        t = QWidget(); lv = QVBoxLayout(t)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh", icon="refresh", on=self.load_ports))
        bar.addWidget(button("Publish port…", primary=True, on=self.add_port))
        bar.addWidget(button("Unpublish", danger=True, on=self.delete_port))
        bar.addStretch(1)
        lv.addLayout(bar)
        self.ports = make_table(["Port", "Name", "Access", "URL"], -1)
        lv.addWidget(self.ports, 1)
        tabs.addTab(t, "Ports")

        # Secrets
        t = QWidget(); lv = QVBoxLayout(t)
        self.secrets_view = QPlainTextEdit(); self.secrets_view.setReadOnly(True)
        lv.addWidget(self.secrets_view, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh", icon="refresh", on=self.load_secrets))
        bar.addWidget(button("Add Instabox secret…", primary=True, on=self.add_secret))
        bar.addWidget(button("Add vault key…", on=self.add_vault))
        bar.addWidget(button("Use all on this machine", on=self.apply_secrets))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Secrets")

        # Shell
        t = QWidget(); lv = QVBoxLayout(t)
        row = QHBoxLayout()
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("Command to run on the server machine…")
        self.cmd.returnPressed.connect(self.run_cmd)
        row.addWidget(self.cmd, 1)
        row.addWidget(button("Run", primary=True, on=self.run_cmd))
        lv.addLayout(row)
        self.shell_out = QPlainTextEdit(); self.shell_out.setReadOnly(True)
        lv.addWidget(self.shell_out, 1)
        self.history = make_table(["At", "Command", "Status"], -1)
        self.history.setMaximumHeight(160)
        lv.addWidget(self.history)
        self.history.itemSelectionChanged.connect(self._history_pick)
        tabs.addTab(t, "Shell")

        # Upgrade / template
        t = QWidget(); lv = QVBoxLayout(t)
        self.template_view = QPlainTextEdit(); self.template_view.setReadOnly(True)
        lv.addWidget(self.template_view, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh template info", icon="refresh", on=self.load_template))
        bar.addWidget(button("Refresh machine template…", primary=True, on=self.refresh_template))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Upgrade")
        self._machine_name = ""

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load_health()
        self.load_snaps()
        self.load_ports()
        self.load_secrets()
        self.load_history()
        self.load_template()
        self.load_policy()

    def load_health(self) -> None:
        def ok(d):
            m = d.get("machine") or {}
            self._machine_name = str(m.get("name") or self._machine_name)
            self.health.setPlainText(json.dumps(d, indent=2, default=str)[:12000])
        self.api.get("/api/host", ok, lambda e: self.health.setPlainText(f"Host unavailable: {e}"), params={"refresh": 1})

    def watch_screen(self) -> None:
        def ok(d):
            url = d.get("url") or ""
            if url:
                QDesktopServices.openUrl(QUrl(url))
                self.toast.emit("Opened the live screen in your browser (short-lived link).", "ok")
            else:
                self.toast.emit("The server did not return a screen link.", "warn")
        self.api.post("/api/host/desktop", {"viewOnly": True, "ttl": 3600}, ok, lambda e: self.toast.emit(e, "error"))

    def load_policy(self) -> None:
        self.api.get("/api/admin/policy", lambda d: self.policy.setPlainText(json.dumps(d, indent=2, default=str)), lambda e: self.policy.setPlainText(e))

    def save_policy(self) -> None:
        try:
            body = json.loads(self.policy.toPlainText() or "{}")
        except ValueError as e:
            self.toast.emit(f"Policy is not valid JSON: {e}", "error")
            return
        self.api.put("/api/admin/policy", body, lambda _d: self.toast.emit("Policy saved.", "ok"), lambda e: self.toast.emit(e, "error"))

    def _sel_snap(self) -> dict | None:
        r = self.snaps.currentRow()
        if r >= 0 and self.snaps.item(r, 0) is not None:
            d = self.snaps.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def load_snaps(self) -> None:
        def ok(d):
            self.snaps.setRowCount(0)
            for r in rows_of(d, "snapshots"):
                if isinstance(r, dict):
                    fill_row(self.snaps, [cell_text(r.get("name")), cell_text(r.get("status")), cell_text(r.get("created_at")), cell_text(r.get("size")), cell_text(r.get("template"))], r)
            self.snaps.resizeRowsToContents()
        self.api.get("/api/host/snapshots", ok, lambda e: self.toast.emit(e, "error"))

    def save_snap(self) -> None:
        name, ok = QInputDialog.getText(self, "Save snapshot", "Snapshot name (optional):")
        if ok:
            self.api.post("/api/host/snapshots", {"name": name.strip()}, lambda _d: self.load_snaps(), lambda e: self.toast.emit(e, "error"))

    def restore_snap(self) -> None:
        s = self._sel_snap()
        if not s:
            return
        confirm, ok = QInputDialog.getText(self, "Restore snapshot", f"Type the machine name to confirm restoring “{s.get('name', '')}” (replaces the machine):")
        if ok and confirm.strip():
            self.api.post("/api/host/restore", {"snapshotId": s.get("id"), "state": "running", "confirm": confirm.strip()}, lambda _d: self.toast.emit("Restore started.", "ok"), lambda e: self.toast.emit(e, "error"), timeout=300)

    def fork_machine(self) -> None:
        name, ok = QInputDialog.getText(self, "Copy machine", "Name for the copy:")
        if ok and name.strip():
            self.api.post("/api/host/fork", {"name": name.strip()}, lambda d: show_json(self, "Copy result", d), lambda e: self.toast.emit(e, "error"), timeout=300)

    def delete_snap(self) -> None:
        s = self._sel_snap()
        if s and QMessageBox.question(self, "Delete snapshot", "Delete this snapshot?") == QMessageBox.StandardButton.Yes:
            self.api.delete(f"/api/host/snapshots/{s.get('id')}", lambda _d: self.load_snaps(), lambda e: self.toast.emit(e, "error"))

    def _sel_port(self) -> dict | None:
        r = self.ports.currentRow()
        if r >= 0 and self.ports.item(r, 0) is not None:
            d = self.ports.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def load_ports(self) -> None:
        def ok(d):
            self.ports.setRowCount(0)
            for r in rows_of(d, "ports"):
                if isinstance(r, dict):
                    fill_row(self.ports, [cell_text(r.get("port")), cell_text(r.get("name")), cell_text(r.get("access")), cell_text(r.get("url"))], r)
            self.ports.resizeRowsToContents()
        self.api.get("/api/host/ports", ok, lambda e: self.toast.emit(e, "error"))

    def add_port(self) -> None:
        fields = [("port", "Port", "spin", {"min": 1, "max": 65535, "default": 8765}), ("name", "Name", "text", {}),
                  ("access", "Access", "combo", {"options": [("Public", "public"), ("Private", "private")]})]
        d = FormDialog(self.api, self.store, "Publish port", fields, {"port": 8765, "access": "public"}, self)
        if d.exec():
            b = d.body()
            b["port"] = int(b["port"])
            self.api.post("/api/host/ports", b, lambda x: (show_json(self, "Published port", x), self.load_ports()), lambda e: self.toast.emit(e, "error"))

    def delete_port(self) -> None:
        p = self._sel_port()
        if p and QMessageBox.question(self, "Unpublish port", f"Unpublish port {p.get('port')}?") == QMessageBox.StandardButton.Yes:
            self.api.delete(f"/api/host/ports/{p.get('port')}", lambda _d: self.load_ports(), lambda e: self.toast.emit(e, "error"))

    def load_secrets(self) -> None:
        self.api.get("/api/host/secrets", lambda d: self.secrets_view.setPlainText(json.dumps(d, indent=2, default=str)[:12000]), lambda e: self.secrets_view.setPlainText(e))

    def add_secret(self) -> None:
        fields = [("name", "Secret name", "text", {}), ("value", "Value", "secret", {}),
                  ("delivery", "Delivery", "combo", {"options": [("Proxy", "proxy"), ("Env", "env")]}),
                  ("hosts", "Hosts (comma separated, blank = all for proxy)", "text", {"placeholder": "*"})]
        d = FormDialog(self.api, self.store, "Add Instabox secret", fields, {"delivery": "proxy"}, self)
        if d.exec():
            b = d.body()
            hosts = [h.strip() for h in str(b.pop("hosts") or "").split(",") if h.strip()] or (["*"] if b.get("delivery") == "proxy" else [])
            b["hosts"] = hosts
            name = b.pop("name")
            self.api.put(f"/api/host/secrets/{name}", b, lambda _x: (self.toast.emit("Secret saved.", "ok"), self.load_secrets()), lambda e: self.toast.emit(e, "error"))

    def add_vault(self) -> None:
        fields = [("name", "Vault key", "text", {}), ("value", "Value", "secret", {})]
        d = FormDialog(self.api, self.store, "Add vault key", fields, None, self)
        if d.exec():
            b = d.body()
            self.api.put(f"/api/host/vault/{b.pop('name')}", b, lambda _x: (self.toast.emit("Vault key saved.", "ok"), self.load_secrets()), lambda e: self.toast.emit(e, "error"))

    def apply_secrets(self) -> None:
        self.api.post("/api/host/secrets/apply", {"all": True}, lambda _d: self.toast.emit("Secrets applied on this machine.", "ok"), lambda e: self.toast.emit(e, "error"))

    def run_cmd(self) -> None:
        cmd = self.cmd.text().strip()
        if not cmd:
            return
        self.shell_out.setPlainText("Running…")
        def ok(d):
            txt = d if isinstance(d, str) else (d.decode("utf-8", "replace") if isinstance(d, (bytes, bytearray)) else json.dumps(d, default=str))
            self.shell_out.setPlainText(str(txt)[:20000])
            self.load_history()
        self.api.post("/api/host/exec", {"cmd": cmd, "timeout": 600}, ok, lambda e: self.shell_out.setPlainText(e), timeout=650)

    def load_history(self) -> None:
        def ok(d):
            self.history.setRowCount(0)
            for r in rows_of(d, "commands"):
                if isinstance(r, dict):
                    fill_row(self.history, [cell_text(r.get("at")), cell_text(r.get("command")), cell_text(r.get("status") or r.get("exit"))], r)
            self.history.resizeRowsToContents()
        self.api.get("/api/host/exec/history", ok, lambda _e: None, params={"limit": 15})

    def _history_pick(self) -> None:
        r = self.history.currentRow()
        if r >= 0 and self.history.item(r, 0) is not None:
            d = self.history.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if isinstance(d, dict) and d.get("command"):
                self.cmd.setText(str(d["command"]))

    def load_template(self) -> None:
        self.api.get("/api/host/template", lambda d: self.template_view.setPlainText(json.dumps(d, indent=2, default=str)[:12000]), lambda e: self.template_view.setPlainText(e))

    def refresh_template(self) -> None:
        confirm, ok = QInputDialog.getText(self, "Refresh machine template", "Type the machine name to confirm:")
        if ok and confirm.strip():
            self.api.post("/api/host/template/refresh", {"confirm": confirm.strip()}, lambda d: (show_json(self, "Template refresh", d), self.load_template()), lambda e: self.toast.emit(e, "error"), timeout=600)


# --------------------------------------------------------------------- Account, keys, plan
def _plans() -> dict:
    try:
        from core.auth import PLANS
        return PLANS
    except Exception:
        return {"free": {"label": "Free", "price_usd": 0}, "pro": {"label": "Pro", "price_usd": 5}}


class AccountPage(QWidget):
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Account", "Your signed-in account, sessions, API keys and plan."))
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        t = QWidget(); lv = QVBoxLayout(t)
        self.me_label = label("Loading…", muted=True)
        lv.addWidget(self.me_label)
        f = QFormLayout()
        self.p_name = QLineEdit()
        self.p_tz = QLineEdit()
        self.p_tz.setPlaceholderText("e.g. Africa/Harare")
        f.addRow("Display name", self.p_name)
        f.addRow("Timezone", self.p_tz)
        lv.addLayout(f)
        lv.addWidget(button("Save profile", on=self.save_profile))
        self.new_pw = QLineEdit()
        self.new_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_pw.setPlaceholderText("New password")
        row = QHBoxLayout(); row.addWidget(self.new_pw, 1); row.addWidget(button("Change password", danger=True, on=self.change_password)); lv.addLayout(row)
        lv.addWidget(label("Sessions on this account (cookie sessions list here; the desktop service-token connection is not a cookie session).", muted=True))
        self.sessions = make_table(["Session", "Created", "Expires", "Current"], -1)
        lv.addWidget(self.sessions, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh sessions", icon="refresh", on=self.load_sessions))
        bar.addWidget(button("Revoke selected", danger=True, on=self.revoke_session))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Account & sessions")

        t = QWidget(); lv = QVBoxLayout(t)
        row = QHBoxLayout()
        self.key_name = QLineEdit()
        self.key_name.setPlaceholderText("API key name…")
        row.addWidget(self.key_name, 1)
        row.addWidget(button("Create key", primary=True, on=self.create_key))
        lv.addLayout(row)
        self.keys = make_table(["Name", "Active", "Created", "Last used"], -1)
        lv.addWidget(self.keys, 1)
        bar = QHBoxLayout()
        bar.addWidget(button("Refresh keys", icon="refresh", on=self.load_keys))
        bar.addWidget(button("Revoke selected key", danger=True, on=self.revoke_key))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "API keys")

        t = QWidget(); lv = QVBoxLayout(t)
        self.plan_label = label("", muted=True)
        lv.addWidget(self.plan_label)
        self.plan_table = make_table(["Plan", "Price", "Max Bots", "Weekly tokens"], -1)
        lv.addWidget(self.plan_table, 1)
        bar = QHBoxLayout()
        self.plan_combo = QComboBox()
        for pk, pv in _plans().items():
            self.plan_combo.addItem(f"{pv.get('label', pk)} — ${pv.get('price_usd', 0)}", pk)
        bar.addWidget(self.plan_combo)
        bar.addWidget(button("Switch plan (admin-gated)", primary=True, on=self.switch_plan))
        bar.addStretch(1)
        lv.addLayout(bar)
        tabs.addTab(t, "Plan")

        t = QWidget(); lv = QVBoxLayout(t)
        lv.addWidget(label("Sign in with email + password (stores a user session on this PC; the service-token connection above stays as-is).", muted=True))
        f = QFormLayout()
        self.li_email = QLineEdit()
        self.li_pw = QLineEdit()
        self.li_pw.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Email", self.li_email)
        f.addRow("Password", self.li_pw)
        lv.addLayout(f)
        self.li_msg = label("", muted=True)
        lv.addWidget(self.li_msg)
        bar = QHBoxLayout()
        bar.addWidget(button("Sign in", primary=True, on=self.sign_in))
        bar.addWidget(button("Create account", on=self.sign_up))
        bar.addWidget(button("Sign out", on=self.sign_out))
        bar.addStretch(1)
        lv.addLayout(bar)
        lv.addStretch(1)
        tabs.addTab(t, "Sign in")

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load_me()
        self.load_sessions()
        self.load_keys()
        self._load_plans()

    def load_me(self) -> None:
        def ok(d):
            self.me_label.setText(f"{d.get('name') or d.get('email')} · {d.get('email')} · {d.get('plan_label') or d.get('plan')} · {d.get('bots_count', 0)} Bots" + (" · admin" if d.get("is_admin") else ""))
            self.plan_label.setText(f"Current plan: {d.get('plan_label') or d.get('plan')} (${d.get('plan_price', '')}) · max Bots {d.get('max_bots', '—')} · weekly tokens {d.get('weekly_tokens', '—')}")
            self._me = d
            idx = self.plan_combo.findData(d.get("plan"))
            if idx >= 0:
                self.plan_combo.setCurrentIndex(idx)
        self.api.get("/api/me", ok, lambda e: self.me_label.setText(f"Not signed in as a user: {e}"))

    def save_profile(self) -> None:
        self.api.put("/api/me/profile", {"name": self.p_name.text().strip(), "timezone": self.p_tz.text().strip()}, lambda _d: self.toast.emit("Profile saved.", "ok"), lambda e: self.toast.emit(e, "error"))

    def change_password(self) -> None:
        pw = self.new_pw.text()
        if len(pw) < 8:
            self.toast.emit("Password must be at least 8 characters.", "warn")
            return
        self.api.post("/api/password", {"password": pw}, lambda _d: (self.new_pw.clear(), self.toast.emit("Password changed.", "ok")), lambda e: self.toast.emit(e, "error"))

    def load_sessions(self) -> None:
        def ok(d):
            self.sessions.setRowCount(0)
            for r in rows_of(d, "sessions"):
                if isinstance(r, dict):
                    fill_row(self.sessions, [cell_text(r.get("id"))[:40], cell_text(r.get("created_at")), cell_text(r.get("expires_at")), cell_text(r.get("current"))], r)
            self.sessions.resizeRowsToContents()
        self.api.get("/api/sessions", ok, lambda e: self.toast.emit(e, "error"))

    def revoke_session(self) -> None:
        r = self.sessions.currentRow()
        if r >= 0 and self.sessions.item(r, 0) is not None:
            d = self.sessions.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if isinstance(d, dict) and QMessageBox.question(self, "Revoke session", "Revoke this session?") == QMessageBox.StandardButton.Yes:
                self.api.delete(f"/api/sessions/{d.get('id')}", lambda _x: self.load_sessions(), lambda e: self.toast.emit(e, "error"))

    def load_keys(self) -> None:
        def ok(d):
            self.keys.setRowCount(0)
            for r in rows_of(d, "keys"):
                if isinstance(r, dict):
                    fill_row(self.keys, [cell_text(r.get("name")), cell_text(r.get("active")), cell_text(r.get("created_at")), cell_text(r.get("last_used"))], r)
            self.keys.resizeRowsToContents()
        self.api.get("/api/api-keys", ok, lambda e: self.toast.emit(e, "error"))

    def create_key(self) -> None:
        name = self.key_name.text().strip() or "desktop"
        def ok(d):
            show_json(self, "API key — copy it now (shown once)", {"name": name, "secret": d.get("secret"), "id": d.get("key_id")})
            self.key_name.clear()
            self.load_keys()
        self.api.post("/api/api-keys", {"name": name}, ok, lambda e: self.toast.emit(e, "error"))

    def revoke_key(self) -> None:
        r = self.keys.currentRow()
        if r >= 0 and self.keys.item(r, 0) is not None:
            d = self.keys.item(r, 0).data(Qt.ItemDataRole.UserRole)
            if isinstance(d, dict) and QMessageBox.question(self, "Revoke API key", "Revoke this key?") == QMessageBox.StandardButton.Yes:
                self.api.delete(f"/api/api-keys/{d.get('id')}", lambda _x: self.load_keys(), lambda e: self.toast.emit(e, "error"))

    def _load_plans(self) -> None:
        self.plan_table.setRowCount(0)
        for pk, pv in _plans().items():
            fill_row(self.plan_table, [pv.get("label", pk), f"${pv.get('price_usd', 0)}", cell_text(pv.get("max_bots")), cell_text(pv.get("weekly_tokens"))], {"id": pk})
        self.plan_table.resizeRowsToContents()

    def switch_plan(self) -> None:
        me = getattr(self, "_me", {}) or {}
        email = me.get("email")
        plan = self.plan_combo.currentData()
        if not email or not plan:
            self.toast.emit("Sign in first (or load_me failed).", "warn")
            return
        self.api.post(f"/api/admin/account/{email}/plan", {"plan": plan}, lambda _d: (self.toast.emit("Plan updated.", "ok"), self.load_me()), lambda e: self.toast.emit(e, "error"))

    def _store_session(self, d: dict) -> None:
        sess = d.get("session") or ""
        email = d.get("email") or self.li_email.text().strip().lower()
        if sess:
            try:
                from core import secrets
                secrets.set_secret("ui:user_session", sess)
                secrets.set_secret("ui:user_email", email)
            except Exception:
                pass
        self.li_msg.setText(f"Signed in as {email}.")
        self.li_pw.clear()
        self.load_me()

    def sign_in(self) -> None:
        self.api.post("/api/login", {"email": self.li_email.text().strip().lower(), "password": self.li_pw.text()}, self._store_session, lambda e: self.li_msg.setText(e))

    def sign_up(self) -> None:
        self.api.post("/api/signup", {"email": self.li_email.text().strip().lower(), "password": self.li_pw.text()}, self._store_session, lambda e: self.li_msg.setText(e))

    def sign_out(self) -> None:
        def done(_d=None):
            try:
                from core import secrets
                secrets.delete_secret("ui:user_session")
                secrets.delete_secret("ui:user_email")
            except Exception:
                pass
            self.li_msg.setText("Signed out.")
        self.api.post("/api/logout", {}, lambda d: done(d), lambda _e: done())


# --------------------------------------------------------------------- Admin centre
class AdminPage(QWidget):
    toast = Signal(str, str)
    openBot = Signal(str)
    openThread = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Admin centre", "Accounts, usage, server settings and the engineering Bot. Admin access required."))
        tabs = QTabWidget()
        v.addWidget(tabs, 1)

        t = QWidget(); lv = QVBoxLayout(t)
        self.stats_view = QPlainTextEdit(); self.stats_view.setReadOnly(True)
        lv.addWidget(self.stats_view, 1)
        lv.addWidget(button("Refresh stats", icon="refresh", on=self.load_stats))
        tabs.addTab(t, "Stats")

        t = QWidget(); lv = QVBoxLayout(t)
        self.users = make_table(["Email", "Admin", "Week tokens", "Bots"], -1)
        lv.addWidget(self.users, 1)
        self.user_detail = QPlainTextEdit(); self.user_detail.setReadOnly(True); self.user_detail.setMaximumHeight(170)
        lv.addWidget(self.user_detail)
        bar = QHBoxLayout()
        self.plan_combo = QComboBox()
        for pk, pv in _plans().items():
            self.plan_combo.addItem(pv.get("label", pk), pk)
        bar.addWidget(button("Refresh users", icon="refresh", on=self.load_users))
        bar.addWidget(self.plan_combo)
        bar.addWidget(button("Set plan", on=self.set_plan))
        bar.addWidget(button("Toggle admin", danger=True, on=self.toggle_admin))
        bar.addStretch(1)
        lv.addLayout(bar)
        self.users.itemSelectionChanged.connect(self._user_pick)
        tabs.addTab(t, "Users & access")

        t = QWidget(); lv = QVBoxLayout(t)
        self.eng_view = QPlainTextEdit(); self.eng_view.setReadOnly(True)
        lv.addWidget(self.eng_view, 1)
        row = QHBoxLayout()
        self.machine_id = QLineEdit()
        self.machine_id.setPlaceholderText("Release-target machine ID")
        row.addWidget(self.machine_id, 1)
        row.addWidget(button("Save machine ID", on=self.save_eng_config))
        row.addWidget(button("Refresh", icon="refresh", on=self.load_eng))
        row.addWidget(button("Create / open engineering Bot", primary=True, on=self.eng_bot))
        lv.addLayout(row)
        tabs.addTab(t, "Engineering")

        t = QWidget(); lv = QVBoxLayout(t)
        self.settings_view = QPlainTextEdit(); self.settings_view.setReadOnly(True)
        lv.addWidget(self.settings_view, 1)
        lv.addWidget(button("Refresh admin settings", icon="refresh", on=self.load_settings))
        tabs.addTab(t, "Admin settings")

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load_stats()
        self.load_users()
        self.load_eng()
        self.load_settings()

    def load_stats(self) -> None:
        self.api.get("/api/admin/stats", lambda d: self.stats_view.setPlainText(json.dumps(d, indent=2, default=str)), lambda e: self.stats_view.setPlainText(e))

    def load_users(self) -> None:
        def ok(d):
            self.users.setRowCount(0)
            for r in rows_of(d, "users"):
                if isinstance(r, dict):
                    fill_row(self.users, [cell_text(r.get("email")), "✓" if r.get("is_admin") else "", cell_text(r.get("week_tokens")), cell_text(r.get("bots_count"))], r)
            self.users.resizeRowsToContents()
        self.api.get("/api/admin/users", ok, lambda e: self.toast.emit(e, "error"))

    def _sel_user(self) -> dict | None:
        r = self.users.currentRow()
        if r >= 0 and self.users.item(r, 0) is not None:
            d = self.users.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def _user_pick(self) -> None:
        u = self._sel_user()
        if u:
            self.api.get(f"/api/admin/account/{u.get('email')}", lambda d: self.user_detail.setPlainText(json.dumps(d, indent=2, default=str)[:6000]), lambda _e: self.user_detail.setPlainText(json.dumps(u, indent=2, default=str)))

    def set_plan(self) -> None:
        u = self._sel_user()
        if u:
            self.api.post(f"/api/admin/account/{u.get('email')}/plan", {"plan": self.plan_combo.currentData()}, lambda _d: (self.toast.emit("Plan updated.", "ok"), self.load_users()), lambda e: self.toast.emit(e, "error"))

    def toggle_admin(self) -> None:
        u = self._sel_user()
        if u:
            self.api.post(f"/api/admin/account/{u.get('email')}/admin", {"is_admin": not bool(u.get("is_admin"))}, lambda _d: self.load_users(), lambda e: self.toast.emit(e, "error"))

    def load_eng(self) -> None:
        def ok(d):
            self._eng = d
            self.eng_view.setPlainText(json.dumps(d, indent=2, default=str)[:12000])
            dep = d.get("deployment") or {}
            if dep.get("machine_id"):
                self.machine_id.setText(str(dep["machine_id"]))
        self.api.get("/api/admin/engineering", ok, lambda e: self.eng_view.setPlainText(e))

    def save_eng_config(self) -> None:
        self.api.put("/api/admin/engineering/config", {"machine_id": self.machine_id.text().strip()}, lambda d: (self._eng_result(d), self.toast.emit("Saved.", "ok")), lambda e: self.toast.emit(e, "error"))

    def _eng_result(self, d) -> None:
        if isinstance(d, dict):
            self.eng_view.setPlainText(json.dumps(d, indent=2, default=str)[:12000])

    def eng_bot(self) -> None:
        def ok(d):
            bot = d.get("bot") or {}
            if bot.get("id"):
                self.openBot.emit(bot["id"])
            elif bot.get("thread_id"):
                self.openThread.emit(bot["thread_id"], bot.get("id", ""))
            else:
                show_json(self, "Engineering bot", d)
        self.api.post("/api/admin/engineering/bot", {}, ok, lambda e: self.toast.emit(e, "error"), timeout=120)

    def load_settings(self) -> None:
        self.api.get("/api/admin/settings", lambda d: self.settings_view.setPlainText(json.dumps(d, indent=2, default=str)[:16000]), lambda e: self.settings_view.setPlainText(e))
