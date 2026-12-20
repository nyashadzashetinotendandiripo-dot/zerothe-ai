"""Marketplace: browse ready-made Bots by category and add them in one click."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QFileDialog, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .api import Api
from .store import Store
from .widgets import Avatar, button, card, chip, clear_layout, label, prop, PageHeader, page_layout

CATEGORIES = ["All", "Engineering", "Sales", "Marketing", "Design", "Personal", "Recruiting & People", "Product", "Operations"]


class MarketplacePage(QWidget):
    openBot = Signal(str)
    toast = Signal(str, str)

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        self.query = ""
        self.category = "All"
        root = page_layout(self, PageHeader(
            "Marketplace",
            "Pick a ready-made Bot by category and add it. Setup is a message: the Bot introduces itself, asks for the access it needs, "
            "and never sends, pays, or publishes without your approval."))
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name, creator, or what it does…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        top.addWidget(self.search, 1)
        root.addLayout(top)
        cats = QHBoxLayout()
        cats.setSpacing(8)
        self.cat_buttons: dict[str, QPushButton] = {}
        for c in CATEGORIES:
            b = button(c, primary=(c == "All"), flat=(c != "All"), on=lambda _=False, c=c: self.set_category(c))
            b.setProperty("chiplike", True)
            self.cat_buttons[c] = b
            cats.addWidget(b)
        cats.addStretch(1)
        root.addLayout(cats)
        irow = QHBoxLayout()
        irow.addWidget(button("Import Bot package (.gbbot)…", on=self.import_package))
        irow.addWidget(button("Refresh community", icon="refresh", on=self.load_community))
        irow.addStretch(1)
        root.addLayout(irow)
        root.addWidget(label("Community templates", h2=True))
        csc = QScrollArea()
        csc.setWidgetResizable(True)
        csc.setFrameShape(QScrollArea.Shape.NoFrame)
        csc.setMaximumHeight(280)
        self.comm_host = QWidget()
        self.comm_grid = QGridLayout(self.comm_host)
        self.comm_grid.setContentsMargins(0, 0, 0, 0)
        self.comm_grid.setSpacing(14)
        csc.setWidget(self.comm_host)
        root.addWidget(csc)
        self.comm_empty = label("No community templates yet.", muted=True)
        root.addWidget(self.comm_empty)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QScrollArea.Shape.NoFrame)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        sc.setWidget(self.grid_host)
        root.addWidget(sc, 1)
        self.empty = label("", muted=True)
        self.empty.hide()
        root.addWidget(self.empty)
        store.botsChanged.connect(self.rebuild)
        store.settingsChanged.connect(self.rebuild)
        self.rebuild()
        self.load_community()

    # -- community + import ------------------------------------------------------
    def load_community(self) -> None:
        def ok(d: dict) -> None:
            clear_layout(self.comm_grid)
            community = d.get("community") or []
            mine = d.get("mine") or []
            self.comm_empty.setVisible(not community and not mine)
            i = 0
            for t in community:
                self.comm_grid.addWidget(self._comm_card(t, mine=False), i // 2, i % 2)
                i += 1
            for t in mine:
                self.comm_grid.addWidget(self._comm_card(t, mine=True), i // 2, i % 2)
                i += 1
        self.api.get("/api/templates/community", ok, lambda _e: None)

    def _comm_card(self, t: dict, mine: bool) -> QWidget:
        c = card("hover")
        v = QVBoxLayout(c)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(Avatar(t.get("emoji") or "🤖", 40), 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.addWidget(label(t.get("name", "Template"), h2=True, wrap=False))
        col.addWidget(label("by " + (t.get("creator") or "community") + (" · yours" if mine else ""), faint=True, wrap=False))
        head.addLayout(col, 1)
        v.addLayout(head)
        v.addWidget(label(t.get("blurb") or t.get("job", ""), muted=True))
        foot = QHBoxLayout()
        foot.addStretch(1)
        if mine:
            foot.addWidget(button("Unpublish", danger=True, on=lambda _=False, t=t: self.unpublish(t)))
        else:
            foot.addWidget(button("Hire", primary=True, on=lambda _=False, t=t: self.hire(t)))
        v.addLayout(foot)
        return c

    def hire(self, t: dict) -> None:
        def ok(bot: dict) -> None:
            self.toast.emit(f"{bot.get('name')} hired.", "ok")
            self.store.refresh_all(lambda: self.openBot.emit(bot["id"]))
        self.api.post(f"/api/templates/community/{t['id']}/hire", {}, ok, lambda e: self.toast.emit(e, "error"))

    def unpublish(self, t: dict) -> None:
        if QMessageBox.question(self, "Unpublish", "Remove your published template? Bots already hired from it are unaffected.") == QMessageBox.StandardButton.Yes:
            self.api.delete(f"/api/templates/community/{t['id']}", lambda _d: self.load_community(), lambda e: self.toast.emit(e, "error"))

    def import_package(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Bot package", "", "Bot packages (*.gbbot *.zip)")
        if not path:
            return
        with open(path, "rb") as f:
            data = f.read()
        def ok(d: dict) -> None:
            bot = d.get("bot") or {}
            need = ", ".join(d.get("connectors_needed") or []) or "none"
            self.toast.emit(f"Imported {bot.get('name', 'Bot')}. Connectors needed: {need}. Routines skipped: {d.get('routines_skipped', 0)}.", "ok")
            self.store.refresh_all(lambda: self.openBot.emit(bot.get("id", "")))
        self.api.request("POST", "/api/bots/import", ok, lambda e: self.toast.emit(e, "error"), content=data)

    # -- filtering ---------------------------------------------------------------
    def _on_search(self, text: str) -> None:
        self.query = (text or "").strip().lower()
        self.rebuild()

    def set_category(self, c: str) -> None:
        self.category = c
        for name, b in self.cat_buttons.items():
            prop(b, "primary", name == c)
            prop(b, "flat", name != c)
        self.rebuild()

    def _matches(self, t: dict) -> bool:
        if self.category != "All" and t.get("category", "Other") != self.category:
            return False
        if not self.query:
            return True
        hay = " ".join(str(t.get(k, "")) for k in ("name", "creator", "blurb", "job", "category")).lower()
        return self.query in hay

    def _installed_count(self, tid: str) -> int:
        return sum(1 for b in self.store.bots if b.get("template") == tid)

    def rebuild(self) -> None:
        clear_layout(self.grid)
        entries = [t for t in self.store.templates if self._matches(t)]
        self.empty.setText("Nothing matches. Clear the search or pick another category." if (self.query or self.category != "All")
                           else "No templates available yet.")
        self.empty.setVisible(not entries)
        for i, t in enumerate(entries):
            self.grid.addWidget(self._card(t), i // 2, i % 2)

    # -- cards -------------------------------------------------------------------
    def _card(self, t: dict) -> QWidget:
        c = card("hover")
        v = QVBoxLayout(c)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(Avatar(t.get("emoji") or "🤖", 40), 0, Qt.AlignmentFlag.AlignTop)
        namecol = QVBoxLayout()
        namecol.setSpacing(1)
        namecol.addWidget(label(t["name"], h2=True, wrap=False))
        namecol.addWidget(label("by " + (t.get("creator") or "Zerothe Team"), faint=True, wrap=False))
        head.addLayout(namecol, 1)
        head.addWidget(chip(t.get("category") or "Other"), 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)
        v.addWidget(label(t.get("blurb") or t.get("job", ""), muted=True))
        foot = QHBoxLayout()
        foot.setSpacing(8)
        n = self._installed_count(t["id"])
        if n:
            foot.addWidget(chip(f"Installed ×{n}"))
        foot.addStretch(1)
        add = button("Add", primary=True, on=lambda _=False, t=t: self.add(t))
        foot.addWidget(add)
        v.addLayout(foot)
        return c

    # -- add ---------------------------------------------------------------------
    def add(self, t: dict) -> None:
        name = t["name"]
        taken = {b["name"].strip().lower() for b in self.store.bots}
        if name.lower() in taken:
            k = 2
            while f"{name} {k}".lower() in taken:
                k += 1
            name = f"{name} {k}"

        def ok(bot: dict) -> None:
            self.toast.emit(f"{bot['name']} added. Say hello to start setup.", "ok")
            self.store.refresh_all(lambda: self.openBot.emit(bot["id"]))

        def fail(e: str) -> None:
            self.toast.emit(e, "error")

        self.api.post("/api/bots/from_template", {"template": t["id"], "name": name}, ok, fail)
