from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF, QPainterPath
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from contexthelper.agenda import ANSWERED, CURRENT, DONE, MISSED, OPEN, PARTIAL, SKIPPED
from contexthelper.ui import theme
from contexthelper.ui.widgets import (ElidedLabel, LinesLabel, button, card, divider, icon_button, label, row,
                                      set_tone)

ICON = 16
SMALL_ICON = 10
DRAWN = 16.0
ASK_LINES = 2
LIST_ROWS = 4.5
OPEN_ROWS = 9
HEADER_HEIGHT = 24
DETAIL_INDENT = ICON + 10
DETAIL_GAP = 2
ASK = "ASK"
FOLLOW_UP = "FOLLOW-UP"
EMPTY = "Your whole agenda is covered."
STATES = {"waiting": "Waiting for their answer", "checking": "Checking what was covered…", PARTIAL: "Partly covered",
          "ready": "Bring it up when it fits"}
STATUS_NAMES = {OPEN: "Not discussed yet", CURRENT: "Now", PARTIAL: "Partly covered", ANSWERED: "Covered",
                SKIPPED: "Skipped", MISSED: "Not discussed"}
SO_FAR = "So far: {answer}"
THEN = "Then: {questions}"
BULLET = "• {question}"
SHOW_DETAILS = "Show the questions"
HIDE_DETAILS = "Hide the questions"
RESULTS_TITLE = "Agenda"


def done_count(items: list[dict]) -> int:
    return sum(1 for item in items if item["status"] in DONE)


def line_to_ask(item: dict) -> str:
    if item["status"] == PARTIAL and item.get("left"):
        return item["left"][0]
    return item.get("ask") or item["text"]


def details(item: dict) -> tuple[str, list[str]]:
    """What an opened row shows: what was said so far, and the questions still to ask."""
    status, answer = item["status"], item.get("answer", "")
    if status == ANSWERED:
        return answer, []
    if status == SKIPPED:
        return "", []
    questions = item.get("left") or ([] if status == PARTIAL else item.get("questions") or [])
    questions = [question for question in questions if question != item["text"]]
    return (answer if status == PARTIAL else ""), questions


def paint_status(painter: QPainter, status: str) -> None:
    box = QRectF(1.5, 1.5, DRAWN - 3, DRAWN - 3)
    round_pen = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    if status in (CURRENT, ANSWERED, MISSED):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color({CURRENT: "accent", ANSWERED: "success", MISSED: "danger"}[status]))
        painter.drawEllipse(box)
        mark = theme.color("on_danger" if status == MISSED else "on_accent")
        if status == CURRENT:
            painter.setBrush(mark)
            painter.drawPolygon(QPolygonF([QPointF(6.4, 5), QPointF(11.4, 8), QPointF(6.4, 11)]))
            return
        painter.setPen(QPen(mark, 1.8, *round_pen))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if status == ANSWERED:
            painter.drawPolyline(QPolygonF([QPointF(5, 8.2), QPointF(7.2, 10.4), QPointF(11, 6)]))
        else:
            painter.drawLine(QPointF(5.6, 5.6), QPointF(10.4, 10.4))
            painter.drawLine(QPointF(10.4, 5.6), QPointF(5.6, 10.4))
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


