from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from contexthelper.triggers import ASKED, ATTENTION
from contexthelper.ui import theme
from contexthelper.ui.hint_history import HintNavigation
from contexthelper.ui.widgets import Dot, LinesLabel, chip, icon_button, label, row

MINI_SIZE = QSize(440, 130)
RADIUS = 14
OPACITY = 244
DRAG_PIXELS = 4
LINE_LIMIT = 3
BORDERS = {ASKED: ("danger", 2), ATTENTION: ("amber", 2)}
SAY = "SAY"


class MiniPrompter(QWidget):
    open_main = Signal()
    moved = Signal(QPoint)
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setWindowTitle("ContextHelper mini prompter")
        self.setFixedSize(MINI_SIZE)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.state = ""
        self.press: QPoint | None = None
        self.dragged = False
        self.dot = Dot("muted", 8)
        self.say = label(SAY, "label", "accent")
        self.source = chip("", "neutral")
        self.source.hide()
        self.hint_navigation = HintNavigation(compact=True)
        self.close_button = icon_button("x", "Close the mini prompter (Esc)", 24, "muted")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.clicked.connect(lambda checked=False: self.close())
        self.line = LinesLabel("mini", LINE_LIMIT, "muted")
        self.line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 10, 10, 14)
        layout.setSpacing(6)
        layout.addLayout(row(self.dot, self.say, None, self.source, self.hint_navigation, self.close_button,
                             spacing=8))
        layout.addWidget(self.line, 1)
        self.line.setContentsMargins(0, 0, 8, 0)
        self.escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.escape.activated.connect(self.close)
        self.setToolTip("Click to open the main window; drag to move; Esc closes")

    def show_line(self, text: str, source: str, state: str, listening: bool, muted: bool, caption: str = SAY) -> None:
        self.state = state
        self.say.setText(caption)
        self.line.set_text(text, tone="muted" if muted else "text")
        self.source.setText(source)
        self.source.setVisible(bool(source))
        self.dot.set_tone("danger" if listening else "muted")
        self.update()

    def place(self, saved: QPoint | None) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        if saved is not None and any(item.availableGeometry().contains(saved) for item in QApplication.screens()):
            self.move(saved)
        else:
            self.move(screen.right() - self.width() - 24, screen.top() + 24)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tone, width = BORDERS.get(self.state, ("border", 1))
        rect = QRectF(self.rect()).adjusted(width / 2, width / 2, -width / 2, -width / 2)
        painter.setPen(QPen(theme.color(tone), width))
        painter.setBrush(theme.color("surface", OPACITY))
        painter.drawRoundedRect(rect, RADIUS, RADIUS)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            target = event.globalPosition().toPoint() - self.press
            if self.dragged or (target - self.pos()).manhattanLength() > DRAG_PIXELS:
                self.dragged = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.move(target)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.press is not None and event.button() == Qt.MouseButton.LeftButton:
            self.press = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if self.dragged:
                self.moved.emit(self.pos())
            else:
                self.open_main.emit()
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
