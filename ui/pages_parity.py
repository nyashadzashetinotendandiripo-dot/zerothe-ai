"""Android parity pages (shared framework): the desktop counterparts of the
RN-only screens in rn-app/src/WebUI.js and Screens.js (Goals, Spaces, Swarm,
Workflows, Webhooks/Triggers, Timeline, Work hub)."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from .api import Api
from .pages_inbox import fill_row, fmt_time, make_table
from .store import Store
from .widgets import button, card, label, PageHeader, page_layout


def rows_of(d, *keys) -> list:
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in list(keys) + ["items", "results", "data", "rows", "entries"]:
            v = d.get(k)
            if isinstance(v, list):
                return v
    return []


def cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "✓" if v else ""
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)[:120]
    if isinstance(v, float) and v > 1e9:
        return fmt_time(v)
    return str(v)


def show_json(parent, title: str, obj) -> None:
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.resize(760, 520)
    v = QVBoxLayout(d)
    t = QPlainTextEdit()
    t.setReadOnly(True)
    t.setFont(parent.font() if hasattr(parent, "font") else t.font())
    t.setPlainText(json.dumps(obj, indent=2, default=str) if not isinstance(obj, str) else obj)
    v.addWidget(t, 1)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    bb.rejected.connect(d.reject)
    bb.accepted.connect(d.accept)
    v.addWidget(bb)
    d.exec()


def bot_combo(store: Store, allow_none: bool = False, none_label: str = "All Bots") -> QComboBox:
    c = QComboBox()
    if allow_none:
        c.addItem(none_label, "")
    for b in store.bots:
        if not b.get("archived"):
            c.addItem(f"{b.get('emoji') or ''} {b['name']}".strip(), b["id"])
    return c


class FormDialog(QDialog):
    """Simple field form. fields: list of (key, label, kind, opts).
    kind: text | multi | secret | check | spin | combo(list of (label,val)) | bots | (bots with none option if opts.get('none'))."""

    def __init__(self, api: Api, store: Store, title: str, fields: list, initial: dict | None = None, parent=None):
        super().__init__(parent)
        self.api, self.store, self.fields = api, store, fields
        initial = initial or {}
        self.setWindowTitle(title)
        self.resize(540, 420)
        v = QVBoxLayout(self)
        f = QFormLayout()
        self.w = {}
        for key, lab, kind, opts in [(x[0], x[1], x[2], x[3] if len(x) > 3 else {}) for x in fields]:
            init = initial.get(key, opts.get("default", ""))
            if kind in ("text", "secret"):
                w = QLineEdit(str(init or ""))
                if kind == "secret":
                    w.setEchoMode(QLineEdit.EchoMode.Password)
                if opts.get("placeholder"):
                    w.setPlaceholderText(opts["placeholder"])
            elif kind == "multi":
                w = QPlainTextEdit(str(init or ""))
                w.setMinimumHeight(90)
                if opts.get("placeholder"):
                    w.setPlaceholderText(opts["placeholder"])
            elif kind == "check":
                w = QCheckBox(lab)
                w.setChecked(bool(init))
            elif kind == "spin":
                w = QSpinBox()
                w.setRange(int(opts.get("min", 0)), int(opts.get("max", 100000)))
                w.setValue(int(init or 0))
                if opts.get("suffix"):
                    w.setSuffix(opts["suffix"])
            elif kind == "combo":
                w = QComboBox()
                for lbl, val in opts.get("options", []):
                    w.addItem(lbl, val)
                idx = w.findData(init)
                if idx >= 0:
                    w.setCurrentIndex(idx)
            elif kind == "bots":
                w = bot_combo(store, allow_none=bool(opts.get("none")))
                idx = w.findData(init)
                if idx >= 0:
                    w.setCurrentIndex(idx)
            else:
                w = QLineEdit(str(init or ""))
            self.w[key] = w
            f.addRow("" if kind == "check" else lab, w)
        v.addLayout(f)
        self.err = label("")
        v.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._submit)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._action = None

    def body(self) -> dict:
        out = {}
        for key, lab, kind, opts in [(x[0], x[1], x[2], x[3] if len(x) > 3 else {}) for x in self.fields]:
            w = self.w[key]
            if kind == "multi" or kind == "text" or kind == "secret":
                out[key] = w.toPlainText().strip() if kind == "multi" else w.text().strip()
            elif kind == "check":
                out[key] = w.isChecked()
            elif kind == "spin":
                out[key] = w.value()
            elif kind in ("combo", "bots"):
                out[key] = w.currentData()
            if kind == "spin" and opts.get("int"):
                out[key] = int(out[key])
        return out

    def _submit(self) -> None:
        if self._action:
            self._action(self.body())
        else:
            self.accept()


class DataPage(QWidget):
    """Table + JSON-detail page over one GET endpoint, with optional toolbar actions."""

    toast = Signal(str, str)
    openThread = Signal(str, str)
    openBot = Signal(str)
    openPage = Signal(str)

    def __init__(self, api: Api, store: Store, title: str, subtitle: str, endpoint: str, columns: list[tuple[str, str]],
                 keys: tuple = (), detail_height: int = 170):
        super().__init__()
        self.api, self.store = api, store
        self.title, self.endpoint, self.columns, self.keys = title, endpoint, columns, keys
        self.rows: list[dict] = []
        v = page_layout(self, PageHeader(title, subtitle))
        self.toolbar = QHBoxLayout()
        self.toolbar.addWidget(button("Refresh", icon="refresh", on=self.load))
        v.addLayout(self.toolbar)
        self.table = make_table([c[0] for c in columns], -1)
        self.table.itemSelectionChanged.connect(self._show_detail)
        v.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(detail_height)
        self.detail.setPlaceholderText("Select a row to see its details.")
        v.addWidget(self.detail)
        self._extra_toolbar()

    def _extra_toolbar(self) -> None:
        pass

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()

    def load(self) -> None:
        def ok(d) -> None:
            self.rows = rows_of(d, *self.keys)
            self._render(self.rows)
        self.api.get(self.endpoint, ok, lambda e: self.toast.emit(e, "error"))

    def _render(self, rows: list) -> None:
        self.table.setRowCount(0)
        for r in rows:
            if not isinstance(r, dict):
                r = {"value": r}
            fill_row(self.table, [cell_text(r.get(k)) for _h, k in self.columns], r)
        self.table.resizeRowsToContents()

    def selected(self) -> dict | None:
        r = self.table.currentRow()
        if r >= 0 and self.table.item(r, 0) is not None:
            d = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def _show_detail(self) -> None:
        r = self.selected()
        if r is not None:
            self.detail.setPlainText(json.dumps(r, indent=2, default=str))

    def detail_json(self, obj) -> None:
        self.detail.setPlainText(json.dumps(obj, indent=2, default=str) if not isinstance(obj, str) else obj)

    def confirm(self, text: str) -> bool:
        return QMessageBox.question(self, self.title, text) == QMessageBox.StandardButton.Yes

    def act_post(self, path: str, body: dict, done=None, label_done: str = "Done") -> None:
        def ok(d) -> None:
            self.toast.emit(label_done, "ok")
            if done:
                done(d)
            else:
                self.load()
        self.api.post(path, body, ok, lambda e: self.toast.emit(e, "error"))

    def act_put(self, path: str, body: dict, done=None) -> None:
        self.api.put(path, body, lambda d: (done(d) if done else self.load()), lambda e: self.toast.emit(e, "error"))

    def act_delete(self, path: str) -> None:
        self.api.delete(path, lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Work hub
class WorkHubPage(QWidget):
    openPage = Signal(str)
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Work", "Goals, tasks, schedules, workflows, teams and approvals — in one place."))
        self.counts = label("", muted=True)
        v.addWidget(self.counts)
        items = [
            ("goals", "Goals", "Track outcomes and long-running work", "sparkle"),
            ("timeline", "Tasks & activity", "Review recent runs, results, and failures", "log"),
            ("routines", "Routines", "Schedule recurring work", "routines"),
            ("workflow", "Workflows", "Build repeatable multi-step processes", "play"),
            ("swarm", "Agent teams", "Coordinate Bots on larger jobs", "users"),
            ("inbox", "Approvals", "Review actions waiting for your decision", "check"),
        ]
        for key, t, s, ic in items:
            c = card("hover")
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            h = QHBoxLayout(c)
            h.setContentsMargins(16, 14, 16, 14)
            h.addWidget(label(t, h2=True, wrap=False))
            h.addWidget(label(s, muted=True))
            h.addStretch(1)
            b = button("Open", on=lambda _=False, k=key: self.openPage.emit(k))
            h.addWidget(b)
            c.mousePressEvent = lambda e, k=key: self.openPage.emit(k)
            v.addWidget(c)
        v.addStretch(1)
        v.addWidget(button("Refresh counts", icon="refresh", on=self.load_counts))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load_counts()

    def load_counts(self) -> None:
        def done(a, g, r):
            def n(x, *ks):
                rows = rows_of(x, *ks)
                return len(rows)
            parts = []
            na = n(a)
            if na:
                parts.append(f"{na} approvals waiting")
            ng = len([x for x in rows_of(g, "goals") if str(x.get("status")) not in ("done", "completed")])
            if ng:
                parts.append(f"{ng} active goals")
            nr = n(r, "routines")
            if nr:
                parts.append(f"{nr} routines configured")
            self.counts.setText(" · ".join(parts) if parts else "Nothing needs you right now.")
        self.api.get("/api/approvals", lambda a: self.api.get("/api/goals", lambda g: self.api.get("/api/routines", lambda r: done(a, g, r), lambda _e: done(a, g, [])), lambda _e: done(a, [], [])), lambda _e: None, params={"status": "waiting_approval", "limit": 100})


# --------------------------------------------------------------------- Timeline
class TimelinePage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Timeline", "Recent runs per Bot: what ran, how it ended, and any error.", "",
                         [("Started", "started_at"), ("Status", "status"), ("Steps", "steps"), ("Error", "error")], keys=("timeline",))
        self.bot_picker = bot_combo(store)
        self.toolbar.insertWidget(1, self.bot_picker)
        self.bot_picker.currentIndexChanged.connect(lambda _i: self.load())

    def load(self) -> None:
        bid = self.bot_picker.currentData()
        if not bid:
            self._render([])
            return
        self.api.get(f"/api/bots/{bid}/timeline", lambda d: self._render(rows_of(d, "timeline")), lambda e: self.toast.emit(e, "error"), params={"limit": 100})


# --------------------------------------------------------------------- Goals
class GoalsPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Goals", "Outcomes your Bots keep working toward, with follow-ups they owe you.",
                         "/api/goals", [("Goal", "title"), ("Target", "target"), ("Status", "status"), ("Bot", "bot_name"), ("Next run", "next_run_at")], keys=("goals",))
        self.toolbar.addWidget(button("New goal…", primary=True, on=self.new_goal))
        self.toolbar.addWidget(button("Edit…", on=self.edit_goal))
        self.toolbar.addWidget(button("Work on it now", on=self.run_goal))
        self.toolbar.addWidget(button("Pause / resume", on=self.toggle_goal))
        self.toolbar.addWidget(button("Activity", on=self.activity))
        self.toolbar.addWidget(button("Delete", danger=True, on=self.delete_goal))
        self.toolbar.addStretch(1)
        self.toolbar.addWidget(label("Follow-ups", h2=True, wrap=False))
        v = self.layout()
        self.fu_table = make_table(["Note", "Bot", "Due"], -1)
        v.addWidget(label("Follow-ups", h2=True))
        v.addWidget(self.fu_table)
        self.toolbar.addWidget(button("Open follow-up", on=self.open_followup))
        self.toolbar.addWidget(button("Cancel follow-up", danger=True, on=self.cancel_followup))
        self._followups: list[dict] = []

    def load(self) -> None:
        super().load()
        self.api.get("/api/followups", lambda d: self._render_fu(rows_of(d, "followups")), lambda _e: None)

    def _render_fu(self, rows: list) -> None:
        self._followups = rows
        self.fu_table.setRowCount(0)
        for r in rows:
            if isinstance(r, dict):
                fill_row(self.fu_table, [cell_text(r.get("note")), cell_text(r.get("bot_name") or self.store.bot_name(r.get("bot_id", ""))), cell_text(r.get("due_at"))], r)
        self.fu_table.resizeRowsToContents()

    def _goal_form(self, goal: dict | None):
        fields = [("bot_id", "Bot", "bots", {}), ("title", "Goal", "text", {"placeholder": "e.g. Book 10 qualified calls"}),
                  ("target", "Target", "multi", {"placeholder": "What success looks like"}),
                  ("cadence_minutes", "Check every", "combo", {"options": [("Hourly", 60), ("Every 6 hours", 360), ("Daily", 1440), ("Weekly", 10080)]})]
        d = FormDialog(self.api, self.store, "Edit goal" if goal else "New goal", fields, goal or {"cadence_minutes": 1440}, self)
        if d.exec():
            body = d.body()
            if goal:
                self.act_put(f"/api/goals/{goal['id']}", body)
            else:
                self.act_post("/api/goals", body, label_done="Goal created.")
        return

    def new_goal(self) -> None:
        self._goal_form(None)

    def edit_goal(self) -> None:
        g = self.selected()
        if g:
            self._goal_form(g)

    def run_goal(self) -> None:
        g = self.selected()
        if g:
            self.act_post(f"/api/goals/{g['id']}/run", {}, label_done="Goal run started.")

    def toggle_goal(self) -> None:
        g = self.selected()
        if g:
            nxt = "paused" if g.get("status") == "active" else "active"
            self.act_put(f"/api/goals/{g['id']}", {"status": nxt})

    def delete_goal(self) -> None:
        g = self.selected()
        if g and self.confirm(f"Delete goal “{g.get('title', '')}”?"):
            self.act_delete(f"/api/goals/{g['id']}")

    def activity(self) -> None:
        g = self.selected()
        if g:
            self.api.get(f"/api/goals/{g['id']}/activity", lambda d: show_json(self, "Goal activity", d), lambda e: self.toast.emit(e, "error"), params={"limit": 60})

    def _sel_fu(self) -> dict | None:
        r = self.fu_table.currentRow()
        if r >= 0 and self.fu_table.item(r, 0) is not None:
            d = self.fu_table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def open_followup(self) -> None:
        f = self._sel_fu()
        if f and f.get("thread_id"):
            self.openThread.emit(f["thread_id"], f.get("bot_id", ""))

    def cancel_followup(self) -> None:
        f = self._sel_fu()
        if f and self.confirm("Cancel this follow-up?"):
            self.api.delete(f"/api/followups/{f['id']}", lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Spaces
class SpacesPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Spaces", "Saved widget boards your Bots build in chat: charts, tables, stats and steps.",
                         "/api/spaces", [("Title", "title"), ("Description", "description"), ("Bot", "bot_name"), ("Pinned", "pinned"), ("Updated", "updated_at")], keys=("spaces",))
        self.toolbar.addWidget(button("Pin / unpin", on=self.toggle_pin))
        self.toolbar.addWidget(button("Open Bot chat", on=self.open_chat))
        self.toolbar.addWidget(button("Delete", danger=True, on=self.delete_space))
        self.toolbar.addStretch(1)

    def toggle_pin(self) -> None:
        s = self.selected()
        if s:
            self.act_put(f"/api/spaces/{s['id']}", {"pinned": not bool(s.get("pinned"))})

    def open_chat(self) -> None:
        s = self.selected()
        if s and s.get("thread_id"):
            self.openThread.emit(s["thread_id"], s.get("bot_id", ""))

    def delete_space(self) -> None:
        s = self.selected()
        if s and self.confirm("Delete this space?"):
            self.act_delete(f"/api/spaces/{s['id']}")


# --------------------------------------------------------------------- Swarm
class SwarmPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Agent teams", "Dispatch one task to several Bots in parallel, sequence, consensus or hierarchy.",
                         "/api/swarms", [("Team", "name"), ("Strategy", "strategy"), ("Status", "status"), ("Created", "created_at")], keys=("swarms",))
        self.toolbar.addWidget(button("New team…", primary=True, on=self.new_swarm))
        self.toolbar.addWidget(button("Run task…", on=self.run_task))
        self.toolbar.addWidget(button("View tasks", on=self.view_tasks))
        self.toolbar.addStretch(1)

    def new_swarm(self) -> None:
        fields = [("name", "Team name", "text", {}),
                  ("strategy", "Strategy", "combo", {"options": [("Parallel", "parallel"), ("Sequential", "sequential"), ("Consensus", "consensus"), ("Hierarchical", "hierarchical")]})]
        d = FormDialog(self.api, self.store, "New team", fields, {"strategy": "parallel"}, self)
        if d.exec():
            b = d.body()
            b["bot_ids"] = [x["id"] for x in self.store.bots if not x.get("archived")]
            self.act_post("/api/swarms", b, label_done="Team created.")

    def run_task(self) -> None:
        s = self.selected()
        if not s:
            return
        trigger, ok = QInputDialog.getText(self, "Run task", "Task for every Bot in this team:")
        if ok and trigger.strip():
            self.act_post(f"/api/swarms/{s['id']}/task", {"trigger": trigger.strip()},
                          lambda d: show_json(self, "Dispatch result", d), label_done="Task dispatched.")

    def view_tasks(self) -> None:
        s = self.selected()
        if s:
            self.api.get(f"/api/swarms/{s['id']}/tasks", lambda d: show_json(self, "Team tasks", d), lambda e: self.toast.emit(e, "error"))


# --------------------------------------------------------------------- Workflows
def _wf_nodes(wf: dict) -> list:
    n = wf.get("nodes")
    if isinstance(n, str):
        try:
            n = json.loads(n or "[]")
        except ValueError:
            n = []
    return n if isinstance(n, list) else []


class WorkflowPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Workflows", "Repeatable multi-step processes: Bot messages and waits, run on demand.",
                         "/api/workflows", [("Workflow", "name"), ("Status", "status"), ("Trigger", "trigger"), ("Created", "created_at")], keys=("workflows",))
        self.toolbar.addWidget(button("New workflow…", primary=True, on=self.new_wf))
        self.toolbar.addWidget(button("Edit steps…", on=self.edit_wf))
        self.toolbar.addWidget(button("Run", on=self.run_wf))
        self.toolbar.addWidget(button("Runs", on=self.view_runs))
        self.toolbar.addWidget(button("Delete", danger=True, on=self.delete_wf))
        self.toolbar.addStretch(1)

    def new_wf(self) -> None:
        d = FormDialog(self.api, self.store, "New workflow", [("name", "Name", "text", {})], None, self)
        if d.exec():
            self.act_post("/api/workflows", {"name": d.body()["name"], "nodes": "[]", "edges": "[]", "trigger": "manual"}, label_done="Workflow created.")

    def edit_wf(self) -> None:
        wf = self.selected()
        if not wf:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Steps · {wf.get('name', '')}")
        dlg.resize(620, 460)
        v = QVBoxLayout(dlg)
        nodes = list(_wf_nodes(wf))
        lst = make_table(["#", "Step"], -1)
        v.addWidget(lst, 1)

        def render():
            lst.setRowCount(0)
            for i, nd in enumerate(nodes):
                data = nd.get("data") or {}
                txt = f"{nd.get('type')}: {data.get('message') or (str(data.get('seconds') or '') + 's') or data.get('bot_id') or ''}"
                fill_row(lst, [str(i + 1), txt], nd)

        def add_bot():
            fields = [("bot_id", "Bot", "bots", {}), ("message", "Message", "multi", {})]
            fd = FormDialog(self.api, self.store, "Bot message step", fields, None, dlg)
            if fd.exec():
                b = fd.body()
                nodes.append({"id": f"n{len(nodes) + 1}", "type": "bot_message", "data": {"bot_id": b["bot_id"], "message": b["message"]}})
                render()

        def add_wait():
            sec, ok = QInputDialog.getInt(dlg, "Wait step", "Seconds (0-300):", 30, 0, 300)
            if ok:
                nodes.append({"id": f"n{len(nodes) + 1}", "type": "wait", "data": {"seconds": sec}})
                render()

        def remove():
            r = lst.currentRow()
            if 0 <= r < len(nodes):
                nodes.pop(r)
                render()

        bar = QHBoxLayout()
        bar.addWidget(button("Add Bot message…", on=add_bot))
        bar.addWidget(button("Add wait…", on=add_wait))
        bar.addWidget(button("Remove step", danger=True, on=remove))
        bar.addStretch(1)
        v.addLayout(bar)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        render()
        if dlg.exec() == QDialog.DialogCode.Accepted:
            edges = [{"id": f"edge-{i}", "source": nodes[i]["id"], "target": nodes[i + 1]["id"]} for i in range(len(nodes) - 1)] if len(nodes) > 1 else []
            self.act_put(f"/api/workflows/{wf['id']}", {"nodes": nodes, "edges": edges})

    def run_wf(self) -> None:
        wf = self.selected()
        if wf:
            self.act_post(f"/api/workflows/{wf['id']}/run", {}, lambda d: show_json(self, "Run result", d), label_done="Workflow run started.")

    def view_runs(self) -> None:
        wf = self.selected()
        if wf:
            self.api.get(f"/api/workflows/{wf['id']}/runs", lambda d: show_json(self, "Runs", d), lambda e: self.toast.emit(e, "error"))

    def delete_wf(self) -> None:
        wf = self.selected()
        if wf and self.confirm("Delete this workflow?"):
            self.act_delete(f"/api/workflows/{wf['id']}")


# --------------------------------------------------------------------- Webhooks + triggers
class WebhooksPage(DataPage):
    def __init__(self, api: Api, store: Store):
        super().__init__(api, store, "Webhooks & triggers", "Outbound webhooks your systems can listen to, and inbound triggers that start a Bot.",
                         "/api/webhooks", [("Name", "name"), ("URL", "url"), ("Active", "active"), ("Deliveries", "deliveries")], keys=("webhooks",))
        self.toolbar.addWidget(button("New webhook…", primary=True, on=self.new_hook))
        self.toolbar.addWidget(button("Test", on=self.test_hook))
        self.toolbar.addWidget(button("Delete", danger=True, on=self.delete_hook))
        self.toolbar.addStretch(1)
        v = self.layout()
        v.addWidget(label("Inbound triggers", h2=True))
        self.trg = make_table(["Trigger", "Bot", "Provider", "Enabled", "Fired"], -1)
        v.addWidget(self.trg)
        bar = QHBoxLayout()
        bar.addWidget(button("New trigger…", primary=True, on=self.new_trigger))
        bar.addWidget(button("Enable / disable", on=self.toggle_trigger))
        bar.addWidget(button("Rotate URL", on=self.rotate_trigger))
        bar.addWidget(button("Delete trigger", danger=True, on=self.delete_trigger))
        bar.addStretch(1)
        v.addLayout(bar)

    def load(self) -> None:
        super().load()
        self.api.get("/api/triggers", lambda d: self._render_trg(rows_of(d)), lambda _e: None)

    def _render_trg(self, rows: list) -> None:
        self.trg.setRowCount(0)
        for r in rows:
            if isinstance(r, dict):
                fill_row(self.trg, [cell_text(r.get("name")), cell_text(r.get("bot_name") or r.get("bot_id")), cell_text(r.get("provider")), cell_text(r.get("enabled")), cell_text(r.get("fire_count"))], r)
        self.trg.resizeRowsToContents()

    def _sel_trg(self) -> dict | None:
        r = self.trg.currentRow()
        if r >= 0 and self.trg.item(r, 0) is not None:
            d = self.trg.item(r, 0).data(Qt.ItemDataRole.UserRole)
            return d if isinstance(d, dict) else None
        return None

    def new_hook(self) -> None:
        fields = [("name", "Name", "text", {}), ("url", "URL", "text", {"placeholder": "https://…"}),
                  ("events", "Events (comma separated)", "text", {"default": "message, turn_done"})]
        d = FormDialog(self.api, self.store, "New webhook", fields, None, self)
        if d.exec():
            b = d.body()
            b["events"] = [e.strip() for e in str(b["events"]).split(",") if e.strip()]
            self.act_post("/api/webhooks", b, lambda x: show_json(self, "Webhook created (keep the secret safe)", x), label_done="Webhook created.")

    def test_hook(self) -> None:
        h = self.selected()
        if h:
            self.api.post(f"/api/webhooks/{h['id']}/test", {}, lambda d: show_json(self, "Test delivery", d), lambda e: self.toast.emit(e, "error"))

    def delete_hook(self) -> None:
        h = self.selected()
        if h and self.confirm("Delete this webhook?"):
            self.act_delete(f"/api/webhooks/{h['id']}")

    def new_trigger(self) -> None:
        fields = [("bot_id", "Bot", "bots", {}), ("name", "Name", "text", {}), ("prompt", "Prompt for the Bot", "multi", {}),
                  ("provider", "Provider", "combo", {"options": [("URL token", "token"), ("GitHub", "github"), ("Slack", "slack"), ("Svix", "svix")]}),
                  ("signing_secret", "Signing secret (required unless URL token)", "secret", {}),
                  ("enabled", "Enabled", "check", {"default": True})]
        d = FormDialog(self.api, self.store, "New trigger", fields, None, self)
        if d.exec():
            b = d.body()
            if b["provider"] != "token" and not b.get("signing_secret"):
                self.toast.emit("A signing secret is required for this provider.", "warn")
                return
            self.act_post("/api/triggers", b, label_done="Trigger created.")

    def toggle_trigger(self) -> None:
        t = self._sel_trg()
        if t:
            self.api.put(f"/api/triggers/{t['id']}", {"enabled": not bool(t.get("enabled"))}, lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))

    def rotate_trigger(self) -> None:
        t = self._sel_trg()
        if t and self.confirm("Rotate this trigger URL? The old URL stops working."):
            self.api.post(f"/api/triggers/{t['id']}/rotate", {}, lambda d: (self.detail_json(d), self.load()), lambda e: self.toast.emit(e, "error"))

    def delete_trigger(self) -> None:
        t = self._sel_trg()
        if t and self.confirm("Delete this trigger?"):
            self.api.delete(f"/api/triggers/{t['id']}", lambda _d: self.load(), lambda e: self.toast.emit(e, "error"))
