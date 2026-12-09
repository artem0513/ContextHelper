from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from contexthelper.agenda import ANSWERED, CURRENT, DONE, OPEN, PARTIAL, SKIPPED
from contexthelper.ui import theme
from contexthelper.ui.widgets import (ElidedLabel, LinesLabel, button, card, chip, divider, icon_button, label, row,
                                      set_tone)

ICON = 16
SMALL_ICON = 10
DRAWN = 16.0
ASK_LINES = 2
LIST_ROWS = 4.5
HEADER_HEIGHT = 24
BLOCK_RADIUS = 8
BLOCK_BAR = 3
ASK = "ASK"
FOLLOW_UP = "FOLLOW-UP"
EMPTY = "All your questions are done."
STATES = {"waiting": "Waiting for their answer", "checking": "Checking their answer…", PARTIAL: "Partly answered",
          "ready": "Ask it when it fits"}
STATUS_NAMES = {OPEN: "Open", CURRENT: "Now", PARTIAL: "Partly answered", ANSWERED: "Answered", SKIPPED: "Skipped"}


def done_count(items: list[dict]) -> int:
    return sum(1 for item in items if item["status"] in DONE)


def line_to_ask(item: dict) -> str:
    if item["status"] == PARTIAL and item.get("follow_up"):
        return item["follow_up"]
    return item.get("ask") or item["text"]


def paint_status(painter: QPainter, status: str) -> None:
    box = QRectF(1.5, 1.5, DRAWN - 3, DRAWN - 3)
    round_pen = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    if status in (CURRENT, ANSWERED):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color("accent" if status == CURRENT else "success"))
        painter.drawEllipse(box)
        mark = theme.color("on_accent")
        if status == CURRENT:
            painter.setBrush(mark)
            painter.drawPolygon(QPolygonF([QPointF(6.4, 5), QPointF(11.4, 8), QPointF(6.4, 11)]))
        else:
            painter.setPen(QPen(mark, 1.8, *round_pen))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF([QPointF(5, 8.2), QPointF(7.2, 10.4), QPointF(11, 6)]))
        return
    tone = {PARTIAL: "amber", SKIPPED: "muted"}.get(status, "border_strong")
    painter.setPen(QPen(theme.color(tone), 1.5))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(box)
    if status == PARTIAL:
        half = QPainterPath()
        half.moveTo(box.center())
        half.arcTo(box, 90, 180)
        half.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color("amber"))
        painter.drawPath(half)
    elif status == SKIPPED:
        painter.setPen(QPen(theme.color("muted"), 1.5, *round_pen))
        painter.drawPolyline(QPolygonF([QPointF(5.5, 5.5), QPointF(8.2, 8), QPointF(5.5, 10.5)]))
        painter.drawLine(QPointF(10.5, 5.5), QPointF(10.5, 10.5))


class StatusIcon(QWidget):
    def __init__(self, status: str = OPEN, size: int = ICON):
        super().__init__()
        self.status = ""
        self.setFixedSize(size, size)
        self.set_status(status)

    def set_status(self, status: str) -> None:
        self.status = status
        self.setToolTip(STATUS_NAMES.get(status, status))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / DRAWN, self.height() / DRAWN)
        paint_status(painter, self.status)
        painter.end()


class Strip(QWidget):
    def __init__(self):
        super().__init__()
        self.statuses: list[str] = []
        self.setFixedHeight(SMALL_ICON)

    def set_statuses(self, statuses: list[str]) -> None:
        self.statuses = statuses
        self.setFixedWidth(max(0, len(statuses) * (SMALL_ICON + 4) - 4))
        self.setToolTip(", ".join(f"{number} {STATUS_NAMES.get(status, status).lower()}"
                                  for number, status in enumerate(statuses, 1)))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = SMALL_ICON / DRAWN
        for number, status in enumerate(self.statuses):
            painter.save()
            painter.translate(number * (SMALL_ICON + 4), 0)
            painter.scale(scale, scale)
            paint_status(painter, status)
            painter.restore()
        painter.end()


