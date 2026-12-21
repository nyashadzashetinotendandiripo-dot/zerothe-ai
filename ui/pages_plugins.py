"""Plugins, connectors and MCP servers."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QScrollArea, QTabWidget, QVBoxLayout, QWidget)

from core import paths

from . import theme
from .api import Api
from .pages_inbox import fill_row, make_table
from .store import Store
from .widgets import button, card, chip, clear_layout, label, PageHeader, page_layout


class ConfigureDialog(QDialog):
    def __init__(self, api: Api, info: dict, parent=None):
        super().__init__(parent)
        self.api, self.info = api, info
        self.setWindowTitle(f"Configure {info['name']}")
        self.resize(520, 360)
        v = QVBoxLayout(self)
        if info.get("help"):
            v.addWidget(label(info["help"], muted=True))
        if info.get("setup_url"):
            from PySide6.QtWidgets import QLabel as _QLabel
            link = _QLabel(f"<a href=\"{info['setup_url']}\">{info.get('setup_label') or 'Open setup in your browser'}</a> — create the app there, then paste the ID/secret below and press Connect.")
            link.setWordWrap(True)
            link.setOpenExternalLinks(True)
            v.addWidget(link)
        if info.get("oauth"):
            v.addWidget(label("When the vendor asks for a redirect URL, use http://127.0.0.1:8765/oauth/callback", muted=True))
        f = QFormLayout()
        self.edits: dict[str, QLineEdit] = {}
        for fld in info["fields"]:
            e = QLineEdit(fld.get("value", ""))
            e.setPlaceholderText("•••••••• saved (type to replace)" if fld.get("secret") and fld.get("set") else fld.get("placeholder", ""))
            if fld.get("secret"):
                e.setEchoMode(QLineEdit.EchoMode.Password)
            f.addRow(fld["label"] + (" *" if fld.get("required") else ""), e)
            self.edits[fld["key"]] = e
        if not info["fields"]:
            f.addRow(label("This plugin needs no configuration."))
        v.addLayout(f)
        v.addWidget(label("Secrets are stored in the Windows Credential Manager, never in files. Everything on the shared computer, including connected accounts, is available to every Bot you grant it to.", muted=True))
        self.err = label("")
        self.err.setStyleSheet(f"color: {theme.palette()['bad']};")
        v.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def save(self) -> None:
        body = {k: e.text() for k, e in self.edits.items() if e.text() != "" or not any(f["key"] == k and f.get("secret") for f in self.info["fields"])}
        self.api.put(f"/api/plugins/{self.info['id']}/config", body, lambda _: self.accept(), lambda e: self.err.setText(e))


class McpDialog(QDialog):
    def __init__(self, api: Api, cfg: dict | None = None, parent=None):
        super().__init__(parent)
        self.api, self.cfg = api, cfg or {}
        self.setWindowTitle("MCP server")
        self.resize(560, 520)
        v = QVBoxLayout(self)
        v.addWidget(label("Add any Model Context Protocol server. Its tools become available to the Bots you grant it to. Use ${secret:NAME} in env or headers to pull a value from the credential store.", muted=True))
        f = QFormLayout()
        self.name = QLineEdit(self.cfg.get("name", ""))
        self.transport = QComboBox()
        for t, k in (("Local program (stdio)", "stdio"), ("Remote: streamable HTTP", "http"), ("Remote: SSE", "sse")):
            self.transport.addItem(t, k)
        self.transport.setCurrentIndex(max(0, self.transport.findData(self.cfg.get("transport", "stdio"))))
        self.command = QLineEdit(self.cfg.get("command", ""))
        self.command.setPlaceholderText("npx")
        self.args = QLineEdit(" ".join(self.cfg.get("args", [])))
        self.args.setPlaceholderText("-y @modelcontextprotocol/server-filesystem C:\\path")
        self.url = QLineEdit(self.cfg.get("url", ""))
        self.url.setPlaceholderText("https://example.com/mcp")
        self.env = QPlainTextEdit("\n".join(f"{k}={v_}" for k, v_ in (self.cfg.get("env") or {}).items()))
        self.env.setPlaceholderText("KEY=value  (one per line)")
        self.env.setFixedHeight(70)
        self.headers = QPlainTextEdit("\n".join(f"{k}: {v_}" for k, v_ in (self.cfg.get("headers") or {}).items()))
        self.headers.setPlaceholderText("Authorization: Bearer ${secret:mcp:myserver}")
        self.headers.setFixedHeight(70)
        self.trust = QComboBox()
        for t, k in (("Ask before each tool call", "ask"), ("Read-only tools run freely, others ask", "readonly_auto"), ("Trusted: never ask", "trusted")):
            self.trust.addItem(t, k)
        self.trust.setCurrentIndex(max(0, self.trust.findData(self.cfg.get("trust", "ask"))))
        for lab, w in (("Name", self.name), ("Transport", self.transport), ("Command", self.command), ("Arguments", self.args), ("URL", self.url), ("Environment", self.env),
                       ("Headers", self.headers), ("Approvals", self.trust)):
            f.addRow(lab, w)
        v.addLayout(f)
        self.err = label("")
        v.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def save(self) -> None:
        import shlex
        try:
            args = shlex.split(self.args.text(), posix=False)
        except ValueError:
            args = self.args.text().split()
        env = dict(l.split("=", 1) for l in self.env.toPlainText().splitlines() if "=" in l)
        headers = {k.strip(): v_.strip() for k, v_ in (l.split(":", 1) for l in self.headers.toPlainText().splitlines() if ":" in l)}
        body = {"id": self.cfg.get("id"), "name": self.name.text().strip(), "transport": self.transport.currentData(), "command": self.command.text().strip(),
                "args": args, "url": self.url.text().strip(), "env": env, "headers": headers, "trust": self.trust.currentData(), "enabled": True}
        self.api.post("/api/mcp", body, lambda _: self.accept(), lambda e: self.err.setText(e))


class RestDialog(QDialog):
    def __init__(self, api: Api, parent=None):
        super().__init__(parent)
        self.api = api
        self.setWindowTitle("Add a REST connector")
        self.resize(500, 340)
        v = QVBoxLayout(self)
        v.addWidget(label("A generic connector for any JSON API. Bots can GET freely; POST/PUT/PATCH/DELETE ask for approval unless you allow writes.", muted=True))
        f = QFormLayout()
        self.name = QLineEdit()
        self.base = QLineEdit()
        self.base.setPlaceholderText("https://api.example.com/v1")
        self.auth = QComboBox()
        for t, k in (("No authentication", "none"), ("Bearer token", "bearer"), ("API key in a header", "header"), ("Basic auth", "basic")):
            self.auth.addItem(t, k)
        self.header = QLineEdit("X-API-Key")
        self.user = QLineEdit()
        self.user.setPlaceholderText("Username (basic auth)")
        self.desc = QLineEdit()
        self.desc.setPlaceholderText("What this API is for (shown to the Bot)")
        for lab, w in (("Name", self.name), ("Base URL", self.base), ("Auth", self.auth), ("Header name", self.header), ("Username", self.user), ("Description", self.desc)):
            f.addRow(lab, w)
        v.addLayout(f)
        self.writes = None
        self.err = label("")
        v.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def save(self) -> None:
        body = {"name": self.name.text().strip(), "base_url": self.base.text().strip(), "auth": self.auth.currentData(), "header_name": self.header.text().strip(),
                "username": self.user.text().strip(), "description": self.desc.text().strip(), "allow_writes": False}
        self.api.post("/api/plugins/rest", body, lambda _: self.accept(), lambda e: self.err.setText(e))


class PluginsPage(QWidget):
    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        v = page_layout(self, PageHeader("Plugins & connectors", "Bots use connectors where they exist and the browser for everything else. A Bot only gets a connector after you grant it, usually when it asks."))
        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)

        self.conn_box = QWidget()
        self.conn_l = QVBoxLayout(self.conn_box)
        self.conn_l.setSpacing(10)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(self.conn_box)
        w = QWidget()
        wl = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(button("Add REST connector…", on=self.add_rest))
        bar.addStretch(1)
        wl.addLayout(bar)
        wl.addWidget(sc, 1)
        self.conn_page = w
        self.tabs.addTab(w, "Connectors")

        self.market = QWidget()
        mv = QVBoxLayout(self.market)
        inst = QHBoxLayout()
        self.source = QLineEdit()
        self.source.setPlaceholderText("Install from a local folder or a git URL (https://github.com/you/your-plugin.git)")
        inst.addWidget(self.source, 1)
        inst.addWidget(button("Browse…", on=self.browse))
        inst.addWidget(button("Install", primary=True, on=lambda: self.install(self.source.text().strip())))
        mv.addLayout(inst)
        self.market_l = QVBoxLayout()
        self.market_l.setSpacing(10)
        msc = QScrollArea()
        msc.setWidgetResizable(True)
        mw = QWidget()
        mw.setLayout(self.market_l)
        msc.setWidget(mw)
        mv.addWidget(msc, 1)
        self.tabs.addTab(self.market, "Marketplace")

        mcp = QWidget()
        cv = QVBoxLayout(mcp)
        cb = QHBoxLayout()
        cb.addWidget(button("Add server…", primary=True, on=lambda: self.edit_mcp(None)))
        cb.addWidget(button("Paste JSON config…", on=self.paste_mcp))
        cb.addWidget(button("Edit…", on=self.edit_selected_mcp))
        cb.addWidget(button("Restart", on=self.restart_mcp))
        cb.addWidget(button("Remove", danger=True, on=self.remove_mcp))
        cb.addStretch(1)
        cv.addLayout(cb)
        self.mcp = make_table(["Name", "Transport", "Command / URL", "Status", "Tools", "Approvals"], 2)
        cv.addWidget(self.mcp)
        self.tabs.addTab(mcp, "MCP servers")
        self._plugins: list[dict] = []
        self._dir_catalog: dict = {}
        self._dir_live: dict = {}
        try:
            _dd = paths.resource_root() / "assets" / "connectors"
            self._dir_catalog = json.loads((_dd / "connectorCatalog.json").read_text(encoding="utf-8"))
            self._dir_live = (json.loads((_dd / "connectorLive.packed.json").read_text(encoding="utf-8")).get("entries") or {})
        except (OSError, ValueError):
            self._dir_catalog, self._dir_live = {}, {}

        dirw = QWidget()
        dv = QVBoxLayout(dirw)
        dbar = QHBoxLayout()
        self.dir_q = QLineEdit()
        self.dir_q.setPlaceholderText("Search apps, plugins and MCPs…")
        self.dir_bucket = QComboBox()
        for t, k in (("Apps", "apps"), ("Plugins", "plugins"), ("MCPs", "mcps")):
            self.dir_bucket.addItem(t, k)
        self.dir_cat = QComboBox()
        self.dir_count = label("", muted=True, wrap=False)
        dbar.addWidget(self.dir_q, 1)
        dbar.addWidget(self.dir_bucket)
        dbar.addWidget(self.dir_cat)
        dbar.addWidget(self.dir_count)
        dv.addLayout(dbar)
        self.dir_table = make_table(["Name", "Publisher", "Category", "Status"], 0)
        dv.addWidget(self.dir_table, 1)
        self.dir_info = label("Select an entry to see details.", muted=True)
        dv.addWidget(self.dir_info)
        darow = QHBoxLayout()
        self.dir_mcp_btn = button("Add as MCP server…", primary=True, on=self._dir_add_mcp)
        self.dir_site_btn = button("Open website", on=self._dir_open_site)
        self.dir_plugin_btn = button("Show in Connectors", on=self._dir_show_plugin)
        for b in (self.dir_mcp_btn, self.dir_site_btn, self.dir_plugin_btn):
            b.setEnabled(False)
            darow.addWidget(b)
        darow.addStretch(1)
        dv.addLayout(darow)
        self.tabs.insertTab(1, dirw, "Directory")
        self.dir_q.textChanged.connect(lambda _t: self._dir_render())
        self.dir_bucket.currentIndexChanged.connect(lambda _i: self._dir_bucket_changed())
        self.dir_cat.currentIndexChanged.connect(lambda _i: self._dir_render())
        self.dir_table.itemSelectionChanged.connect(self._dir_selected)
        self._dir_bucket_changed()
        self._loaded = False
        self._dirty = True

        def _on_plugins_event(ev: dict) -> None:
            if ev.get("type") == "plugins":
                self._dirty = True
                if self.isVisible():
                    self.load()
        store.event.connect(_on_plugins_event)
        # /api/plugins takes ~2s server-side; don't refetch it on every tab
        # click. Load once, then only when a plugins event dirtied the data
        # (explicit actions below call load() themselves).
        self.tabs.currentChanged.connect(lambda _: (self.load() if self._dirty else self.load_mcp()))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()

    def load(self) -> None:
        def ok(d: dict) -> None:
            self._loaded, self._dirty = True, False
            clear_layout(self.conn_l)
            self._plugins = d["plugins"]
            for p in d["plugins"]:
                self.conn_l.addWidget(self._plugin_card(p))
            self.conn_l.addStretch(1)
            clear_layout(self.market_l)
            if not d["install_allowed"]:
                self.market_l.addWidget(label("Plugin installation is disabled by your administrator."))
            for e in d["catalog"]:
                self.market_l.addWidget(self._catalog_card(e, d["install_allowed"]))
            self.market_l.addStretch(1)
            if hasattr(self, "dir_table"):
                self._dir_render()
        self.api.get("/api/plugins", ok)
        self.load_mcp()

    def _plugin_card(self, p: dict) -> QFrame:
        c = card()
        h = QVBoxLayout(c)
        h.setContentsMargins(14, 12, 14, 12)
        top = QHBoxLayout()
        top.addWidget(label(p["name"], h2=True, wrap=False))
        top.addWidget(chip({"builtin": "built-in", "declarative": "plugin", "python": "code plugin", "rest": "REST"}.get(p["kind"], p["kind"])))
        if not p["allowed"]:
            top.addWidget(chip("blocked by admin", "bad"))
        elif p["configured"]:
            top.addWidget(chip("connected", "ok"))
        else:
            top.addWidget(chip("needs setup", "warn"))
        top.addStretch(1)
        h.addLayout(top)
        h.addWidget(label(p["description"], muted=True))
        tools = ", ".join(t["name"] + ("" if t["read_only"] else "*") for t in p["tools"][:8])
        if tools:
            h.addWidget(label("Tools: " + tools + ("…" if len(p["tools"]) > 8 else "") + "   (* asks for approval)", muted=True))
        row = QHBoxLayout()
        if p["allowed"]:
            row.addWidget(button("Configure…", on=lambda p=p: self.configure(p)))
            if p["oauth"]:
                row.addWidget(button("Connect…" if not p["connected"] else "Reconnect…", primary=not p["connected"], on=lambda p=p: self.connect_oauth(p)))
            if p.get("setup_url"):
                row.addWidget(button(p.get("setup_label") or "Open setup…", on=lambda p=p: QDesktopServices.openUrl(QUrl(p["setup_url"]))))
            row.addWidget(button("Test", on=lambda p=p: self.test(p)))
            row.addWidget(button("Items…", on=lambda p=p: self.items(p)))
        if p["removable"]:
            row.addWidget(button("Remove", danger=True, on=lambda p=p: self.remove(p)))
        row.addStretch(1)
        h.addLayout(row)
        return c

    def _catalog_card(self, e: dict, allowed: bool) -> QFrame:
        c = card()
        h = QHBoxLayout(c)
        h.setContentsMargins(14, 12, 14, 12)
        col = QVBoxLayout()
        top = QHBoxLayout()
        top.addWidget(label(e["name"], h2=True, wrap=False))
        top.addWidget(chip({"declarative": "no code", "python": "runs code"}.get(e.get("kind", ""), e.get("kind", ""))))
        top.addStretch(1)
        col.addLayout(top)
        col.addWidget(label(e.get("description", ""), muted=True))
        h.addLayout(col, 1)
        if e.get("installed"):
            h.addWidget(chip("installed", "ok"))
        else:
            b = button("Install", primary=True, on=lambda e=e: self.install(e["source"], e.get("kind")))
            b.setEnabled(allowed)
            h.addWidget(b)
        return c

    # -- actions ----------------------------------------------------------------------
    def configure(self, p: dict) -> None:
        if ConfigureDialog(self.api, p, self).exec():
            self.store.refresh_all()
            self.load()

    def connect_oauth(self, p: dict) -> None:
        def ok(d: dict) -> None:
            QDesktopServices.openUrl(QUrl(d["url"]))
            QMessageBox.information(self, "Sign in", "Finish signing in in your browser. This window updates when it is done.")
        self.api.post(f"/api/plugins/{p['id']}/connect", {}, ok, lambda e: QMessageBox.warning(self, "Cannot connect", e))

    def items(self, p: dict) -> None:
        """Plugin items (e.g. Gmail inbox): list with optional query, delete at provider."""
        from .pages_inbox import fill_row as _fr, make_table as _mt
        d = QDialog(self)
        d.setWindowTitle(f"{p['name']} items")
        d.resize(760, 480)
        v = QVBoxLayout(d)
        bar = QHBoxLayout()
        q = QLineEdit()
        q.setPlaceholderText("Query (e.g. Gmail search)…")
        bar.addWidget(q, 1)
        table = _mt(["Subject / title", "From", "Date", "Snippet"], -1)
        v.addLayout(bar)
        v.addWidget(table, 1)
        brow = QHBoxLayout()
        def load_items():
            params = {"query": q.text().strip()} if q.text().strip() else {}
            def ok(x):
                rows = x if isinstance(x, list) else (x.get("items") or [])
                table.setRowCount(0)
                for r in rows:
                    if isinstance(r, dict):
                        _fr(table, [r.get("subject") or r.get("title") or r.get("name", ""), r.get("from") or r.get("sender", ""), r.get("date") or "", (r.get("snippet") or r.get("body") or "")[:160]], r)
                table.resizeRowsToContents()
            self.api.get(f"/api/plugins/{p['id']}/items", ok, lambda e: QMessageBox.warning(d, p["name"], e), params=params)
        def delete_item():
            r0 = table.currentRow()
            if r0 >= 0 and table.item(r0, 0) is not None:
                it = table.item(r0, 0).data(Qt.ItemDataRole.UserRole)
                if isinstance(it, dict) and QMessageBox.question(d, "Delete item", "Delete this item at the provider? This cannot be undone.") == QMessageBox.StandardButton.Yes:
                    self.api.delete(f"/api/plugins/{p['id']}/items/{it.get('id')}", lambda _x: load_items(), lambda e: QMessageBox.warning(d, "Delete", e))
        bar.addWidget(button("Search", primary=True, on=load_items))
        brow.addWidget(button("Delete selected item", danger=True, on=delete_item))
        brow.addStretch(1)
        v.addLayout(brow)
        load_items()
        d.exec()

    def test(self, p: dict) -> None:
        self.api.post(f"/api/plugins/{p['id']}/test", {}, lambda d: QMessageBox.information(self, p["name"], d["message"]), lambda e: QMessageBox.warning(self, p["name"], e))

    def remove(self, p: dict) -> None:
        if QMessageBox.question(self, "Remove", f"Remove {p['name']} and delete its saved credentials?") == QMessageBox.StandardButton.Yes:
            self.api.delete(f"/api/plugins/{p['id']}", lambda _: self.load())

    def add_rest(self) -> None:
        if RestDialog(self.api, self).exec():
            self.load()

    def browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose a plugin folder (contains plugin.json)")
        if d:
            self.source.setText(d)

    def install(self, source: str, kind: str | None = None) -> None:
        if not source:
            return
        if kind != "declarative":
            if QMessageBox.question(self, "Install plugin", "Code plugins run inside the background service with your permissions. Only install plugins you trust.\n\nContinue?") != QMessageBox.StandardButton.Yes:
                return
        self.api.post("/api/plugins/install", {"source": source}, lambda p: (QMessageBox.information(self, "Installed", f"{p['name']} installed. Configure it, then grant it to a Bot."), self.load()),
                      lambda e: QMessageBox.warning(self, "Install failed", e), timeout=240)

    # -- directory (bundled APK catalog) ---------------------------------------------------
    def _dir_entries(self) -> list[dict]:
        return list(self._dir_catalog.get(self.dir_bucket.currentData()) or [])

    def _dir_live_for(self, e: dict) -> dict:
        return self._dir_live.get(f"{self.dir_bucket.currentData()}:{e.get('id')}") or {}

    @staticmethod
    def _live_label(live: dict) -> str:
        s = (live or {}).get("status")
        if not s:
            return ""
        if s == "ready":
            return "Ready" + (f" · {live.get('tools')} tools" if live.get("tools") else "")
        return {"needs_auth": "Sign-in required", "needs_credentials": "Credential required",
                "blocked": "Blocked · not the publisher", "dead": "Unavailable", "no_endpoint": "No endpoint"}.get(s, str(s))

    def _dir_bucket_changed(self) -> None:
        cats = sorted({str(e.get("category") or "Other") for e in self._dir_entries()})
        cur = self.dir_cat.currentText()
        self.dir_cat.blockSignals(True)
        self.dir_cat.clear()
        self.dir_cat.addItem("All categories", "")
        for c in cats:
            self.dir_cat.addItem(c, c)
        if cur:
            i = self.dir_cat.findText(cur)
            if i >= 0:
                self.dir_cat.setCurrentIndex(i)
        self.dir_cat.blockSignals(False)
        self._dir_render()

    def _dir_render(self) -> None:
        q = self.dir_q.text().strip().casefold()
        cat = str(self.dir_cat.currentData() or "")
        rows = []
        for e in self._dir_entries():
            if cat and str(e.get("category") or "") != cat:
                continue
            hay = " ".join(str(e.get(k) or "") for k in ("name", "publisher", "description", "category")).casefold()
            if q and q not in hay:
                continue
            rows.append(e)
        self.dir_table.setRowCount(0)
        for e in rows[:500]:
            fill_row(self.dir_table, [e.get("name") or e.get("id"), e.get("publisher") or "", e.get("category") or "",
                                      self._live_label(self._dir_live_for(e))], e)
        self.dir_table.resizeRowsToContents()
        live: dict[str, int] = {}
        for e in rows:
            st = (self._dir_live_for(e) or {}).get("status")
            if st:
                live[st] = live.get(st, 0) + 1
        summary = " · ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(live.items(), key=lambda x: -x[1])[:4])
        self.dir_count.setText(f"{len(rows)} of {len(self._dir_entries())}" + (f" · {summary}" if summary else ""))
        self._dir_selected()

    def _dir_sel(self) -> dict | None:
        r = self.dir_table.currentRow()
        it = self.dir_table.item(r, 0) if r >= 0 else None
        d = it.data(Qt.ItemDataRole.UserRole) if it else None
        return d if isinstance(d, dict) else None

    def _dir_selected(self) -> None:
        e = self._dir_sel() or {}
        live = self._dir_live_for(e) if e else {}
        bits = [str(e.get("description") or "")[:600]]
        if e.get("metadata"):
            bits.append(str(e["metadata"]))
        if live.get("endpoint"):
            bits.append("Endpoint: " + str(live["endpoint"]))
        if live.get("reason"):
            bits.append("Verified: " + str(live["reason"]))
        self.dir_info.setText("\n".join(b for b in bits if b) or "Select an entry to see details.")
        self.dir_mcp_btn.setEnabled(bool(e and live.get("endpoint")))
        self.dir_site_btn.setEnabled(bool(e and str(e.get("website") or e.get("sourceUrl") or "").startswith("http")))
        self.dir_plugin_btn.setEnabled(bool(e and self._installed_match(e)))

    def _installed_match(self, e: dict) -> dict | None:
        def key(x) -> str:
            return "".join(ch for ch in str(x or "").lower() if ch.isalnum())
        k = key(e.get("id")) or key(e.get("name"))
        for p in self._plugins:
            if k and k in (key(p.get("id")), key(p.get("name"))):
                return p
        return None

    def _dir_add_mcp(self) -> None:
        e = self._dir_sel()
        if not e:
            return
        url = str((self._dir_live_for(e) or {}).get("endpoint") or "")
        if not url:
            return
        cfg = {"name": str(e.get("name") or e.get("id") or "MCP"),
               "transport": "sse" if url.rstrip("/").endswith("/sse") else "http", "url": url}
        if McpDialog(self.api, cfg, self).exec():
            self.load_mcp()

    def _dir_open_site(self) -> None:
        e = self._dir_sel() or {}
        url = str(e.get("website") or e.get("sourceUrl") or "")
        if url.startswith("http"):
            QDesktopServices.openUrl(QUrl(url))

    def _dir_show_plugin(self) -> None:
        e = self._dir_sel()
        if e and self._installed_match(e):
            self.tabs.setCurrentWidget(self.conn_page)

    # -- MCP -----------------------------------------------------------------------------
    def load_mcp(self) -> None:
        def ok(rows: list) -> None:
            self.mcp.setRowCount(0)
            for r in rows:
                fill_row(self.mcp, [r["name"], r["transport"], r["command"] + " " + " ".join(r["args"]) if r["transport"] == "stdio" else r["url"],
                                    r["status"] + (f": {r['error'][:80]}" if r["error"] else ""), r["tool_count"], r["trust"]], r)
            self.mcp.resizeRowsToContents()
        self.api.get("/api/mcp", ok)

    def _sel(self) -> dict | None:
        r = self.mcp.currentRow()
        return self.mcp.item(r, 0).data(Qt.ItemDataRole.UserRole) if r >= 0 else None

    def edit_mcp(self, cfg: dict | None) -> None:
        if McpDialog(self.api, cfg, self).exec():
            self.load_mcp()

    def edit_selected_mcp(self) -> None:
        s = self._sel()
        if s:
            self.edit_mcp(s)

    def paste_mcp(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("Paste MCP config")
        d.resize(540, 360)
        v = QVBoxLayout(d)
        v.addWidget(label('Paste the standard config, e.g. {"mcpServers": {"fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]}}}', muted=True))
        te = QPlainTextEdit()
        v.addWidget(te, 1)
        err = label("")
        v.addWidget(err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        v.addWidget(bb)
        bb.rejected.connect(d.reject)
        bb.accepted.connect(lambda: self.api.post("/api/mcp", {"import_json": te.toPlainText()}, lambda _: d.accept(), lambda e: err.setText(e)))
        if d.exec():
            self.load_mcp()

    def restart_mcp(self) -> None:
        s = self._sel()
        if s:
            self.api.post(f"/api/mcp/{s['id']}/restart", {}, lambda _: self.load_mcp())

    def remove_mcp(self) -> None:
        s = self._sel()
        if s and QMessageBox.question(self, "Remove", f"Remove MCP server {s['name']}?") == QMessageBox.StandardButton.Yes:
            self.api.delete(f"/api/mcp/{s['id']}", lambda _: self.load_mcp())
