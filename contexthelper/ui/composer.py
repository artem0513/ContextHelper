import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence, QPixmap, QTextOption
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from contexthelper.ui import theme
from contexthelper.ui.images import is_blank, pick_screen, prepare_image
from contexthelper.ui.widgets import icon_button

THUMB_SIZE = (120, 64)
HIDE_MS = 300
MAX_NOTE_LINES = 4
NOTE_PADDING = 10
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp")
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp)"
BLANK_SCREENSHOT = "screenshot: the picture came back blank" + (
    "; allow screen capture for ContextHelper in System Settings → Privacy & Security → Screen Recording, then "
    "restart the app" if sys.platform == "darwin" else "")


def note_placeholder() -> str:
    paste = QKeySequence(QKeySequence.StandardKey.Paste).toString(QKeySequence.SequenceFormat.NativeText)
    return f"Add a note or paste a screenshot ({paste})…"


def image_files(mime) -> list[str]:
    if not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile().lower().endswith(IMAGE_SUFFIXES)]


def mime_image(mime) -> QImage | None:
    data = mime.imageData() if mime.hasImage() else None
    if isinstance(data, QPixmap):
        data = data.toImage()
    return data if isinstance(data, QImage) and not data.isNull() else None


class NoteEdit(QPlainTextEdit):
    def __init__(self, paste_image: Callable[[], bool], send: Callable[[], None], focused: Callable[[bool], None]):
        super().__init__()
        self.paste_image = paste_image
        self.send = send
        self.focused = focused
        self.setProperty("bare", True)
        self.setTabChangesFocus(True)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(2)
        self.document().contentsChanged.connect(self.fit)
        self.setAcceptDrops(False)
        self.fit()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(text)

    def fit(self) -> None:
        line = self.fontMetrics().lineSpacing()
        lines = max(1, min(MAX_NOTE_LINES, round(self.document().size().height())))
        self.setFixedHeight(lines * line + 2 * self.document().documentMargin() + 4)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.send()
            return
        if event.matches(QKeySequence.StandardKey.Paste) and self.paste_image():
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.focused(True)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.focused(False)


class Thumbnail(QFrame):
    def __init__(self, png: bytes, remove: Callable[["Thumbnail"], None]):
        super().__init__()
        self.png = png
        self.setObjectName("thumbnail")
        pixmap = QPixmap()
        pixmap.loadFromData(png, "PNG")
        picture = QLabel()
        picture.setPixmap(pixmap.scaled(*THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        self.remove_button = icon_button("x", "Remove this screenshot", 22, "muted")
        self.remove_button.clicked.connect(lambda checked=False: remove(self))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 2, 4)
        layout.setSpacing(2)
        layout.addWidget(picture)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignTop)


class Composer(QFrame):
    def __init__(self, send: Callable[[str, list[bytes]], bool], report: Callable[[str], None]):
        super().__init__()
        self.setObjectName("composer")
        self.deliver = send
        self.report = report
        self.enabled = True
        self.attachments: list[Thumbnail] = []
        self.grab_timer = QTimer(self)
        self.grab_timer.setSingleShot(True)
        self.grab_timer.setInterval(HIDE_MS)
        self.grab_timer.timeout.connect(self.grab_screen)
        self.note = NoteEdit(self.paste, self.send, self.set_focused)
        self.note.setPlaceholderText(note_placeholder())
        self.note.setToolTip("Enter sends, Shift+Enter starts a new line. Image files can be dropped here.")
        self.note.textChanged.connect(self.update_send)
        self.shot_button = icon_button("camera", "Screenshot: hide this window for a moment and attach the other "
                                                 "screen (with one screen: the main screen)", tone="muted")
        self.shot_button.clicked.connect(lambda checked=False: self.screenshot())
        self.attach_button = icon_button("paperclip", "Attach an image file", tone="muted")
        self.attach_button.clicked.connect(lambda checked=False: self.pick_files())
        self.send_button = icon_button("send-horizontal", "Send the note and the screenshots to the assistant now "
                                                          "(Enter)", tone="accent")
        self.send_button.clicked.connect(lambda checked=False: self.send())
        self.thumbs = QWidget()
        self.thumbs_layout = QHBoxLayout(self.thumbs)
        self.thumbs_layout.setContentsMargins(0, 0, 0, 0)
        self.thumbs_layout.setSpacing(8)
        self.thumbs_layout.addStretch(1)
        self.thumbs.hide()
        field = QHBoxLayout()
        field.setSpacing(2)
        field.addWidget(self.note, 1, Qt.AlignmentFlag.AlignVCenter)
        for widget in (self.shot_button, self.attach_button, self.send_button):
            field.addWidget(widget, 0, Qt.AlignmentFlag.AlignBottom)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(NOTE_PADDING + 4, 6, 6, 6)
        layout.setSpacing(6)
        layout.addWidget(self.thumbs)
        layout.addLayout(field)
        self.setAcceptDrops(True)
        self.update_send()

    def set_focused(self, on: bool) -> None:
        theme.set_property(self, "focused", on)

    def update_send(self) -> None:
        self.send_button.setEnabled(self.enabled and bool(self.note.text().strip() or self.attachments))

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        for widget in (self.note, self.shot_button, self.attach_button):
            widget.setEnabled(on)
        self.update_send()

    def send(self) -> None:
        if not self.enabled:
            return
        text = self.note.text().strip()
        images = [thumb.png for thumb in self.attachments]
        if (text or images) and self.deliver(text, images):
            self.note.clear()
            for thumb in list(self.attachments):
                self.remove_attachment(thumb)

    def paste(self) -> bool:
        if not self.enabled:
            return False
        return self.attach_mime(QGuiApplication.clipboard().mimeData())

    def attach_mime(self, mime) -> bool:
        if mime is None or not self.enabled:
            return False
        image = mime_image(mime)
        if image is not None:
            self.attach(image)
            return True
        files = image_files(mime)
        for path in files:
            self.attach_file(path)
        return bool(files)

    def attach_file(self, path: str) -> None:
        try:
            self.attach(Path(path).read_bytes())
        except OSError as error:
            self.report(f"image: {error}")

    def pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach images", "", IMAGE_FILTER)
        for path in paths:
            self.attach_file(path)

    def attach(self, source: QImage | bytes) -> None:
        try:
            png = prepare_image(source)
        except ValueError as error:
            self.report(f"image: {error}")
            return
        thumb = Thumbnail(png, self.remove_attachment)
        self.attachments.append(thumb)
        self.thumbs_layout.insertWidget(len(self.attachments) - 1, thumb)
        self.thumbs.show()
        self.update_send()

    def remove_attachment(self, thumb: Thumbnail) -> None:
        if thumb in self.attachments:
            self.attachments.remove(thumb)
            self.thumbs_layout.removeWidget(thumb)
            thumb.hide()
            thumb.deleteLater()
        self.thumbs.setVisible(bool(self.attachments))
        self.update_send()

    def screenshot(self) -> None:
        if not self.enabled or self.grab_timer.isActive():
            return
        self.window().hide()
        self.grab_timer.start()

    def grab_screen(self) -> None:
        window = self.window()
        try:
            screen = pick_screen(QGuiApplication.screens(), window.screen(), QGuiApplication.primaryScreen())
            image = screen.grabWindow(0).toImage()
        finally:
            window.show()
            window.raise_()
            window.activateWindow()
        if is_blank(image):
            self.report(BLANK_SCREENSHOT)
        else:
            self.attach(image)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if self.enabled and (mime.hasImage() or image_files(mime)):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if self.attach_mime(event.mimeData()):
            event.acceptProposedAction()
