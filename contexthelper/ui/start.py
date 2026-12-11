import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QItemSelectionModel, QRect, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QLineEdit, QPlainTextEdit, QSizePolicy,
                               QStackedWidget, QStyle, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from contexthelper import prompts
from contexthelper.agenda import AgendaRequest, agenda_item_key
from contexthelper.config import Settings
from contexthelper.engine.base import AgentEngine, SessionInfo
from contexthelper.meeting import day_name
from contexthelper.ui import theme
from contexthelper.ui.background import Background
from contexthelper.ui.icon import app_icon
from contexthelper.ui.widgets import (Banner, ComboBox, IconLabel, Segmented, bar, button, card, column,
                                      icon_button, label, row)

log = logging.getLogger(__name__)

WORK, GENERAL = "work", "general"
REVIEW, NORMAL = "review", "normal"  # the model roles: the strong model for my work, the normal one otherwise
FULL, FAST = "full", "fast"
SYSTEM, FILES = "system", "files"
KINDS = [(WORK, "My work", "code-xml"), (GENERAL, "General", "globe")]
ENGINE_TIP = "The assistant that forks your session and answers: each runs on its own subscription"
ANSWERS = [(FULL, "Full", None), (FAST, "Fast", "zap")]
ANSWER_TIPS = {FULL: "The assistant answers questions, adds comments and suggests the next step",
               FAST: "For quick questions, like an interview: only questions get an answer, a short one, sent sooner"}
AUDIO = [(SYSTEM, "System sound + microphone"), (FILES, "Test with WAV files…")]
LOADING = "Loading sessions…"
PREPARE_TEXT = "Prepare && start"
PREPARE_TIP = "Fork the session, prepare a short brief and start listening"
START_TEXT = "Start without context"
START_TIP = ("A general meeting: the assistant does not read the selected session or your code; it answers "
             "from general knowledge")
GENERAL_START_TEXT = "Start"
GENERAL_START_TIP = "Start listening; the assistant answers from general knowledge"
GENERAL_NOTE = ("The assistant answers from general knowledge. It does not see your code, files or working "
                "sessions. Typed notes and screenshots still work.")
NO_SESSION = "Pick a working session first."
IMPORTED_GROUP = "From another computer"
IMPORTED_GROUP_TIP = ("Sessions copied from another computer, picked up by themselves from {folders}, and a newer copy "
                      "too. The assistant knows their conversation, not their code")
FOUND_ONE = "“{title}” from another computer is in the list now."
FOUND_MANY = "{count} sessions from another computer are in the list now."
IMPORT_SYNC_MS = 60_000  # a session copied to, or changed in, a watched folder shows up within a minute
AGENDA_PLACEHOLDER = "What to go through: questions or topics, one per line (optional)"
AGENDA_TIP = ("Your agenda for this call, one item per line. During the call the assistant shows what to ask next and "
              "marks each item covered, partly covered with the questions still open, or not discussed.")
