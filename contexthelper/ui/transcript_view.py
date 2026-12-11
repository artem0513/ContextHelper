from collections import deque

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QStackedWidget,
                               QVBoxLayout, QWidget)

from contexthelper.transcript import ME, SPEAKER_LABELS, THEM, TYPED
from contexthelper.ui import theme
from contexthelper.ui.widgets import DEFAULT_LANGUAGE, IconLabel, TranslationBlock, button, card, column, label, row

MAX_LINES = 300
COLLAPSED_LINES = 3
MAX_HEIGHT = 16777215
EMPTY = "Nothing said yet. The lines of the call appear here."
SPEAKER_TONES = {THEM: "accent", ME: "muted", TYPED: "muted"}
RIGHT_SPEAKERS = (ME, TYPED)
BUBBLE_KINDS = {THEM: "them", ME: "me", TYPED: "typed"}
BUBBLE_GAP = 72  # room left free on the other side, so a bubble never spans the whole width
BUBBLE_PADDING = (12, 7, 12, 9)
MIN_BUBBLE = 120
HEADER_SPACING = 8
TEXT_SLACK = 4  # a wrapped label needs a few pixels more than the measured text to keep it on one line
STILL_SPEAKING = " …"
RENAME_TIP = "Click to name this voice. Two labels with the same name become one voice"
FINISHED_PHRASES = 200  # phrases already final or gone, so a late preview of one does not come back


class NameLabel(QLabel):
    """The speaker label of a bubble; a voice label can be clicked to name that voice."""
    clicked = Signal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.property("voice"):
            self.clicked.emit()
            return
        super().mousePressEvent(event)


