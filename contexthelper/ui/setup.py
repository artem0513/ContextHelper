import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QItemSelectionModel, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QRadioButton, QSizePolicy, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from contexthelper.config import Settings
from contexthelper.engine.base import AgentEngine, SessionInfo
from contexthelper.ui.background import Background
from contexthelper.ui.card import SMALL_SCALE, dim, plain_label, scaled

DEFAULT_NAME = "Meeting"
LOADING = "Loading sessions…"
NO_SESSION = "Fork: pick a session above"
START_TIP = "Start listening"
TITLE_COLUMN, ENGINE_COLUMN, TIME_COLUMN = 0, 1, 2
SESSION_ROLE = Qt.ItemDataRole.UserRole
COUNT_ROLE = Qt.ItemDataRole.UserRole + 1
PATH_ROLE = Qt.ItemDataRole.UserRole + 2
MUTED_ROLE = Qt.ItemDataRole.UserRole + 3
RECENT_ROLE = Qt.ItemDataRole.UserRole + 4
WEEK_DAYS = 7
RECENT = timedelta(days=WEEK_DAYS)
TITLE_SCALE = 1.1
SECTION_SCALE = 1.1
ROW_PADDING = 8
PROJECT_PADDING = 14
DETAIL_GAP = 10
SECTION_GAP = 10
BROWSE_WIDTH = 32
BUTTON_WIDTH = 110
TEXT_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def with_model(text: str, model: str | None) -> str:
    return f"{text} ({model})" if model else text


