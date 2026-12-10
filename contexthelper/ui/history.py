"""Past meetings on this computer: their summary, transcript and suggestions; and the voices saved from them."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QDialog, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QTextBrowser,
                               QVBoxLayout, QWidget)

from contexthelper.config import Settings
from contexthelper.meeting import folder_parts
from contexthelper.ui import theme
from contexthelper.ui.dialogs import ConfirmDialog
from contexthelper.ui.icon import app_icon
from contexthelper.ui.widgets import Segmented, bar, button, card, column, label, render_markdown, row
from contexthelper.voices import People

SUMMARY, TRANSCRIPT, HINTS = "summary", "transcript", "hints"
PAGES = [(SUMMARY, "Summary", "file-text"), (TRANSCRIPT, "Transcript", "message-circle-question"),
         (HINTS, "Suggestions", "lightbulb")]
FILES = {SUMMARY: "summary.md", TRANSCRIPT: "transcript.md", HINTS: "hints.md"}
MISSING = {SUMMARY: "No summary was written for this meeting.", TRANSCRIPT: "Nothing was said in this meeting.",
           HINTS: "There were no suggestions in this meeting."}
NO_MEETINGS = "No meetings yet. A meeting shows up here once it starts."
NO_VOICES = "No saved voices. Click a voice label during a call and give it a name to save it."
FORGET_TITLE = "Forget {name}?"
FORGET_TEXT = "Later calls will no longer show {name} by name. Their saved voice is deleted from this computer."
MEETING_ROLE = Qt.ItemDataRole.UserRole
ROW_HEIGHT = 44
LIST_WIDTH = 300
VOICES_SIZE = (420, 380)


@dataclass
class PastMeeting:
    folder: Path
    when: datetime
    name: str


def past_meetings(root: Path) -> list[PastMeeting]:
    """The meeting folders under root, newest first."""
    try:
        folders = [path for path in Path(root).iterdir() if path.is_dir()]
    except OSError:
        return []
    found = []
    for folder in folders:
        parts = folder_parts(folder.name)
        if parts is not None:
            found.append(PastMeeting(folder, *parts))
    return sorted(found, key=lambda meeting: (meeting.when, meeting.folder.name), reverse=True)


def read_page(meeting: PastMeeting, page: str) -> str:
    try:
        return (meeting.folder / FILES[page]).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


class MeetingDelegate(QStyledItemDelegate):
    """A meeting row: its name on the left, its day and time muted on the right."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), ROW_HEIGHT)

    def paint(self, painter, option, index) -> None:
        meeting: PastMeeting = index.data(MEETING_ROLE)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = option.rect.adjusted(6, 2, -6, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("accent_tint" if selected else "surface_2"))
            painter.drawRoundedRect(box, 8, 8)
        caption, body = theme.font("caption"), theme.font("strong" if selected else "body")
        when = f"{meeting.when.day} {meeting.when:%b, %H:%M}"
        text = QRect(box.left() + 12, box.top(), box.width() - 24, box.height())
        painter.setFont(caption)
        painter.setPen(theme.color("muted"))
        painter.drawText(text, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, when)
        text.setRight(text.right() - QFontMetrics(caption).horizontalAdvance(when) - 10)
        painter.setFont(body)
        painter.setPen(theme.color("text"))
        painter.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(body).elidedText(meeting.name, Qt.TextElideMode.ElideRight, text.width()))
        painter.restore()


class VoicesDialog(QDialog):
    """The people whose voices are saved, each with Forget."""

    def __init__(self, parent, people: People):
        super().__init__(parent)
        self.people = people
        self.setWindowTitle("Saved voices")
        self.setWindowIcon(app_icon())
        self.resize(*VOICES_SIZE)
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.empty = label(NO_VOICES, "body", "muted", wrap=True)
        holder = card()
        holder.setLayout(column(self.list, self.empty, None, margins=(16, 12, 16, 12)))
        close = button("Close", "primary")
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Saved voices", "title"))
        layout.addWidget(label("Kept only on this computer, to show these people by name in later calls.", "body",
                               "muted", wrap=True))
        layout.addWidget(holder, 1)
        layout.addLayout(row(None, close))
        self.rows: dict[str, QWidget] = {}
        self.fill()

    def fill(self) -> None:
        for widget in self.rows.values():
            self.list.removeWidget(widget)
            widget.deleteLater()
        self.rows = {}
        for name in self.people.names():
            line = QWidget()
            forget = button("Forget", "ghost", "x", f"Delete the saved voice of {name}", tone="muted")
            forget.clicked.connect(lambda checked=False, n=name: self.forget(n))
            line.setLayout(row(label(name, "body"), None, forget))
            line.forget = forget
            self.list.addWidget(line)
            self.rows[name] = line
        self.empty.setVisible(not self.rows)

    def confirm(self, name: str) -> bool:
        dialog = ConfirmDialog(self, FORGET_TITLE.format(name=name), FORGET_TEXT.format(name=name), "Forget")
        return dialog.exec() == QDialog.DialogCode.Accepted

    def forget(self, name: str) -> None:
        if self.confirm(name):
            self.people.forget(name)
            self.fill()


