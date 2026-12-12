"""Visual identity: tokens, fonts and the style sheet.

The look borrows from road guide signs, because the program guides a move
from one system to another: a deep sign-green side panel with a white inset
border, Overpass (a typeface drawn from highway signage) for all text, and
quiet neutral surfaces everywhere else. The green panel is the one bold
element; the rest stays plain so that data and choices are easy to read.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

FONT = "Overpass"
MONO = "Overpass Mono"


@dataclass(frozen=True)
class Tokens:
    dark: bool
    canvas: str  # window background
    paper: str  # panels, lists, inputs
    raised: str  # hover and secondary surfaces
    rule: str  # borders and dividers
    ink: str  # main text
    muted: str  # secondary text
    sign: str  # the guide-sign green of the side panel
    sign_ink: str  # text on the side panel
    accent: str  # primary actions, selection, progress
    accent_ink: str
    accent_soft: str  # tinted backgrounds for the selected state
    caution: str
    caution_soft: str
    stop: str
    stop_soft: str
    done: str
    focus: str


LIGHT = Tokens(
    dark=False,
    canvas="#EDF0EE",
    paper="#FFFFFF",
    raised="#F5F7F6",
    rule="#D2D9D5",
    ink="#1B2420",
    muted="#5C6964",
    sign="#0D6B47",
    sign_ink="#FFFFFF",
    accent="#0D6B47",
    accent_ink="#FFFFFF",
    accent_soft="#E1EFE8",
    caution="#8A5600",
    caution_soft="#FBF0D9",
    stop="#B3261E",
    stop_soft="#F9E3E1",
    done="#1F7A52",
    focus="#0D6B47",
)
DARK = Tokens(
    dark=True,
    canvas="#121715",
    paper="#1A201E",
    raised="#222A27",
    rule="#2F3935",
    ink="#E3EAE6",
    muted="#97A49E",
    sign="#0B4A33",
    sign_ink="#F1F7F4",
    accent="#3DAE7C",
    accent_ink="#06140E",
    accent_soft="#183A2C",
    caution="#E0A43A",
    caution_soft="#3A2D14",
    stop="#EF7A6E",
    stop_soft="#3D1D1A",
    done="#5CC493",
    focus="#5CC493",
)

_current = LIGHT


def tokens() -> Tokens:
    return _current


def load_fonts() -> bool:
    folder = resources.files("distrohopper.gui") / "fonts"
    ok = False
    for entry in folder.iterdir():
        if entry.name.endswith(".ttf"):
            with resources.as_file(entry) as path:
                ok = QFontDatabase.addApplicationFont(str(path)) >= 0 or ok
    return ok


def font(size: float = 13, weight: QFont.Weight = QFont.Weight.Normal, mono: bool = False) -> QFont:
    f = QFont(MONO if mono else FONT)
    f.setPixelSize(round(size))
    f.setWeight(weight)
    if not mono and hasattr(QFont, "Tag"):
        f.setFeature(QFont.Tag("tnum"), 1)  # figures line up in columns of sizes
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def system_is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    scheme = getattr(hints, "colorScheme", lambda: Qt.ColorScheme.Unknown)()
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    window = QGuiApplication.palette().color(QPalette.ColorRole.Window)
    return window.lightness() < 110


def apply(app: QApplication, mode: str = "system") -> Tokens:
    global _current
    dark = system_is_dark() if mode == "system" else mode == "dark"
    t = DARK if dark else LIGHT
    _current = t
    app.setStyle("Fusion")
    app.setFont(font(13))
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: t.canvas,
        QPalette.ColorRole.WindowText: t.ink,
        QPalette.ColorRole.Base: t.paper,
        QPalette.ColorRole.AlternateBase: t.raised,
        QPalette.ColorRole.Text: t.ink,
        QPalette.ColorRole.Button: t.paper,
        QPalette.ColorRole.ButtonText: t.ink,
        QPalette.ColorRole.Highlight: t.accent_soft,
        QPalette.ColorRole.HighlightedText: t.ink,
        QPalette.ColorRole.ToolTipBase: t.ink,
        QPalette.ColorRole.ToolTipText: t.paper,
        QPalette.ColorRole.PlaceholderText: t.muted,
        QPalette.ColorRole.Link: t.accent,
        QPalette.ColorRole.Mid: t.rule,
        QPalette.ColorRole.Midlight: t.raised,
        QPalette.ColorRole.Dark: t.rule,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(t.muted))
    app.setPalette(p)
    app.setStyleSheet(stylesheet(t))
    return t


_ASSETS: dict[str, str] = {}


def _assets(t: Tokens) -> dict[str, str]:
    """Small images for check boxes and arrows, drawn in the theme colours."""
    import atexit
    import shutil
    import tempfile

    from distrohopper.gui import icons

    if "dir" not in _ASSETS:
        _ASSETS["dir"] = tempfile.mkdtemp(prefix="distrohopper-theme-")
        atexit.register(shutil.rmtree, _ASSETS["dir"], True)
    folder = _ASSETS["dir"]
    out = {}
    for key, name, color, size in (
        ("check", "check", t.accent_ink, 14),
        ("partial", "skipped-line", t.accent_ink, 14),
        ("down", "chevron-down", t.muted, 12),
        ("up", "chevron-up", t.muted, 12),
    ):
        path = f"{folder}/{key}-{'d' if t.dark else 'l'}.png"
        icons.pixmap(name, color, size).save(path)
        out[key] = path
    return out


def stylesheet(t: Tokens) -> str:
    a = _assets(t)
    return f"""
