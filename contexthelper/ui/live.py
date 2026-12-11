from datetime import datetime

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QInputDialog, QMenu, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from contexthelper.events import Event
from contexthelper.meeting import Meeting
from contexthelper.prompts import GENERAL_SOURCE, REQUESTS, TRANSLATION_LANGUAGES, parse_hint
from contexthelper.transcript import THEM
from contexthelper.translation import mostly_latin
from contexthelper.triggers import ACTIVE, ASKED, ATTENTION, PASSIVE
from contexthelper.ui import theme
from contexthelper.ui.agenda_view import AgendaPanel
from contexthelper.ui.background import Background
from contexthelper.ui.composer import Composer, image_files
from contexthelper.ui.dialogs import ConfirmDialog
from contexthelper.ui.hint_history import Hint, HintNavigation
from contexthelper.ui.transcript_view import TranscriptPanel
from contexthelper.ui.widgets import (LANGUAGE_CODES, Banner, Dot, ElidedLabel, IconLabel, LinesLabel, Stripe,
                                      TranslationBlock, bar, button, card, chip, icon_button, label, row, set_chip,
                                      set_tone)

NORMAL = "normal"
HOTKEY_ACTIONS = ("ask_now", "toggle_active", "ask_hard", "not_for_me")
SOURCE_LABELS = {"log": "From the decision log", "code": "From the code", GENERAL_SOURCE: "General knowledge"}
SOURCE_ICONS = {"log": "notebook-pen", "code": "code-xml", GENERAL_SOURCE: "globe"}
NO_CONTEXT = "No context"
NO_CONTEXT_TIP = "General meeting: the assistant does not read any working session or your code"
CONTEXT_CHARS = 28
STATUS_WORDS = {"listening", "stopped", "finished", "discarded", "translation on", "translation off"}
BUSY_TEXT = {"prepare": "Preparing the brief…", "summary": "Writing the summary…",
             "agenda": "Preparing your questions…", "next": "Finding the next question…"}
SUGGEST_TIP = "Suggest topics for the call and append them to your agenda"
FINISH_TITLE = "Finish the meeting?"
FINISH_TEXT = "Listening stops and the summary is written. You cannot go back to this meeting."
SILENCE_WARNING_S = 15
SILENCE_TEXT = "Nobody has spoken for {quiet}. The meeting finishes in {left} s."
KEEP_LISTENING = "Keep listening"
AUTO_FINISHED = "The meeting finished by itself after {quiet} of silence."
NEXT_TIP = "What should I ask next? The assistant suggests the one question to ask now, to move the call forward"
ACTION_LABELS = {"next_button": "What to ask next?", "hard": "Strong model", "not_me": "Not for me"}
ACTION_SPACING = 8
VOICE_NAME_PROMPT = "Who is this? Giving two labels the same name joins them."
VOICE_MEMORY_PROMPT = "ContextHelper saves a voice profile on this device to recognise them in later calls."
THINKING = "Thinking…"
IDLE_LISTENING = "Listening… I'll suggest what to say as the call goes."
IDLE_QUIET = "Not listening. Notes and screenshots still work."
IDLE_PREPARING = "Getting ready… I'll suggest what to say as the call goes."
NOTHING = "Nothing to say right now."
ASKED_FOR = (*REQUESTS, "manual", "hard")  # turns the owner asked for: an empty answer to one of them is shown
ASKED_TITLE = "You are being asked"
ERROR_PREFIXES = {"agent": "The assistant had a problem", "audio": "Audio problem", "translation": "Translation failed",
                  "prepare": "Could not prepare the brief", "finish": "Could not finish", "image": "Image",
                  "screenshot": "Screenshot", "filter": "The relevance check failed",
                  "summary of the passive part": "Could not summarize the earlier part",
                  "meeting": "Something went wrong", "agenda": "Could not check the answer"}
AGENT_ERROR = "agent"
TRANSLATION_ERROR = "translation"
PREPARE_ERROR = "prepare"
LANGUAGE_NAMES = {"ru": "Russian", "uk": "Українська"}
ECHO_HINT = "Your microphone hears the call. Duplicates are removed; headphones give cleaner results."
LIMIT_NAMES = {"five_hour": "5-hour", "seven_day": "7-day", "seven_day_opus": "7-day Opus",
               "seven_day_sonnet": "7-day Sonnet"}
SAY_WORDS = 1
STREAM_TAIL = 200
FLASH_MS = 350
FLASHES = 8
STATUS_MS = 8000
TICK_MS = 1000
LINE_LIMIT = 3
KEY_HEIGHT = 20
CARD_MARGINS = (22, 16, 22, 18)
PAGE_MARGINS = (24, 16, 24, 16)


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


def limit_text(data: dict, now: datetime | None = None, resets: bool = False) -> str:
    kind = data.get("limit_kind")
    if not kind:
        return ""
    text = f"{LIMIT_NAMES.get(kind, kind.replace('_', ' '))} limit"
    if data.get("limit_utilization") is not None:
        text += f" {round(data['limit_utilization'] * 100)}%"
    elif data.get("limit_status"):
        text += f": {data['limit_status']}"
    when = reset_time(data.get("limit_resets_at"), now or datetime.now()) if resets else ""
    return text + (f", resets {when}" if when else "")