AGENDA_LINES = 3
AGENDA_MIN_LINES = 2
GENERAL_KEY = "general"
MAX_SAVED_AGENDAS = 20
SESSION_ROLE = Qt.ItemDataRole.UserRole
COUNT_ROLE = Qt.ItemDataRole.UserRole + 1
PATH_ROLE = Qt.ItemDataRole.UserRole + 2
TIME_ROLE = Qt.ItemDataRole.UserRole + 3
ENGINE_ROLE = Qt.ItemDataRole.UserRole + 4
RECENT_ROLE = Qt.ItemDataRole.UserRole + 5
WEEK_DAYS = 7
RECENT = timedelta(days=WEEK_DAYS)
PROJECT_HEIGHT = 36
SESSION_HEIGHT = 40
TEXT_LEFT = 38
CHEVRON_LEFT = 14
ROW_INSET = 6
BAR_WIDTH = 3
GAP = 10
LABEL_WIDTH = 104
TEXT_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT_ALIGN = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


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
        return QSize(option.rect.width(), SESSION_HEIGHT if index.data(SESSION_ROLE) else PROJECT_HEIGHT)

    def paint(self, painter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if index.data(SESSION_ROLE) is None:
            self.paint_project(painter, option, index, hovered)
        else:
            self.paint_session(painter, option, index, hovered, bool(option.state & QStyle.StateFlag.State_Selected))
        painter.restore()

    def paint_project(self, painter, option, index, hovered: bool) -> None:
        rect = option.rect
        box = QRectF(rect.adjusted(ROW_INSET, 2, -ROW_INSET, -2))
        if hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("surface_2"))
            painter.drawRoundedRect(box, 8, 8)
        expanded = option.widget.isExpanded(index)
        chevron = QRect(rect.left() + CHEVRON_LEFT, rect.center().y() - 8, 16, 16)
        theme.icon("chevron-down" if expanded else "chevron-right", "muted").paint(painter, chevron)
        strong, caption = theme.font("strong"), theme.font("caption")
        heavy, small = QFontMetrics(strong), QFontMetrics(caption)
        text = QRect(rect.left() + TEXT_LEFT, rect.top(), rect.width() - TEXT_LEFT - 16, rect.height())
        count = index.data(COUNT_ROLE) or ""
        name = heavy.elidedText(index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight,
                                text.width() - small.horizontalAdvance(count) - GAP)
        painter.setFont(strong)
        painter.setPen(theme.color("text"))
        painter.drawText(text, TEXT_ALIGN, name)
        text.setLeft(text.left() + heavy.horizontalAdvance(name) + GAP)
        painter.setFont(caption)
        painter.setPen(theme.color("muted"))
        painter.drawText(text, TEXT_ALIGN, count)
        text.setLeft(text.left() + small.horizontalAdvance(count) + GAP)
        painter.drawText(text, TEXT_ALIGN, small.elidedText(str(index.data(PATH_ROLE) or ""),
                                                            Qt.TextElideMode.ElideMiddle, text.width()))

    def paint_session(self, painter, option, index, hovered: bool, selected: bool) -> None:
        rect = option.rect
        box = QRectF(rect.adjusted(ROW_INSET, 2, -ROW_INSET, -2))
        painter.setPen(Qt.PenStyle.NoPen)
        if selected:
            painter.setBrush(theme.color("accent_tint"))
            painter.drawRoundedRect(box, 8, 8)
            painter.setBrush(theme.color("accent"))
            painter.drawRoundedRect(QRectF(box.left() + 4, box.top() + 9, BAR_WIDTH, box.height() - 18), 1.5, 1.5)
        elif hovered:
            painter.setBrush(theme.color("surface_2"))
            painter.drawRoundedRect(box, 8, 8)
        caption = theme.font("caption")
        small = QFontMetrics(caption)
        text = QRect(rect.left() + TEXT_LEFT, rect.top(), rect.width() - TEXT_LEFT - 18, rect.height())
        when = index.data(TIME_ROLE) or ""
        painter.setFont(caption)
        painter.setPen(theme.color("muted"))
        painter.drawText(text, RIGHT_ALIGN, when)
        text.setRight(text.right() - small.horizontalAdvance(when) - GAP)
        engine = index.data(ENGINE_ROLE)
        if engine:
            width = small.horizontalAdvance(engine) + 14
            pill = QRectF(text.right() - width, rect.center().y() - 10, width, 20)
            painter.setBrush(theme.color("surface_2"))
            painter.drawRoundedRect(pill, 10, 10)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, engine)
            text.setRight(int(pill.left()) - GAP)
        body = theme.font("strong" if selected else "body")
        painter.setFont(body)
        painter.setPen(theme.color("text"))
        painter.drawText(text, TEXT_ALIGN, QFontMetrics(body).elidedText(
            index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight, text.width()))


class SessionTree(QTreeWidget):
    def selectionCommand(self, index, event=None):
        if index.isValid() and not index.parent().isValid():
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(index, event)


