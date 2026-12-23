"""Design system: warm, human desktop theme (dark default) + light variant.

Direction: "Warm Studio / Paper & Ember" - a friendly, crafted workspace that feels
like a calm desk: warm paper neutrals, soft depth, a confident accent, generous
spacing, and crisp type. Both modes are first-class. Status uses small dots and
soft tinted pills.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient

# Warm dark: aligned to the Figma "ZerotheBot redesign" dark frames
# (measured: bg #0F1014, sidebar #14161D, card #191C25, warm approval #2D2515).
DARK = {
    "bg": "#0F1014", "panel": "#191C25", "panel2": "#232736", "raised": "#2A2F42", "line": "#262B3A", "line2": "#32384C",
    "text": "#F5F6FA", "muted": "#9AA0B5", "faint": "#8A91AB", "accent": "#7c9cff", "accent_hi": "#98b2ff", "accent_text": "#0b0e16",
    "accent_dim": "#2A2F45", "accent_soft": "#23263A", "ok": "#5FCF8F", "ok_bg": "#182A22", "warn": "#FFC36B", "warn_bg": "#2D2515",
    "bad": "#F07D7D", "bad_bg": "#2E1C1C", "user": "#2B3468", "code": "#0F1014", "hover": "#1E2231", "select": "#23263A",
}
# Warm light: paper/linen canvas, clean white surfaces, warm ink.
LIGHT = {
    "bg": "#FBF8F5", "panel": "#FFFFFF", "panel2": "#F5F1ED", "raised": "#ECE7E2", "line": "#E8E2DC", "line2": "#D9D2CA",
    "text": "#1F1B18", "muted": "#6A625B", "faint": "#736A63", "accent": "#3d63dd", "accent_hi": "#5476e8", "accent_text": "#ffffff",
    "accent_dim": "#DEE6FA", "accent_soft": "#EDF2FC", "ok": "#17724A", "ok_bg": "#E7F5EE", "warn": "#8F5607", "warn_bg": "#FBF2DE",
    "bad": "#B83C3C", "bad_bg": "#FBEAEA", "user": "#E8EEFB", "code": "#F3EFEB", "hover": "#F6F2EE", "select": "#E8EEFA",
}
# Corner-radius tokens (4px-grid). QSS needs literals so these are inlined into qss().
RADIUS = {"xs": 6, "sm": 8, "md": 10, "lg": 12, "xl": 16, "card": 20, "card_sm": 16, "big": 24, "pill": 999}
_current = dict(DARK)
_name = "dark"        # the theme in use: dark or light
_pref = "dark"        # what the user chose: dark, light or auto (match Windows)

FONT = '"Segoe UI Variable Text", "Segoe UI Variable Display", "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", Arial, sans-serif'

# Appearance options (stored per user in the UI config, not in the service): accent colour, density and text size.
ACCENTS = {   # key: (label, dark-theme colour, light-theme colour)
    "indigo": ("Indigo", "#7c9cff", "#3d63dd"),
    "violet": ("Violet", "#a58bff", "#6d4fe0"),
    "teal": ("Teal", "#47c7bd", "#0f8f89"),
    "green": ("Green", "#5bc48a", "#2a9460"),
    "amber": ("Amber", "#f0b45a", "#b36a00"),
    "rose": ("Rose", "#f27a9d", "#d03c6c"),
}
DENSITIES = {"comfortable": ("Comfortable", 1.0), "compact": ("Compact", 0.78)}
TEXT_SIZES = {"small": ("Small", 12), "default": ("Default", 13), "large": ("Large", 15)}
_opts = {"accent": "indigo", "density": "comfortable", "text": "default"}


def _mix(a: str, b: str, t: float) -> str:
    """Blend colour a towards b by t (0..1)."""
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * t), round(ca.green() + (cb.green() - ca.green()) * t),
                  round(ca.blue() + (cb.blue() - ca.blue()) * t)).name()


def _luma(c: str) -> float:
    q = QColor(c)
    return 0.299 * q.redF() + 0.587 * q.greenF() + 0.114 * q.blueF()


def _contrast(a: str, b: str) -> float:
    """WCAG contrast ratio between two colours (1..21)."""
    def lum(c: str) -> float:
        def f(v: float) -> float:
            v /= 255.0
            return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        q = QColor(c)
        return 0.2126 * f(q.red()) + 0.7152 * f(q.green()) + 0.0722 * f(q.blue())
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _rebuild() -> None:
    base = LIGHT if _name == "light" else DARK
    _current.clear()
    _current.update(base)
    label, dark_c, light_c = ACCENTS[_opts["accent"]]
    acc = light_c if _name == "light" else dark_c
    bg, panel = base["bg"], base["panel"]
    # Hover must move the accent AWAY from its label colour so text contrast only improves:
    # white labels get a darker fill, near-black labels a lighter one (dark theme is always black-on-bright).
    text = "#ffffff" if _contrast(acc, "#ffffff") >= _contrast(acc, "#000000") else "#000000"
    if text == "#ffffff":
        hi = _mix(acc, "#000000", 0.18 if _name == "dark" else 0.12)
    else:
        hi = _mix(acc, "#ffffff", 0.18 if _name == "dark" else 0.10)
    _current.update(
        accent=acc, accent_hi=hi, accent_text=text,
        accent_dim=_mix(panel, acc, 0.30 if _name == "dark" else 0.22), accent_soft=_mix(panel, acc, 0.14 if _name == "dark" else 0.09),
        select=_mix(panel, acc, 0.16 if _name == "dark" else 0.11), user=_mix(bg, acc, 0.26 if _name == "dark" else 0.16))
    # Compatibility/semantic aliases used by newer UI code.
    _current.update(
        surface=_current["panel"], surface2=_current["panel2"], card=_current["panel"],
        line_soft=_current["line"], text2=_current["muted"], danger=_current["bad"],
        sel=_current["select"], shadow="#000000" if _name == "dark" else "#1F1B18",
    )


def palette() -> dict:
    return _current


def theme_name() -> str:
    return _name


def _apps_use_light() -> bool | None:
    """Windows' own light/dark setting for apps (None when it cannot be read, e.g. on other systems)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except (ImportError, OSError):
        return None