class Line(QWidget):
    """One line of the call as a chat bubble: the others on the left, the owner (and typed notes) on the right."""
    rename = Signal(str)

    def __init__(self, index: int | None, speaker: str, text: str, clock: str, start: float, voice: str = "",
                 who: str = ""):
        super().__init__()
        self.index = index
        self.start = start
        self.speaker = speaker
        self.source = text
        self.voice = voice
        self.right = speaker in RIGHT_SPEAKERS
        self.time = label(clock, "caption", "muted")
        self.who = NameLabel()
        self.who.setTextFormat(Qt.TextFormat.PlainText)
        theme.set_font(self.who, "caption_strong")
        self.who.setProperty("tone", SPEAKER_TONES.get(speaker, "muted"))
        self.who.clicked.connect(lambda: self.rename.emit(self.voice))
        self.set_who(voice, who)
        self.text = label(text, "body", wrap=True, selectable=True)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if speaker == TYPED:
            font = self.text.font()
            font.setItalic(True)
            self.text.setFont(font)
            self.text.setProperty("tone", "muted")
        self.block = TranslationBlock()
        self.block.hide()
        self.translation = ""
        self.pending = False
        self.preview = False
        self.bubble = QFrame()
        self.bubble.setProperty("bubble", BUBBLE_KINDS.get(speaker, "them"))
        inner = QVBoxLayout(self.bubble)
        inner.setContentsMargins(*BUBBLE_PADDING)
        inner.setSpacing(3)
        inner.addLayout(row(self.who, self.time, None, spacing=8))
        inner.addWidget(self.text)
        inner.addWidget(self.block)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(0)
        if self.right:
            layout.addSpacing(BUBBLE_GAP)
            layout.addStretch(1)
            layout.addWidget(self.bubble)
        else:
            layout.addWidget(self.bubble)
            layout.addStretch(1)
            layout.addSpacing(BUBBLE_GAP)

    def set_who(self, voice: str, who: str) -> None:
        self.voice = voice
        self.who.setText(who or SPEAKER_LABELS.get(self.speaker, self.speaker))
        self.who.setProperty("voice", voice)
        self.who.setCursor(Qt.CursorShape.PointingHandCursor if voice else Qt.CursorShape.ArrowCursor)
        self.who.setToolTip(RENAME_TIP if voice else "")
        font = self.who.font()
        font.setUnderline(bool(voice))
        self.who.setFont(font)
        if self.isVisible():
            self.fit_bubble()

    def natural_width(self) -> int:
        """The bubble width that fits the longest unwrapped part, so short lines get small bubbles."""
        text = QFontMetrics(self.text.font()).horizontalAdvance(self.text.text()) + TEXT_SLACK
        header = (QFontMetrics(self.who.font()).horizontalAdvance(self.who.text()) + HEADER_SPACING
                  + QFontMetrics(self.time.font()).horizontalAdvance(self.time.text()))
        widest = max(text, header)
        if self.block.isVisibleTo(self):
            margins = self.block.layout().contentsMargins()
            widest = max(widest, margins.left() + margins.right() + self.block.pill.sizeHint().width()
                         + self.block.layout().spacing() + TEXT_SLACK
                         + QFontMetrics(self.block.text.font()).horizontalAdvance(self.block.text.text()))
        return widest + BUBBLE_PADDING[0] + BUBBLE_PADDING[2]

    def fit_bubble(self) -> None:
        room = max(MIN_BUBBLE, self.width() - BUBBLE_GAP)
        self.bubble.setFixedWidth(max(MIN_BUBBLE, min(self.natural_width(), room)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_bubble()

    def set_text(self, text: str) -> None:
        self.source = text
        self.text.setText(text + STILL_SPEAKING if self.preview else text)
        self.fit_bubble()

    def set_preview(self, on: bool) -> None:
        """A preview is the live text of a phrase that is still going on: muted, with a trailing ellipsis, until the
        final text replaces it."""
        self.preview = on
        theme.set_property(self.text, "tone", "muted" if on or self.speaker == TYPED else None)
        self.set_text(self.source)

    def set_translation(self, text: str, language: str) -> None:
        self.translation = text
        self.pending = False
        self.block.set_language(language)
        self.block.set_text(text)
        self.fit_bubble()

    def set_pending(self, language: str) -> None:
        self.pending = True
        self.block.set_language(language)
        self.block.set_pending()

    def clear_pending(self) -> None:
        self.pending = False

    def show_translation(self, on: bool) -> None:
        self.block.setVisible(on and (bool(self.translation) or self.pending))
        self.fit_bubble()


class TranscriptPanel(QWidget):
    copy_clicked = Signal()
    rename_voice = Signal(str)
    save_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.lines: list[Line] = []
        self.previews: dict[str, Line] = {}
        self.finished_phrases: deque[str] = deque(maxlen=FINISHED_PHRASES)
        self.translations_on = False
        self.collapsed = False
        self.stick = True
        self.toggle = button("Transcript", "ghost", "chevron-down", "Collapse the transcript to the last lines",
                             height=theme.SMALL_HEIGHT)
        theme.set_font(self.toggle, "strong")
        self.toggle.clicked.connect(lambda checked=False: self.set_collapsed(not self.collapsed))
        self.count = label("", "caption", "muted")
        self.copy = button("Copy", "ghost", "copy", "Copy the transcript in the original language (Ctrl+Shift+C)",
                           height=theme.SMALL_HEIGHT)
        self.save = button("Save…", "ghost", "download", "Save the transcript to a file", height=theme.SMALL_HEIGHT)
        self.copy.clicked.connect(lambda checked=False: self.copy_clicked.emit())
        self.save.clicked.connect(lambda checked=False: self.save_clicked.emit())
        self.empty_text = label(EMPTY, "body", "muted", wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mic = IconLabel("mic", "muted", QSize(22, 22))
        self.empty = QWidget()
        self.empty.setLayout(column(None, row(None, mic, None), self.empty_text, None, spacing=10,
                                    margins=(16, 12, 16, 16)))
        self.body = QWidget()
        self.body.setObjectName("scroll-body")
        self.list = QVBoxLayout(self.body)
        self.list.setContentsMargins(16, 4, 14, 10)
        self.list.setSpacing(2)
        self.list.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        self.scroll.verticalScrollBar().valueChanged.connect(self.scrolled)
        self.scroll.verticalScrollBar().rangeChanged.connect(self.range_changed)
        frame = card()
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(6, 6, 6, 4)
        inner.setSpacing(0)
        inner.addLayout(row(self.toggle, self.count, None, self.copy, self.save, spacing=4))
        self.pages = QStackedWidget()
        self.pages.addWidget(self.empty)
        self.pages.addWidget(self.scroll)
        inner.addWidget(self.pages, 1)
        self.pages.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.update_count()

    def add_line(self, index: int | None, speaker: str, text: str, clock: str, start: float, pending: bool = False,
                 language: str = DEFAULT_LANGUAGE, phrase: str = "", voice: str = "", who: str = "") -> Line:
        line = self.previews.pop(phrase, None) if phrase else None
        if phrase:
            self.finished_phrases.append(phrase)
        if line is not None:
            line.index = index
            line.set_who(voice, who)
            line.set_preview(False)
            line.set_text(text)
            if pending:
                line.set_pending(language)
            line.show_translation(self.translations_on)
            self.update_count()
            return line
        line = Line(index, speaker, text, clock, start, voice, who)
        if pending:
            line.set_pending(language)
        line.show_translation(self.translations_on)
        return self.insert(line)

    def set_voice_labels(self, labels: dict[str, str]) -> None:
        for line in self.lines:
            if line.voice and line.voice in labels:
                line.set_who(line.voice, labels[line.voice])

    def set_preview(self, speaker: str, phrase: str, text: str, clock: str, start: float) -> None:
        if not phrase or phrase in self.finished_phrases:
            return
        line = self.previews.get(phrase)
        if line is not None:
            line.set_text(text)
            return
        line = Line(None, speaker, text, clock, start)
        line.set_preview(True)
        self.previews[phrase] = line
        self.insert(line)

    def end_preview(self, phrase: str) -> None:
        self.finished_phrases.append(phrase)
        line = self.previews.pop(phrase, None)
        if line is not None and line in self.lines:
            self.lines.remove(line)
            self.list.removeWidget(line)
            line.deleteLater()
            self.update_count()

    def insert(self, line: Line) -> Line:
        line.rename.connect(self.rename_voice.emit)
        start = line.start
        position = len(self.lines)
        while position > 0 and self.lines[position - 1].start > start:
            position -= 1
        self.list.insertWidget(position, line)
        self.lines.insert(position, line)
        while len(self.lines) > MAX_LINES:
            old = self.lines.pop(0)
            self.list.removeWidget(old)
            old.deleteLater()
            for phrase in [key for key, preview in self.previews.items() if preview is old]:
                del self.previews[phrase]
        self.pages.setCurrentWidget(self.scroll)
        self.apply_collapse()
        self.update_count()
        return line

    def find(self, index: int | None, source: str = "") -> Line | None:
        for line in reversed(self.lines):
            if line.preview:
                continue
            if (index is not None and line.index == index) or (index is None and line.source == source):
                return line
        return None

    def set_translation(self, index: int | None, source: str, text: str, language: str = DEFAULT_LANGUAGE) -> None:
        line = self.find(index, source)
        if line is not None:
            line.set_translation(text, language)
            line.show_translation(self.translations_on)

    def clear_pending(self) -> None:
        for line in self.lines:
            if line.pending:
                line.clear_pending()
                line.show_translation(self.translations_on)

    def show_translations(self, on: bool) -> None:
        self.translations_on = on
        for line in self.lines:
            line.show_translation(on)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.toggle.setIcon(theme.icon("chevron-right" if collapsed else "chevron-down", "text"))
        self.toggle.setToolTip("Show the whole transcript" if collapsed else "Collapse the transcript to the last lines")
        self.apply_collapse()

    def apply_collapse(self) -> None:
        for number, line in enumerate(self.lines):
            line.setVisible(not self.collapsed or number >= len(self.lines) - COLLAPSED_LINES)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if self.collapsed else
                                               Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum if self.collapsed else
                           QSizePolicy.Policy.Expanding)
        self.pages.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred if self.collapsed else
                                 QSizePolicy.Policy.Ignored)
        self.fit()
        if self.stick:
            QTimer.singleShot(0, self.to_bottom)

    def fit(self) -> None:
        if self.collapsed:
            width = self.scroll.viewport().width()
            height = self.list.heightForWidth(width) if self.list.hasHeightForWidth() else self.body.sizeHint().height()
            self.scroll.setFixedHeight(max(height, 0))
        else:
            self.scroll.setMinimumHeight(0)
            self.scroll.setMaximumHeight(MAX_HEIGHT)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.collapsed:
            self.fit()

    def sizeHint(self) -> QSize:
        return QSize(400, 240)

    def update_count(self) -> None:
        final = sum(not line.preview for line in self.lines)
        self.count.setText(f"{final} line{'' if final == 1 else 's'}" if final else "")
        self.copy.setEnabled(bool(final))
        self.save.setEnabled(bool(final))

    def scrolled(self, value: int) -> None:
        bar = self.scroll.verticalScrollBar()
        self.stick = value >= bar.maximum() - 4

    def range_changed(self, low: int, high: int) -> None:
        if self.stick:
            self.scroll.verticalScrollBar().setValue(high)

    def to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def plain_text(self) -> str:
        return "\n".join(f"{line.time.text()} {line.who.text()} {line.source}" for line in self.lines
                         if not line.preview)
