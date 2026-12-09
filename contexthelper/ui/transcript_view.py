from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QGridLayout, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from contexthelper.transcript import ME, SPEAKER_LABELS, THEM, TYPED
from contexthelper.ui import theme
from contexthelper.ui.widgets import DEFAULT_LANGUAGE, IconLabel, TranslationBlock, button, card, column, label, row

MAX_LINES = 300
COLLAPSED_LINES = 3
MAX_HEIGHT = 16777215
EMPTY = "Nothing said yet. The lines of the call appear here."
TIME_WIDTH = 44
SPEAKER_TONES = {THEM: "accent", ME: "muted", TYPED: "muted"}


class Line(QWidget):
    def __init__(self, index: int | None, speaker: str, text: str, clock: str, start: float, speaker_width: int):
        super().__init__()
        self.index = index
        self.start = start
        self.speaker = speaker
        self.source = text
        self.time = label(clock, "caption", "muted")
        self.time.setFixedWidth(TIME_WIDTH)
        self.who = label(SPEAKER_LABELS.get(speaker, speaker), "strong", SPEAKER_TONES.get(speaker, "muted"))
        self.who.setFixedWidth(speaker_width)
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
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(6)
        layout.addWidget(self.time, 0, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.who, 0, 1, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.text, 0, 2)
        layout.addWidget(self.block, 1, 2)
        layout.setColumnStretch(2, 1)
        self.time.setContentsMargins(0, 2, 0, 0)

    def set_translation(self, text: str, language: str) -> None:
        self.translation = text
        self.pending = False
        self.block.set_language(language)
        self.block.set_text(text)

    def set_pending(self, language: str) -> None:
        self.pending = True
        self.block.set_language(language)
        self.block.set_pending()

    def clear_pending(self) -> None:
        self.pending = False

    def show_translation(self, on: bool) -> None:
        self.block.setVisible(on and (bool(self.translation) or self.pending))


class TranscriptPanel(QWidget):
    copy_clicked = Signal()
    save_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.lines: list[Line] = []
        self.translations_on = False
        self.collapsed = False
        self.stick = True
        speaker_font = QFontMetrics(theme.font("strong"))
        self.speaker_width = max(speaker_font.horizontalAdvance(text) for text in SPEAKER_LABELS.values()) + 6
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
                 language: str = DEFAULT_LANGUAGE) -> Line:
        line = Line(index, speaker, text, clock, start, self.speaker_width)
        if pending:
            line.set_pending(language)
        line.show_translation(self.translations_on)
        position = len(self.lines)
        while position > 0 and self.lines[position - 1].start > start:
            position -= 1
        self.list.insertWidget(position, line)
        self.lines.insert(position, line)
        while len(self.lines) > MAX_LINES:
            old = self.lines.pop(0)
            self.list.removeWidget(old)
            old.deleteLater()
        self.pages.setCurrentWidget(self.scroll)
        self.apply_collapse()
        self.update_count()
        return line

    def find(self, index: int | None, source: str = "") -> Line | None:
        for line in reversed(self.lines):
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
        self.count.setText(f"{len(self.lines)} line{'' if len(self.lines) == 1 else 's'}" if self.lines else "")
        self.copy.setEnabled(bool(self.lines))
        self.save.setEnabled(bool(self.lines))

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
        return "\n".join(f"{line.time.text()} {line.who.text()} {line.source}" for line in self.lines)