def system_theme() -> str:
    return "light" if _apps_use_light() else "dark"


def preference() -> str:
    return _pref


def set_theme(name: str) -> dict:
    """name: dark | light | auto. `auto` follows Windows' app mode."""
    global _name, _pref
    _pref = name if name in ("light", "dark", "auto") else "dark"
    _name = system_theme() if _pref == "auto" else _pref
    _rebuild()
    return _current


def configure(accent: str | None = None, density: str | None = None, text: str | None = None) -> None:
    """Set appearance options (unknown values are ignored) and recompute the palette."""
    if accent in ACCENTS:
        _opts["accent"] = accent
    if density in DENSITIES:
        _opts["density"] = density
    if text in TEXT_SIZES:
        _opts["text"] = text
    _rebuild()


def options() -> dict:
    return dict(_opts)


def dp(n: float) -> int:
    """Scale a spacing value by the density setting (compact = tighter)."""
    return max(1, round(n * DENSITIES[_opts["density"]][1]))


def base_size() -> int:
    return TEXT_SIZES[_opts["text"]][1]


def _arrow_url(color: str) -> str:
    """Render a small chevron to a temp PNG so combo boxes show a dropdown arrow (QSS needs a file)."""
    try:
        import os
        import tempfile

        from . import icons
        d = os.path.join(tempfile.gettempdir(), "zerothebot-ui")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"chevron-{color.strip('#')}.png")
        if not os.path.exists(path):
            icons.pixmap("chevron-down", color, 12, 2.2).save(path, "PNG")
        return path.replace("\\", "/")
    except Exception:
        return ""


def chip_work_fg() -> str:
    """Foreground for the 'working' status chip: must stay WCAG AA on the accent-tinted chip background."""
    acc = _current["accent"]
    return _mix(acc, "#ffffff", 0.22) if _name == "dark" else _mix(acc, "#000000", 0.30)


