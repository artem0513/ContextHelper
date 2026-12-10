import re
import sys
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory, QWidget

from contexthelper.ui import icons

LIGHT = {"background": "#F7F7FB", "surface": "#FFFFFF", "surface_2": "#F1F0F7", "border": "#E3E1EE",
         "border_strong": "#CBC8DB", "text": "#1B1A23", "muted": "#6B6880", "accent": "#5B4BE0",
         "accent_hover": "#4E3ED3", "accent_text": "#4F3FD6", "accent_tint": "#EEEBFF", "on_accent": "#FFFFFF",
         "amber": "#F59E0B", "amber_tint": "#FFF4DB", "amber_text": "#8A5600", "danger": "#E5484D",
         "danger_hover": "#D63B40", "danger_tint": "#FDECEC", "danger_text": "#C42E33", "success": "#2F9E5B",
         "success_tint": "#E4F5EA", "on_danger": "#FFFFFF", "tooltip": "#1B1A23", "on_tooltip": "#F7F7FB",
         "shimmer": "#FFFFFF", "pulse": "#FAD4D5"}
DARK = {"background": "#15141B", "surface": "#1E1D26", "surface_2": "#272631", "border": "#363445",
        "border_strong": "#4A475C", "text": "#EDEBF5", "muted": "#A19EB3", "accent": "#8F80FF",
        "accent_hover": "#A194FF", "accent_text": "#ABA0FF", "accent_tint": "#2C2850", "on_accent": "#15122E",
        "amber": "#FBBF24", "amber_tint": "#3A2E12", "amber_text": "#FBBF24", "danger": "#FF6B70",
        "danger_hover": "#FF8286", "danger_tint": "#3B1D20", "danger_text": "#FF8A8E", "success": "#4CC38A",
        "success_tint": "#173326", "on_danger": "#2A0B0D", "tooltip": "#EDEBF5", "on_tooltip": "#15141B",
        "shimmer": "#5A52A8", "pulse": "#5A2529"}
TYPE = {"caption": (12, QFont.Weight.Normal), "caption_strong": (12, QFont.Weight.DemiBold),
        "body": (14, QFont.Weight.Normal), "strong": (14, QFont.Weight.DemiBold),
        "subtitle": (18, QFont.Weight.DemiBold), "title": (22, QFont.Weight.DemiBold),
        "hero": (24, QFont.Weight.DemiBold), "mini": (18, QFont.Weight.DemiBold),
        "label": (11, QFont.Weight.Bold), "key": (11, QFont.Weight.Normal)}
WINDOWS_FONTS = ("Segoe UI Variable", "Segoe UI")
FUSION = "fusion"
LABEL_SPACING = 8
BUTTON_HEIGHT = 36
PRIMARY_HEIGHT = 40
SMALL_HEIGHT = 30
CHECK_SIZE = 16
TOKEN = re.compile(r"@([a-z_0-9]+)")
ICON_CACHE = Path(tempfile.gettempdir()) / "contexthelper-ui"
current = dict(LIGHT)
state = {"dark": False, "family": "", "applied": False, "style": ""}