def usage_text(data: dict, now: datetime | None = None) -> str:
    turns = int(data.get("turns") or 0)
    parts = [f"{turns} turn{'' if turns == 1 else 's'}",
             f"in {short_number(data.get('input_tokens'))} / out {short_number(data.get('output_tokens'))}",
             f"cache {short_number(data.get('cache_read_tokens'))} read / "
             f"{short_number(data.get('cache_write_tokens'))} written"]
    limit = limit_text(data, now, resets=True)
    return " · ".join(parts + ([limit] if limit else []))


def usage_chip(data: dict) -> str:
    turns = int(data.get("turns") or 0)
    limit = limit_text(data)
    return f"{turns} turn{'' if turns == 1 else 's'}" + (f" · {limit}" if limit else "")


def human_error(message: str) -> tuple[str, str]:
    prefix, _, rest = message.partition(": ")
    if rest and prefix in ERROR_PREFIXES:
        return prefix, f"{ERROR_PREFIXES[prefix]}: {rest}"
    return "", message[:1].upper() + message[1:]


def elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


def duration_text(seconds: float) -> str:
    minutes, rest = divmod(max(0, int(seconds)), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


class KeyButton(QPushButton):
    def __init__(self, text: str, variant: str, icon: str, key: str, tooltip: str):
        super().__init__()
        self.setProperty("variant", variant)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(theme.BUTTON_HEIGHT)
        self.setToolTip(tooltip)
        self.setAccessibleName(text)
        self.tone = "accent" if variant == "tonal" else None
        self.icon_label = IconLabel(icon, "accent_text" if variant == "tonal" else "text")
        self.text_label = label(text, "strong" if variant == "tonal" else "body", self.tone)
        self.key = chip(key, "key", "key")
        self.key.setProperty("tone", self.tone)
        self.key.setFixedHeight(KEY_HEIGHT)
        self.key.setVisible(bool(key))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 12, 0)
        layout.setSpacing(8)
        layout.addWidget(self.icon_label)
        layout.addWidget(self.text_label)
        layout.addWidget(self.key)
        for widget in (self.icon_label, self.text_label, self.key):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setMinimumWidth(layout.sizeHint().width())

    def text(self) -> str:
        return self.text_label.text()

    def sizeHint(self) -> QSize:
        return QSize(self.layout().sizeHint().width(), theme.BUTTON_HEIGHT)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            set_tone(self.text_label, self.tone if self.isEnabled() else "muted")
            set_tone(self.key, self.tone if self.isEnabled() else "muted")