def _check_url(color: str) -> str:
    """Render a white checkmark to a temp PNG so checked checkboxes show a tick (QSS needs a file)."""
    try:
        import os
        import tempfile
        d = os.path.join(tempfile.gettempdir(), "zerothebot-ui")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"check-{color.strip('#')}.png")
        if not os.path.exists(path):
            pm = QPixmap(16, 16)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(color), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(QPolygonF([QPointF(3.5, 8.5), QPointF(6.5, 11.5), QPointF(12.5, 5.0)]))
            p.end()
            pm.save(path, "PNG")
        return path.replace("\\", "/")
    except Exception:
        return ""


def qss() -> str:
    c = _current
    arrow = _arrow_url(c["muted"])
    check = _check_url(c["accent_text"])
    work_fg = chip_work_fg()
    r = RADIUS
    acc_press = _mix(c["accent"], "#000000", 0.20)
    if _contrast(c["accent_text"], acc_press) < 4.5:   # pressed fill must not eat label contrast
        acc_press = _mix(c["accent"], "#ffffff", 0.18)
    fs, small, tiny = base_size(), base_size() - 1, base_size() - 2
    bv, bh = dp(8), dp(15) if dp(15) > 10 else 10
    iv = dp(8)
    arrow_rule = f"QComboBox::down-arrow {{ image: url({arrow}); width: 12px; height: 12px; }}" if arrow else ""
    # Figma dark frames: sidebar is its own surface (#14161D), not a bg/panel mix.
    side_bg = "#14161D" if _name == "dark" else _mix(c["bg"], c["panel"], 0.55)
    return f"""
* {{ font-family: {FONT}; font-size: {fs}px; color: {c['text']}; outline: none; }}
QWidget {{ background: transparent; }}
QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget#root {{ background: {c['bg']}; }}
QToolTip {{ background: {c['raised']}; color: {c['text']}; border: 1px solid {c['line2']}; padding: 6px 10px; border-radius: {r['md']}px; }}

/* type scale */
QLabel[muted="true"] {{ color: {c['muted']}; }}
QLabel[faint="true"] {{ color: {c['faint']}; font-size: {small}px; }}
QLabel[h1="true"] {{ font-size: {fs + 11}px; font-weight: 700; letter-spacing: -0.5px; }}
QLabel[h2="true"] {{ font-size: {fs + 2}px; font-weight: 650; letter-spacing: -0.1px; }}
QLabel[eyebrow="true"] {{ color: {c['faint']}; font-size: {tiny}px; font-weight: 700; letter-spacing: 1.5px; }}

/* chips / badges */
QLabel[chip="true"] {{ background: {c['panel2']}; color: {c['muted']}; border: 1px solid {c['line']}; border-radius: {r['lg']}px; padding: 3px 10px; font-size: {tiny}px; }}
QLabel[chip="ok"] {{ background: {c['ok_bg']}; color: {c['ok']}; border-radius: {r['lg']}px; padding: 3px 10px; font-size: {tiny}px; }}
QLabel[chip="warn"] {{ background: {c['warn_bg']}; color: {c['warn']}; border-radius: {r['lg']}px; padding: 3px 10px; font-size: {tiny}px; }}
QLabel[chip="bad"] {{ background: {c['bad_bg']}; color: {c['bad']}; border-radius: {r['lg']}px; padding: 3px 10px; font-size: {tiny}px; }}
QLabel[chip="work"] {{ background: {c['accent_dim']}; color: {work_fg}; border-radius: {r['lg']}px; padding: 3px 10px; font-size: {tiny}px; font-weight: 700; }}
QLabel[cite="true"] {{ background: {c['panel2']}; border: 1px solid {c['line2']}; border-radius: {r['pill']}px; padding: 4px 10px; font-size: {tiny}px; }}
QLabel[cite="true"]:hover {{ border-color: {c['accent']}; background: {c['accent_soft']}; }}
QLabel[badge="true"] {{ background: {c['accent']}; color: {c['accent_text']}; border-radius: {r['lg']}px; padding: 1px 7px; font-size: {tiny}px; font-weight: 700; }}

/* surfaces */
QFrame[card="true"] {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: {r['card']}px; }}
QFrame[card="hover"] {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: {r['card_sm']}px; }}
QFrame[card="hover"]:hover {{ border: 1px solid {c['accent_dim']}; background: {c['hover']}; }}
QFrame[card="approval"] {{ background: {c['warn_bg']}; border: 1px solid {c['line2']}; border-left: 4px solid {c['warn']}; border-radius: {r['card_sm']}px; }}
QFrame[card="question"] {{ background: {c['accent_soft']}; border: 1px solid {c['line2']}; border-left: 4px solid {c['accent']}; border-radius: {r['card_sm']}px; }}
QFrame[card="tile"] {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: {r['card']}px; }}
QFrame[card="tile"]:hover {{ border-color: {c['accent_dim']}; background: {c['hover']}; }}
QFrame[card="tile"][hot="true"] {{ background: {c['warn_bg']}; border: 1px solid {_mix(c['warn'], c['line2'], 0.5)}; }}
QFrame[card="plain"] {{ background: transparent; border: none; }}
QFrame[sep="true"] {{ background: {c['line']}; max-height: 1px; min-height: 1px; border: none; }}
QFrame[vsep="true"] {{ background: {c['line']}; max-width: 1px; min-width: 1px; border: none; }}
QFrame#sidebar {{ background: {side_bg}; border-right: 1px solid {c['line']}; }}
QFrame#composer {{ background: {c['panel']}; border: 1px solid {c['line2']}; border-radius: {r['big']}px; }}
QFrame#activity {{ background: {c['panel']}; border-left: 1px solid {c['line']}; }}
QFrame#toolgroup {{ background: {c['panel2']}; border: 1px solid {c['line']}; border-radius: {r['xl']}px; }}
QFrame#screenshot {{ background: {c['panel2']}; border: 1px solid {c['line']}; border-radius: {r['card_sm']}px; }}

/* sidebar brand / section */
QLabel#brandMark {{ color: {c['text']}; font-size: {fs + 3}px; font-weight: 700; letter-spacing: -0.2px; }}
QLabel#brandSub {{ color: {c['faint']}; font-size: {tiny}px; }}
QFrame#brandCard {{ background: transparent; border: none; }}

/* buttons */
QPushButton[chiplike="true"][flat="true"] {{ background: transparent; border: 1px solid {c['line2']}; border-radius: {r['pill']}px; padding: 6px 14px; color: {c['muted']}; }}
QPushButton[chiplike="true"][flat="true"]:hover {{ border-color: {c['accent']}; color: {c['text']}; background: {c['accent_soft']}; }}
QPushButton[chiplike="true"][flat="true"]:pressed {{ background: {c['raised']}; }}
QPushButton[chiplike="true"][primary="true"] {{ background: {c['accent']}; color: {c['accent_text']}; border: 1px solid {c['accent']}; border-radius: {r['pill']}px; padding: 6px 14px; font-weight: 700; }}
QPushButton[chiplike="true"][primary="true"]:hover {{ background: {c['accent_hi']}; border-color: {c['accent_hi']}; }}
QPushButton[chiplike="true"][primary="true"]:pressed {{ background: {acc_press}; border-color: {acc_press}; }}
QPushButton[chiplike="true"]:focus {{ border-color: {c['accent']}; }}

QPushButton {{ background: {c['panel2']}; border: 1px solid {c['line2']}; border-radius: {r['lg']}px; padding: {bv}px {bh}px; min-height: 18px; }}
QPushButton:hover {{ background: {c['raised']}; border-color: {_mix(c['line2'], c['faint'], 0.35)}; }}
QPushButton:pressed {{ background: {c['line2']}; }}
QPushButton:focus {{ border-color: {c['accent']}; }}
QPushButton:disabled {{ color: {c['faint']}; background: {c['panel']}; border-color: {c['line']}; }}
QPushButton[primary="true"] {{ background: {c['accent']}; color: {c['accent_text']}; border: 1px solid {c['accent']}; font-weight: 700; }}
QPushButton[primary="true"]:hover {{ background: {c['accent_hi']}; border-color: {c['accent_hi']}; }}
QPushButton[primary="true"]:pressed {{ background: {acc_press}; border-color: {acc_press}; }}
QPushButton[primary="true"]:focus {{ border-color: {c['accent_text']}; }}
QPushButton[primary="true"]:disabled {{ background: {c['accent_dim']}; color: {c['muted']}; border-color: {c['accent_dim']}; }}
QPushButton[danger="true"] {{ background: transparent; border: 1px solid {c['line2']}; color: {c['bad']}; }}
QPushButton[danger="true"]:hover {{ background: {c['bad_bg']}; border-color: {c['bad']}; }}
QPushButton[danger="true"]:pressed {{ background: {c['bad']}; color: #ffffff; border-color: {c['bad']}; }}
QPushButton[danger="true"]:focus {{ border-color: {c['text']}; }}
QPushButton[flat="true"] {{ background: transparent; border: 1px solid transparent; border-radius: {r['lg']}px; color: {c['muted']}; padding: 6px 10px; }}
QPushButton[flat="true"]:hover {{ color: {c['text']}; background: {c['hover']}; }}
QPushButton[flat="true"]:pressed {{ background: {c['line2']}; color: {c['text']}; }}
QPushButton[flat="true"]:focus {{ border-color: {c['accent']}; }}
QPushButton[iconbtn="true"] {{ background: transparent; border: 1px solid transparent; border-radius: {r['md']}px; padding: 0px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }}
QPushButton[iconbtn="true"]:hover {{ background: {c['hover']}; border-color: {c['line']}; }}
QPushButton[iconbtn="true"]:pressed {{ background: {c['line2']}; }}
QPushButton[iconbtn="true"]:focus {{ border-color: {c['accent']}; }}
QPushButton[iconbtn="accent"] {{ background: {c['accent']}; border: 1px solid transparent; border-radius: 16px; padding: 0px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }}
QPushButton[iconbtn="accent"]:hover {{ background: {c['accent_hi']}; }}
QPushButton[iconbtn="accent"]:pressed {{ background: {acc_press}; }}
QPushButton[iconbtn="accent"]:focus {{ border-color: {c['text']}; }}
QPushButton[iconbtn="accent"]:disabled {{ background: {c['accent_dim']}; }}
QPushButton[iconbtn="true"][small="true"] {{ min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; border-radius: 6px; }}
QPushButton[iconbtn="danger"] {{ background: {c['bad_bg']}; border: 1px solid {c['bad']}; border-radius: 16px; padding: 0px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }}
QPushButton[iconbtn="danger"]:pressed {{ background: {c['bad']}; }}
QPushButton[iconbtn="danger"]:focus {{ border-color: {c['text']}; }}
QPushButton[side="true"] {{ background: transparent; border: 1px solid transparent; border-radius: {r['md']}px; text-align: left; padding: 8px 10px; color: {c['muted']}; }}
QPushButton[side="true"]:hover {{ background: {c['hover']}; color: {c['text']}; }}
QPushButton[side="true"]:pressed {{ background: {c['line2']}; }}
QPushButton[side="true"]:focus {{ border-color: {c['accent']}; }}
QPushButton[side="true"]:checked {{ background: {c['select']}; color: {c['text']}; border-left: 3px solid {c['accent']}; padding-left: 7px; }}
QPushButton[chipbtn="true"] {{ background: {c['panel']}; border: 1px solid {c['line2']}; border-radius: {r['pill']}px; padding: 8px 16px; color: {c['muted']}; }}
QPushButton[chipbtn="true"]:hover {{ border-color: {c['accent']}; color: {c['text']}; background: {c['accent_soft']}; }}
QPushButton[chipbtn="true"]:pressed {{ background: {c['raised']}; }}
QPushButton[chipbtn="true"]:focus {{ border-color: {c['text']}; background: {c['raised']}; }}

/* inputs */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QTimeEdit, QComboBox {{
  background: {c['panel']}; border: 1px solid {c['line2']}; border-radius: {r['md']}px; padding: 8px 12px; selection-background-color: {c['accent_dim']}; }}
QLineEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover, QTimeEdit:hover {{ border-color: {c['faint']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{ border: 1px solid {c['accent']}; background: {_mix(c['panel'], c['bg'], 0.35)}; }}
QLineEdit[bare="true"], QPlainTextEdit[bare="true"] {{ border: none; background: transparent; padding: 4px 4px; }}
QLineEdit[search="true"] {{ border-radius: {r['pill']}px; padding: 9px 16px 9px 16px; background: {c['panel2']}; border: 1px solid {c['line']}; }}
QLineEdit[search="true"]:hover {{ border-color: {c['line2']}; background: {c['hover']}; }}
QLineEdit[search="true"]:focus {{ border: 1px solid {c['accent']}; background: {c['panel']}; }}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
{arrow_rule}
QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['line2']}; border-radius: {r['md']}px; selection-background-color: {c['accent_dim']}; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button, QTimeEdit::up-button, QTimeEdit::down-button {{ width: 0; border: none; }}
QCheckBox {{ spacing: 9px; }}
QCheckBox:focus::indicator {{ border-color: {c['accent']}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: {r['xs'] + 1}px; border: 1px solid {c['line2']}; background: {c['panel']}; }}
QCheckBox::indicator:hover {{ border-color: {c['accent']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: url({check}); }}
QCheckBox::indicator:disabled {{ background: {c['panel2']}; border-color: {c['line']}; image: none; }}
QCheckBox:disabled {{ color: {c['faint']}; }}

/* lists / tables */
QListWidget, QTreeWidget, QTableWidget, QListView {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: {r['card']}px; }}
QListWidget::item {{ padding: {iv}px 10px; border-radius: {r['md']}px; margin: 1px 4px; }}
QListWidget::item:focus {{ background: {c['accent_soft']}; color: {c['text']}; }}
QListWidget::item:selected {{ background: {c['select']}; color: {c['text']}; }}
QListWidget::item:hover:!selected {{ background: {c['hover']}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {c['faint']}; border: none; border-bottom: 1px solid {c['line']}; padding: 10px 10px; font-size: {tiny}px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; }}
QTableWidget {{ gridline-color: transparent; }}
QTableWidget::item {{ padding: 8px 10px; border-bottom: 1px solid {c['line']}; }}
QTableWidget::item:focus {{ background: {c['accent_soft']}; color: {c['text']}; outline: 1px solid {c['accent']}; }}
QTableWidget::item:selected {{ background: {c['select']}; color: {c['text']}; }}
QTableWidget::item:hover {{ background: {c['hover']}; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

/* tabs */
QTabWidget::pane {{ border: none; top: 0px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; padding: 10px 14px; margin-right: 2px; color: {c['muted']}; border: none; border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; font-weight: 700; }}
QTabBar::tab:focus {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; }}

/* scroll / split / misc */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['line2']}; border-radius: 4px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {c['faint']}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['line2']}; border-radius: 4px; min-width: 36px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ width: 0; height: 0; background: transparent; }}
QSplitter::handle {{ background: {c['line']}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QProgressBar {{ background: {c['panel2']}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
QMenu {{ background: {c['raised']}; border: 1px solid {c['line2']}; border-radius: {r['md']}px; padding: 6px; }}
QMenu::item {{ padding: 8px 18px 8px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c['accent_dim']}; }}
QMenu::separator {{ height: 1px; background: {c['line']}; margin: 5px 8px; }}
QTextBrowser {{ background: transparent; border: none; }}
QGroupBox {{ border: 1px solid {c['line']}; border-radius: {r['card_sm']}px; margin-top: 16px; padding: 16px 14px 12px 14px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 14px; padding: 0 6px; color: {c['muted']}; font-weight: 700; }}
QMessageBox, QInputDialog {{ background: {c['bg']}; }}
QDialogButtonBox QPushButton:default {{ background: {c['accent']}; color: {c['accent_text']}; border: 1px solid {c['accent']}; font-weight: 700; }}
QDialogButtonBox QPushButton:default:hover {{ background: {c['accent_hi']}; }}
QDialogButtonBox QPushButton:default:pressed {{ background: {acc_press}; border-color: {acc_press}; }}
QDialogButtonBox QPushButton:default:focus {{ border-color: {c['accent_text']}; }}

/* sidebar rows / swatches / kbd */
QFrame[siderow="true"] {{ background: transparent; border: 1px solid transparent; border-radius: {r['lg']}px; }}
QFrame[siderow="true"]:hover {{ background: {c['hover']}; }}
QFrame[siderow="true"][focused="true"] {{ border: 1px solid {c['accent']}; }}
QFrame[siderow="true"][checked="true"] {{ background: {c['select']}; border: 1px solid {_mix(c['select'], c['accent'], 0.18)}; }}
QFrame[siderow="true"][checked="true"][focused="true"] {{ border: 1px solid {c['accent']}; }}
QFrame[swatch="true"] {{ border-radius: 13px; border: 2px solid transparent; }}
QFrame[swatch="true"][on="true"] {{ border: 2px solid {c['text']}; }}
QLabel[kbd="true"] {{ background: {c['panel2']}; color: {c['muted']}; border: 1px solid {c['line2']}; border-radius: {r['xs'] + 1}px; padding: 2px 7px; font-size: {tiny}px; }}
"""