class HistoryView(QWidget):
    back = Signal()

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setObjectName("screen")
        self.settings = settings
        self.meetings: list[PastMeeting] = []
        self.title = label("History", "title")
        self.subtitle = label("Meetings saved on this computer", "body", "muted")
        self.voices = button("Saved voices", "secondary", "user", "The people whose voices are saved, to forget one",
                             height=theme.SMALL_HEIGHT)
        self.voices.clicked.connect(lambda checked=False: self.show_voices())
        self.list = QListWidget()
        self.list.setItemDelegate(MeetingDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setFixedWidth(LIST_WIDTH)
        self.list.currentItemChanged.connect(lambda current, previous: self.show_page())
        self.pages = Segmented(PAGES)
        self.pages.changed.connect(lambda page: self.show_page())
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.document().setDocumentMargin(4)
        self.copy = button("Copy", "secondary", "copy", "Copy this page")
        self.copy.clicked.connect(lambda checked=False: self.copy_page())
        self.folder = button("Open folder", "secondary", "folder-open", "Open this meeting's folder")
        self.folder.clicked.connect(lambda checked=False: self.open_folder())
        self.empty = label(NO_MEETINGS, "body", "muted", wrap=True)
        sheet = card()
        sheet.setLayout(column(row(self.pages, None), self.browser, row(self.copy, None, self.folder, spacing=8),
                               spacing=10, margins=(18, 14, 18, 14)))
        sheet.layout().setStretchFactor(self.browser, 1)
        self.sheet = sheet
        list_card = card()
        list_card.setLayout(column(self.list, margins=(1, 6, 1, 6)))
        self.list_card = list_card
        back = button("Back to start screen", "secondary", "arrow-left", "Back to the start screen")
        back.clicked.connect(lambda checked=False: self.back.emit())
        self.back_button = back
        footer = bar("bottom")
        footer.setLayout(row(None, back, margins=(24, 14, 24, 14)))
        content = row(list_card, sheet, spacing=14)
        content.setStretch(1, 1)
        body = column(row(column(self.title, self.subtitle, spacing=2), None, self.voices, spacing=10), self.empty,
                      content, spacing=14, margins=(28, 22, 28, 18))
        body.setStretchFactor(content, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addWidget(footer)

    def load(self) -> None:
        """Read the meeting folders again, keeping the selected meeting when it is still there."""
        selected = self.selected()
        self.meetings = past_meetings(self.settings.meetings_dir)
        self.list.blockSignals(True)
        self.list.clear()
        for meeting in self.meetings:
            item = QListWidgetItem(meeting.name)
            item.setData(MEETING_ROLE, meeting)
            item.setToolTip(f"{meeting.name}\n{meeting.when:%d %b %Y, %H:%M}\n{meeting.folder}")
            self.list.addItem(item)
        self.list.blockSignals(False)
        found = not self.meetings
        self.empty.setVisible(found)
        for widget in (self.list_card, self.sheet):
            widget.setVisible(not found)
        folders = [meeting.folder for meeting in self.meetings]
        index = folders.index(selected.folder) if selected is not None and selected.folder in folders else 0
        if self.meetings:
            self.list.setCurrentRow(index)
        self.show_page()

    def selected(self) -> PastMeeting | None:
        item = self.list.currentItem()
        return item.data(MEETING_ROLE) if item is not None else None

    def page_text(self) -> str:
        meeting = self.selected()
        return read_page(meeting, self.pages.value()) if meeting is not None else ""

    def show_page(self) -> None:
        meeting = self.selected()
        text = self.page_text()
        if text:
            render_markdown(self.browser, text)
        else:
            self.browser.setPlainText(MISSING[self.pages.value()] if meeting is not None else "")
        self.copy.setEnabled(bool(text))
        self.folder.setEnabled(meeting is not None)

    def copy_page(self) -> None:
        text = self.page_text()
        if text:
            QGuiApplication.clipboard().setText(text)

    def open_folder(self) -> None:
        meeting = self.selected()
        if meeting is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(meeting.folder)))

    def voices_dialog(self) -> VoicesDialog:
        return VoicesDialog(self, People(self.settings.people_file))

    def show_voices(self) -> None:
        self.voices_dialog().exec()