class FollowUp(QWidget):
    def __init__(self):
        super().__init__()
        self.pill = chip("Follow-up", "amber", "label")
        self.pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text = ElidedLabel("", "caption")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 10, 4)
        layout.setSpacing(8)
        layout.addWidget(self.pill)
        layout.addWidget(self.text, 1)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, BLOCK_RADIUS, BLOCK_RADIUS)
        painter.setClipPath(shape)
        painter.fillRect(rect, theme.color("amber_tint"))
        painter.fillRect(QRectF(0, 0, BLOCK_BAR, rect.height()), theme.color("amber"))
        painter.end()


class AgendaRow(QFrame):
    clicked = Signal(int)
    reopened = Signal(int)

    def __init__(self, item: dict):
        super().__init__()
        self.setObjectName("agendaRow")
        self.item_id = item["id"]
        self.status = item["status"]
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Make this the question to ask now")
        self.icon = StatusIcon(item["status"])
        self.text = ElidedLabel(item["text"], "body", "muted" if item["status"] in DONE else None)
        answer = item.get("answer", "") if item["status"] == ANSWERED else ""
        self.answer = ElidedLabel(answer, "caption", "muted")
        self.answer.setVisible(bool(answer))
        self.follow_up = FollowUp()
        self.follow_up.text.set_text(item.get("follow_up", ""))
        self.follow_up.setVisible(item["status"] == PARTIAL and bool(item.get("follow_up")))
        self.reopen = icon_button("rotate-ccw", "Reopen this question", theme.SMALL_HEIGHT - 6, "muted")
        self.reopen.setVisible(item["status"] in (*DONE, PARTIAL))
        self.reopen.clicked.connect(lambda checked=False: self.reopened.emit(self.item_id))
        top = QWidget()
        top.setFixedHeight(theme.SMALL_HEIGHT)
        top.setLayout(row(self.icon, self.text, self.answer, self.reopen, spacing=10))
        top.layout().setStretch(1, 3 if answer else 1)
        top.layout().setStretch(2, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(0)
        layout.addWidget(top)
        layout.addWidget(self.follow_up)
        follow = self.follow_up.sizeHint().height() + 4 if not self.follow_up.isHidden() else 0
        self.setFixedHeight(theme.SMALL_HEIGHT + follow)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.item_id)
        super().mouseReleaseEvent(event)


