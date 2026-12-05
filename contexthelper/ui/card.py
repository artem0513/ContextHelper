import html
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from contexthelper.events import Event
from contexthelper.meeting import Meeting
from contexthelper.prompts import parse_hint
from contexthelper.transcript import THEM
from contexthelper.triggers import ACTIVE, ASKED, ATTENTION, PASSIVE
from contexthelper.ui.background import Background
from contexthelper.ui.images import is_blank, pick_screen, prepare_image

NORMAL = "normal"
PREPARING = "preparing…"
WAITING = "Waiting for a question"
NOTHING = "Nothing to say"
BUSY_TEXT = {"prepare": "preparing the brief…", "summary": "writing the summary…"}
SOURCE_TAGS = {"log": "from the log", "code": "my reading of the code"}
HOTKEY_ACTIONS = ("ask_now", "toggle_active", "ask_hard", "not_for_me")
AGENT_ERROR = "agent"
STREAM_TAIL = 160
TRANSCRIPT_LINES = 300
TRANSCRIPT_HEIGHT = 104
FLASH_MS = 350
FLASHES = 10
HINT_SCALE = 1.7
NAME_SCALE = 1.15
SMALL_SCALE = 0.92
DEFAULT_COLOR = "#4c8bf5"
ACTIVE_COLOR = "#2e7d32"
BACKGROUNDS = {NORMAL: ("palette(base)", "palette(base)"), ATTENTION: ("#fff1b8", "#4a3d00"),
               ASKED: ("#ffd4d4", "#5c1616")}
FLASH_BACKGROUND = ("#ff8f8f", "#a32020")
BORDERS = {NORMAL: "palette(mid)", ATTENTION: "#e0a800", ASKED: "#d32f2f"}
ERROR_COLORS = ("#c62828", "#ff8a80")
LINK_COLORS = ("#1a56c4", "#8ab4f8")
PILL = "border-radius: 4px; padding: 2px 8px; font-weight: 600;"
NOTE_PLACEHOLDER = "Type a note or question for the assistant…"
THUMB_SIZE = (150, 60)
HIDE_MS = 300
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp")
BLANK_SCREENSHOT = "screenshot: the picture came back blank" + (
    "; allow screen capture for ContextHelper in System Settings → Privacy & Security → Screen Recording, then "
    "restart the app" if sys.platform == "darwin" else "")


def is_dark() -> bool:
    return QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def themed(pair: tuple[str, str]) -> str:
    return pair[1] if is_dark() else pair[0]


def short_number(value) -> str:
    value = int(value or 0)
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 10_000:
        return f"{round(value / 1000)}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return str(value)


def reset_time(text: str | None, now: datetime) -> str:
    if not text:
        return ""
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return text
    if when.tzinfo is not None:
        when = when.astimezone().replace(tzinfo=None)
    return f"{when:%H:%M}" if when.date() == now.date() else f"{when:%a %H:%M}"


def usage_text(data: dict, now: datetime | None = None) -> str:
    turns = int(data.get("turns") or 0)
    parts = [f"{turns} turn{'' if turns == 1 else 's'}",
             f"in {short_number(data.get('input_tokens'))} / out {short_number(data.get('output_tokens'))}",
             f"cache {short_number(data.get('cache_read_tokens'))} read / "
             f"{short_number(data.get('cache_write_tokens'))} written"]
    kind = data.get("limit_kind")
    if kind:
        limit = f"{kind.replace('_', ' ')} limit"
        if data.get("limit_utilization") is not None:
            limit += f" {round(data['limit_utilization'] * 100)}%"
        elif data.get("limit_status"):
            limit += f": {data['limit_status']}"
        resets = reset_time(data.get("limit_resets_at"), now or datetime.now())
        if resets:
            limit += f", resets {resets}"
        parts.append(limit)
    return " · ".join(parts)


def scaled(widget, factor: float, weight: QFont.Weight | None = None) -> None:
    font = widget.font()
    font.setPointSizeF(font.pointSizeF() * factor)
    if weight is not None:
        font.setWeight(weight)
    widget.setFont(font)


