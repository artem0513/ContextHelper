from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (QFontMetricsF, QIcon, QLinearGradient, QPainter, QPainterPath, QTextBlockFormat,
                           QTextCharFormat, QTextCursor, QTextLayout, QTextOption)
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from contexthelper.prompts import TRANSLATION_LANGUAGES
from contexthelper.ui import theme

ICON_SIZE = QSize(16, 16)
BIG_ICON = QSize(20, 20)
DOT_SIZE = 10
STRIPE_HEIGHT = 3
STRIPE_MS = 1400
SHIMMER_MS = 1300
BLOCK_RADIUS = 8
BLOCK_BAR = 3
BLOCK_PADDING = (14, 8, 12, 9)
PENDING = "Translating…"
MARKDOWN_LINE_HEIGHT = 140
HEADING_TOP = 16
HEADING_BOTTOM = 6
ITEM_BOTTOM = 4
LANGUAGE_CODES = {"ru": "RU", "uk": "UA"}
DEFAULT_LANGUAGE = "ru"


def label(text: str = "", kind: str = "body", tone: str | None = None, wrap: bool = False,
          selectable: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    theme.set_font(widget, kind)
    if tone:
        widget.setProperty("tone", tone)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def chip(text: str = "", tone: str = "neutral", kind: str = "caption") -> QLabel:
    widget = label(text, kind)
    widget.setProperty("chip", tone)
    return widget


def set_tone(widget: QWidget, tone: str | None) -> None:
    theme.set_property(widget, "tone", tone)


def set_chip(widget: QLabel, tone: str) -> None:
    theme.set_property(widget, "chip", tone)


def button(text: str = "", variant: str = "secondary", icon: str | None = None, tooltip: str = "",
           height: int | None = None, tone: str | None = None) -> QPushButton:
    widget = QPushButton(text)
    widget.setProperty("variant", variant)
    widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFixedHeight(height or (theme.PRIMARY_HEIGHT if variant == "primary" else theme.BUTTON_HEIGHT))
    theme.set_font(widget, "strong" if variant in ("primary", "danger", "tonal") else "body")
    if icon:
        icon_tone = tone or {"primary": "on_accent", "danger": "on_danger", "tonal": "accent_text",
                             "link": "accent_text"}.get(variant, "text")
        widget.setIcon(theme.icon(icon, icon_tone))
        widget.setIconSize(ICON_SIZE)
    if tooltip:
        widget.setToolTip(tooltip)
    if tone:
        widget.setProperty("tone", tone)
    return widget


def icon_button(icon: str, tooltip: str, size: int = theme.BUTTON_HEIGHT, tone: str = "text",
                checkable: bool = False) -> QPushButton:
    widget = QPushButton()
    widget.setProperty("variant", "icon")
    widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFixedSize(size, size)
    widget.setIcon(theme.icon(icon, tone))
    widget.setIconSize(ICON_SIZE if size <= theme.SMALL_HEIGHT else BIG_ICON)
    widget.setToolTip(tooltip)
    widget.setAccessibleName(tooltip.split("\n")[0])
    widget.setCheckable(checkable)
    return widget


def card(name: str = "") -> QFrame:
    frame = QFrame()
    if name:
        frame.setObjectName(name)
    else:
        frame.setProperty("card", True)
    return frame


def row(*items, spacing: int = 8, margins: tuple = (0, 0, 0, 0)) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(*items, spacing: int = 8, margins: tuple = (0, 0, 0, 0)) -> QVBoxLayout:
    layout = QVBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str, str | None]], height: int = theme.BUTTON_HEIGHT):
        super().__init__()
        self.setObjectName("segmented")
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        for value, text, icon in options:
            item = button(text, "segment", icon, height=height - 8, tone="muted" if icon else None)
            item.setCheckable(True)
            item.toggled.connect(lambda on, v=value: on and self.changed.emit(v))
            self.group.addButton(item)
            self.buttons[value] = item
            layout.addWidget(item)
        self.setFixedHeight(height)
        self.set_value(options[0][0])

    def value(self) -> str:
        return next(value for value, item in self.buttons.items() if item.isChecked())

    def set_value(self, value: str) -> None:
        if value in self.buttons:
            self.buttons[value].setChecked(True)

    def set_text(self, value: str, text: str) -> None:
        self.buttons[value].setText(text)


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", kind: str = "body", tone: str | None = None,
                 mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight):
        super().__init__()
        self.full_text = ""
        self.mode = mode
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(24)
        theme.set_font(self, kind)
        if tone:
            self.setProperty("tone", tone)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self.full_text = " ".join(text.split())
        self.elide()

    def elide(self) -> None:
        width = self.contentsRect().width()
        shown = self.fontMetrics().elidedText(self.full_text, self.mode, width) if width > 0 else self.full_text
        super().setText(shown)
        self.setToolTip(self.full_text if shown != self.full_text else "")

    def sizeHint(self) -> QSize:
        margins = self.contentsMargins()
        return QSize(self.fontMetrics().horizontalAdvance(self.full_text) + margins.left() + margins.right() + 2,
                     super().sizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.elide()


def render_markdown(browser, text: str) -> None:
    browser.setMarkdown(text)
    cursor = QTextCursor(browser.document())
    block = browser.document().begin()
    while block.isValid():
        layout = QTextBlockFormat()
        level = block.blockFormat().headingLevel()
        layout.setLineHeight(MARKDOWN_LINE_HEIGHT, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        layout.setTopMargin(HEADING_TOP if level else 0)
        layout.setBottomMargin(HEADING_BOTTOM if level else ITEM_BOTTOM)
        cursor.setPosition(block.position())
        cursor.mergeBlockFormat(layout)
        if level:
            cursor.setPosition(block.position() + max(0, block.length() - 1), QTextCursor.MoveMode.KeepAnchor)
            heading = QTextCharFormat()
            heading.setFont(theme.font("subtitle" if level <= 1 else "strong"))
            cursor.mergeCharFormat(heading)
        block = block.next()


def wrapped_lines(text: str, font, width: float, limit: int) -> list[str]:
    text = " ".join(text.split())
    if not text or width <= 0:
        return [text] if text else []
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    units = text.encode("utf-16-le")
    spans = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()

    def piece(start: int, end: int | None = None) -> str:
        return units[start * 2:None if end is None else end * 2].decode("utf-16-le", errors="ignore").strip()

    lines = [piece(start, start + length) for start, length in spans]
    if len(lines) > limit:
        rest = piece(spans[limit - 1][0])
        lines = lines[:limit - 1] + [QFontMetricsF(font).elidedText(rest, Qt.TextElideMode.ElideRight, width)]
    return lines


class LinesLabel(QWidget):
    def __init__(self, kind: str, limit: int, tone: str = "text"):
        super().__init__()
        self.text = ""
        self.limit = limit
        self.tone = tone
        self.setFont(theme.font(kind))
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_text(self, text: str, kind: str | None = None, tone: str | None = None) -> None:
        self.text = text
        if kind:
            self.setFont(theme.font(kind))
        if tone:
            self.tone = tone
        self.updateGeometry()
        self.update()

    def lines(self, width: float) -> list[str]:
        return wrapped_lines(self.text, self.font(), width, self.limit)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        count = max(1, len(self.lines(width)))
        return round(QFontMetricsF(self.font()).lineSpacing() * count) + 2

    def sizeHint(self) -> QSize:
        width = self.width() if self.width() > 50 else 400
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(50, self.heightForWidth(max(self.width(), 50)))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self.font())
        painter.setPen(theme.color(self.tone))
        metrics = QFontMetricsF(self.font())
        y = metrics.ascent()
        for line in self.lines(self.width()):
            painter.drawText(QPointF(0, y), line)
            y += metrics.lineSpacing()
        painter.end()


class Dot(QWidget):
    def __init__(self, tone: str = "muted", size: int = DOT_SIZE):
        super().__init__()
        self.tone = tone
        self.setFixedSize(size, size)

    def set_tone(self, tone: str) -> None:
        self.tone = tone
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color(self.tone))
        painter.drawEllipse(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        painter.end()


class Stripe(QWidget):
    def __init__(self):
        super().__init__()
        self.phase = 0.0
        self.setFixedHeight(STRIPE_HEIGHT)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(STRIPE_MS)
        self.animation.setLoopCount(-1)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.animation.valueChanged.connect(self.step)
        self.hide()

    def step(self, value) -> None:
        self.phase = float(value)
        self.update()

    def set_running(self, on: bool) -> None:
        self.setVisible(on)
        if on and self.animation.state() != QVariantAnimation.State.Running:
            self.animation.start()
        elif not on:
            self.animation.stop()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        radius = rect.height() / 2
        painter.setBrush(theme.color("accent_tint"))
        painter.drawRoundedRect(rect, radius, radius)
        width = rect.width() * 0.3
        left = -width + self.phase * (rect.width() + width)
        painter.setBrush(theme.color("accent"))
        painter.drawRoundedRect(QRectF(left, 0, width, rect.height()).intersected(rect), radius, radius)
        painter.end()


class TranslationBlock(QWidget):
    def __init__(self, kind: str = "body", language: str = DEFAULT_LANGUAGE):
        super().__init__()
        self.pending = False
        self.phase = 0.0
        self.language = ""
        self.pill = chip("", "ru", "label")
        self.pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text = label("", kind, wrap=True, selectable=True)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*BLOCK_PADDING)
        layout.setSpacing(10)
        layout.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.text, 1)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(SHIMMER_MS)
        self.animation.setLoopCount(-1)
        self.animation.valueChanged.connect(self.step)
        self.set_language(language)

    def step(self, value) -> None:
        self.phase = float(value)
        self.update()

    def set_language(self, language: str) -> None:
        self.language = language
        self.pill.setText(LANGUAGE_CODES.get(language, language.upper()))
        self.setAccessibleName(f"{TRANSLATION_LANGUAGES.get(language, language)} translation")

    def set_text(self, text: str) -> None:
        self.pending = False
        self.animation.stop()
        self.text.setText(text)
        set_tone(self.text, None)

    def set_pending(self) -> None:
        self.pending = True
        self.text.setText(PENDING)
        set_tone(self.text, "muted")
        if self.animation.state() != QVariantAnimation.State.Running:
            self.animation.start()

    def hideEvent(self, event) -> None:
        self.animation.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.pending:
            self.animation.start()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, BLOCK_RADIUS, BLOCK_RADIUS)
        painter.setClipPath(shape)
        painter.fillRect(rect, theme.color("accent_tint"))
        if self.pending:
            width = rect.width() * 0.45
            center = -width + self.phase * (rect.width() + 2 * width)
            gradient = QLinearGradient(center - width, 0, center + width, 0)
            gradient.setColorAt(0, theme.color("shimmer", 0))
            gradient.setColorAt(0.5, theme.color("shimmer", 150))
            gradient.setColorAt(1, theme.color("shimmer", 0))
            painter.fillRect(rect, gradient)
        painter.fillRect(QRectF(0, 0, BLOCK_BAR, rect.height()), theme.color("accent"))
        painter.end()