def mono() -> QFont:
    f = QFont("Cascadia Mono, Consolas, DejaVu Sans Mono, monospace")
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSize(max(8, round(base_size() * 0.75)))
    return f


def app_icon(size: int = 256) -> QIcon:
    """Draw the app icon: a friendly bot in a warm, modern mark (no binary asset)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    # Warm deep backdrop with subtle gradient.
    bg = QLinearGradient(0, 0, 0, size)
    bg.setColorAt(0.0, QColor("#2E2825"))
    bg.setColorAt(1.0, QColor("#151312"))
    p.setBrush(QBrush(bg))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0, 0, size, size), 30 * s, 30 * s)
    # Accent glow.
    glow = QRadialGradient(QPointF(64 * s, 52 * s), 44 * s)
    glow.setColorAt(0.0, QColor(124, 156, 255, 95))
    glow.setColorAt(1.0, QColor(124, 156, 255, 0))
    p.setBrush(QBrush(glow))
    p.drawEllipse(QRectF(20 * s, 10 * s, 88 * s, 88 * s))
    # Bot head.
    p.setBrush(QBrush(QColor("#7C9CFF")))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(28 * s, 38 * s, 72 * s, 56 * s), 20 * s, 20 * s)
    # Antenna.
    p.drawRoundedRect(QRectF(60 * s, 20 * s, 8 * s, 20 * s), 4 * s, 4 * s)
    p.setBrush(QBrush(QColor("#F0C06A")))
    p.drawEllipse(QRectF(57 * s, 12 * s, 14 * s, 14 * s))
    # Face.
    p.setBrush(QBrush(QColor("#171412")))
    p.drawEllipse(QRectF(43 * s, 56 * s, 14 * s, 14 * s))
    p.drawEllipse(QRectF(71 * s, 56 * s, 14 * s, 14 * s))
    # Smile.
    pen = QPen(QColor("#171412"), 3.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(54 * s, 78 * s)
    path.quadTo(64 * s, 84 * s, 74 * s, 78 * s)
    p.drawPath(path)
    # Eye highlights.
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#F3EEEA")))
    p.drawEllipse(QRectF(46.5 * s, 58.5 * s, 4 * s, 4 * s))
    p.drawEllipse(QRectF(74.5 * s, 58.5 * s, 4 * s, 4 * s))
    p.end()
    return QIcon(pm)


def status_dot(color: str, size: int = 10) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QBrush(QColor(color)))
    p.setPen(QPen(Qt.PenStyle.NoPen))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)