class AgendaRow(QFrame):
    """One agenda item: its status, its text and what was said; opened, the questions still to ask."""
    clicked = Signal(int)
    reopened = Signal(int)
    toggled = Signal(int)

    def __init__(self, item: dict, expanded: bool = False, interactive: bool = True):
        super().__init__()
        self.setObjectName("agendaRow")
        self.item_id = item["id"]
        self.status = item["status"]
        self.interactive = interactive
        if interactive:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("Make this the question to ask now")
        self.icon = StatusIcon(item["status"])
        self.text = ElidedLabel(item["text"], "body", "muted" if item["status"] in (*DONE, MISSED) else None)
        answer = item.get("answer", "") if item["status"] in (ANSWERED, PARTIAL) else ""
        self.answer = ElidedLabel(answer, "caption", "muted")
        self.answer.setVisible(bool(answer))
        note, questions = details(item)
        lines = ([SO_FAR.format(answer=note)] if note and questions else []) + [
            BULLET.format(question=question) for question in questions]
        self.expanded = expanded and bool(lines)
        self.chevron = icon_button("chevron-down" if self.expanded else "chevron-right",
                                   HIDE_DETAILS if self.expanded else SHOW_DETAILS, theme.SMALL_HEIGHT - 6, "muted")
        self.chevron.setVisible(bool(lines))
        self.chevron.clicked.connect(lambda checked=False: self.toggled.emit(self.item_id))
        self.reopen = icon_button("rotate-ccw", "Reopen this question", theme.SMALL_HEIGHT - 6, "muted")
        self.reopen.setVisible(interactive and item["status"] in (*DONE, PARTIAL))
        self.reopen.clicked.connect(lambda checked=False: self.reopened.emit(self.item_id))
        top = QWidget()
        top.setFixedHeight(theme.SMALL_HEIGHT)
        top.setLayout(row(self.icon, self.text, self.answer, self.chevron, self.reopen, spacing=10))
        top.layout().setStretch(1, 3 if answer else 1)
        top.layout().setStretch(2, 2)
        self.lines = [ElidedLabel(line, "caption", "amber" if item["status"] == PARTIAL and line.startswith("•")
                                  else "muted") for line in lines]
        self.details = QWidget()
        box = QVBoxLayout(self.details)
        box.setContentsMargins(DETAIL_INDENT, 0, 6, 6)
        box.setSpacing(DETAIL_GAP)
        for line in self.lines:
            line.setToolTip(line.full_text)
            box.addWidget(line)
        self.details.setVisible(self.expanded)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(0)
        layout.addWidget(top)
        layout.addWidget(self.details)
        extra = (sum(line.sizeHint().height() + DETAIL_GAP for line in self.lines) + 6) if self.expanded else 0
        self.setFixedHeight(theme.SMALL_HEIGHT + extra)

    def mouseReleaseEvent(self, event) -> None:
        if (self.interactive and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self.item_id)
        super().mouseReleaseEvent(event)


class AgendaList(QScrollArea):
    """Agenda rows in a scroll area; each row can be opened to show its questions."""
    selected = Signal(int)
    reopened = Signal(int)

    def __init__(self, interactive: bool = True, rows: float = LIST_ROWS):
        super().__init__()
        self.interactive = interactive
        self.visible_rows = rows
        self.enabled = True
        self.expanded: set[int] = set()
        self.items: list[dict] = []
        self.rows: list[AgendaRow] = []
        self.body = QWidget()
        self.body.setObjectName("scroll-body")
        self.list = QVBoxLayout(self.body)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.list.addStretch(1)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(self.body)

    def fill(self, items: list[dict]) -> None:
        self.items = list(items)
        for old in self.rows:
            self.list.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.rows = []
        for item in self.items:
            line = AgendaRow(item, item["id"] in self.expanded, self.interactive)
            line.clicked.connect(lambda item_id: self.enabled and self.selected.emit(item_id))
            line.reopened.connect(lambda item_id: self.enabled and self.reopened.emit(item_id))
            line.toggled.connect(self.toggle)
            self.list.insertWidget(self.list.count() - 1, line)
            self.rows.append(line)
        height = sum(line.height() for line in self.rows) + 2
        rows = OPEN_ROWS if any(line.expanded for line in self.rows) else self.visible_rows
        self.setFixedHeight(min(height, round(theme.SMALL_HEIGHT * rows)))

    def toggle(self, item_id: int) -> None:
        self.expanded ^= {item_id}
        self.fill(self.items)