class AgendaPanel(QWidget):
    asked = Signal()
    skipped = Signal()
    answered = Signal(int)
    reopened = Signal(int)
    selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.items: list[dict] = []
        self.current: int | None = None
        self.collapsed = False
        self.enabled = True
        self.rows: list[AgendaRow] = []
        self.icon = StatusIcon(CURRENT)
        self.caption = label(ASK, "label", "accent")
        self.state = label("", "caption", "muted")
        self.strip = Strip()
        self.progress = label("", "caption", "muted")
        self.toggle = icon_button("chevron-down", "Hide the other questions", HEADER_HEIGHT, "muted")
        self.toggle.clicked.connect(lambda checked=False: self.set_collapsed(not self.collapsed))
        self.line = LinesLabel("subtitle", ASK_LINES)
        self.question = ElidedLabel("", "caption", "muted")
        self.asked_button = button("Asked", "tonal", "message-circle-question", "I asked it: listen for their answer",
                                   height=theme.SMALL_HEIGHT)
        self.answered_button = button("Mark answered", "secondary", "check", "Their answer is enough; go to the next "
                                      "question", height=theme.SMALL_HEIGHT)
        self.skip_button = button("Skip", "ghost", "chevron-right", "Leave this question and go to the next one",
                                  height=theme.SMALL_HEIGHT, tone="muted")
        self.asked_button.clicked.connect(lambda checked=False: self.enabled and self.asked.emit())
        self.skip_button.clicked.connect(lambda checked=False: self.enabled and self.skipped.emit())
        self.answered_button.clicked.connect(
            lambda checked=False: self.enabled and self.current is not None and self.answered.emit(self.current))
        self.details = QWidget()
        self.details.setLayout(row(self.question, self.asked_button, self.answered_button, self.skip_button,
                                   spacing=6))
        self.details.layout().setStretch(0, 1)
        self.empty = label(EMPTY, "body", "muted")
        self.divider = divider()
        self.body = QWidget()
        self.body.setObjectName("scroll-body")
        self.list = QVBoxLayout(self.body)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.list.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        frame = card()
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(14, 6, 8, 8)
        inner.setSpacing(4)
        inner.addLayout(row(self.icon, self.caption, self.state, self.empty, None, self.strip, 6, self.progress,
                            self.toggle, spacing=8))
        inner.addWidget(self.line)
        inner.addWidget(self.details)
        inner.addWidget(self.divider)
        inner.addWidget(self.scroll)
        self.line.setContentsMargins(0, 0, 6, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.hide()

    def current_item(self) -> dict | None:
        return next((item for item in self.items if item["id"] == self.current), None)

    def set_state(self, state: dict) -> None:
        self.items = list(state.get("items") or [])
        self.current = state.get("current")
        self.setVisible(bool(self.items))
        self.progress.setText(f"{done_count(self.items)} of {len(self.items)} done")
        self.strip.set_statuses([item["status"] for item in self.items])
        self.show_current(self.current_item(), bool(state.get("checking")))
        self.fill([item for item in self.items if item["id"] != self.current])

    def show_current(self, item: dict | None, checking: bool) -> None:
        for widget in (self.icon, self.caption, self.state, self.line, self.details):
            widget.setVisible(item is not None)
        self.empty.setVisible(item is None)
        if item is None:
            return
        partial = item["status"] == PARTIAL
        follow_up = partial and bool(item.get("follow_up"))
        self.icon.set_status(PARTIAL if partial else CURRENT)
        self.caption.setText(FOLLOW_UP if follow_up else ASK)
        set_tone(self.caption, "amber" if follow_up else "accent")
        self.line.set_text(line_to_ask(item), tone="text")
        state = "checking" if checking else "waiting" if item["asked"] else PARTIAL if partial else "ready"
        self.state.setText(STATES[state])
        number = self.items.index(item) + 1
        if follow_up and item.get("answer"):
            detail = f"{number}. So far: {item['answer']}"
        elif (item.get("ask") or item["text"]) != item["text"] or follow_up:
            detail = f"{number}. {item['text']}"
        else:
            detail = f"Question {number} of {len(self.items)}"
        self.question.set_text(detail)
        self.asked_button.setEnabled(self.enabled and not item["asked"])

    def fill(self, items: list[dict]) -> None:
        for old in self.rows:
            self.list.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.rows = []
        for item in items:
            line = AgendaRow(item)
            line.clicked.connect(lambda item_id: self.enabled and self.selected.emit(item_id))
            line.reopened.connect(lambda item_id: self.enabled and self.reopened.emit(item_id))
            self.list.insertWidget(self.list.count() - 1, line)
            self.rows.append(line)
        height = sum(line.height() for line in self.rows) + 2
        self.scroll.setMaximumHeight(min(height, round(theme.SMALL_HEIGHT * LIST_ROWS)))
        self.scroll.setMinimumHeight(1)
        self.show_list()

    def show_list(self) -> None:
        shown = bool(self.rows) and not self.collapsed
        self.scroll.setVisible(shown)
        self.divider.setVisible(shown)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.toggle.setIcon(theme.icon("chevron-right" if collapsed else "chevron-down", "muted"))
        self.toggle.setToolTip("Show all questions" if collapsed else "Hide the other questions")
        self.show_list()

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        for widget in (self.answered_button, self.skip_button):
            widget.setEnabled(on)
        current = self.current_item()
        self.asked_button.setEnabled(on and current is not None and not current["asked"])

    def line_text(self) -> str:
        current = self.current_item()
        return line_to_ask(current) if current else ""