class Banner(QFrame):
    action = Signal()
    link_clicked = Signal()
    closed = Signal()

    def __init__(self, closable: bool = True):
        super().__init__()
        self.tone = "info"
        self.icon = IconLabel("info")
        self.text = label("", "body", wrap=True)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.button = button("", "ghost", height=theme.SMALL_HEIGHT)
        self.button.clicked.connect(lambda checked=False: self.action.emit())
        self.link = button("", "link", height=theme.SMALL_HEIGHT)
        self.link.clicked.connect(lambda checked=False: self.link_clicked.emit())
        self.link.hide()
        self.close_button = icon_button("x", "Dismiss", theme.SMALL_HEIGHT, "muted")
        self.close_button.clicked.connect(self.dismiss)
        self.close_button.setVisible(closable)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 8, 8)
        layout.setSpacing(10)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.link, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def show_message(self, tone: str, text: str, action: str = "", icon: str | None = None,
                     action_icon: str | None = None, link: str = "") -> None:
        """action_icon makes the action a filled primary button with that icon, for an action not to be missed;
        link adds a small link before it."""
        self.link.setText(link)
        self.link.setVisible(bool(link))
        self.tone = tone
        theme.set_property(self, "banner", tone)
        name = icon or {"danger": "circle-alert", "warning": "triangle-alert", "success": "check",
                        "update": "sparkles"}.get(tone, "info")
        self.icon.set_icon(name, {"danger": "danger_text", "warning": "amber_text", "success": "success"}.get(
            tone, "accent_text"))
        self.text.setText(text)
        theme.set_font(self.text, "strong" if action_icon else "body")
        theme.set_property(self.button, "variant", "primary" if action_icon else "ghost")
        theme.set_font(self.button, "strong" if action_icon else "body")
        self.button.setIcon(theme.icon(action_icon, "on_accent") if action_icon else QIcon())
        self.button.setText(action)
        self.button.setVisible(bool(action))
        self.show()

    def dismiss(self) -> None:
        self.hide()
        self.closed.emit()


class ComboBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(theme.BUTTON_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def bar(edge: str) -> QFrame:
    frame = QFrame()
    frame.setProperty("bar", edge)
    return frame


class IconLabel(QWidget):
    def __init__(self, name: str | QIcon, tone: str = "text", size: QSize = ICON_SIZE):
        super().__init__()
        self.name = name
        self.tone = tone
        self.setFixedSize(size)

    def set_icon(self, name: str, tone: str | None = None) -> None:
        self.name = name
        self.tone = tone or self.tone
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        shown = self.name if isinstance(self.name, QIcon) else theme.icon(self.name, self.tone)
        shown.paint(painter, self.rect())
        painter.end()
