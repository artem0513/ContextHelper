from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from contexthelper.ui import theme
from contexthelper.ui.agenda_view import AgendaResults
from contexthelper.ui.widgets import Banner, ElidedLabel, Stripe, bar, button, card, column, label, render_markdown, row

WRITING = "Writing the summary… This can take up to a minute."
COPIED = "The summary is on the clipboard."
NO_SUMMARY = "No summary was written."
BACK = "Back to start screen"
WAITING_WIDTH = 220


class SummaryView(QWidget):
    copy_summary = Signal()
    copy_transcript = Signal()
    save_transcript = Signal()
    open_folder = Signal()
    new_meeting = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("screen")
        self.text = ""
        self.path = ""
        self.title = label("Summary", "title")
        self.subtitle = label("", "body", "muted")
        self.banner = Banner()
        self.agenda = AgendaResults()
        self.stripe = Stripe()
        self.stripe.setFixedWidth(WAITING_WIDTH)
        self.waiting_text = label(WRITING, "body", "muted")
        self.waiting = QWidget()
        self.waiting.setLayout(column(None, row(None, self.stripe, None), self.waiting_text, None, spacing=14))
        self.waiting_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.document().setDocumentMargin(4)
        self.path_label = ElidedLabel("", "caption", "muted", Qt.TextElideMode.ElideMiddle)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sheet = card()
        sheet.setLayout(column(self.waiting, self.browser, self.path_label, spacing=10, margins=(22, 18, 22, 14)))
        sheet.layout().setStretchFactor(self.browser, 1)
        sheet.layout().setStretchFactor(self.waiting, 1)
        self.copy = button("Copy summary", "primary", "copy", "Copy the summary to the clipboard")
        self.transcript_copy = button("Copy transcript", "secondary", "copy",
                                      "Copy the transcript in the original language (Ctrl+Shift+C)")
        self.transcript_save = button("Save transcript…", "secondary", "download", "Save the transcript to a file")
        self.folder = button("Open folder", "secondary", "folder-open", "Open the meeting folder: transcript, summary "
                             "and hints", height=theme.SMALL_HEIGHT)
        self.new = button(BACK, "secondary", "arrow-left", "Back to the start screen, to start a new meeting")
        for widget, signal in ((self.copy, self.copy_summary), (self.transcript_copy, self.copy_transcript),
                               (self.transcript_save, self.save_transcript), (self.folder, self.open_folder),
                               (self.new, self.new_meeting)):
            widget.clicked.connect(lambda checked=False, s=signal: s.emit())
        footer = bar("bottom")
        footer.setLayout(row(self.copy, self.transcript_copy, self.transcript_save, None, self.new,
                             spacing=8, margins=(24, 14, 24, 14)))
        header = row(column(self.title, self.subtitle, spacing=2), None, self.folder, spacing=10)
        header.setAlignment(self.folder, Qt.AlignmentFlag.AlignTop)
        body = column(header, self.banner, self.agenda, sheet, spacing=14,
                      margins=(28, 22, 28, 18))
        body.setStretchFactor(sheet, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addWidget(footer)

    def set_meeting(self, name: str, when: datetime, general: bool = False) -> None:
        kind = "General meeting" if general else "My work"
        self.subtitle.setText(f"{name} · {when:%d %b %Y, %H:%M} · {kind}")

    def set_agenda(self, items: list[dict] | None) -> None:
        self.agenda.set_items(items)

    def set_waiting(self) -> None:
        self.text = ""
        self.banner.hide()
        self.agenda.set_items([])
        self.stripe.set_running(True)
        self.waiting.show()
        self.browser.hide()
        self.path_label.hide()
        self.copy.setEnabled(False)
        self.new.setEnabled(False)

    def set_summary(self, text: str | None, path: str, error: str = "", note: str = "") -> None:
        self.stripe.set_running(False)
        self.waiting.hide()
        self.text = text or ""
        self.path = path
        self.browser.setVisible(bool(text))
        if text:
            render_markdown(self.browser, text)
        self.path_label.set_text(path if text else "")
        self.path_label.setToolTip(path)
        self.path_label.setVisible(bool(text and path))
        self.copy.setEnabled(bool(text))
        self.new.setEnabled(True)
        if error:
            self.banner.show_message("danger", f"{NO_SUMMARY if not text else 'Finished with a problem.'} {error}")
        elif text:
            self.banner.show_message("success", f"{note} {COPIED}" if note else COPIED)
        elif note:
            self.banner.show_message("info", note)
        else:
            self.banner.show_message("danger", NO_SUMMARY)