class StartView(QWidget):
    begin = Signal(bool)
    begin_general = Signal()
    settings_clicked = Signal()
    history_clicked = Signal()

    def __init__(self, settings: Settings, engine: AgentEngine, parent=None, engines: dict | None = None,
                 now: Callable[[], datetime] = datetime.now):
        super().__init__(parent)
        self.setObjectName("screen")
        self.settings = settings
        self.engine = engine
        self.engines = engines or {engine.name: engine}
        self.now = now
        self.sessions: list[SessionInfo] = []
        self.wanted_session = ""
        self.limit_text = ""
        self.loading = False
        self.syncing = False
        self.import_timer = QTimer(self)
        self.import_timer.setInterval(IMPORT_SYNC_MS)
        self.import_timer.timeout.connect(self.sync_imports)
        self.import_timer.start()
        self.models = self.engine_models()

        logo = IconLabel(app_icon(), size=QSize(28, 28))
        title = label("ContextHelper", "subtitle")
        self.settings_button = button("Settings", "ghost", "settings", "OpenAI key, assistant and your names")
        self.settings_button.clicked.connect(lambda checked=False: self.settings_clicked.emit())
        self.update_button = button("Update", "primary", "download", "Install the new version",
                                    height=theme.BUTTON_HEIGHT)
        self.update_button.hide()
        self.history_button = button("History", "ghost", "clock", "Past meetings: summaries, transcripts and saved voices")
        self.history_button.clicked.connect(lambda checked=False: self.history_clicked.emit())
        self.key_banner = Banner(closable=False)
        self.key_banner.action.connect(self.settings_clicked.emit)
        self.message = Banner()
        self.update_banner = Banner()

        question = label("What is this meeting about?", "strong")
        self.assistant = Segmented([(name, getattr(item, "label", name.title()), None)
                                    for name, item in self.engines.items()])
        self.assistant.set_value(engine.name)
        self.assistant.setToolTip(ENGINE_TIP)
        self.assistant.setVisible(len(self.engines) > 1)
        self.assistant.changed.connect(self.engine_changed)
        self.kind = Segmented(KINDS)
        self.kind.buttons[WORK].setToolTip("Fork one of your working sessions (read-only) so the assistant can check "
                                           "its answers against your code")
        self.kind.buttons[GENERAL].setToolTip("No working session: the assistant answers from general knowledge")
        self.kind.changed.connect(self.kind_changed)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Search sessions by title, project folder or id")
        self.filter.setClearButtonEnabled(True)
        self.filter.addAction(theme.icon("search", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.filter.setFixedHeight(theme.BUTTON_HEIGHT)
        self.filter.textChanged.connect(self.apply_filter)
        self.refresh = icon_button("refresh-cw", "Reload the session list", tone="muted")
        self.refresh.clicked.connect(self.load_sessions)
        self.tree = SessionTree()
        self.tree.setColumnCount(1)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemDelegate(SessionDelegate(self.tree))
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setMouseTracking(True)
        self.tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tree.setMinimumHeight(SESSION_HEIGHT)
        self.tree.itemClicked.connect(self.item_clicked)
        self.tree.itemDoubleClicked.connect(self.item_double_clicked)
        self.tree.itemSelectionChanged.connect(self.selection_changed)
        self.tree.itemActivated.connect(self.item_double_clicked)
        tree_card = card()
        tree_layout = QVBoxLayout(tree_card)
        tree_layout.setContentsMargins(1, 6, 1, 6)
        tree_layout.addWidget(self.tree)
        self.count = label("", "caption", "muted")
        self.headless = QCheckBox("Show headless sessions")
        self.headless.setProperty("tone", "muted")
        theme.set_font(self.headless, "caption")
        self.headless.setToolTip("Also list sessions started without a window, for example by scripts or reviews")
        self.headless.toggled.connect(self.load_sessions)
        work = QWidget()
        work.setLayout(column(row(self.filter, self.refresh), tree_card,
                              row(self.count, None, self.headless), spacing=10))
        general = card()
        general.setLayout(row(IconLabel("globe", "accent_text", QSize(20, 20)), label(GENERAL_NOTE, wrap=True),
                              spacing=14, margins=(18, 16, 18, 16)))
        general.layout().setAlignment(Qt.AlignmentFlag.AlignTop)
        general_page = QWidget()
        general_page.setLayout(column(general))
        self.pages = QStackedWidget()
        self.pages.addWidget(work)
        self.pages.addWidget(general_page)

        self.agendas: dict[str, list[str]] = {}
        self.agenda_key = ""
        self.agenda_context = (engine.name, "")
        self.agenda_request: AgendaRequest | None = None
        self.generated_agendas: dict[tuple[str, str], dict[str, tuple[str, list[str]]]] = {}
        self.agenda_edit = QPlainTextEdit()
        self.agenda_edit.setPlaceholderText(AGENDA_PLACEHOLDER)
        self.agenda_edit.setToolTip(AGENDA_TIP)
        self.agenda_edit.setTabChangesFocus(True)
        self.agenda_edit.document().setDocumentMargin(6)
        spacing = self.agenda_edit.fontMetrics().lineSpacing()
        self.agenda_edit.setMinimumHeight(round(spacing * AGENDA_MIN_LINES) + 18)
        self.agenda_edit.setMaximumHeight(round(spacing * AGENDA_LINES) + 18)
        self.generate_agenda_button = button("Generate agenda", "secondary", "sparkles",
                                             "Suggest topics for the call and append them to your agenda",
                                             height=theme.SMALL_HEIGHT)
        self.generate_agenda_button.clicked.connect(self.generate_agenda)
        self.agenda_feedback = label("", "caption", "muted", wrap=True)
        self.agenda_feedback.hide()
        self.answers = Segmented(ANSWERS)
        for value, tip in ANSWER_TIPS.items():
            self.answers.buttons[value].setToolTip(tip)
        self.audio = ComboBox()
        for value, text in AUDIO:
            self.audio.addItem(text, value)
        self.audio.currentIndexChanged.connect(self.update_files)
        self.me_file = QLineEdit()
        self.me_file.setPlaceholderText("Microphone WAV (me)")
        self.them_file = QLineEdit()
        self.them_file.setPlaceholderText("Other side WAV (them)")
        self.me_browse = button("Browse…", "secondary", tooltip="Pick a WAV file")
        self.them_browse = button("Browse…", "secondary", tooltip="Pick a WAV file")
        for edit in (self.me_file, self.them_file):
            edit.setFixedHeight(theme.BUTTON_HEIGHT)
        self.me_browse.clicked.connect(lambda checked=False: self.browse(self.me_file))
        self.them_browse.clicked.connect(lambda checked=False: self.browse(self.them_file))
        self.me_row = QWidget()
        self.me_row.setLayout(row(self.me_file, self.me_browse))
        self.them_row = QWidget()
        self.them_row.setLayout(row(self.them_file, self.them_browse))
        self.me_label = label("Me", tone="muted")
        self.them_label = label("Them", tone="muted")
        form = QGridLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setColumnMinimumWidth(0, LABEL_WIDTH)
        form.setColumnStretch(1, 1)
        agenda_label = label("Agenda", tone="muted")
        agenda_label.setContentsMargins(0, 7, 0, 0)
        editor = column(row(self.agenda_edit, column(self.generate_agenda_button, None)), self.agenda_feedback,
                        spacing=4)
        for number, (text, field) in enumerate(((agenda_label, editor),
                                                ("Answers", row(self.answers, None)),
                                                ("Audio", row(self.audio, None)),
                                                (self.me_label, self.me_row), (self.them_label, self.them_row))):
            form.addWidget(label(text, tone="muted") if isinstance(text, str) else text, number, 0,
                           Qt.AlignmentFlag.AlignTop if field is editor else Qt.AlignmentFlag.AlignVCenter)
            if isinstance(field, QWidget):
                form.addWidget(field, number, 1)
            else:
                form.addLayout(field, number, 1)

        self.model_line = label("", "caption", "muted")
        self.model_line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.secondary = button(START_TEXT, "secondary", tooltip=START_TIP)
        self.primary = button(PREPARE_TEXT, "primary", "play", PREPARE_TIP)
        self.secondary.clicked.connect(lambda checked=False: self.begin_general.emit())
        self.primary.clicked.connect(lambda checked=False: self.begin.emit(self.kind.value() == WORK))
        bottom = bar("bottom")
        bottom.setLayout(row(self.model_line, None, self.secondary, self.primary, spacing=10,
                             margins=(24, 14, 24, 14)))
        bottom.layout().setStretch(0, 1)

        body = column(row(logo, title, None, self.update_button, self.history_button, self.settings_button, spacing=10), 4, self.key_banner, self.update_banner, self.message,
                      row(question, None, self.assistant, self.kind), self.pages, form, spacing=14,
                      margins=(24, 18, 24, 18))
        self.filler = QWidget()
        self.filler.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        body.addWidget(self.filler, 1)
        self.body = body
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addWidget(bottom)
        buttons = list(self.assistant.buttons.values())
        for first, second in zip(buttons, buttons[1:] + [self.kind.buttons[WORK]]):
            self.setTabOrder(first, second)
        self.setTabOrder(self.kind.buttons[WORK], self.kind.buttons[GENERAL])
        for first, second in ((self.kind.buttons[GENERAL], self.filter), (self.filter, self.refresh),
                              (self.refresh, self.tree), (self.tree, self.headless),
                              (self.headless, self.agenda_edit),
                              (self.agenda_edit, self.generate_agenda_button),
                              (self.generate_agenda_button, self.answers.buttons[FULL]),
                              (self.answers.buttons[FULL], self.answers.buttons[FAST]),
                              (self.answers.buttons[FAST], self.audio), (self.audio, self.me_file),
                              (self.me_file, self.me_browse), (self.me_browse, self.them_file),
                              (self.them_file, self.them_browse), (self.them_browse, self.secondary),
                              (self.secondary, self.primary)):
            self.setTabOrder(first, second)
        self.update_files()
        self.kind_changed(WORK)

    def say(self, text: str) -> None:
        if text:
            self.message.show_message("danger", text)
        else:
            self.message.hide()

    def set_recognizer_problem(self, problem: str | None) -> None:
        if problem:
            self.key_banner.show_message("warning", f"Speech recognition is off: {problem}. You can still prepare "
                                                    "and type questions, but the call is not heard.", "Open settings")
        else:
            self.key_banner.hide()

    def kind_changed(self, kind: str) -> None:
        general = kind == GENERAL
        self.pages.setCurrentIndex(1 if general else 0)
        for number in range(self.pages.count()):
            self.pages.widget(number).setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
                                                    if number == self.pages.currentIndex() else
                                                    QSizePolicy.Policy.Ignored)
        self.body.setStretchFactor(self.pages, 0 if general else 1)
        self.filler.setVisible(general)
        self.secondary.setVisible(not general)
        self.primary.setText(GENERAL_START_TEXT if general else PREPARE_TEXT)
        self.primary.setToolTip(GENERAL_START_TIP if general else PREPARE_TIP)
        self.update_model_line()
        self.switch_agenda()

    def agenda_key_now(self) -> str:
        if self.is_general():
            return GENERAL_KEY
        session = self.selected_session()
        return session.id if session else ""

    def switch_agenda(self) -> None:
        key = self.agenda_key_now()
        context = self.engine.name, key
        if self.agenda_context != context:
            self.agenda_context = context
            self.cancel_agenda_generation()
        self.refresh_agenda_generation()
        if not key or key == self.agenda_key:
            return
        if self.agenda_key:
            self.agendas.pop(self.agenda_key, None)
            self.agendas[self.agenda_key] = self.agenda()
        self.agenda_key = key
        self.agenda_edit.setPlainText("\n".join(self.agendas.get(key, [])))

    def agenda(self) -> list[str]:
        lines = (" ".join(line.split()) for line in self.agenda_edit.toPlainText().splitlines())
        return [line for line in lines if line]

    def agenda_details(self) -> dict[str, tuple[str, list[str]]]:
        return self.generated_agendas.get(self.agenda_context, {})

    def refresh_agenda_generation(self) -> None:
        running = self.agenda_request is not None
        self.generate_agenda_button.setText("Generating agenda…" if running else "Generate agenda")
        self.generate_agenda_button.setEnabled(bool(self.agenda_context[1]) and not running)

    def generate_agenda(self) -> None:
        if self.agenda_request is not None or not self.agenda_context[1]:
            return
        session = None if self.is_general() else self.selected_session()
        request = AgendaRequest(self.engine, session, self.role())
        self.agenda_request = request
        self.agenda_feedback.hide()
        self.refresh_agenda_generation()
        prompt = prompts.agenda_suggest(self.settings.language, bool(session and session.imported),
                                        general=session is None, meeting=session.title if session else "",
                                        existing=tuple(self.agenda()))
        Background(self, lambda: request.run(prompt),
                   lambda suggestions, error: self.agenda_generated(request, suggestions, error))

    def agenda_generated(self, request: AgendaRequest, suggestions, error) -> None:
        if request is not self.agenda_request:
            return
        self.agenda_request = None
        self.refresh_agenda_generation()
        if error is not None:
            self.agenda_feedback.setText(str(error))
            self.agenda_feedback.show()
            return
        used = {agenda_item_key(text) for text in self.agenda()}
        added = []
        details = self.generated_agendas.setdefault(self.agenda_context, {})
        for text, ask, questions in suggestions:
            key = agenda_item_key(text)
            if key not in used:
                used.add(key)
                added.append(text)
                details[text] = (ask, questions)
        if added:
            self.agenda_edit.appendPlainText("\n".join(added))
        else:
            self.agenda_feedback.setText("No new agenda items.")
            self.agenda_feedback.show()

    def cancel_agenda_generation(self, *, background: bool = True) -> None:
        request, self.agenda_request = self.agenda_request, None
        if request is not None:
            def close_request() -> None:
                try:
                    request.close()
                except Exception:
                    log.exception("could not close the agenda request")

            if background:
                Background(self, close_request, lambda result, error: None)
            else:
                close_request()
        self.agenda_feedback.hide()
        self.refresh_agenda_generation()

    def set_limit(self, text: str) -> None:
        self.limit_text = text
        self.update_model_line()

    def update_model_line(self) -> None:
        model = self.models.get(self.role(), "")
        parts = [f"Model: {model}" if model else "", self.limit_text]
        self.model_line.setText(" · ".join(part for part in parts if part))

    def engine_models(self) -> dict[str, str]:
        return dict(getattr(self.engine, "models", None) or self.settings.models(self.engine.name))

    def engine_changed(self, name: str) -> None:
        if self.select_engine(name):
            self.settings.engine = name  # the same choice as the assistant in Settings: the next start opens with it
            try:
                self.settings.save_fields("engine")
            except (OSError, ValueError) as error:
                log.warning("could not save the assistant: %s", error)
            self.tree.clear()
            self.sessions = []
            self.load_sessions()

    def select_engine(self, name: str) -> bool:
        if name not in self.engines or name == self.engine.name:
            return False
        self.engine = self.engines[name]
        self.assistant.set_value(name)
        self.models = self.engine_models()
        self.update_model_line()
        self.switch_agenda()
        return True

    def load_sessions(self) -> None:
        self.loading = True
        self.refresh.setEnabled(False)
        self.count.setText(LOADING)
        include = self.headless.isChecked()
        engine = self.engine
        Background(self, lambda: engine.list_sessions(include_headless=include),
                   lambda sessions, error: self.sessions_loaded(sessions, error, engine))

    def sessions_loaded(self, sessions, error, engine=None) -> None:
        if engine is not None and engine is not self.engine:
            return  # the list of the assistant that was chosen before
        self.loading = False
        self.refresh.setEnabled(self.tree.isEnabled())
        if error is not None:
            self.count.setText("")
            self.say(f"Could not list your sessions: {error}")
            return
        selected = self.selected_session()
        self.sessions = list(sessions or [])
        self.fill(selected.id if selected else self.wanted_session)
        self.sync_imports()

    def sync_imports(self) -> None:
        """Look for sessions from another computer while this screen is shown; fill the list again if one came."""
        if self.syncing or self.isHidden():
            return
        self.syncing = True
        engine = self.engine
        Background(self, engine.sync_imports, lambda copied, error: self.imports_synced(copied, error, engine))

    def imports_synced(self, copied, error, engine=None) -> None:
        self.syncing = False
        if engine is not None and engine is not self.engine:
            return  # found for the assistant that was chosen before
        if error is not None:
            log.info("could not look for sessions from another computer: %s", error)
            return
        if not copied:
            return
        known = {session.id for session in self.sessions}
        new = [session for session in copied if session.id not in known]
        if len(new) == 1:
            self.message.show_message("success", FOUND_ONE.format(title=new[0].title))
        elif new:
            self.message.show_message("success", FOUND_MANY.format(count=len(new)))
        self.load_sessions()

    def fill(self, selected_id: str | None) -> None:
        now = self.now()
        with QSignalBlocker(self.tree):
            self.tree.clear()
        engines = len({session.engine for session in self.sessions}) > 1
        chosen = None
        for folder, sessions in group_sessions(self.sessions):
            imported = sessions[0].imported
            project = QTreeWidgetItem([IMPORTED_GROUP if imported else project_name(folder)])
            project.setFlags(Qt.ItemFlag.ItemIsEnabled)
            project.setData(0, COUNT_ROLE, plural(len(sessions), "session"))
            project.setData(0, PATH_ROLE, "" if imported else str(folder))
            project.setData(0, RECENT_ROLE, now - sessions[0].updated <= RECENT)
            project.setToolTip(0, self.imported_tip() if imported else str(folder))
            for session in sessions:
                item = QTreeWidgetItem([session.title])
                item.setData(0, SESSION_ROLE, session)
                item.setData(0, TIME_ROLE, friendly_time(session.updated, now))
                item.setData(0, ENGINE_ROLE, session.engine if engines else None)
                item.setToolTip(0, f"{session.title}\n{session.id}\n{session.updated:%Y-%m-%d %H:%M}")
                project.addChild(item)
                if chosen is None or session.id == selected_id:
                    chosen = item
            self.tree.addTopLevelItem(project)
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
                session = item.data(0, SESSION_ROLE)
                text = f"{session.title} {session.project_dir} {session.id}".lower()
                item.setHidden(not all(word in text for word in words))
                if not item.isHidden():
                    shown = True
                    if first is None:
                        first = item
            project.setHidden(not shown)
            project.setExpanded(bool(words) or bool(project.data(0, RECENT_ROLE)))
        if words and first is not None and self.selected_session() is None:
            self.tree.setCurrentItem(first)
        for item in self.tree.selectedItems():
            item.parent().setExpanded(True)
            self.tree.scrollToItem(item)
        self.selection_changed()

    def item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(0, SESSION_ROLE) is None:
            item.setExpanded(not item.isExpanded())

    def item_double_clicked(self, item: QTreeWidgetItem, column: int = 0) -> None:
        if item.data(0, SESSION_ROLE) is not None:
            self.tree.setCurrentItem(item)
            self.agenda_edit.setFocus()

    def selection_changed(self) -> None:
        session = self.selected_session()
        if session is not None:
            self.wanted_session = session.id
        self.switch_agenda()

    def selected_session(self) -> SessionInfo | None:
        for item in self.tree.selectedItems():
            session = item.data(0, SESSION_ROLE)
            if session is not None and not item.isHidden():
                return session
        return None

    def is_general(self) -> bool:
        return self.kind.value() == GENERAL

    def meeting_name(self) -> str:
        """The name a meeting has until its summary names it by what it was about."""
        return day_name(self.settings.meetings_dir, self.now())

    def role(self, general: bool | None = None) -> str:
        return NORMAL if (self.is_general() if general is None else general) else REVIEW

    def fast(self) -> bool:
        return self.answers.value() == FAST

    def wav_files(self) -> tuple[Path | None, Path | None] | None:
        if self.audio.currentData() != FILES:
            return None
        return tuple(Path(edit.text().strip().strip('"')) if edit.text().strip() else None
                     for edit in (self.me_file, self.them_file))

    def imported_tip(self) -> str:
        folders = [str(Path(folder).expanduser()) for folder in self.settings.import_folders]
        return IMPORTED_GROUP_TIP.format(folders=", ".join(folders) or "no folder (import_folders is empty)")

    def browse(self, edit: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "WAV file", edit.text(), "WAV files (*.wav);;All files (*)")
        if path:
            edit.setText(str(Path(path)))

    def update_files(self) -> None:
        on = self.audio.currentData() == FILES
        for widget in (self.me_row, self.them_row, self.me_label, self.them_label):
            widget.setVisible(on)

    def saved_agendas(self) -> dict[str, list[str]]:
        agendas = {key: lines for key, lines in self.agendas.items() if key != self.agenda_key}
        if self.agenda_key:
            agendas[self.agenda_key] = self.agenda()
        kept = [(key, lines) for key, lines in agendas.items() if lines]
        return dict(kept[-MAX_SAVED_AGENDAS:])

    def choices(self) -> dict:
        session = self.selected_session()
        return {"kind": self.kind.value(), "fast": self.fast(), "audio": self.audio.currentData(),
                "session": session.id if session else self.wanted_session, "agendas": self.saved_agendas()}

    def restore(self, saved: dict) -> None:
        agendas = saved.get("agendas")
        if isinstance(agendas, dict):
            self.agendas = {key: [line for line in lines if isinstance(line, str)] for key, lines in agendas.items()
                            if isinstance(key, str) and isinstance(lines, list)}
            self.agenda_key = ""
        if saved.get("kind") in (WORK, GENERAL):
            self.kind.set_value(saved["kind"])
        if isinstance(saved.get("fast"), bool):
            self.answers.set_value(FAST if saved["fast"] else FULL)
        index = self.audio.findData(saved.get("audio"))
        if index >= 0:
            self.audio.setCurrentIndex(index)
        if isinstance(saved.get("session"), str):
            self.wanted_session = saved["session"]
        self.switch_agenda()
