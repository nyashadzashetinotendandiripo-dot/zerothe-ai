"""Home: one glance at the whole team. What needs you, who is working, how much of the week is used, what just happened."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QScrollArea, QTextBrowser, QVBoxLayout,
                               QWidget)

from . import theme
from .api import Api, load_ui_config, save_ui_config
from .pages_inbox import fmt_time
from .pages_usage_log import fmt_tokens
from .store import Store
from .widgets import Avatar, button, card, clear_layout, label, repolish

STATE_TEXT = {"idle": "Idle", "work": "Working", "wait": "Needs you", "takeover": "You're driving"}


def greeting() -> str:
    h = datetime.now().hour
    return "Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 18 else "Good evening"


class DigestDialog(QDialog):
    """What every Bot did: today, yesterday, the last 24 hours or this week. Built from the action log, no model involved."""

    def __init__(self, api: Api, parent=None, spec: str = "today"):
        super().__init__(parent)
        self.api = api
        self.setWindowTitle("Digest")
        self.resize(640, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 18)
        top = QHBoxLayout()
        top.addWidget(label("Digest", h1=True, wrap=False))
        top.addStretch(1)
        self.spec = QComboBox()
        for text, key in (("Today", "today"), ("Yesterday", "yesterday"), ("Last 24 hours", "24h"), ("This week", "week")):
            self.spec.addItem(text, key)
        self.spec.setCurrentIndex(max(0, self.spec.findData(spec)))
        self.spec.currentIndexChanged.connect(lambda _i: self.load())
        top.addWidget(self.spec)
        v.addLayout(top)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        v.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.copy_btn = button("Copy as Markdown", on=self.copy)
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        row.addWidget(button("Close", primary=True, on=self.accept))
        v.addLayout(row)
        self.markdown = ""
        self.load()

    def load(self) -> None:
        def ok(d: dict) -> None:
            self.markdown = d["markdown"]
            self.view.setMarkdown(d["markdown"])
        self.api.get("/api/digest", ok, lambda e: self.view.setPlainText(e), params={"spec": self.spec.currentData()})

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.markdown)
        self.copy_btn.setText("Copied")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy as Markdown"))


class Tile(QFrame):
    """A big number with a caption. Clickable; turns amber when `hot` (something is waiting on you)."""
    clicked = Signal()

    def __init__(self, caption: str):
        super().__init__()
        self.setProperty("card", "tile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, theme.dp(14), 18, theme.dp(14))
        v.setSpacing(2)
        self.caption = QLabel(caption.upper())
        self.caption.setProperty("eyebrow", True)
        self.value = QLabel("0")
        self.value.setStyleSheet(f"font-size: {theme.base_size() + 15}px; font-weight: 600; letter-spacing: -0.5px;")
        self.sub = QLabel("")
        self.sub.setProperty("faint", True)
        self.sub.setWordWrap(True)
        for w in (self.caption, self.value, self.sub):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            v.addWidget(w)
        self.bar: QProgressBar | None = None

    def set(self, value: str, sub: str = "", hot: bool = False) -> None:
        self.value.setText(value)
        self.sub.setText(sub)
        self.setProperty("hot", hot)
        repolish(self)

    def add_bar(self) -> QProgressBar:
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.layout().addWidget(self.bar)  # type: ignore[union-attr]
        self.bar.hide()
        return self.bar

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class HomePage(QWidget):
    openBot = Signal(str)
    openThread = Signal(str, str)
    openPage = Signal(str)
    newBot = Signal()

    def __init__(self, api: Api, store: Store):
        super().__init__()
        self.api, self.store = api, store
        self.actions: list[dict] = []
        self.today: dict[str, int] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(sc)
        body = QWidget()
        sc.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(36, 30, 36, 28)
        v.setSpacing(theme.dp(20))

        self.banner = QFrame()
        self.banner.setProperty("card", "approval")
        bl = QVBoxLayout(self.banner)
        bl.setContentsMargins(18, 12, 12, 12)
        bl.setSpacing(8)
        btop = QHBoxLayout()
        btop.setSpacing(12)
        bcol = QVBoxLayout()
        bcol.setSpacing(2)
        self.banner_title = label("", wrap=False)
        self.banner_title.setStyleSheet("font-weight: 600;")
        self.banner_text = label("", muted=True, wrap=False)
        bcol.addWidget(self.banner_title)
        bcol.addWidget(self.banner_text)
        btop.addLayout(bcol, 1)
        self.banner_open = button("View release", on=self.open_release)
        btop.addWidget(self.banner_open, 0, Qt.AlignmentFlag.AlignVCenter)
        btop.addWidget(button("Dismiss", flat=True, on=self.dismiss_update), 0, Qt.AlignmentFlag.AlignVCenter)
        bl.addLayout(btop)
        self.banner.hide()
        self.update_info: dict = {}
        v.addWidget(self.banner)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        self.hello = label("", h1=True, wrap=False)
        self.summary = label("", muted=True)
        col.addWidget(self.hello)
        col.addWidget(self.summary)
        head.addLayout(col, 1)
        head.addWidget(button("New Bot", primary=True, icon="plus", on=self.newBot.emit), 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)

        # Figma order: greeting first, then the top pending approval banner,
        # then the team. Tiles/stats live in the bottom-right card (below).
        self.top_need = QVBoxLayout()
        self.top_need.setSpacing(8)
        v.addLayout(self.top_need)

        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.t_need, self.t_work, self.t_tokens = Tile("Needs you"), Tile("Working now"), Tile("Tokens this week")
        self.t_need.clicked.connect(lambda: self.openPage.emit("inbox"))
        self.t_work.clicked.connect(lambda: self.openPage.emit("computer"))
        self.t_tokens.clicked.connect(lambda: self.openPage.emit("usage"))
        self.token_bar = self.t_tokens.add_bar()
        for t in (self.t_need, self.t_work, self.t_tokens):
            tiles.addWidget(t, 1)
        # Tiles are kept but folded into the stats card below (Figma: one
        # Today card, not a separate tile row). Hidden until stats card exists.
        self._tiles_row = tiles
        self._stashed_tiles = True

        cols = QHBoxLayout()
        cols.setSpacing(24)
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(label("Your team", h2=True, wrap=False))
        self.team = QGridLayout()
        self.team.setSpacing(12)
        self.team.setColumnStretch(0, 1)
        self.team.setColumnStretch(1, 1)
        self.team.setColumnStretch(2, 1)
        left.addLayout(self.team)
        left.addSpacing(8)
        left.addWidget(label("Recent activity", h2=True, wrap=False))
        self.feed_card = card()
        self.feed = QVBoxLayout(self.feed_card)
        self.feed.setContentsMargins(14, 8, 14, 8)
        self.feed.setSpacing(0)
        left.addWidget(self.feed_card)
        left.addStretch(1)
        cols.addLayout(left, 3)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(label("Today", h2=True, wrap=False))
        self.stats_card = card()
        sv = QVBoxLayout(self.stats_card)
        sv.setContentsMargins(18, 14, 18, 14)
        sv.setSpacing(8)
        self.stat_tasks = label("Tasks  —", wrap=False)
        self.stat_files = label("Files written  —", wrap=False)
        self.stat_tokens = label("Tokens this week  —", wrap=False)
        self.stat_digest = button("Full digest", flat=True, on=lambda: DigestDialog(self.api, self).exec())
        for w in (self.stat_tasks, self.stat_files, self.stat_tokens):
            sv.addWidget(w)
        sv.addWidget(self.stat_digest, 0, Qt.AlignmentFlag.AlignLeft)
        self.token_bar_row = QHBoxLayout()
        self.token_bar_label = label("", faint=True)
        self.token_bar_row.addWidget(self.token_bar)
        self.token_bar_row.addWidget(self.token_bar_label, 1)
        sv.addLayout(self.token_bar_row)
        right.addWidget(self.stats_card)
        right.addSpacing(8)
        left.addWidget(label("TODAY SO FAR", eyebrow=True))
        self.digest_card = card()
        dl = QHBoxLayout(self.digest_card)
        dl.setContentsMargins(18, 14, 14, 14)
        self.digest_text = label("Loading…", muted=True)
        dl.addWidget(self.digest_text, 1)
        dl.addWidget(button("Full digest", on=lambda: DigestDialog(self.api, self).exec()), 0, Qt.AlignmentFlag.AlignVCenter)
        left.addWidget(self.digest_card)
        self.need_head = label("NEEDS YOU", eyebrow=True)
        self.need_box = QVBoxLayout()
        self.need_box.setSpacing(8)
        right.addWidget(self.need_head)
        right.addLayout(self.need_box)
        right.addStretch(1)
        cols.addLayout(right, 2)
        v.addLayout(cols, 1)

        for sig in (store.botsChanged, store.busyChanged, store.approvalsChanged):
            sig.connect(self.render)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.load)
        self.render()

    # ------------------------------------------------------------------ data
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.load()
        self.timer.start(20000)

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.timer.stop()

    def load(self) -> None:
        def usage(d: dict) -> None:
            self.today = d.get("today", {})
            lim, tot = d.get("limit", 0), d.get("total", 0)
            if lim:
                self.t_tokens.set(fmt_tokens(tot), f"of {fmt_tokens(lim)} ({100 * tot // lim}%)")
                self.token_bar.setRange(0, lim)
                self.token_bar.setValue(min(tot, lim))
                self.token_bar.show()
            else:
                self.t_tokens.set(fmt_tokens(tot), "no weekly limit set")
                self.token_bar.hide()
            self.render()

        def feed(rows: list) -> None:
            self.actions = rows
            self.render_feed()
        def digest(d: dict) -> None:
            self.digest_text.setText(d["headline"])

        def updates(d: dict) -> None:
            dismissed = load_ui_config().get("dismissed_update", "")
            self.update_info = d
            show = bool(d.get("newer")) and d.get("latest") != dismissed
            self.banner.setVisible(show)
            if show:
                self.banner_text.setText(f"ZerotheBot {d['latest']} is out. You have {d['current']}.")
            if show:
                self.banner_title.setText("Update available")
        self.api.get("/api/digest", digest, lambda _e: None, params={"spec": "today"})
        self.api.get("/api/updates", updates, lambda _e: None)
        self.api.get("/api/usage", usage)
        self.api.get("/api/actions", feed, params={"limit": 8})
        self.render()

    def open_release(self) -> None:
        if self.update_info.get("url"):
            QDesktopServices.openUrl(QUrl(self.update_info["url"]))

    def dismiss_update(self) -> None:
        cfg = load_ui_config()
        cfg["dismissed_update"] = self.update_info.get("latest", "")
        save_ui_config(cfg)
        self.banner.hide()

    # ---------------------------------------------------------------- render
    def render(self) -> None:
        s, p = self.store, theme.palette()
        working = [b for b in s.bots if s.state_of(b["id"])[0] in ("work", "takeover")]
        n_need = len(s.approvals)
        self.hello.setText(greeting())
        if not s.bots:
            self.summary.setText("No Bots yet. Create one to get started.")
        elif n_need:
            self.summary.setText(f"{n_need} thing{'s' if n_need != 1 else ''} waiting for your approval. {len(working)} working right now.")
        elif working:
            self.summary.setText(f"{len(working)} of {len(s.bots)} Bots {'is' if len(working) == 1 else 'are'} working. Nothing needs you.")
        else:
            self.summary.setText(f"All {len(s.bots)} Bots are idle. Message one to hand it a task.")
        self.t_need.set(str(n_need), "open the inbox" if n_need else "all clear", hot=n_need > 0)
        self.t_work.set(str(len(working)), ", ".join(b["name"] for b in working)[:60] or "nobody is busy")
        # Figma Today stats (tokens tile keeps its real value/bar hidden in the card)
        try:
            self.stat_tokens.setText(f"Tokens this week  {self.t_tokens.value.text()}")
        except Exception:
            pass
        try:
            self.stat_tasks.setText(f"Tasks  {len(self.actions) if hasattr(self,'actions') else 0}")
        except Exception:
            pass

        # Top approval banner (Figma): the single most urgent pending approval.
        clear_layout(self.top_need)
        if s.approvals:
            a = s.approvals[0]
            c = card("approval")
            h = QHBoxLayout(c)
            h.setContentsMargins(18, 12, 12, 12)
            h.setSpacing(12)
            col = QVBoxLayout()
            col.setSpacing(2)
            title = label(a.get("summary", "")[:110], wrap=True)
            title.setStyleSheet("font-weight: 600;")
            col.addWidget(title)
            col.addWidget(label(f"{s.bot_name(a['bot_id'])}  ·  {a.get('category', '')}  ·  {fmt_time(a.get('created_at') or a.get('ts') or 0)}", faint=True))
            h.addLayout(col, 1)
            h.addWidget(button("Review", primary=True, on=lambda a=a: self.openThread.emit(a.get("thread_id", ""), a["bot_id"])), 0, Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(button("Inbox", flat=True, on=lambda: self.openPage.emit("inbox")), 0, Qt.AlignmentFlag.AlignVCenter)
            self.top_need.addWidget(c)
            if len(s.approvals) > 1:
                self.top_need.addWidget(label(f"+{len(s.approvals) - 1} more waiting in Inbox", faint=True))

        clear_layout(self.team)
        for i, b in enumerate(s.bots):
            kind, text = s.state_of(b["id"])
            c = card("hover")
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            h = QHBoxLayout(c)
            h.setContentsMargins(14, theme.dp(12), 14, theme.dp(12))
            h.setSpacing(12)
            h.addWidget(Avatar(b.get("emoji") or "🤖", 40), 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(1)
            name = QLabel(b["name"] + ("  ⏸" if b.get("paused") else ""))
            name.setStyleSheet("font-weight: 600;")
            st = QLabel(("● " if kind != "idle" else "") + STATE_TEXT[kind] + (f" · {text}" if kind == "work" and text and text != "working" else ""))
            colour = {"idle": p["faint"], "work": p["accent"], "wait": p["warn"], "takeover": p["warn"]}[kind]
            st.setStyleSheet(f"color: {colour}; font-size: {theme.base_size() - 1}px;")
            text_job = b.get("job", "")
            job = label(text_job if len(text_job) <= 64 else text_job[:61].rstrip() + "…", muted=True)
            job.setMinimumHeight(job.fontMetrics().lineSpacing() * 2 + 4)   # same height for every card; two lines never clip
            for w in (name, st):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                col.addWidget(w)
            cap = int(b.get("daily_token_limit") or 0)
            if cap:
                used = self.today.get(b["id"], 0)
                bl = QLabel(f"Today {fmt_tokens(used)} of {fmt_tokens(cap)}" + ("  ·  budget used up" if used >= cap else ""))
                bl.setStyleSheet(f"color: {p['warn'] if used >= cap else p['faint']}; font-size: {theme.base_size() - 1}px;")
                bl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                col.addWidget(bl)
            job.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            col.addWidget(job)
            h.addLayout(col, 1)
            pend = len(s.pending_for_bot(b["id"]))
            if pend:
                badge = QLabel(str(pend))
                badge.setProperty("badge", True)
                badge.setFixedHeight(18)
                badge.setMinimumWidth(18)
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                h.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            # Message button (Figma bot cards carry a primary Message action)
            h.addWidget(button("Message", primary=True, on=lambda bid=b["id"]: self.openBot.emit(bid)), 0, Qt.AlignmentFlag.AlignVCenter)
            c.mouseReleaseEvent = lambda e, bid=b["id"]: self.openBot.emit(bid)  # type: ignore[assignment]
            self.team.addWidget(c, i // 3, i % 3)

        clear_layout(self.need_box)
        self.need_head.setVisible(bool(s.approvals))
        for a in s.approvals[:4]:
            c = card("approval")
            h = QHBoxLayout(c)
            h.setContentsMargins(14, 10, 12, 10)
            h.setSpacing(10)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(a.get("summary", "")[:110], wrap=True))
            col.addWidget(label(f"{s.bot_name(a['bot_id'])}  ·  {a.get('category', '')}", faint=True))
            h.addLayout(col, 1)
            h.addWidget(button("Review", on=lambda a=a: self.openThread.emit(a.get("thread_id", ""), a["bot_id"])), 0, Qt.AlignmentFlag.AlignVCenter)
            self.need_box.addWidget(c)
        if len(s.approvals) > 4:
            self.need_box.addWidget(button(f"See all {len(s.approvals)}", flat=True, on=lambda: self.openPage.emit("inbox")))
        self.render_feed()

    def render_feed(self) -> None:
        p = theme.palette()
        clear_layout(self.feed)
        if not self.actions:
            self.feed.addWidget(label("Nothing yet. Bot actions show up here as they happen.", faint=True))
            return
        dot = {"ok": p["ok"], "error": p["bad"], "denied": p["warn"], "blocked": p["warn"]}
        for a in self.actions:
            row = QHBoxLayout()
            row.setContentsMargins(0, theme.dp(7), 0, theme.dp(7))
            row.setSpacing(10)
            d = QLabel()
            d.setFixedSize(8, 8)
            d.setStyleSheet(f"background: {dot.get(a.get('status', ''), p['faint'])}; border-radius: 4px;")
            row.addWidget(d, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(0)
            what = a.get("url") or a.get("path") or ""
            col.addWidget(label(f"{self.store.bot_name(a['bot_id'])}  ·  {a['tool']}", wrap=False))
            col.addWidget(label(f"{fmt_time(a['ts'])}" + (f"  ·  {what[:46]}" if what else ""), faint=True, wrap=False))
            row.addLayout(col, 1)
            self.feed.addLayout(row)