def plain_label(text: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def dim(label: QLabel, on: bool) -> None:
    label.setForegroundRole(QPalette.ColorRole.PlaceholderText if on else QPalette.ColorRole.WindowText)


def mixed_color(widget) -> str:
    palette = widget.palette()
    text, back = palette.color(QPalette.ColorRole.WindowText), palette.color(QPalette.ColorRole.Window)
    return QColor((text.red() + back.red()) // 2, (text.green() + back.green()) // 2,
                  (text.blue() + back.blue()) // 2).name()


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


class NoteEdit(QLineEdit):
    def __init__(self, paste_image: Callable[[], bool]):
        super().__init__()
        self.paste_image = paste_image

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Paste) and self.paste_image():
            return
        super().keyPressEvent(event)


class Thumbnail(QFrame):
    def __init__(self, png: bytes, remove: Callable[["Thumbnail"], None]):
        super().__init__()
        self.png = png
        self.setObjectName("thumbnail")
        self.setStyleSheet("QFrame#thumbnail { border: 1px solid palette(mid); border-radius: 4px; }")
        pixmap = QPixmap()
        pixmap.loadFromData(png, "PNG")
        picture = QLabel()
        picture.setPixmap(pixmap.scaled(*THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        self.remove_button = QToolButton()
        self.remove_button.setText("×")
        self.remove_button.setToolTip("Remove this screenshot")
        self.remove_button.setAutoRaise(True)
        self.remove_button.clicked.connect(lambda checked=False: remove(self))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 0, 3)
        layout.setSpacing(0)
        layout.addWidget(picture)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignTop)


class MeetingCard(QFrame):
    changed = Signal()

    def __init__(self, meeting: Meeting, parent=None):
        super().__init__(parent)
        self.meeting = meeting
        self.color = meeting.color or DEFAULT_COLOR
        self.state = NORMAL
        self.background = ""
        self.mode = meeting.mode
        self.topic = ""
        self.acknowledged = False
        self.hint_after_alert = False
        self.busy = False
        self.stream = ""
        self.has_line = False
        self.preparing = False
        self.prepared = False
        self.finishing = False
        self.closed = False
        self.summary_path = ""
        self.flashes = 0
        self.flash_on = False
        self.flash_timer = QTimer(self)
        self.flash_timer.setInterval(FLASH_MS)
        self.flash_timer.timeout.connect(self.flash)
        self.attachments: list[Thumbnail] = []
        self.grab_timer = QTimer(self)
        self.grab_timer.setSingleShot(True)
        self.grab_timer.setInterval(HIDE_MS)
        self.grab_timer.timeout.connect(self.grab_screen)
        self.paste_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Paste), self)
        self.paste_shortcut.activated.connect(lambda: self.isVisible() and self.paste())
        self.setAcceptDrops(True)
        self.setObjectName("card")
        self.build()
        self.set_mode(meeting.mode)
        self.restyle()

    def build(self) -> None:
        hotkeys = self.meeting.settings.hotkeys
        self.dot = QLabel("●")
        scaled(self.dot, NAME_SCALE)
        self.title = plain_label(self.meeting.name)
        scaled(self.title, NAME_SCALE, QFont.Weight.Bold)
        self.mode_label = QLabel()
        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(self.dot)
        header.addWidget(self.title, 1)
        header.addWidget(self.mode_label)

        self.hint = plain_label(WAITING)
        scaled(self.hint, HINT_SCALE, QFont.Weight.DemiBold)
        dim(self.hint, True)
        self.why = plain_label()
        dim(self.why, True)
        self.why.hide()
        self.tag = plain_label(wrap=False)
        self.tag.setStyleSheet("border: 1px solid palette(mid); border-radius: 8px; padding: 1px 8px;")
        scaled(self.tag, SMALL_SCALE)
        self.tag.hide()
        why_row = QHBoxLayout()
        why_row.addWidget(self.why, 1)
        why_row.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignTop)
        self.stream_label = plain_label()
        font = self.stream_label.font()
        font.setItalic(True)
        self.stream_label.setFont(font)
        dim(self.stream_label, True)
        self.stream_label.hide()

        paste_key = QKeySequence(QKeySequence.StandardKey.Paste).toString(QKeySequence.SequenceFormat.NativeText)
        self.note = NoteEdit(self.paste)
        self.note.setPlaceholderText(NOTE_PLACEHOLDER)
        self.note.setToolTip(f"Enter sends. {paste_key} attaches a copied image; image files can be dropped on the "
                             "card.")
        self.note.setAcceptDrops(False)
        self.note.returnPressed.connect(self.send_note)
        self.shot_button = QPushButton("Screenshot")
        self.shot_button.setToolTip("Hide this window for a moment and attach a screenshot of the other screen "
                                    "(with one screen: the main screen)")
        self.shot_button.clicked.connect(lambda checked=False: self.screenshot())
        self.send_button = QPushButton("Send")
        self.send_button.setToolTip("Send the note and the screenshots to the assistant now")
        self.send_button.clicked.connect(lambda checked=False: self.send_note())
        note_row = QHBoxLayout()
        note_row.setSpacing(6)
        note_row.addWidget(self.note, 1)
        note_row.addWidget(self.shot_button)
        note_row.addWidget(self.send_button)
        self.thumbs = QWidget()
        self.thumbs_layout = QHBoxLayout(self.thumbs)
        self.thumbs_layout.setContentsMargins(0, 0, 0, 0)
        self.thumbs_layout.setSpacing(6)
        self.thumbs_layout.addStretch(1)
        self.thumbs.hide()

        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setMaximumBlockCount(TRANSCRIPT_LINES)
        self.transcript.setFixedHeight(TRANSCRIPT_HEIGHT)
        self.transcript.setPlaceholderText("Recent lines of the call appear here")
        scaled(self.transcript, SMALL_SCALE)
        self.usage = plain_label("no agent turns yet")
        scaled(self.usage, SMALL_SCALE)
        dim(self.usage, True)

        self.ask = self.button("What do I answer?", "ask_now", hotkeys)
        scaled(self.ask, 1.0, QFont.Weight.Bold)
        self.toggle = self.button("Go active", "toggle_active", hotkeys)
        self.hard = self.button("Ask the strong model", "ask_hard", hotkeys)
        model = self.meeting.settings.models(self.meeting.engine.name).get("hard", "")
        tip = f"One answer from the strong model ({model}) for the last question" if model else \
            "One answer from the strong model for the last question"
        self.hard.setToolTip(tip + (f"\nHotkey: {hotkeys['ask_hard']}" if hotkeys.get("ask_hard") else ""))
        self.not_me = self.button("Not for me", "not_for_me", hotkeys)
        self.finish_button = QPushButton("Finish")
        self.finish_button.setToolTip("Stop listening, write the summary and copy it to the clipboard")
        self.finish_button.clicked.connect(lambda checked=False: self.finish())
        first = QHBoxLayout()
        first.addWidget(self.ask, 3)
        first.addWidget(self.toggle, 2)
        second = QHBoxLayout()
        second.addWidget(self.hard)
        second.addWidget(self.not_me)
        second.addStretch(1)
        second.addWidget(self.finish_button)

        self.status = plain_label()
        scaled(self.status, SMALL_SCALE)
        dim(self.status, True)
        self.error = plain_label()
        scaled(self.error, SMALL_SCALE)
        self.error.hide()
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        self.summary.setOpenExternalLinks(True)
        self.summary.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(6)
        layout.addLayout(header)
        layout.addWidget(self.hint)
        layout.addLayout(why_row)
        layout.addWidget(self.stream_label)
        layout.addLayout(note_row)
        layout.addWidget(self.thumbs)
        layout.addWidget(self.transcript)
        layout.addWidget(self.usage)
        layout.addLayout(first)
        layout.addLayout(second)
        layout.addWidget(self.status)
        layout.addWidget(self.error)
        layout.addWidget(self.summary)

    def button(self, text: str, action: str, hotkeys: dict) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(lambda checked=False: self.run(action))
        if hotkeys.get(action):
            button.setToolTip(f"Hotkey: {hotkeys[action]}")
        return button

    def handle(self, event: Event) -> bool:
        if event.meeting_id != self.meeting.id:
            return False
        data = event.data
        if event.kind == "status":
            self.status.setText(data.get("text", ""))
        elif event.kind == "utterance":
            self.add_line(data)
        elif event.kind == "mode":
            self.set_mode(data.get("mode", PASSIVE))
        elif event.kind == "alert":
            self.alert(data.get("level", ATTENTION), data.get("topic", ""))
        elif event.kind == "turn_started":
            self.start_turn(data.get("reason", ""))
        elif event.kind == "hint_delta":
            self.add_stream(data.get("text", ""))
        elif event.kind == "hint":
            self.show_hint(data)
        elif event.kind == "usage":
            self.usage.setText(usage_text(data))
            self.usage.setToolTip(f"Cost reported by the engine: ${float(data.get('cost_usd') or 0):.2f}")
        elif event.kind == "brief":
            self.end_turn()
        elif event.kind == "summary":
            self.end_turn()
            self.summary_path = data.get("path", "")
        elif event.kind == "error":
            self.show_error(data.get("message", ""))
        return True

    def run(self, action: str) -> None:
        if self.closed or self.finishing:
            return
        actions = {"ask_now": self.meeting.ask_now, "toggle_active": self.meeting.toggle_active,
                   "ask_hard": self.meeting.ask_hard, "not_for_me": self.not_for_me}
        actions[action]()

    def add_line(self, data: dict) -> None:
        speaker = data.get("speaker", "")
        clock = self.meeting.transcript.clock(float(data.get("start") or 0.0))[:5]
        muted = mixed_color(self)
        who = self.color if speaker == THEM else muted
        self.transcript.appendHtml(f'<span style="color:{muted}">{clock}</span> '
                                   f'<b style="color:{who}">{html.escape(speaker)}</b> '
                                   f'{html.escape(data.get("text", ""))}')

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        active = mode == ACTIVE
        self.mode_label.setText("ACTIVE" if active else "PASSIVE")
        self.mode_label.setStyleSheet(f"background: {ACTIVE_COLOR}; color: white; {PILL}" if active else
                                      f"background: palette(mid); color: palette(window-text); {PILL}")
        self.toggle.setText("Go passive" if active else "Go active")
        if mode == PASSIVE and self.state != NORMAL:
            self.reset_alert()

    def alert(self, level: str, topic: str) -> None:
        if level == ASKED:
            self.state = ASKED
            self.flashes = FLASHES
            self.flash_on = True
            self.flash_timer.start()
        elif self.state == ASKED:
            return
        else:
            self.state = ATTENTION
        self.topic = topic
        self.acknowledged = False
        self.hint_after_alert = False
        self.restyle()

    def acknowledge(self) -> None:
        if self.state == NORMAL:
            return
        self.acknowledged = True
        if self.hint_after_alert:
            self.reset_alert()
        else:
            self.changed.emit()

    def reset_alert(self) -> None:
        self.state = NORMAL
        self.topic = ""
        self.acknowledged = False
        self.hint_after_alert = False
        self.flash_timer.stop()
        self.flash_on = False
        self.restyle()
        self.changed.emit()

    def flash(self) -> None:
        self.flashes -= 1
        self.flash_on = not self.flash_on and self.flashes > 0
        if self.flashes <= 0:
            self.flash_timer.stop()
        self.restyle()

    def restyle(self) -> None:
        if self.state == ASKED and self.flash_on:
            self.background = themed(FLASH_BACKGROUND)
        else:
            self.background = themed(BACKGROUNDS[self.state])
        width = 1 if self.state == NORMAL else 2
        self.setStyleSheet(f"QFrame#card {{ background: {self.background}; border: {width}px solid "
                           f"{BORDERS[self.state]}; border-left: 6px solid {self.color}; border-radius: 8px; "
                           "border-top-left-radius: 0px; border-bottom-left-radius: 0px; }")
        self.dot.setStyleSheet(f"color: {self.color};")
        self.error.setStyleSheet(f"color: {themed(ERROR_COLORS)};")

    def start_turn(self, reason: str) -> None:
        self.busy = True
        self.stream = ""
        self.stream_label.setText(BUSY_TEXT.get(reason, PREPARING))
        self.stream_label.show()
        dim(self.hint, True)

    def add_stream(self, text: str) -> None:
        self.busy = True
        self.stream += text
        preview = parse_hint(self.stream)[0]
        if len(preview) > STREAM_TAIL:
            preview = "…" + preview[-STREAM_TAIL:]
        self.stream_label.setText(f"{PREPARING} {preview}")
        self.stream_label.show()

    def end_turn(self) -> None:
        self.busy = False
        self.stream = ""
        self.stream_label.hide()
        dim(self.hint, not self.has_line)

    def show_hint(self, data: dict) -> None:
        say = (data.get("say") or "").strip()
        self.has_line = bool(say)
        self.end_turn()
        self.hint.setText(f"Say: {say}" if say else NOTHING)
        why = (data.get("why") or "").strip()
        self.why.setText(why)
        self.why.setVisible(bool(why))
        tag = SOURCE_TAGS.get(data.get("source"), "")
        self.tag.setText(tag)
        self.tag.setVisible(bool(tag))
        if self.state != NORMAL:
            self.hint_after_alert = True
            if self.acknowledged:
                self.reset_alert()

    def line(self) -> str:
        return self.hint.text() if self.hint_after_alert and not self.busy else PREPARING

    def show_error(self, message: str) -> None:
        self.error.setText(f"{datetime.now():%H:%M} {message}")
        self.error.setToolTip(message)
        self.error.show()
        if self.busy and message.startswith(AGENT_ERROR):
            self.end_turn()

    def not_for_me(self) -> None:
        if self.meeting.not_for_me():
            if self.state != NORMAL:
                self.reset_alert()
        else:
            self.status.setText("no alert to mark as not for me")

    def prepare(self) -> None:
        if self.preparing or self.prepared or self.finishing or self.closed:
            return
        self.preparing = True
        self.changed.emit()
        Background(self, self.meeting.prepare, self.prepare_done)

    def prepare_done(self, ok, error) -> None:
        self.preparing = False
        self.prepared = bool(ok)
        if error is not None:
            self.show_error(f"prepare: {error}")
        self.changed.emit()

    def start(self) -> None:
        if not self.finishing and not self.closed:
            self.meeting.start()
            self.changed.emit()

    def finish(self) -> None:
        if self.finishing or self.closed:
            return
        self.finishing = True
        self.set_controls(False)
        self.status.setText("finishing: writing the summary…")
        self.changed.emit()
        Background(self, self.meeting.finish, self.finish_done)

    def finish_done(self, text, error) -> None:
        self.finishing = False
        self.closed = True
        self.end_turn()
        if self.state != NORMAL:
            self.reset_alert()
        self.mode_label.setText("FINISHED")
        self.mode_label.setStyleSheet(f"background: palette(mid); color: palette(window-text); {PILL}")
        if error is not None:
            self.show_error(f"finish: {error}")
        if text:
            QGuiApplication.clipboard().setText(text)
            path = self.summary_path or str(self.meeting.folder / "summary.md")
            link = QUrl.fromLocalFile(path).toString()
            self.summary.setText(f'Summary copied to the clipboard:<br><a style="color:{themed(LINK_COLORS)}" '
                                 f'href="{html.escape(link)}">{html.escape(path)}</a>')
        else:
            self.summary.setText("No summary was written; see the error above.")
        self.summary.show()
        self.changed.emit()

    def set_controls(self, enabled: bool) -> None:
        for widget in (self.ask, self.toggle, self.hard, self.not_me, self.finish_button, self.note, self.shot_button,
                       self.send_button):
            widget.setEnabled(enabled)

    def send_note(self) -> None:
        if self.closed or self.finishing:
            return
        text = self.note.text().strip()
        images = [thumb.png for thumb in self.attachments]
        if (text or images) and self.meeting.send_note(text, images):
            self.note.clear()
            for thumb in list(self.attachments):
                self.remove_attachment(thumb)

    def paste(self) -> bool:
        if self.closed or self.finishing:
            return False
        return self.attach_mime(QGuiApplication.clipboard().mimeData())

    def attach_mime(self, mime) -> bool:
        if mime is None:
            return False
        image = mime_image(mime)
        if image is not None:
            self.attach(image)
            return True
        files = image_files(mime)
        for path in files:
            try:
                self.attach(Path(path).read_bytes())
            except OSError as error:
                self.show_error(f"image: {error}")
        return bool(files)

    def attach(self, source: QImage | bytes) -> None:
        try:
            png = prepare_image(source)
        except ValueError as error:
            self.show_error(f"image: {error}")
            return
        thumb = Thumbnail(png, self.remove_attachment)
        self.attachments.append(thumb)
        self.thumbs_layout.insertWidget(len(self.attachments) - 1, thumb)
        self.thumbs.show()

    def remove_attachment(self, thumb: Thumbnail) -> None:
        if thumb in self.attachments:
            self.attachments.remove(thumb)
            self.thumbs_layout.removeWidget(thumb)
            thumb.hide()
            thumb.deleteLater()
        self.thumbs.setVisible(bool(self.attachments))

    def screenshot(self) -> None:
        if self.closed or self.finishing or self.grab_timer.isActive():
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
            self.show_error(BLANK_SCREENSHOT)
        else:
            self.attach(image)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if not (self.closed or self.finishing) and (mime.hasImage() or image_files(mime)):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if not (self.closed or self.finishing) and self.attach_mime(event.mimeData()):
            event.acceptProposedAction()

    def mousePressEvent(self, event) -> None:
        self.acknowledge()
        super().mousePressEvent(event)
