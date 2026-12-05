from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QRadioButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from contexthelper.config import Settings
from contexthelper.engine.base import AgentEngine, SessionInfo
from contexthelper.ui.background import Background

COLUMNS = ("Engine", "Title", "Project folder", "Updated")
DEFAULT_NAME = "Meeting"
BROWSE_WIDTH = 32
SESSION_ROLE = Qt.ItemDataRole.UserRole


def with_model(text: str, model: str | None) -> str:
    return f"{text} ({model})" if model else text


class SetupView(QWidget):
    prepare_clicked = Signal()
    start_clicked = Signal()
    finish_clicked = Signal()

    def __init__(self, settings: Settings, engine: AgentEngine, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.engine = engine
        self.sessions: list[SessionInfo] = []
        models = settings.models(engine.name)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter sessions by title, folder or id")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(self.load_sessions)
        self.headless = QCheckBox("Show headless sessions")
        self.headless.setToolTip("Also list sessions started without a window, e.g. by scripts or reviews")
        self.headless.toggled.connect(self.load_sessions)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.filter, 1)
        filter_row.addWidget(self.headless)
        filter_row.addWidget(self.refresh)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setColumnWidth(2, 150)

        self.name = QLineEdit()
        self.name.setPlaceholderText(DEFAULT_NAME)
        self.normal = QRadioButton(with_model("Normal", models.get("normal")))
        self.review = QRadioButton(with_model("Review: defending my code", models.get("review")))
        self.normal.setChecked(True)
        self.en = QRadioButton("English only")
        self.ru = QRadioButton("Auto (Russian, Ukrainian, English)")
        self.en.setToolTip("Pin recognition to English, e.g. for a client call; avoids accented English being heard as Russian")
        self.ru.setToolTip("The recognizer detects the language of each phrase; mixed Russian, Ukrainian and English terms work")
        (self.en if settings.language == "en" else self.ru).setChecked(True)
        self.system = QRadioButton("System sound + microphone")
        self.files = QRadioButton("Two WAV files (test)")
        self.system.setChecked(True)
        self.files.toggled.connect(self.update_files)
        for first, second in ((self.normal, self.review), (self.en, self.ru), (self.system, self.files)):
            group = QButtonGroup(self)
            group.addButton(first)
            group.addButton(second)
        self.me_file = QLineEdit()
        self.me_file.setPlaceholderText("me: microphone WAV")
        self.them_file = QLineEdit()
        self.them_file.setPlaceholderText("them: other side WAV")
        self.me_browse = QPushButton("…")
        self.them_browse = QPushButton("…")
        for button in (self.me_browse, self.them_browse):
            button.setFixedWidth(BROWSE_WIDTH)
            button.setToolTip("Pick a WAV file")
        self.me_browse.clicked.connect(lambda checked=False: self.browse(self.me_file))
        self.them_browse.clicked.connect(lambda checked=False: self.browse(self.them_file))

        self.prepare = QPushButton("Prepare")
        self.prepare.setToolTip("Fork the session and get a short brief for the call")
        self.start = QPushButton("Start")
        self.start.setToolTip("Start listening")
        self.finish = QPushButton("Finish")
        self.finish.setToolTip("Stop, write the summary and copy it to the clipboard")
        self.prepare.clicked.connect(lambda checked=False: self.prepare_clicked.emit())
        self.start.clicked.connect(lambda checked=False: self.start_clicked.emit())
        self.finish.clicked.connect(lambda checked=False: self.finish_clicked.emit())
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow("Meeting", self.name)
        form.addRow("Mode", self.row(self.normal, self.review))
        form.addRow("Language", self.row(self.ru, self.en))
        form.addRow("Audio", self.row(self.system, self.files))
        form.addRow("", self.row(self.me_file, self.me_browse))
        form.addRow("", self.row(self.them_file, self.them_browse))
        buttons = QHBoxLayout()
        buttons.addWidget(self.prepare)
        buttons.addWidget(self.start)
        buttons.addWidget(self.finish)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Working session to fork (read-only)"))
        layout.addLayout(filter_row)
        layout.addWidget(self.tree, 1)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.message)
        self.update_files()

    def row(self, *widgets) -> QWidget:
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            layout.addWidget(widget, 1 if isinstance(widget, QLineEdit) else 0)
        if not any(isinstance(widget, QLineEdit) for widget in widgets):
            layout.addStretch(1)
        return box

    def say(self, text: str) -> None:
        self.message.setText(text)

    def load_sessions(self) -> None:
        self.refresh.setEnabled(False)
        self.say("Loading sessions…")
        include = self.headless.isChecked()
        Background(self, lambda: self.engine.list_sessions(include_headless=include), self.sessions_loaded)

    def sessions_loaded(self, sessions, error) -> None:
        self.refresh.setEnabled(self.tree.isEnabled())
        if error is not None:
            self.say(f"Could not list sessions: {error}")
            return
        selected = self.selected_session()
        self.sessions = list(sessions or [])
        self.tree.clear()
        for index, session in enumerate(self.sessions):
            item = QTreeWidgetItem([session.engine, session.title, str(session.project_dir),
                                    f"{session.updated:%Y-%m-%d %H:%M}"])
            item.setData(0, SESSION_ROLE, index)
            item.setToolTip(1, session.title)
            item.setToolTip(2, f"{session.project_dir}\n{session.id}")
            self.tree.addTopLevelItem(item)
            if selected is not None and session.id == selected.id:
                item.setSelected(True)
        if selected is None and self.tree.topLevelItemCount():
            self.tree.topLevelItem(0).setSelected(True)
        self.apply_filter()
        self.say(f"{len(self.sessions)} sessions" if self.sessions else "No sessions found")

    def apply_filter(self) -> None:
        words = self.filter.text().lower().split()
        for number in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(number)
            session = self.sessions[item.data(0, SESSION_ROLE)]
            text = f"{session.engine} {session.title} {session.project_dir} {session.id}".lower()
            item.setHidden(not all(word in text for word in words))

    def selected_session(self) -> SessionInfo | None:
        items = [item for item in self.tree.selectedItems() if not item.isHidden()]
        return self.sessions[items[0].data(0, SESSION_ROLE)] if items else None

    def meeting_name(self) -> str:
        return self.name.text().strip() or DEFAULT_NAME

    def role(self) -> str:
        return "review" if self.review.isChecked() else "normal"

    def language(self) -> str:
        return "en" if self.en.isChecked() else "ru"

    def wav_files(self) -> tuple[Path | None, Path | None] | None:
        if not self.files.isChecked():
            return None
        return tuple(Path(edit.text().strip().strip('"')) if edit.text().strip() else None
                     for edit in (self.me_file, self.them_file))

    def browse(self, edit: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "WAV file", edit.text(), "WAV files (*.wav);;All files (*)")
        if path:
            edit.setText(str(Path(path)))

    def update_files(self) -> None:
        on = self.files.isChecked() and self.name.isEnabled()
        for widget in (self.me_file, self.them_file, self.me_browse, self.them_browse):
            widget.setEnabled(on)

    def lock(self, locked: bool) -> None:
        for widget in (self.tree, self.filter, self.refresh, self.name, self.normal, self.review, self.en, self.ru,
                       self.system, self.files):
            widget.setEnabled(not locked)
        self.update_files()

    def set_buttons(self, prepare: bool, start: bool, finish: bool) -> None:
        self.prepare.setEnabled(prepare)
        self.start.setEnabled(start)
        self.finish.setEnabled(finish)