class HeroCard(QFrame):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("hero")
        self.setProperty("state", NORMAL)
        self.setProperty("pulse", False)
        self.stripe = Stripe()
        self.stripe.setParent(self)
        self.say = label("SAY", "label", "accent")
        self.topic = chip("", "amber")
        self.topic.hide()
        self.reason = chip("Strong model", "accent")
        self.reason.hide()
        self.status = ElidedLabel("", "caption", "muted", Qt.TextElideMode.ElideLeft)
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.line = LinesLabel("subtitle", LINE_LIMIT, "muted")
        self.translation = TranslationBlock()
        self.translation.hide()
        self.why = ElidedLabel("", "body", "muted")
        self.source_icon = IconLabel("globe", "muted")
        self.source = label("", "caption", "muted")
        self.source_box = QFrame()
        self.source_box.setProperty("chip", "neutral")
        source_layout = QHBoxLayout(self.source_box)
        source_layout.setContentsMargins(8, 3, 10, 3)
        source_layout.setSpacing(6)
        source_layout.addWidget(self.source_icon)
        source_layout.addWidget(self.source)
        self.source_box.hide()
        self.footer = QWidget()
        self.footer.setLayout(row(self.why, self.source_box, spacing=12))
        self.footer.layout().setStretch(0, 1)
        self.footer.hide()
        self.hint_navigation = HintNavigation()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*CARD_MARGINS)
        layout.setSpacing(10)
        layout.addLayout(row(self.say, self.topic, self.reason, self.status, spacing=8))
        layout.itemAt(0).layout().setStretch(3, 1)
        layout.addWidget(self.line)
        layout.addWidget(self.translation)
        layout.addWidget(self.footer)
        layout.addWidget(self.hint_navigation, alignment=Qt.AlignmentFlag.AlignRight)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    def set_source(self, source: str | None) -> None:
        text = SOURCE_LABELS.get(source or "", "")
        self.source.setText(text)
        self.source_icon.set_icon(SOURCE_ICONS.get(source or "", "info"))
        self.source_box.setVisible(bool(text))

    def fit(self) -> None:
        if self.width() > 0:
            self.setMinimumHeight(self.heightForWidth(self.width()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.stripe.setGeometry(14, 2, self.width() - 28, self.stripe.height())
        self.fit()


    def mousePressEvent(self, event) -> None:
        self.clicked.emit()
        super().mousePressEvent(event)


class LiveView(QWidget):
    changed = Signal()
    finishing_started = Signal()
    finished = Signal(object, object)
    copy_transcript = Signal()
    save_transcript = Signal()
    mini_clicked = Signal()
    action_clicked = Signal(str)
    target_changed = Signal(str)

    def __init__(self, meeting: Meeting, keys: dict[str, str] | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("screen")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.meeting = meeting
        self.keys = keys or {}
        self.state = NORMAL
        self.mode = meeting.mode
        self.topic = ""
        self.acknowledged = False
        self.hint_after_alert = False
        self.busy = False
        self.busy_reason = ""
        self.stream = ""
        self.hints: list[Hint] = []
        self.hint_index: int | None = None
        self.empty_hint = Hint(language=meeting.translation_target)
        self.preparing = False
        self.prepared = False
        self.finishing = False
        self.closed = False
        self.locked = False
        self.brief: dict | None = None
        self.usage: dict = {}
        self.recognizer_problem = ""
        self.error_kind = ""
        self.flashes = 0
        self.flash_on = False
        self.flash_timer = QTimer(self)
        self.flash_timer.setInterval(FLASH_MS)
        self.flash_timer.timeout.connect(self.flash)
        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.setInterval(STATUS_MS)
        self.status_timer.timeout.connect(lambda: self.hero.status.set_text(self.busy_text()))
        self.clock = QTimer(self)
        self.clock.setInterval(TICK_MS)
        self.clock.timeout.connect(self.tick)
        self.build()
        self.set_mode(meeting.mode)
        self.show_target()
        self.set_translation_shown(meeting.translation_enabled)
        self.agenda.set_state(meeting.agenda_state())
        self.show_suggest()
        self.refresh()
        self.clock.start()
        self.setAcceptDrops(True)

    def context_text(self) -> str:
        session = self.meeting.session_info
        if session is None:
            return NO_CONTEXT
        title = " ".join(session.title.split())
        return "Context: " + (title if len(title) <= CONTEXT_CHARS else title[:CONTEXT_CHARS - 1] + "…")

    def context_tip(self) -> str:
        session = self.meeting.session_info
        if session is None:
            return NO_CONTEXT_TIP
        if session.imported:
            return (f"The assistant is a read-only fork of “{session.title}”, copied from another computer: it knows "
                    "that conversation but cannot read the code")
        return f"The assistant is a read-only fork of “{session.title}”\n{session.project_dir}"

    def build(self) -> None:
        self.dot = Dot("muted")
        self.state_label = label("Not listening", "strong")
        self.name = ElidedLabel(self.meeting.name, "body", "muted")
        self.name.setToolTip(str(self.meeting.folder))
        self.context = chip(self.context_text(), "neutral", "caption")
        self.context.setToolTip(self.context_tip())
        self.timer = label("00:00", "body", "muted")
        self.timer.setToolTip("Time since the meeting started")
        self.translate = button("Translate", "pill", "languages", height=theme.SMALL_HEIGHT, tone="muted")
        self.translate.setCheckable(True)
        self.translate.toggled.connect(self.translate_toggled)
        self.language = button("", "pill", "chevron-down", "Translate into Russian or Ukrainian",
                               height=theme.SMALL_HEIGHT, tone="muted")
        self.language.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.language_menu = QMenu(self)
        self.languages = QActionGroup(self)
        for code, name in LANGUAGE_NAMES.items():
            action = self.language_menu.addAction(name)
            action.setCheckable(True)
            action.setData(code)
            self.languages.addAction(action)
            action.triggered.connect(lambda checked=False, c=code: self.set_target(c))
        self.language.clicked.connect(lambda checked=False: self.language_menu.popup(
            self.language.mapToGlobal(self.language.rect().bottomLeft())))
        self.mode_pill = button("Passive", "pill", height=theme.SMALL_HEIGHT)
        self.mode_pill.setCheckable(True)
        self.mode_pill.clicked.connect(lambda checked=False: self.run("toggle_active"))
        self.mini = icon_button("picture-in-picture-2", self.tip("Mini prompter: a small window on top of the call",
                                                                 "mini"), tone="text", checkable=True)
        self.mini.clicked.connect(lambda checked=False: self.mini_clicked.emit())
        self.menu_button = icon_button("ellipsis", "More", tone="text")
        self.menu = QMenu(self)
        self.brief_action = self.menu_item("Brief…", "file-text", "brief")
        self.start_over_action = self.menu_item("Start over…", "rotate-ccw", "start_over")
        self.folder_action = self.menu_item("Open meeting folder", "folder-open", "folder")
        self.menu.addSeparator()
        self.on_top_action = self.menu_item("Keep window on top", "pin", "on_top")
        self.on_top_action.setCheckable(True)
        self.settings_action = self.menu_item("Settings…", "settings", "settings")
        self.brief_action.setEnabled(False)
        self.brief_action.setVisible(not self.meeting.is_general)
        self.menu_button.clicked.connect(self.open_menu)
        top = bar("top")
        top.setLayout(row(self.dot, self.state_label, label("·", "body", "muted"), self.name,
                          label("·", "body", "muted"), self.timer, self.context, None,
                          row(self.translate, self.language, spacing=2),
                          self.mode_pill, self.mini, self.menu_button, spacing=8, margins=(24, 10, 16, 10)))

        self.asked = Banner(closable=False)
        self.asked.action.connect(self.acknowledge)
        self.asked.mousePressEvent = lambda event: self.acknowledge()
        self.asked.setCursor(Qt.CursorShape.PointingHandCursor)
        self.notice = Banner()
        self.notice.action.connect(self.notice_action)
        self.silence_banner = Banner()
        self.silence_banner.action.connect(self.keep_listening)
        self.auto_finished = ""
        self.echo_banner = Banner()
        self.hero = HeroCard()
        self.hero.clicked.connect(self.acknowledge)
        self.hero.hint_navigation.moved.connect(self.move_hint)
        self.hero.hint_navigation.latest_clicked.connect(self.latest_hint)

        self.ask = KeyButton("What do I answer?", "tonal", "message-circle-question", self.keys.get("ask_now", ""),
                             self.tip("Ask the assistant for a line now", "ask_now"))
        self.ask.clicked.connect(lambda checked=False: self.run("ask_now"))
        models = getattr(self.meeting.engine, "models", None) or self.meeting.settings.models(self.meeting.engine.name)
        model = models.get("hard", "")
        hard_tip = f"One careful answer from the strong model ({model})" if model else \
            "One careful answer from the strong model"
        self.hard = button(ACTION_LABELS["hard"], "secondary", "sparkles", self.tip(hard_tip, "ask_hard"))
        self.hard.clicked.connect(lambda checked=False: self.run("ask_hard"))
        self.next_button = button(ACTION_LABELS["next_button"], "secondary", "lightbulb", NEXT_TIP)
        self.next_button.clicked.connect(lambda checked=False: self.run("ask_next"))
        self.not_me = button(ACTION_LABELS["not_me"], "ghost", "bell-off",
                             self.tip("Not for me: clear the alert and note it as a false alarm", "not_for_me"),
                             tone="muted")
        self.compact_actions = False
        self.action_width = (sum(getattr(self, name).sizeHint().width() for name in ACTION_LABELS)
                             + ACTION_SPACING * len(ACTION_LABELS))
        for name in ACTION_LABELS:
            getattr(self, name).setMinimumWidth(theme.BUTTON_HEIGHT)
        self.not_me.clicked.connect(lambda checked=False: self.run("not_for_me"))
        for widget in (self.hard, self.not_me):
            widget.setMinimumWidth(1)

        self.suggest_button = button("Generate agenda", "secondary", "notebook-pen", SUGGEST_TIP,
                                     height=theme.SMALL_HEIGHT)
        self.suggest_button.clicked.connect(lambda checked=False: self.suggest_agenda())
        self.suggest_feedback = label("", "caption", "muted", wrap=True)
        self.suggest_feedback.hide()
        self.suggest_box = card()
        self.suggest_box.setLayout(row(self.suggest_button, self.suggest_feedback, None, margins=(10, 8, 10, 8)))
        self.suggesting = False
        self.agenda = AgendaPanel()
        self.agenda.skipped.connect(lambda: self.agenda_action(self.meeting.agenda_skip))
        self.agenda.answered.connect(lambda item_id: self.agenda_action(self.meeting.agenda_answered, item_id))
        self.agenda.reopened.connect(lambda item_id: self.agenda_action(self.meeting.agenda_reopen, item_id))
        self.agenda.selected.connect(lambda item_id: self.agenda_action(self.meeting.agenda_select, item_id))

        self.transcript = TranscriptPanel()
        self.transcript.copy_clicked.connect(self.copy_transcript.emit)
        self.transcript.save_clicked.connect(self.save_transcript.emit)
        self.transcript.rename_voice.connect(self.rename_voice)
        self.composer = Composer(self.meeting.send_note, self.show_error)
        self.paste_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Paste), self)
        self.paste_shortcut.activated.connect(lambda: self.isVisible() and self.composer.paste())

        self.keys_label = ElidedLabel("", "caption", "muted")
        self.usage_label = chip("No answers yet", "neutral")
        self.finish_button = button("Finish meeting", "secondary", "square",
                                    "Stop listening, write the summary and copy it to the clipboard")
        self.finish_button.clicked.connect(lambda checked=False: self.request_finish())
        footer = bar("bottom")
        footer.setLayout(row(self.keys_label, self.usage_label, self.finish_button, spacing=12,
                             margins=(24, 10, 24, 10)))
        footer.layout().setStretch(0, 1)

        content = QVBoxLayout()
        content.setContentsMargins(*PAGE_MARGINS)
        content.setSpacing(12)
        content.addWidget(self.asked)
        content.addWidget(self.notice)
        content.addWidget(self.silence_banner)
        content.addWidget(self.echo_banner)
        content.addWidget(self.hero)
        content.addLayout(row(self.ask, self.next_button, self.hard, self.not_me, None, spacing=8))
        content.addSpacing(4)
        content.addWidget(self.suggest_box)
        content.addWidget(self.agenda)
        content.addWidget(self.transcript, 1)
        self.spacer = QWidget()
        self.spacer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.spacer.hide()
        content.addWidget(self.spacer, 1)
        content.addWidget(self.composer)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(top)
        layout.addLayout(content, 1)
        layout.addWidget(footer)
        self.transcript.toggle.clicked.connect(lambda checked=False: self.spacer.setVisible(self.transcript.collapsed))
        agenda = self.agenda
        for first, second in ((self.ask, self.hard), (self.hard, self.not_me), (self.not_me, self.suggest_button),
                              (self.suggest_button, agenda.answered_button),
                              (agenda.answered_button, agenda.skip_button),
                              (agenda.skip_button, agenda.toggle), (agenda.toggle, self.transcript.toggle),
                              (self.transcript.toggle, self.transcript.copy), (self.transcript.copy,
                                                                               self.transcript.save),
                              (self.transcript.save, self.composer.note), (self.composer.note,
                                                                           self.composer.shot_button),
                              (self.composer.shot_button, self.composer.attach_button),
                              (self.composer.attach_button, self.composer.send_button),
                              (self.composer.send_button, self.finish_button), (self.finish_button, self.translate),
                              (self.translate, self.language), (self.language, self.mode_pill),
                              (self.mode_pill, self.mini),
                              (self.mini, self.menu_button)):
            self.setTabOrder(first, second)

    def tip(self, text: str, action: str) -> str:
        key = self.keys.get(action)
        return f"{text} ({key})" if key else text

    def menu_item(self, text: str, icon: str, name: str) -> QAction:
        action = self.menu.addAction(theme.icon(icon, "text"), text)
        action.triggered.connect(lambda checked=False, n=name: self.action_clicked.emit(n))
        return action

    def open_menu(self) -> None:
        self.menu.popup(self.menu_button.mapToGlobal(self.menu_button.rect().bottomLeft()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_actions()

    def fit_actions(self) -> None:
        """When the action row does not fit the window, the secondary buttons show only their icons; their tooltips
        still name them. The widths with labels are measured once, so switching never resizes the window."""
        room = self.width() - PAGE_MARGINS[0] - PAGE_MARGINS[2]
        compact = self.ask.sizeHint().width() + self.action_width > room
        if compact != self.compact_actions:
            self.compact_actions = compact
            for name, label in ACTION_LABELS.items():
                getattr(self, name).setText("" if compact else label)

    def rename_voice(self, voice: str) -> None:
        if not voice or self.closed or self.finishing:
            return
        current = self.meeting.voices.name(voice)
        name = self.ask_name(current)
        if name is not None and (current or name.strip()) and not self.closed and not self.finishing:
            self.meeting.rename_voice(voice, name)

    def ask_name(self, current: str) -> str | None:
        prompt = VOICE_NAME_PROMPT
        if self.meeting.people is not None:
            prompt += "\n" + VOICE_MEMORY_PROMPT
        name, ok = QInputDialog.getText(self, "Name this voice", prompt, text=current)
        return name if ok else None

    def set_keys_text(self, text: str, tooltip: str = "") -> None:
        self.keys_label.set_text(text)
        self.keys_label.setToolTip(tooltip or text)

    def handle(self, event: Event) -> bool:
        if event.meeting_id != self.meeting.id:
            return False
        data = event.data
        kind = event.kind
        if kind == "status":
            self.show_status(data.get("text", ""))
        elif kind == "utterance":
            self.add_line(data)
        elif kind == "preview":
            start = float(data.get("start") or 0.0)
            self.transcript.set_preview(data.get("speaker", ""), data.get("phrase", ""), data.get("text", ""),
                                        self.meeting.transcript.clock(start)[:5], start)
        elif kind == "preview_end":
            self.transcript.end_preview(data.get("phrase", ""))
        elif kind == "voices":
            self.transcript.set_voice_labels(dict(data.get("labels") or {}))
        elif kind == "translation":
            self.transcript.set_translation(data.get("index"), data.get("source", ""), data.get("text", ""),
                                            data.get("language") or self.meeting.translation_target)
        elif kind == "hint_translation":
            self.hint_translated(data)
        elif kind == "mode":
            self.set_mode(data.get("mode", PASSIVE))
        elif kind == "alert":
            self.alert(data.get("level", ATTENTION), data.get("topic", ""))
        elif kind == "turn_started":
            self.start_turn(data.get("reason", ""))
        elif kind == "hint_delta":
            self.add_stream(data.get("text", ""))
        elif kind == "hint":
            self.show_hint(data)
        elif kind == "usage":
            self.set_usage(data)
        elif kind == "brief":
            self.brief = dict(data)
            self.brief_action.setEnabled(True)
            self.end_turn()
        elif kind == "summary":
            self.end_turn()
        elif kind == "agenda":
            self.agenda.set_state(data)
            if self.busy and self.busy_reason == "agenda":
                self.end_turn()
        elif kind == "agenda_suggested":
            self.suggesting = False
            message = data.get("error", "")
            self.suggest_feedback.setText(message)
            self.suggest_feedback.setVisible(bool(message))
            self.show_suggest()
        elif kind == "echo":
            self.echo_banner.show_message("info", ECHO_HINT, icon="headphones")
        elif kind == "error":
            self.show_error(data.get("message", ""))
        self.changed.emit()
        return True

    def run(self, action: str) -> None:
        if self.closed or self.finishing or self.locked:
            return
        actions = {"ask_now": self.meeting.ask_now, "toggle_active": self.meeting.toggle_active,
                   "ask_hard": self.meeting.ask_hard, "not_for_me": self.not_for_me,
                   "ask_next": self.meeting.ask_next}
        actions[action]()

    def agenda_action(self, action, *args) -> None:
        if not (self.closed or self.finishing or self.locked):
            action(*args)

    def show_status(self, text: str) -> None:
        if text in STATUS_WORDS:
            self.refresh()
            return
        self.hero.status.set_text(sentence(text))
        self.status_timer.start()

    def busy_text(self) -> str:
        if self.busy:
            return BUSY_TEXT.get(self.busy_reason, THINKING)
        return ""

    def add_line(self, data: dict) -> None:
        speaker = data.get("speaker", "")
        text = data.get("text", "")
        start = float(data.get("start") or 0.0)
        clock = self.meeting.transcript.clock(start)[:5]
        pending = self.translating(data, speaker == THEM and mostly_latin(text))
        self.transcript.add_line(data.get("index"), speaker, text, clock, start, pending,
                                 self.meeting.translation_target, data.get("phrase", ""), data.get("voice", ""),
                                 data.get("who", ""))

    def translating(self, data: dict, wanted: bool) -> bool:
        queued = data.get("translating")
        return self.meeting.translation_enabled and (wanted if queued is None else bool(queued))

    def hint_translated(self, data: dict) -> None:
        hint = next((hint for hint in reversed(self.hints) if hint.id == data.get("id")
                     and hint.say == data.get("source", hint.say)), None)
        if hint is not None:
            hint.translation = data.get("text", "")
            hint.language = data.get("language") or hint.language
            hint.pending = False
            if hint is self.current_hint:
                self.update_hero()

    def clear_hint_pending(self) -> None:
        for hint in self.hints:
            hint.pending = False

    def translate_toggled(self, on: bool) -> None:
        if self.closed or self.finishing:
            return
        if on != self.meeting.translation_enabled and not self.meeting.set_translation(on):
            self.translate.setChecked(self.meeting.translation_enabled)
            return
        if not on:
            self.transcript.clear_pending()
            self.clear_hint_pending()
        self.set_translation_shown(on)
        self.changed.emit()

    def set_target(self, code: str) -> None:
        if self.closed or self.finishing or self.locked:
            self.show_target()
            return
        if code != self.meeting.translation_target and not self.meeting.set_translation_target(code):
            self.show_target()
            return
        self.transcript.clear_pending()
        self.clear_hint_pending()
        self.show_target()
        self.update_hero()
        self.target_changed.emit(code)
        self.changed.emit()

    def show_target(self) -> None:
        code = self.meeting.translation_target
        self.language.setText(LANGUAGE_CODES.get(code, code.upper()))
        for action in self.languages.actions():
            action.setChecked(action.data() == code)
        self.translate.setToolTip(f"Translate the other side's lines and the line to say into "
                                  f"{TRANSLATION_LANGUAGES.get(code, code)}. Copy and Save keep the original language.")

    def set_translation_shown(self, on: bool) -> None:
        self.translate.blockSignals(True)
        self.translate.setChecked(on)
        self.translate.blockSignals(False)
        self.translate.setIcon(theme.icon("languages", "accent_text" if on else "muted"))
        self.transcript.show_translations(on)
        self.update_hero()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        active = mode == ACTIVE
        self.mode_pill.setText("Active" if active else "Passive")
        self.mode_pill.setChecked(active)
        self.mode_pill.setToolTip(self.tip("Active: the assistant follows the call and answers on its own. Click to "
                                           "go passive." if active else "Passive: the assistant waits until you are "
                                           "asked or your topic comes up. Click to go active.", "toggle_active"))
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
            self.restyle()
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
        theme.set_property(self.hero, "state", self.state)
        theme.set_property(self.hero, "pulse", self.state == ASKED and self.flash_on)
        topic = self.topic if self.state != NORMAL else ""
        self.hero.topic.setText(topic)
        set_chip(self.hero.topic, "danger" if self.state == ASKED else "amber")
        self.hero.topic.setVisible(bool(topic))
        if self.state == ASKED and not self.acknowledged:
            title = f"{ASKED_TITLE} — {self.topic}" if self.topic else ASKED_TITLE
            self.asked.show_message("danger", title, "Got it", "message-circle-question")
        else:
            self.asked.hide()

    def start_turn(self, reason: str) -> None:
        self.busy = True
        self.busy_reason = reason
        self.stream = ""
        self.status_timer.stop()
        self.hero.status.set_text(self.busy_text())
        self.update_hero()

    def add_stream(self, text: str) -> None:
        self.busy = True
        self.stream += text
        self.update_hero()

    def end_turn(self) -> None:
        self.busy = False
        self.busy_reason = ""
        self.stream = ""
        if not self.status_timer.isActive():
            self.hero.status.set_text("")
        self.update_hero()

    @property
    def current_hint(self) -> Hint:
        if not self.hints:
            return self.empty_hint
        return self.hints[-1 if self.hint_index is None else self.hint_index]

    @property
    def browsing_hint(self) -> bool:
        return self.hint_index is not None

    @property
    def say(self) -> str:
        return self.current_hint.say

    @property
    def source(self) -> str:
        return self.current_hint.source

    @property
    def hint_id(self) -> int | None:
        return self.current_hint.id

    @property
    def say_pending(self) -> bool:
        return self.current_hint.pending

    def newest_hint_position(self) -> int:
        return len(self.hints) - 1 + bool(self.busy and self.streamed())

    def move_hint(self, steps: int) -> None:
        if self.locked or self.closed or self.finishing or not self.hints:
            return
        newest = self.newest_hint_position()
        current = newest if self.hint_index is None else self.hint_index
        position = min(newest, max(0, current + steps))
        self.hint_index = position if position < newest else None
        self.update_hero()
        self.changed.emit()

    def latest_hint(self) -> None:
        if self.locked or self.closed or self.finishing:
            return
        self.hint_index = None
        self.update_hero()
        self.changed.emit()

    def update_hint_navigation(self, navigation: HintNavigation) -> None:
        newest = self.newest_hint_position()
        current = newest if self.hint_index is None else self.hint_index
        navigation.show_position(len(self.hints), current, newest, self.browsing_hint,
                                 not (self.locked or self.closed or self.finishing))

    def show_hint(self, data: dict) -> None:
        say = (data.get("say") or "").strip()
        if not say and data.get("reason") not in ASKED_FOR:
            self.end_turn()  # nothing for the owner on a turn they did not ask for: the screen stays as it was
            return
        self.hints.append(Hint(data.get("id"), say, (data.get("why") or "").strip(), data.get("source") or "",
                               data.get("reason") or "", language=self.meeting.translation_target,
                               pending=self.translating(data, bool(say) and mostly_latin(say, SAY_WORDS))))
        self.end_turn()
        if self.state != NORMAL:
            self.hint_after_alert = True
            if self.acknowledged:
                self.reset_alert()

    def streamed(self) -> str:
        preview = parse_hint(self.stream)[0] if self.stream else ""
        return "…" + preview[-STREAM_TAIL:] if len(preview) > STREAM_TAIL else preview

    def idle_text(self) -> str:
        if self.meeting.listening:
            return IDLE_LISTENING
        return IDLE_PREPARING if self.preparing else IDLE_QUIET

    def update_hero(self) -> None:
        hero = self.hero
        hint = self.current_hint
        waiting = self.busy and not self.browsing_hint
        preview = self.streamed() if waiting else ""
        hero.stripe.set_running(self.busy)
        if preview:
            hero.line.set_text(preview, "hero", "muted")
        elif hint.say:
            hero.line.set_text(hint.say, "hero", "muted" if waiting else "text")
        elif hint.id is not None:
            hero.line.set_text(NOTHING, "subtitle", "muted")
        else:
            hero.line.set_text(self.idle_text(), "subtitle", "muted")
        set_tone(hero.say, "accent" if hint.say and not waiting else "muted")
        hero.reason.setVisible(hint.reason == "hard")
        hero.why.set_text(hint.why)
        hero.set_source(hint.source if hint.say or hint.why else "")
        hero.footer.setVisible(bool(hint.why) or hero.source_box.isVisible())
        shown = self.translate.isChecked() and bool(hint.say) and not preview
        hero.translation.set_language(hint.language)
        if shown and hint.pending and not hint.translation:
            hero.translation.set_pending()
        else:
            hero.translation.set_text(hint.translation)
        hero.translation.setVisible(shown and bool(hint.translation or hint.pending))
        self.update_hint_navigation(hero.hint_navigation)
        hero.fit()

    def line(self) -> str:
        return self.streamed() if self.busy and not self.browsing_hint else self.say

    def ask_line(self) -> str:
        return "" if self.busy or self.say or self.browsing_hint else self.agenda.line_text()

    def show_error(self, message: str) -> None:
        kind, text = human_error(message)
        self.error_kind = kind
        if kind == TRANSLATION_ERROR:
            self.transcript.clear_pending()
            self.clear_hint_pending()
            self.update_hero()
        action = {AGENT_ERROR: "Ask again", PREPARE_ERROR: "Try again"}.get(kind, "")
        self.notice.show_message("danger", text, action)
        if self.busy and kind == AGENT_ERROR:
            self.end_turn()

    def notice_action(self) -> None:
        if self.locked:
            return
        if self.error_kind == AGENT_ERROR:
            self.notice.hide()
            self.run("ask_now")
        elif self.error_kind == PREPARE_ERROR:
            self.notice.hide()
            self.prepare()
        elif self.error_kind == "settings":
            self.action_clicked.emit("settings")
        elif self.error_kind == "start_over":
            self.action_clicked.emit("start_over")

    def set_recognizer(self, problem: str | None) -> None:
        if self.closed or self.finishing or self.meeting.listening:
            return
        if problem:
            self.error_kind = "settings"
            self.notice.show_message("warning", f"Not listening: {problem}.", "Open settings")
        elif self.error_kind == "settings":
            self.error_kind = "start_over"
            self.notice.show_message("info", "Speech recognition is ready. Start over to listen with it.",
                                     "Start over")

    def not_for_me(self) -> None:
        if self.meeting.not_for_me():
            if self.state != NORMAL:
                self.reset_alert()
        else:
            self.show_status("no alert to mark as not for me")

    def set_usage(self, data: dict) -> None:
        self.usage = dict(data)
        self.usage_label.setText(usage_chip(data))
        self.usage_label.setToolTip(f"{usage_text(data)}\nCost reported by the engine: "
                                    f"${float(data.get('cost_usd') or 0):.2f}")

    def show_suggest(self) -> None:
        shown = not (self.closed or self.finishing)
        self.suggest_box.setVisible(shown)
        self.suggest_button.setText("Generating agenda…" if self.suggesting else "Generate agenda")
        self.suggest_button.setEnabled(shown and not self.suggesting and not self.locked)

    def suggest_agenda(self) -> None:
        if self.suggesting or self.closed or self.finishing or self.locked:
            return
        self.suggest_feedback.hide()
        self.suggesting = self.meeting.suggest_agenda()
        self.show_suggest()

    def prepare(self) -> None:
        if self.preparing or self.prepared or self.finishing or self.closed:
            return
        self.preparing = True
        self.refresh()
        Background(self, self.meeting.prepare, self.prepare_done)

    def prepare_done(self, ok, error) -> None:
        self.preparing = False
        self.prepared = bool(ok)
        if error is not None:
            self.show_error(f"prepare: {error}")
        self.refresh()
        self.changed.emit()

    def start(self) -> None:
        if not self.finishing and not self.closed:
            self.meeting.start()
            self.refresh()
            self.changed.emit()

    def request_finish(self) -> None:
        if not (self.finishing or self.closed) and self.confirm_finish():
            self.finish()

    def confirm_finish(self) -> bool:
        dialog = ConfirmDialog(self, FINISH_TITLE, FINISH_TEXT, "Finish meeting", danger=False)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def finish(self) -> None:
        if self.finishing or self.closed:
            return
        self.silence_banner.hide()
        self.finishing = True
        self.set_controls(False)
        self.refresh()
        self.changed.emit()
        self.finishing_started.emit()
        Background(self, self.meeting.finish, self.finish_done)

    def finish_done(self, text, error) -> None:
        self.finishing = False
        self.closed = True
        self.clock.stop()
        self.end_turn()
        if self.state != NORMAL:
            self.reset_alert()
        self.refresh()
        self.changed.emit()
        self.finished.emit(text, error)

    def set_controls(self, enabled: bool) -> None:
        self.locked = not enabled
        for widget in (self.ask, self.next_button, self.hard, self.not_me, self.finish_button, self.mode_pill,
                       self.translate, self.language, self.suggest_button):
            widget.setEnabled(enabled)
        self.agenda.set_enabled(enabled)
        self.update_hint_navigation(self.hero.hint_navigation)
        self.start_over_action.setEnabled(enabled)
        self.show_suggest()
        self.composer.set_enabled(enabled)

    def live_state(self) -> tuple[str, str]:
        if self.closed:
            return "Finished", "muted"
        if self.finishing:
            return "Finishing…", "muted"
        if self.meeting.listening:
            return "Listening", "danger"
        if self.preparing:
            return "Preparing", "accent"
        return "Not listening", "muted"

    def refresh(self) -> None:
        self.show_suggest()
        text, tone = self.live_state()
        self.state_label.setText(text)
        self.dot.set_tone(tone)
        self.tick()
        self.update_hero()

    def tick(self) -> None:
        self.timer.setText(elapsed(self.meeting.now()))
        self.check_silence()

    def check_silence(self) -> None:
        limit = self.meeting.settings.auto_finish_silence_s
        quiet = self.meeting.quiet_seconds()
        if (not limit or quiet is None or self.closed or self.finishing or self.locked
                or not self.meeting.listening):
            self.silence_banner.hide()
            return
        left = limit - quiet
        if left <= 0:
            self.auto_finished = AUTO_FINISHED.format(quiet=duration_text(limit))
            self.finish()
        elif left <= SILENCE_WARNING_S:
            self.silence_banner.show_message("warning", SILENCE_TEXT.format(quiet=duration_text(quiet),
                                                                            left=int(left + 0.999)), KEEP_LISTENING)
        else:
            self.silence_banner.hide()

    def keep_listening(self) -> None:
        self.meeting.keep_listening()
        self.silence_banner.hide()

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if self.composer.enabled and (mime.hasImage() or image_files(mime)):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if self.composer.attach_mime(event.mimeData()):
            event.acceptProposedAction()