QSS = """
QMainWindow, QDialog, QWizard, QWizardPage, QStackedWidget#screens { background: @background; }
QWidget#screen, QWidget#page { background: @background; }
QToolTip { background: @tooltip; color: @on_tooltip; border: none; border-radius: 6px; padding: 6px 8px; }
QLabel { color: @text; background: transparent; }
QLabel[tone="muted"] { color: @muted; }
QLabel[tone="accent"] { color: @accent_text; }
QLabel[tone="danger"] { color: @danger_text; }
QLabel[tone="amber"] { color: @amber_text; }
QLabel[tone="success"] { color: @success; }
QFrame[chip="neutral"] { background: @surface_2; border-radius: 11px; }
QLabel[chip="neutral"] { background: @surface_2; color: @muted; border-radius: 10px; padding: 2px 9px; }
QLabel[chip="accent"] { background: @accent_tint; color: @accent_text; border-radius: 10px; padding: 2px 9px; }
QLabel[chip="amber"] { background: @amber_tint; color: @amber_text; border-radius: 10px; padding: 2px 9px; }
QLabel[chip="danger"] { background: @danger_tint; color: @danger_text; border-radius: 10px; padding: 2px 9px; }
QLabel[chip="key"] { background: transparent; color: @muted; border: 1px solid @border_strong; border-radius: 5px;
                     padding: 0px 5px; }
QLabel[chip="key"][tone="accent"] { color: @accent_text; border-color: @accent; }
QLabel[chip="ru"] { background: @accent; color: @on_accent; border-radius: 8px; padding: 1px 7px; }
QFrame[card="true"] { background: @surface; border: 1px solid @border; border-radius: 12px; }
QFrame[bubble="them"] { background: @surface_2; border: none; border-radius: 14px; }
QFrame[bubble="me"] { background: @accent_tint; border: none; border-radius: 14px; }
QFrame[bubble="typed"] { background: transparent; border: 1px dashed @border_strong; border-radius: 14px; }
QFrame[bar="top"] { background: @surface; border: none; border-bottom: 1px solid @border; }
QFrame[bar="bottom"] { background: @surface; border: none; border-top: 1px solid @border; }
QFrame[banner="danger"] { background: @danger_tint; border: 1px solid @danger; border-radius: 10px; }
QFrame[banner="warning"] { background: @amber_tint; border: 1px solid @amber; border-radius: 10px; }
QFrame[banner="info"] { background: @accent_tint; border: none; border-radius: 10px; }
QFrame[banner="update"] { background: @accent_tint; border: 1px solid @accent; border-radius: 10px; }
QFrame[banner="success"] { background: @success_tint; border: none; border-radius: 10px; }
QFrame#hero { background: @surface; border: 1px solid @border; border-radius: 12px; }
QFrame#hero[state="attention"] { border: 2px solid @amber; }
QFrame#hero[state="asked"] { border: 2px solid @danger; }
QFrame#hero[state="asked"][pulse="true"] { background: @pulse; }
QFrame#composer { background: @surface; border: 1px solid @border; border-radius: 12px; }
QFrame#composer[focused="true"] { border: 2px solid @accent; }
QFrame#segmented { background: @surface_2; border: 1px solid @border; border-radius: 10px; }
QFrame#divider { background: @border; border: none; }
QFrame#thumbnail { background: @surface_2; border: 1px solid @border; border-radius: 8px; }
QFrame#agendaCurrent { background: @surface_2; border: 1px solid @border; border-radius: 10px; }
QFrame#agendaRow { background: transparent; border: none; border-radius: 8px; }
QFrame#agendaRow:hover { background: @surface_2; }

QPushButton { background: @surface; color: @text; border: 1px solid @border_strong; border-radius: 8px;
              padding: 0px 16px; }
QPushButton:hover { background: @surface_2; }
QPushButton:pressed { background: @border; }
QPushButton:focus { border: 2px solid @accent; padding: 0px 15px; }
QPushButton:disabled { color: @muted; background: @surface_2; border-color: @border; }
QPushButton[variant="primary"] { background: @accent; color: @on_accent; border: 2px solid @accent; }
QPushButton[variant="primary"]:hover { background: @accent_hover; border-color: @accent_hover; }
QPushButton[variant="primary"]:focus { border-color: @text; padding: 0px 16px; }
QPushButton[variant="primary"]:disabled { background: @border; color: @muted; border-color: @border; }
QPushButton[variant="tonal"] { background: @accent_tint; color: @accent_text; border: 2px solid @accent_tint; }
QPushButton[variant="tonal"]:hover { border-color: @accent; }
QPushButton[variant="tonal"]:focus { border-color: @accent; padding: 0px 16px; }
QPushButton[variant="tonal"]:disabled { background: @surface_2; color: @muted; border-color: @surface_2; }
QPushButton[variant="danger"] { background: @danger; color: @on_danger; border: 2px solid @danger; }
QPushButton[variant="danger"]:hover { background: @danger_hover; border-color: @danger_hover; }
QPushButton[variant="danger"]:focus { border-color: @text; padding: 0px 16px; }
QPushButton[variant="ghost"] { background: transparent; border: 2px solid transparent; color: @text; }
QPushButton[variant="ghost"]:hover { background: @surface_2; }
QPushButton[variant="ghost"]:pressed { background: @border; }
QPushButton[variant="ghost"]:focus { border-color: @accent; padding: 0px 16px; }
QPushButton[variant="ghost"]:disabled { background: transparent; color: @muted; }
QPushButton[variant="ghost"][tone="muted"] { color: @muted; }
QPushButton[variant="icon"] { background: transparent; border: 2px solid transparent; padding: 0px; }
QPushButton[variant="icon"]:hover { background: @surface_2; }
QPushButton[variant="icon"]:pressed { background: @border; }
QPushButton[variant="icon"]:focus { border-color: @accent; padding: 0px; }
QPushButton[variant="icon"]:disabled { background: transparent; }
QPushButton[variant="icon"]:checked { background: @accent_tint; }
QPushButton[variant="pill"] { background: @surface_2; color: @muted; border: 1px solid @border; border-radius: 15px;
                              padding: 0px 12px; }
QPushButton[variant="pill"]:hover { border-color: @border_strong; color: @text; }
QPushButton[variant="pill"]:checked { background: @accent_tint; color: @accent_text; border-color: @accent; }
QPushButton[variant="pill"]:focus { border: 2px solid @accent; padding: 0px 11px; }
QPushButton[variant="pill"]:disabled { color: @muted; background: @surface_2; border-color: @border; }
QPushButton[variant="segment"] { background: transparent; color: @muted; border: 1px solid transparent;
                                 border-radius: 7px; padding: 0px 14px; }
QPushButton[variant="segment"]:hover { color: @text; }
QPushButton[variant="segment"]:checked { background: @surface; color: @text; border-color: @border; }
QPushButton[variant="segment"]:focus { border: 2px solid @accent; padding: 0px 13px; }
QPushButton[variant="segment"]:disabled { color: @muted; }
QPushButton[variant="link"] { background: transparent; border: none; color: @accent_text; padding: 0px 4px;
                              text-decoration: none; }
QPushButton[variant="link"]:hover { text-decoration: underline; }
QPushButton[variant="link"]:focus { border: 2px solid @accent; padding: 0px 2px; }
QPushButton::menu-indicator { image: none; width: 0px; }

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox { background: @surface; color: @text; border: 1px solid @border_strong;
    border-radius: 8px; selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit, QComboBox { padding: 0px 11px; }
QLineEdit:hover, QComboBox:hover { border-color: @muted; }
QLineEdit:focus, QComboBox:focus { border: 2px solid @accent; padding: 0px 10px; }
QLineEdit:disabled, QComboBox:disabled { color: @muted; background: @surface_2; border-color: @border; }
QLineEdit[bare="true"], QPlainTextEdit[bare="true"] { background: transparent; border: none; padding: 0px; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url("@chevron"); width: 16px; height: 16px; }
QComboBox QAbstractItemView { background: @surface; color: @text; border: 1px solid @border; border-radius: 8px;
    padding: 4px; outline: none; selection-background-color: @accent_tint; selection-color: @text; }
QCheckBox { color: @text; spacing: 8px; }
QCheckBox[tone="muted"] { color: @muted; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @border_strong; border-radius: 4px;
                       background: @surface; }
QCheckBox::indicator:hover { border-color: @accent; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; image: url("@check"); }
QCheckBox:focus { outline: none; }
QRadioButton { color: @text; spacing: 8px; }
QRadioButton::indicator { width: 16px; height: 16px; border: 1px solid @border_strong; border-radius: 9px;
                          background: @surface; }
QRadioButton::indicator:checked { width: 8px; height: 8px; border: 5px solid @accent; background: @on_accent; }
QRadioButton::indicator:disabled { background: @surface_2; border-color: @border; }
QRadioButton:disabled { color: @muted; }

QMenu { background: @surface; color: @text; border: 1px solid @border; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 14px 7px 10px; border-radius: 6px; }
QMenu::item:selected { background: @surface_2; }
QMenu::item:disabled { color: @muted; }
QMenu::separator { height: 1px; background: @border; margin: 5px 6px; }
QMenu::icon { padding-left: 6px; }
QMenu::indicator { width: 14px; height: 14px; padding-left: 6px; }

QTreeView, QListView { background: @surface; color: @text; border: none; outline: none; }
QTextBrowser { background: transparent; color: @text; border: none; selection-background-color: @accent;
               selection-color: @on_accent; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget#scroll-body { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @border_strong; border-radius: 3px; min-height: 32px; }
QScrollBar::handle:vertical:hover { background: @muted; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: @border_strong; border-radius: 3px; min-width: 32px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMessageBox { background: @background; }
"""