QWidget {{ color: {t.ink}; }}
QToolTip {{ background: {t.ink}; color: {t.paper}; border: none; padding: 6px 8px; }}

/* ---- text roles */
QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="section"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {t.muted}; }}
QLabel[role="caption"] {{ color: {t.muted}; font-size: 12px; }}
QLabel[role="mono"] {{ font-family: "{MONO}"; font-size: 12px; color: {t.muted}; }}
QLabel[role="error"] {{ color: {t.stop}; }}

/* ---- buttons */
QPushButton {{
    background: {t.paper}; border: 1px solid {t.rule}; border-radius: 6px;
    padding: 7px 14px; min-height: 20px;
}}
QPushButton:hover {{ background: {t.raised}; }}
QPushButton:pressed {{ background: {t.rule}; }}
QPushButton:focus {{ border: 2px solid {t.focus}; padding: 6px 13px; }}
QPushButton:disabled {{ color: {t.muted}; background: {t.raised}; }}
QPushButton[role="primary"] {{ background: {t.accent}; color: {t.accent_ink}; border-color: {t.accent}; font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: {QColor(t.accent).darker(108).name() if not t.dark else QColor(t.accent).lighter(110).name()}; }}
QPushButton[role="primary"]:disabled {{ background: {t.rule}; border-color: {t.rule}; color: {t.muted}; }}
QPushButton[role="danger"] {{ color: {t.stop}; }}
QPushButton[role="link"] {{ background: transparent; border: none; color: {t.accent}; padding: 2px 0; font-weight: 600; text-align: left; }}
QPushButton[role="link"]:hover {{ text-decoration: underline; }}
QPushButton[role="choice"] {{ text-align: left; padding: 14px 16px; border-radius: 8px; min-height: 84px; }}
QPushButton[role="choice"]:checked {{ border: 2px solid {t.accent}; background: {t.accent_soft}; padding: 13px 15px; }}

/* ---- side panel: the guide sign */
QWidget#sidebar QPushButton {{
    background: transparent; border: none; color: {t.sign_ink}; text-align: left;
    padding: 8px 12px; border-radius: 6px; font-size: 14px;
}}
QWidget#sidebar QPushButton:hover {{ background: rgba(255, 255, 255, 0.10); }}
QWidget#sidebar QPushButton:checked {{ background: {t.sign_ink}; color: {t.sign}; font-weight: 600; }}
QWidget#sidebar QPushButton:focus {{ border: 1px dashed rgba(255, 255, 255, 0.75); padding: 7px 11px; }}
QWidget#sidebar QLabel {{ color: {t.sign_ink}; }}
QWidget#sidebar QLabel[role="caption"] {{ color: rgba(255, 255, 255, 0.72); }}

