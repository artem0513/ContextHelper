from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout

from contexthelper.ui import theme

from contexthelper.ui.icon import app_icon
from contexthelper.ui.widgets import ElidedLabel, button, card, column, label, render_markdown, row

CONFIRM_WIDTH = 440
BRIEF_SIZE = (620, 560)
NOTES_SIZE = (560, 480)


class ConfirmDialog(QDialog):
    def __init__(self, parent, title: str, text: str, confirm: str, danger: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(app_icon())
        self.setFixedWidth(CONFIRM_WIDTH)
        self.heading = label(title, "subtitle")
        self.text = label(text, "body", "muted", wrap=True)
        self.cancel = button("Cancel", "secondary")
        self.confirm = button(confirm, "danger" if danger else "primary", height=36)
        self.cancel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.confirm.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cancel.clicked.connect(self.reject)
        self.confirm.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(self.heading)
        layout.addWidget(self.text)
        layout.addSpacing(12)
        layout.addLayout(row(None, self.cancel, self.confirm, spacing=8))
        self.cancel.setDefault(True)
        self.cancel.setFocus()


class BriefDialog(QDialog):
    def __init__(self, parent, title: str, text: str, path: str):
        super().__init__(parent)
        self.setWindowTitle(f"Brief — {title}")
        self.setWindowIcon(app_icon())
        self.resize(*BRIEF_SIZE)
        self.markdown = text
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        render_markdown(self.browser, text)
        sheet = card()
        sheet.setLayout(column(self.browser, margins=(18, 14, 18, 14)))
        self.path = ElidedLabel(path, "caption", "muted", Qt.TextElideMode.ElideMiddle)
        self.path.setToolTip(path)
        self.copy = button("Copy", "secondary", "copy", "Copy the brief")
        self.copy.clicked.connect(lambda checked=False: QGuiApplication.clipboard().setText(self.markdown))
        close = button("Close", "primary")
        close.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Brief", "title"))
        layout.addWidget(label(title, "body", "muted"))
        layout.addWidget(sheet, 1)
        layout.addWidget(self.path)
        layout.addLayout(row(self.copy, None, close, spacing=8))


class NotesDialog(QDialog):
    """What is new in a version, with the choice to update now. Accepted means: update now."""

    def __init__(self, parent, version: str, notes: str):
        super().__init__(parent)
        self.setWindowTitle(f"What's new in {version}")
        self.setWindowIcon(app_icon())
        self.resize(*NOTES_SIZE)
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        render_markdown(self.browser, notes)
        sheet = card()
        sheet.setLayout(column(self.browser, margins=(18, 14, 18, 14)))
        self.close_button = button("Close", "secondary")
        self.update_button = button("Update now", "primary", "download", height=theme.BUTTON_HEIGHT)
        for widget in (self.close_button, self.update_button):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.close_button.clicked.connect(self.reject)
        self.update_button.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label(f"What's new in {version}", "title"))
        layout.addWidget(sheet, 1)
        layout.addLayout(row(None, self.close_button, self.update_button, spacing=8))
        self.close_button.setFocus()