class AgendaPanel(QWidget):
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
        self.icon = StatusIcon(CURRENT)
        self.caption = label(ASK, "label", "accent")
        self.state = label("", "caption", "muted")
        self.strip = Strip()
        self.progress = label("", "caption", "muted")
        self.toggle = icon_button("chevron-down", "Hide the other questions", HEADER_HEIGHT, "muted")
        self.toggle.clicked.connect(lambda checked=False: self.set_collapsed(not self.collapsed))
        self.line = LinesLabel("subtitle", ASK_LINES)
        self.then = ElidedLabel("", "caption", "amber")
        self.question = ElidedLabel("", "caption", "muted")
        self.answered_button = button("Covered", "secondary", "check", "It is covered: go to the next item",
                                      height=theme.SMALL_HEIGHT)
        self.skip_button = button("Skip", "ghost", "chevron-right", "Leave this item and go to the next one",
                                  height=theme.SMALL_HEIGHT, tone="muted")
        self.skip_button.clicked.connect(lambda checked=False: self.enabled and self.skipped.emit())
        self.answered_button.clicked.connect(
            lambda checked=False: self.enabled and self.current is not None and self.answered.emit(self.current))
        self.details = QWidget()
        self.details.setLayout(row(self.question, self.answered_button, self.skip_button, spacing=6))
        self.details.layout().setStretch(0, 1)
        self.empty = label(EMPTY, "body", "muted")
        self.divider = divider()
        self.scroll = AgendaList()
        self.scroll.selected.connect(self.selected.emit)
        self.scroll.reopened.connect(self.reopened.emit)
        frame = card()
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(14, 6, 8, 8)
        inner.setSpacing(4)
        inner.addLayout(row(self.icon, self.caption, self.state, self.empty, None, self.strip, 6, self.progress,
                            self.toggle, spacing=8))
        inner.addWidget(self.line)
        inner.addWidget(self.then)
        inner.addWidget(self.details)
        inner.addWidget(self.divider)
        inner.addWidget(self.scroll)
        self.line.setContentsMargins(0, 0, 6, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.hide()

    @property
    def rows(self) -> list[AgendaRow]:
        return self.scroll.rows

    def current_item(self) -> dict | None:
        return next((item for item in self.items if item["id"] == self.current), None)

    def set_state(self, state: dict) -> None:
        self.items = list(state.get("items") or [])
        self.current = state.get("current")
        self.setVisible(bool(self.items))
        self.progress.setText(f"{done_count(self.items)} of {len(self.items)} done")
        self.strip.set_statuses([item["status"] for item in self.items])
        self.show_current(self.current_item(), bool(state.get("checking")))
        self.scroll.fill([item for item in self.items if item["id"] != self.current])
        self.show_list()

    def show_current(self, item: dict | None, checking: bool) -> None:
        for widget in (self.icon, self.caption, self.state, self.line, self.details):
            widget.setVisible(item is not None)
        self.empty.setVisible(item is None)
        if item is None:
            self.then.hide()
            return
        partial = item["status"] == PARTIAL
        follow_up = partial and bool(item.get("left"))
        self.icon.set_status(PARTIAL if partial else CURRENT)
        self.caption.setText(FOLLOW_UP if follow_up else ASK)
        set_tone(self.caption, "amber" if follow_up else "accent")
        line = line_to_ask(item)
        self.line.set_text(line, tone="text")
        then = [question for question in (item.get("left") or []) if question not in (line, item["text"])]
        self.then.set_text(THEN.format(questions="; ".join(then)) if then else "")
        self.then.setToolTip("\n".join(then))
        self.then.setVisible(bool(then))
        state = "checking" if checking else "waiting" if item["asked"] else PARTIAL if partial else "ready"
        self.state.setText(STATES[state])
        number = self.items.index(item) + 1
        if follow_up and item.get("answer"):
            detail = f"{number}. {SO_FAR.format(answer=item['answer'])}"
        elif line != item["text"]:
            detail = f"{number}. {item['text']}"
        else:
            detail = f"Item {number} of {len(self.items)}"
        self.question.set_text(detail)

    def show_list(self) -> None:
        shown = bool(self.scroll.rows) and not self.collapsed
        self.scroll.setVisible(shown)
        self.divider.setVisible(shown)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.toggle.setIcon(theme.icon("chevron-right" if collapsed else "chevron-down", "muted"))
        self.toggle.setToolTip("Show all questions" if collapsed else "Hide the other questions")
        self.show_list()

    def set_enabled(self, on: bool) -> None:
        self.enabled = self.scroll.enabled = on
        for widget in (self.answered_button, self.skip_button):
            widget.setEnabled(on)

    def line_text(self) -> str:
        current = self.current_item()
        return line_to_ask(current) if current else ""


class AgendaResults(QWidget):
    """The agenda after the call: covered, partly covered with the questions still open, or not discussed."""

    def __init__(self):
        super().__init__()
        self.title = label(RESULTS_TITLE, "strong")
        self.strip = Strip()
        self.progress = label("", "caption", "muted")
        self.list = AgendaList(interactive=False, rows=OPEN_ROWS)
        frame = card()
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(14, 10, 8, 8)
        inner.setSpacing(6)
        inner.addLayout(row(self.title, None, self.strip, 6, self.progress, spacing=8))
        inner.addWidget(self.list)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.hide()

    def set_items(self, items: list[dict] | None) -> None:
        items = list(items or [])
        self.setVisible(bool(items))
        covered = sum(1 for item in items if item["status"] == ANSWERED)
        self.progress.setText(f"{covered} of {len(items)} covered")
        self.strip.set_statuses([item["status"] for item in items])
        self.list.expanded = {item["id"] for item in items if item["status"] in (PARTIAL, MISSED)}
        self.list.fill(items)