/* ---- inputs */
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{
    background: {t.paper}; border: 1px solid {t.rule}; border-radius: 6px; padding: 6px 8px;
    selection-background-color: {t.accent}; selection-color: {t.accent_ink};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 2px solid {t.focus}; padding: 5px 7px; }}
QLineEdit[role="code"] {{ font-family: "{MONO}"; font-size: 20px; letter-spacing: 2px; padding: 8px 10px; }}
QComboBox {{ padding-right: 28px; min-width: 120px; combobox-popup: 0; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 26px; border: none; }}
QComboBox::down-arrow {{ image: url({a["down"]}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {t.paper}; border: 1px solid {t.rule}; padding: 4px; outline: none;
    selection-background-color: {t.accent_soft}; selection-color: {t.ink};
}}
QSpinBox {{ padding-right: 26px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 24px; border: none; background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-arrow {{ image: url({a["up"]}); width: 10px; height: 10px; }}
QSpinBox::down-arrow {{ image: url({a["down"]}); width: 10px; height: 10px; }}
QCheckBox, QRadioButton {{ spacing: 9px; }}
QCheckBox::indicator, QTreeView::indicator, QListView::indicator {{
    width: 15px; height: 15px; border: 1.5px solid {t.muted}; border-radius: 4px; background: {t.paper};
}}
QCheckBox::indicator:hover, QTreeView::indicator:hover, QListView::indicator:hover {{ border-color: {t.accent}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked {{
    background: {t.accent}; border-color: {t.accent}; image: url({a["check"]});
}}
QTreeView::indicator:indeterminate {{ background: {t.accent}; border-color: {t.accent}; image: url({a["partial"]}); }}
QCheckBox::indicator:disabled {{ background: {t.raised}; border-color: {t.rule}; }}
QRadioButton::indicator {{ width: 15px; height: 15px; border: 1.5px solid {t.muted}; border-radius: 9px; background: {t.paper}; }}
QRadioButton::indicator:hover {{ border-color: {t.accent}; }}
QRadioButton::indicator:checked {{ border: 5px solid {t.accent}; width: 8px; height: 8px; }}

/* ---- panels, lists and trees */
QFrame[role="panel"] {{ background: {t.paper}; border: 1px solid {t.rule}; border-radius: 8px; }}
QFrame[role="inspector"] {{ background: {t.raised}; border: 1px solid {t.rule}; border-radius: 8px; }}
QFrame[role="rule"] {{ background: {t.rule}; max-height: 1px; min-height: 1px; border: none; }}
QTreeView, QListView, QTableView {{
    background: {t.paper}; border: 1px solid {t.rule}; border-radius: 8px; outline: none;
    alternate-background-color: {t.raised};
}}
QTreeView:focus, QListView:focus, QTableView:focus {{ border: 2px solid {t.focus}; }}
QTreeView::item, QListView::item {{ padding: 5px 4px; border: none; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: {t.accent_soft}; color: {t.ink}; }}
QTreeView::item:hover, QListView::item:hover {{ background: {t.raised}; }}
QHeaderView::section {{
    background: {t.paper}; color: {t.muted}; border: none; border-bottom: 1px solid {t.rule};
    padding: 6px 8px; font-size: 12px; font-weight: 600;
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.rule}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {t.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t.rule}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QProgressBar {{ background: {t.rule}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}

QPlainTextEdit[role="log"] {{ font-family: "{MONO}"; font-size: 12px; background: {t.raised}; }}

/* ---- banners */
QFrame[role="banner-info"] {{ background: {t.accent_soft}; border: none; border-radius: 8px; }}
QFrame[role="banner-caution"] {{ background: {t.caution_soft}; border: none; border-radius: 8px; }}
QFrame[role="banner-stop"] {{ background: {t.stop_soft}; border: none; border-radius: 8px; }}

QTabWidget::pane {{ border: none; }}
QMenu {{ background: {t.paper}; border: 1px solid {t.rule}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.accent_soft}; }}
"""


def repolish(widget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