def system_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def is_dark() -> bool:
    return state["dark"]


def hex_color(name: str) -> str:
    return current[name]


def color(name: str, alpha: int | None = None) -> QColor:
    value = QColor(current[name])
    if alpha is not None:
        value.setAlpha(alpha)
    return value


def family() -> str:
    if not state["family"]:
        state["family"] = pick_family()
    return state["family"]


def pick_family() -> str:
    if sys.platform == "win32":
        installed = set(QFontDatabase.families())
        for name in WINDOWS_FONTS:
            if name in installed:
                return name
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()


def font(kind: str = "body") -> QFont:
    size, weight = TYPE[kind]
    value = QFont(family())
    value.setPixelSize(size)
    value.setWeight(weight)
    if kind == "label":
        value.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
    return value


def set_font(widget: QWidget, kind: str) -> QWidget:
    widget.setFont(font(kind))
    return widget


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def palette(tokens: dict) -> QPalette:
    value = QPalette()
    roles = {QPalette.ColorRole.Window: "background", QPalette.ColorRole.WindowText: "text",
             QPalette.ColorRole.Base: "surface", QPalette.ColorRole.AlternateBase: "surface_2",
             QPalette.ColorRole.Text: "text", QPalette.ColorRole.Button: "surface",
             QPalette.ColorRole.ButtonText: "text", QPalette.ColorRole.Highlight: "accent",
             QPalette.ColorRole.HighlightedText: "on_accent", QPalette.ColorRole.PlaceholderText: "muted",
             QPalette.ColorRole.ToolTipBase: "tooltip", QPalette.ColorRole.ToolTipText: "on_tooltip",
             QPalette.ColorRole.Link: "accent_text", QPalette.ColorRole.LinkVisited: "accent_text",
             QPalette.ColorRole.Mid: "border", QPalette.ColorRole.Dark: "border_strong",
             QPalette.ColorRole.Light: "surface", QPalette.ColorRole.Midlight: "surface_2",
             QPalette.ColorRole.Shadow: "border_strong", QPalette.ColorRole.BrightText: "on_accent",
             QPalette.ColorRole.Accent: "accent"}
    for role, name in roles.items():
        value.setColor(role, QColor(tokens[name]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        value.setColor(QPalette.ColorGroup.Disabled, role, QColor(tokens["muted"]))
    return value


def icon(name: str, tone: str = "text"):
    return icons.icon(name, lambda: color(tone), lambda: color("border_strong"))


def asset(name: str, tint: str, size: int) -> str:
    path = ICON_CACHE / f"{name}-{tint.lstrip('#').lower()}-{size}.png"
    if QImage(str(path)).isNull():
        ICON_CACHE.mkdir(parents=True, exist_ok=True)
        part = path.with_name(f"{path.stem}-{uuid.uuid4().hex}.part")
        try:
            icons.save_png(name, QColor(tint), size, part)
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
    return path.as_posix()


def stylesheet(tokens: dict) -> str:
    values = {**tokens, "chevron": asset("chevron-down", tokens["muted"], CHECK_SIZE * 2),
              "check": asset("check", tokens["on_accent"], CHECK_SIZE * 2)}
    return TOKEN.sub(lambda match: values[match.group(1)], QSS)


def ensure() -> None:
    if not state["applied"]:
        apply()


def apply(app: QApplication | None = None, dark: bool | None = None) -> None:
    app = app or QApplication.instance()
    state["applied"] = True
    state["dark"] = system_dark() if dark is None else dark
    current.clear()
    current.update(DARK if state["dark"] else LIGHT)
    if state["style"] != FUSION:
        app.setStyle(QStyleFactory.create(FUSION))
        state["style"] = app.style().name().lower()
    app.setFont(font("body"))
    app.setPalette(palette(current))
    try:
        sheet = stylesheet(current)
    except OSError:
        sheet = TOKEN.sub(lambda match: current.get(match.group(1), ""), QSS)
    app.setStyleSheet(sheet)
    for widget in app.allWidgets():
        widget.update()