def plural(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def friendly_time(when: datetime, now: datetime) -> str:
    days = (now.date() - when.date()).days
    if days == 0:
        return f"today {when:%H:%M}"
    if days == 1:
        return f"yesterday {when:%H:%M}"
    if 1 < days < WEEK_DAYS:
        return f"{when:%a} {when.day} {when:%b}"
    return f"{when.day} {when:%b %Y}"


def project_name(folder: Path) -> str:
    return Path(folder).name or str(folder)


def group_sessions(sessions) -> list[tuple[Path, list[SessionInfo]]]:
    groups: dict[str, list[SessionInfo]] = {}
    for session in sorted(sessions, key=lambda s: s.updated, reverse=True):
        groups.setdefault(os.path.normcase(str(session.project_dir)).casefold(), []).append(session)
    return [(items[0].project_dir, items) for items in groups.values()]


class SessionDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        size = super().sizeHint(option, index)
        padding = PROJECT_PADDING if index.data(COUNT_ROLE) else ROW_PADDING
        return QSize(size.width(), size.height() + padding)

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        if index.data(MUTED_ROLE):
            option.palette.setColor(QPalette.ColorRole.Text, option.palette.color(QPalette.ColorRole.PlaceholderText))

    def paint(self, painter, option, index) -> None:
        count = index.data(COUNT_ROLE)
        if not count:
            super().paint(painter, option, index)
            return
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        name, option.text = option.text, ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        bold = QFont(option.font)
        bold.setBold(True)
        heavy, plain = QFontMetrics(bold), QFontMetrics(option.font)
        count_width = plain.horizontalAdvance(count) + DETAIL_GAP
        name = heavy.elidedText(name, Qt.TextElideMode.ElideRight, rect.width() - count_width)
        painter.save()
        painter.setFont(bold)
        painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        painter.drawText(rect, TEXT_ALIGN, name)
        rect.setLeft(rect.left() + heavy.horizontalAdvance(name) + DETAIL_GAP)
        painter.setFont(option.font)
        painter.setPen(option.palette.color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(rect, TEXT_ALIGN, count)
        rect.setLeft(rect.left() + count_width)
        painter.drawText(rect, TEXT_ALIGN, plain.elidedText(f"·  {index.data(PATH_ROLE)}",
                                                            Qt.TextElideMode.ElideMiddle, rect.width()))
        painter.restore()


class SessionTree(QTreeWidget):
    def selectionCommand(self, index, event=None):
        if index.isValid() and not index.parent().isValid():
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(index, event)


class ForkLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parts = (NO_SESSION, "", "")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    @property
    def full_text(self) -> str:
        return "".join(self.parts)

    def show_session(self, session: SessionInfo | None) -> None:
        if session is None:
            self.parts = (NO_SESSION, "", "")
            self.setToolTip("")
        else:
            self.parts = ("Fork: ", session.title, f" — {project_name(session.project_dir)}")
            self.setToolTip(f"{session.title}\n{session.project_dir}\n{session.id}")
        dim(self, session is None)
        self.elide()

    def elide(self) -> None:
        prefix, title, suffix = self.parts
        metrics = self.fontMetrics()
        room = max(0, self.contentsRect().width() - metrics.horizontalAdvance(prefix + suffix))
        self.setText(prefix + metrics.elidedText(title, Qt.TextElideMode.ElideRight, room) + suffix)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.elide()


class SetupView(QWidget):
    prepare_clicked = Signal()
    start_clicked = Signal()
    finish_clicked = Signal()
    settings_clicked = Signal()

    def __init__(self, settings: Settings, engine: AgentEngine, parent=None,
                 now: Callable[[], datetime] = datetime.now):
        super().__init__(parent)
        self.settings = settings
        self.engine = engine
        self.now = now
        self.sessions: list[SessionInfo] = []
        models = settings.models(engine.name)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Search by title, project folder or id")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(self.load_sessions)
        self.tree = SessionTree()
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setItemDelegate(SessionDelegate(self.tree))
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setExpandsOnDoubleClick(False)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(TITLE_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(ENGINE_COLUMN, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(TIME_COLUMN, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemClicked.connect(self.item_clicked)
        self.tree.itemDoubleClicked.connect(self.item_double_clicked)
        self.tree.itemSelectionChanged.connect(self.update_fork)
        self.title_font = QFont(self.tree.font())
        self.title_font.setPointSizeF(self.title_font.pointSizeF() * TITLE_SCALE)
        self.small_font = QFont(self.tree.font())
        self.small_font.setPointSizeF(self.small_font.pointSizeF() * SMALL_SCALE)
        self.count = plain_label(wrap=False)
        scaled(self.count, SMALL_SCALE)
        dim(self.count, True)
        self.headless = QCheckBox("Show headless sessions")
        self.headless.setToolTip("Also list sessions started without a window, e.g. by scripts or reviews")
        scaled(self.headless, SMALL_SCALE)
        self.headless.toggled.connect(self.load_sessions)

        self.name = QLineEdit()
        self.name.setPlaceholderText(DEFAULT_NAME)
        self.normal = QRadioButton(with_model("Normal", models.get("normal")))
        self.review = QRadioButton(with_model("Review: defending my code", models.get("review")))
        self.review.setChecked(True)
        self.system = QRadioButton("System sound + microphone")
        self.files = QRadioButton("Two WAV files (test)")
        self.system.setChecked(True)
        self.files.toggled.connect(self.update_files)
        for first, second in ((self.normal, self.review), (self.system, self.files)):
            group = QButtonGroup(self)
            group.addButton(first)
            group.addButton(second)
        self.me_file = QLineEdit()
        self.me_file.setPlaceholderText("microphone WAV")
        self.them_file = QLineEdit()
        self.them_file.setPlaceholderText("other side WAV")
        self.me_browse = QPushButton("…")
        self.them_browse = QPushButton("…")
        for button in (self.me_browse, self.them_browse):
            button.setFixedWidth(BROWSE_WIDTH)
            button.setToolTip("Pick a WAV file")
        self.me_browse.clicked.connect(lambda checked=False: self.browse(self.me_file))
        self.them_browse.clicked.connect(lambda checked=False: self.browse(self.them_file))
        self.me_row = self.row(self.me_file, self.me_browse)
        self.them_row = self.row(self.them_file, self.them_browse)

        self.prepare = QPushButton("Prepare")
        self.prepare.setToolTip("Fork the session and get a short brief for the call")
        self.start = QPushButton("Start")
        self.start.setToolTip(START_TIP)
        self.finish = QPushButton("Finish")
        self.finish.setToolTip("Stop, write the summary and copy it to the clipboard")
        self.prepare.clicked.connect(lambda checked=False: self.prepare_clicked.emit())
        self.start.clicked.connect(lambda checked=False: self.start_clicked.emit())
        self.finish.clicked.connect(lambda checked=False: self.finish_clicked.emit())
        self.settings_button = QPushButton("Settings…")
        self.settings_button.setToolTip("OpenAI key, assistant and your names")
        self.settings_button.clicked.connect(lambda checked=False: self.settings_clicked.emit())
        self.fork = ForkLabel()
        self.message = plain_label()

        header = QHBoxLayout()
        header.addWidget(self.section("Session to fork (read-only)", 0), 1)
        header.addWidget(self.settings_button)
        search = QHBoxLayout()
        search.addWidget(self.filter, 1)
        search.addWidget(self.refresh)
        under = QHBoxLayout()
        under.addWidget(self.count, 1)
        under.addWidget(self.headless)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.form.addRow(self.section("Meeting"))
        self.form.addRow("Name", self.name)
        self.form.addRow("Mode", self.row(self.review, self.normal))
        self.form.addRow(self.section("Audio"))
        self.form.addRow("Source", self.row(self.system, self.files))
        self.form.addRow("Me", self.me_row)
        self.form.addRow("Them", self.them_row)
        buttons = QHBoxLayout()
        for button in (self.prepare, self.start, self.finish):
            button.setMinimumWidth(BUTTON_WIDTH)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addLayout(search)
        layout.addWidget(self.tree, 1)
        layout.addLayout(under)
        layout.addLayout(self.form)
        layout.addSpacing(SECTION_GAP)
        layout.addWidget(self.fork)
        layout.addLayout(buttons)
        layout.addWidget(self.message)
        self.update_files()
        self.update_fork()

    def section(self, text: str, gap: int = SECTION_GAP) -> QLabel:
        label = plain_label(text, wrap=False)
        scaled(label, SECTION_SCALE, QFont.Weight.DemiBold)
        label.setContentsMargins(0, gap, 0, 0)
        return label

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
        self.say(LOADING)
        include = self.headless.isChecked()
        Background(self, lambda: self.engine.list_sessions(include_headless=include), self.sessions_loaded)

    def sessions_loaded(self, sessions, error) -> None:
        self.refresh.setEnabled(self.tree.isEnabled())
        if error is not None:
            self.say(f"Could not list sessions: {error}")
            return
        if self.message.text() == LOADING:
            self.say("")
        selected = self.selected_session()
        self.sessions = list(sessions or [])
        self.fill(selected.id if selected else None)

    def fill(self, selected_id: str | None) -> None:
        now = self.now()
        self.tree.clear()
        self.tree.setColumnHidden(ENGINE_COLUMN, len({session.engine for session in self.sessions}) < 2)
        chosen = None
        for folder, sessions in group_sessions(self.sessions):
            project = QTreeWidgetItem([project_name(folder)])
            project.setFlags(Qt.ItemFlag.ItemIsEnabled)
            project.setFont(TITLE_COLUMN, self.title_font)
            project.setData(TITLE_COLUMN, COUNT_ROLE, plural(len(sessions), "session"))
            project.setData(TITLE_COLUMN, PATH_ROLE, str(folder))
            project.setData(TITLE_COLUMN, RECENT_ROLE, now - sessions[0].updated <= RECENT)
            project.setToolTip(TITLE_COLUMN, str(folder))
            for session in sessions:
                item = QTreeWidgetItem([session.title, session.engine, friendly_time(session.updated, now)])
                item.setData(TITLE_COLUMN, SESSION_ROLE, session)
                item.setFont(TITLE_COLUMN, self.title_font)
                item.setToolTip(TITLE_COLUMN, f"{session.title}\n{session.id}")
                item.setFont(ENGINE_COLUMN, self.small_font)
                item.setData(ENGINE_COLUMN, MUTED_ROLE, True)
                item.setData(TIME_COLUMN, MUTED_ROLE, True)
                item.setToolTip(TIME_COLUMN, f"{session.updated:%Y-%m-%d %H:%M}")
                project.addChild(item)
                if chosen is None or session.id == selected_id:
                    chosen = item
            self.tree.addTopLevelItem(project)
            project.setFirstColumnSpanned(True)
        if chosen is not None:
            self.tree.setCurrentItem(chosen)
        self.apply_filter()
        self.count.setText(f"{plural(len(self.sessions), 'session')} in "
                           f"{plural(self.tree.topLevelItemCount(), 'project')}" if self.sessions else
                           "No sessions found")

    def apply_filter(self) -> None:
        words = self.filter.text().lower().split()
        first = None
        for number in range(self.tree.topLevelItemCount()):
            project = self.tree.topLevelItem(number)
            shown = False
            for child in range(project.childCount()):
                item = project.child(child)
                session = item.data(TITLE_COLUMN, SESSION_ROLE)
                text = f"{session.title} {session.project_dir} {session.id}".lower()
                item.setHidden(not all(word in text for word in words))
                if not item.isHidden():
                    shown = True
                    if first is None:
                        first = item
            project.setHidden(not shown)
            project.setExpanded(bool(words) or bool(project.data(TITLE_COLUMN, RECENT_ROLE)))
        if words and first is not None and self.selected_session() is None:
            self.tree.setCurrentItem(first)
        for item in self.tree.selectedItems():
            item.parent().setExpanded(True)
            self.tree.scrollToItem(item)
        self.update_fork()

    def item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(TITLE_COLUMN, SESSION_ROLE) is None:
            item.setExpanded(not item.isExpanded())

    def item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(TITLE_COLUMN, SESSION_ROLE) is not None:
            self.tree.setCurrentItem(item)
            self.name.setFocus()

    def selected_session(self) -> SessionInfo | None:
        for item in self.tree.selectedItems():
            session = item.data(TITLE_COLUMN, SESSION_ROLE)
            if session is not None and not item.isHidden():
                return session
        return None

    def update_fork(self) -> None:
        self.fork.show_session(self.selected_session())

    def meeting_name(self) -> str:
        return self.name.text().strip() or DEFAULT_NAME

    def role(self) -> str:
        return "review" if self.review.isChecked() else "normal"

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
        on = self.files.isChecked()
        for row in (self.me_row, self.them_row):
            self.form.setRowVisible(row, on)
            row.setEnabled(self.name.isEnabled())

    def lock(self, locked: bool) -> None:
        for widget in (self.tree, self.filter, self.refresh, self.name, self.normal, self.review, self.system,
                       self.files):
            widget.setEnabled(not locked)
        self.update_files()

    def set_buttons(self, prepare: bool, start: bool, finish: bool) -> None:
        self.prepare.setEnabled(prepare)
        self.start.setEnabled(start)
        self.finish.setEnabled(finish)
