import logging
import sys
from time import monotonic
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QPoint, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QMainWindow, QMessageBox, QStackedWidget,
                               QSystemTrayIcon, QWidget)

from contexthelper.audio_source import AudioSource, FileAudioSource, SystemAudioSource
from contexthelper.config import Settings
from contexthelper.engine.base import AgentEngine, SessionInfo
from contexthelper.events import Event, EventBus
from contexthelper.meeting import BAD_FILENAME, Meeting
from contexthelper.names import generate_variants, name_key
from contexthelper.prompts import TRANSLATION_LANGUAGES
from contexthelper.stt.base import Recognizer
from contexthelper.triggers import ASKED
from contexthelper.ui import theme
from contexthelper.ui.background import Background
from contexthelper.ui.dialogs import BriefDialog, ConfirmDialog, NotesDialog
from contexthelper.ui.history import HistoryView
from contexthelper.ui.hotkeys import GlobalHotkeys, key_sequence
from contexthelper.ui.icon import app_icon
from contexthelper.ui.live import HOTKEY_ACTIONS, NORMAL, SOURCE_LABELS, LiveView, limit_text
from contexthelper.ui.agenda_view import ASK
from contexthelper.ui.mini import MiniPrompter
from contexthelper.ui.start import NO_SESSION, StartView
from contexthelper.ui.summary import SummaryView
from contexthelper.version import VERSION

try:
    import winsound
except ImportError:
    winsound = None

APP_NAME = "ContextHelper"
WINDOW_SIZE = (820, 720)
MIN_SIZE = (640, 560)
NOTIFY_MS = 10000
ACTION_LABELS = {"ask_now": "answer", "toggle_active": "passive/active", "ask_hard": "strong model",
                 "not_for_me": "not for me"}
GLOBAL_ONLY_ON_WINDOWS = "global hotkeys work only on Windows"
COPY_KEY = "Ctrl+Shift+C"
MINI_KEY = "Ctrl+Shift+M"
TRANSCRIPT_SUFFIX = "-transcript.md"
TRANSCRIPT_FILTER = "Markdown (*.md);;Text files (*.txt);;All files (*)"
START_OVER_TITLE = "Start over?"
START_OVER_TEXT = "This deletes the current transcript and starts a new assistant {what}. The same settings are used."
START_OVER_FORK = {False: "fork", True: "session"}
NO_MEETING = "No meeting is running"
UPDATE_READY = "New version {version} is ready to install."
UPDATE_ACTION = "Update now"
UPDATE_BUTTON = "Update to {version}"
UPDATE_CHECK_MS = 60 * 60 * 1000  # a running app checks again every hour; GitHub allows 60 checks an hour
UPDATE_RECHECK_S = 10 * 60  # back on the start screen, it checks again when the last check is this old
UPDATE_AFTER_MEETING = "Finish the meeting first, then update."
UPDATE_LATER = "Version {version} installs by itself when you are back here after the meeting."
UPDATE_DOWNLOADING = "Downloading version {version}… {percent}%"
UPDATE_INSTALLING = "Installing version {version}. ContextHelper closes and starts again by itself."
UPDATE_MAC = "The new version is open in Finder: drag ContextHelper to Applications and replace the old one."
UPDATE_TIP = "Download and install version {version}"
WHATS_NEW = "What's new"
UPDATE_QUIT_MS = 400
log = logging.getLogger(__name__)


@dataclass
class Choices:
    general: bool
    session: SessionInfo | None
    name: str
    role: str
    wav: tuple[Path | None, Path | None] | None
    prepare: bool
    agenda: list[str] = field(default_factory=list)
    agenda_details: dict[str, tuple[str, list[str]]] = field(default_factory=dict)


def beep() -> None:
    if winsound is not None:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    else:
        QApplication.beep()


def key_name(text: str) -> str:
    return key_sequence(text).toString(QKeySequence.SequenceFormat.NativeText)


def transcript_name(meeting_name: str) -> str:
    return (BAD_FILENAME.sub("_", meeting_name).strip(" ._") or "meeting") + TRANSCRIPT_SUFFIX


def on_mac() -> bool:
    return sys.platform == "darwin"


class UpdateProgress(QObject):
    """Carries download progress from the download thread to the window."""
    changed = Signal(int, int)

    def report(self, received: int, total: int) -> None:
        self.changed.emit(received, total)


class MainWindow(QMainWindow):
    events = Signal(object)

    def __init__(self, settings: Settings, bus: EventBus, engine: AgentEngine, recognizer: Recognizer | None,
                 recognizer_error: str | None = None,
                 open_settings: Callable[[QWidget], tuple[Recognizer | None, str | None] | None] | None = None,
                 updater=None, engines: dict | None = None):
        super().__init__()
        self.updater = updater
        self.updating = False
        self.pending_update: object | None = None
        self.update_progress = UpdateProgress(self)
        self.update_progress.changed.connect(self.show_download)
        theme.ensure()
        self.settings = settings
        self.bus = bus
        self.open_settings = open_settings
        self.name_requests: set[str] = set()
        self.recognizer: Recognizer | None = None
        self.problem = ""
        self.live: LiveView | None = None
        self.choices: Choices | None = None
        self.closing = False
        self.restarting = False
        self.shortcuts: list[QShortcut] = []
        self.keys: dict[str, str] = {}
        self.keys_text = ""
        self.keys_tip = ""
        self.setWindowTitle(f"{APP_NAME} {VERSION}")
        self.setWindowIcon(app_icon())
        self.resize(*WINDOW_SIZE)

        self.start_view = StartView(settings, engine, engines=engines)
        self.start_view.begin.connect(self.begin)
        self.start_view.begin_general.connect(lambda: self.begin(False, general=True))
        self.start_view.settings_clicked.connect(self.edit_settings)
        self.start_view.settings_button.setVisible(open_settings is not None)
        self.summary_view = SummaryView()
        self.summary_view.copy_summary.connect(self.copy_summary)
        self.summary_view.copy_transcript.connect(self.copy_transcript)
        self.summary_view.save_transcript.connect(self.save_transcript)
        self.summary_view.open_folder.connect(self.open_folder)
        self.summary_view.new_meeting.connect(self.new_meeting)
        self.history_view = HistoryView(settings)
        self.history_view.back.connect(self.back_to_start)
        self.start_view.history_clicked.connect(self.show_history)
        self.stack = QStackedWidget()
        self.stack.setObjectName("screens")
        self.stack.addWidget(self.start_view)
        self.stack.addWidget(self.summary_view)
        self.stack.addWidget(self.history_view)
        self.stack.setMinimumWidth(MIN_SIZE[0])
        self.start_view.setMinimumHeight(MIN_SIZE[1])
        self.setCentralWidget(self.stack)
        self.summary_meeting: Meeting | None = None

        self.mini = MiniPrompter()
        self.mini.open_main.connect(self.answer_alert)
        self.mini.hint_navigation.moved.connect(
            lambda steps: self.live is not None and self.live.move_hint(steps))
        self.mini.hint_navigation.latest_clicked.connect(
            lambda: self.live is not None and self.live.latest_hint())
        self.mini.moved.connect(lambda point: self.remember(mini=[point.x(), point.y()]))
        self.mini.closed.connect(lambda: self.live is not None and self.live.mini.setChecked(False))

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(APP_NAME)
            self.tray.messageClicked.connect(self.answer_alert)
            self.tray.activated.connect(lambda reason: self.bring_forward())
            self.tray.show()

        self.hotkeys = GlobalHotkeys()
        QApplication.instance().installNativeEventFilter(self.hotkeys)
        self.register_hotkeys()
        for keys, action in ((COPY_KEY, self.copy_transcript), (MINI_KEY, self.toggle_mini)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(action)
        self.set_recognizer(recognizer, recognizer_error)
        self.events.connect(self.on_event, Qt.ConnectionType.QueuedConnection)
        bus.subscribe(self.events.emit)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda scheme: QTimer.singleShot(0, self.restyle))
        self.start_view.restore(settings.ui_state)
        self.start_view.load_sessions()
        self.start_view.update_banner.action.connect(self.update_now)
        self.start_view.update_banner.closed.connect(self.update_banner_closed)
        self.start_view.update_banner.link_clicked.connect(self.show_notes)
        self.start_view.update_button.clicked.connect(lambda checked=False: self.update_now())
        self.dismissed_update = ""
        self.update_checked_at: float | None = None
        self.install_later = False  # an update found at start waits for the meeting to be over
        self.ready_installer: str | None = None  # downloaded while a meeting ran: installed once it is over
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(UPDATE_CHECK_MS)
        self.update_timer.timeout.connect(self.check_for_update)
        self.update_timer.start()
        self.check_for_update(automatic=True)
        if self.open_settings is not None:
            self.expand_name()
        self.start_view.tree.setFocus()

    def check_for_update(self, automatic: bool = False) -> None:
        """automatic: the check at start, whose update installs without asking where that is allowed."""
        if self.updater is not None and self.settings.check_updates and not self.updating:
            self.update_checked_at = monotonic()
            Background(self, self.updater.check,
                       lambda update, error: self.update_checked(update, error, automatic))

    def installs_by_itself(self) -> bool:
        """A silent install exists only on Windows; on macOS the new app is dragged over the old one."""
        return self.settings.auto_update and not on_mac()

    def in_meeting(self) -> bool:
        """A meeting runs, or its summary is still on screen: no restart now."""
        return self.live is not None

    def check_again_soon(self) -> None:
        """Back on the start screen, where the offer shows: check again unless the last check was just now."""
        last = self.update_checked_at
        if last is None or monotonic() - last >= UPDATE_RECHECK_S:
            self.check_for_update()

    def update_checked(self, update, error, automatic: bool = False) -> None:
        if error is not None:
            log.info("update check failed: %s", error)
            return
        if update is None or self.updating:
            return
        self.pending_update = update
        self.show_update_button()
        if automatic and self.installs_by_itself():
            if self.in_meeting():
                self.install_later = True
                self.start_view.update_banner.show_message("update", UPDATE_LATER.format(version=update.version))
            else:
                self.update_now()
            return
        if update.version != self.dismissed_update:  # a closed banner comes back only for a newer version
            self.show_update_banner()

    def install_waiting(self) -> None:
        """Back on the start screen after a meeting: install what waited for it."""
        if self.updating or self.in_meeting():
            return
        if self.ready_installer is not None:
            installer, self.ready_installer = self.ready_installer, None
            self.updating = True
            self.show_update_button()
            self.update_downloaded(installer, None)
        elif self.install_later and self.pending_update is not None:
            self.install_later = False
            self.update_now()

    def show_update_banner(self) -> None:
        update = self.pending_update
        self.start_view.update_banner.show_message("update", UPDATE_READY.format(version=update.version),
                                                   UPDATE_ACTION, action_icon="download",
                                                   link=WHATS_NEW if update.notes.strip() else "")

    def show_update_button(self) -> None:
        update = self.pending_update
        shown = update is not None and not self.updating
        if shown:
            self.start_view.update_button.setText(UPDATE_BUTTON.format(version=update.version))
            self.start_view.update_button.setToolTip(UPDATE_TIP.format(version=update.version))
        self.start_view.update_button.setVisible(shown)

    def show_notes(self) -> None:
        update = self.pending_update
        if update is None or self.updating:
            return
        if self.notes_dialog(update).exec() == QDialog.DialogCode.Accepted:
            self.update_now()

    def notes_dialog(self, update) -> NotesDialog:
        return NotesDialog(self, update.version, update.notes)

    def update_banner_closed(self) -> None:
        if self.pending_update is not None and not self.updating:
            self.dismissed_update = self.pending_update.version

    def update_now(self) -> None:
        update = self.pending_update
        if update is None or self.updating:
            return
        if self.running():
            self.start_view.update_banner.show_message("warning", UPDATE_AFTER_MEETING, UPDATE_ACTION)
            return
        self.updating = True
        self.show_update_button()
        self.start_view.update_banner.show_message("info", UPDATE_DOWNLOADING.format(version=update.version, percent=0))
        Background(self, lambda: self.updater.download(update, progress=self.update_progress.report),
                   self.update_downloaded)

    def show_download(self, received: int, total: int) -> None:
        if self.pending_update is not None and self.updating and total:
            self.start_view.update_banner.text.setText(UPDATE_DOWNLOADING.format(
                version=self.pending_update.version, percent=min(100, received * 100 // total)))

    def update_downloaded(self, installer, error) -> None:
        if error is None and self.in_meeting():
            # A meeting started while it downloaded: installing now would close it.
            self.updating, self.ready_installer = False, installer
            self.show_update_button()
            self.start_view.update_banner.show_message("update", UPDATE_LATER.format(
                version=self.pending_update.version))
            return
        if error is not None:
            self.updating = False
            self.show_update_button()
            self.start_view.update_banner.show_message("danger", f"Could not update: {error}", "Try again")
            return
        try:
            self.updater.start_install(installer)
        except Exception as error:
            self.updating = False
            self.show_update_button()
            self.start_view.update_banner.show_message("danger", f"Could not start the installer: {error}",
                                                       "Try again")
            return
        if on_mac():
            self.updating = False
            self.start_view.update_banner.show_message("info", UPDATE_MAC)
            return
        self.start_view.update_banner.show_message("info", UPDATE_INSTALLING.format(version=self.pending_update.version))
        QTimer.singleShot(UPDATE_QUIT_MS, QApplication.quit)

    @property
    def engine(self) -> AgentEngine:
        """The assistant chosen on the start screen."""
        return self.start_view.engine

    @property
    def meeting(self) -> Meeting | None:
        return self.live.meeting if self.live is not None else None

    def running(self) -> bool:
        return self.live is not None and not self.live.closed

    def set_recognizer(self, recognizer: Recognizer | None, problem: str | None) -> None:
        self.recognizer = recognizer
        self.problem = problem or ""
        self.start_view.set_recognizer_problem(problem)
        if self.live is not None:
            self.live.set_recognizer(problem)

    def edit_settings(self) -> None:
        if self.open_settings is None:
            return
        result = self.open_settings(self)
        if result is not None:
            self.set_recognizer(*result)
            if self.meeting is not None:
                self.meeting.refresh_names()
            self.expand_name()

    def expand_name(self) -> None:
        name = self.settings.name_to_expand()
        key = name_key(name)
        if not name or key in self.name_requests:
            return
        self.name_requests.add(key)
        # A small standalone request only needs the entered name. Prefer Codex if both CLIs are available.
        selected = self.engine
        engine = self.start_view.engines.get("codex") or selected
        Background(self, lambda: generate_variants(engine, name, fallback=selected),
                   lambda variants, error: self.names_ready(key, variants, error))

    def names_ready(self, key: str, variants: list[str] | None, error: Exception | None) -> None:
        self.name_requests.discard(key)
        if error is not None or variants is None:
            return
        current = name_key(self.settings.name_to_expand()) == key
        self.settings.name_variants[key] = variants
        try:
            self.settings.save_fields("name_variants")
        except (OSError, ValueError):
            log.warning("could not save name variants")
        if current and self.meeting is not None:
            self.meeting.refresh_names()

    def register_hotkeys(self) -> None:
        working, problems = [], []
        is_global = self.hotkeys.available
        for action, text in self.settings.hotkeys.items():
            if action not in HOTKEY_ACTIONS:
                problems.append(f"unknown hotkey action {action!r}")
                continue
            if not text:
                continue
            try:
                sequence = key_sequence(text)
            except ValueError as error:
                problems.append(str(error))
                continue
            shortcut = QShortcut(sequence, self)
            shortcut.activated.connect(lambda a=action: self.on_hotkey(a))
            self.shortcuts.append(shortcut)
            problem = self.hotkeys.register(text, lambda a=action: self.on_hotkey(a)) if is_global else None
            name = sequence.toString(QKeySequence.SequenceFormat.NativeText)
            if problem:
                problems.append(problem)
            else:
                self.keys[action] = name
                working.append(f"{name} {ACTION_LABELS[action]}")
        self.keys["mini"] = QKeySequence(MINI_KEY).toString(QKeySequence.SequenceFormat.NativeText)
        title = "Hotkeys: " if is_global else "Shortcuts in this window: "
        parts = ([title + ", ".join(working)] if working else []) + (
            ["not set: " + "; ".join(problems)] if problems else []) + ([] if is_global else [GLOBAL_ONLY_ON_WINDOWS])
        self.keys_text = " · ".join(parts)
        self.keys_tip = "\n".join(parts)
        if problems:
            self.start_view.message.show_message("warning", "Some hotkeys are not set: " + "; ".join(problems) +
                                                 ". The buttons still work.")

    def on_hotkey(self, action: str) -> None:
        if not self.running() or self.live.finishing:
            self.say(NO_MEETING)
            return
        self.live.run(action)

    def say(self, text: str) -> None:
        if self.live is not None and self.stack.currentWidget() is self.live:
            self.live.show_status(text)
        else:
            self.start_view.say(text)

    def on_event(self, event: Event) -> None:
        live = self.live
        if live is None or not live.handle(event):
            return
        if event.kind == "alert" and event.data.get("level") == ASKED:
            self.asked(event.data.get("topic", ""))
        elif event.kind == "usage":
            self.start_view.set_limit(limit_text(event.data))
        self.update_mini()

    def asked(self, topic: str) -> None:
        if self.settings.sound:
            beep()
        name = self.meeting.name if self.meeting else APP_NAME
        self.notify(f"{name}: you are being asked" + (f" about {topic}" if topic else ""))
        QApplication.alert(self)

    def notify(self, text: str) -> None:
        if self.tray is not None:
            self.tray.showMessage(APP_NAME, text, QSystemTrayIcon.MessageIcon.Warning, NOTIFY_MS)

    def answer_alert(self) -> None:
        self.bring_forward()
        if self.live is not None and not self.live.closed:
            self.stack.setCurrentWidget(self.live)
            self.live.acknowledge()
        self.update_mini()

    def bring_forward(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def make_choices(self, prepare: bool, general: bool = False) -> Choices | None:
        view = self.start_view
        general = general or view.is_general()
        session = None if general else view.selected_session()
        if not general and session is None:
            view.say(NO_SESSION)
            return None
        agenda = view.agenda()
        return Choices(general, session, view.meeting_name(), view.role(general), view.wav_files(),
                       (prepare and not general) or (general and bool(agenda)), agenda,
                       view.agenda_details() if general == view.is_general() else {})

    def make_source(self, wav) -> AudioSource:
        if wav is None:
            return SystemAudioSource(self.settings.mic_device or None, self.settings.them_device or None)
        me, them = wav
        if me is None and them is None:
            raise ValueError("Pick at least one WAV file (me or them).")
        for path in (me, them):
            if path is not None and not path.is_file():
                raise ValueError(f"WAV file not found: {path}")
        return FileAudioSource(me=me, them=them)

    def create_meeting(self, choices: Choices) -> Meeting:
        source = self.make_source(choices.wav)
        return Meeting(self.settings, self.bus, self.engine, self.recognizer, source, choices.session,
                       choices.name, choices.role, self.settings.language, agenda=choices.agenda,
                       agenda_details=choices.agenda_details)

    def translation_target(self) -> str:
        saved = self.settings.ui_state.get("translate_to")
        return saved if isinstance(saved, str) and saved in TRANSLATION_LANGUAGES else self.settings.translate_to

    def begin(self, prepare: bool, general: bool = False) -> None:
        if self.running():
            self.start_over()
            return
        choices = self.make_choices(prepare, general)
        if choices is None:
            return
        self.start_view.say("")
        if self.launch(choices):
            self.start_view.cancel_agenda_generation()
            self.remember(**self.start_view.choices())

    def launch(self, choices: Choices, notice: str = "") -> bool:
        meeting = None
        try:
            meeting = self.create_meeting(choices)
            self.choices = choices
            meeting.set_translation_target(self.translation_target())
            meeting.set_translation(bool(self.settings.ui_state.get("translate")))
            self.show_live(meeting)
            if self.recognizer is not None:
                self.live.start()
            else:
                self.live.set_recognizer(self.problem)
            if choices.prepare:
                self.live.prepare()
        except Exception as error:
            self.new_meeting()
            if meeting is not None:
                Background(self, meeting.discard, lambda ok, failure: None)
            self.start_view.say(". ".join(part for part in (notice, str(error)) if part))
            return False
        if notice:
            self.live.show_error(notice)
        return True

    def show_live(self, meeting: Meeting) -> LiveView:
        self.drop_live()
        live = LiveView(meeting, self.keys)
        live.set_keys_text(self.keys_text, self.keys_tip)
        live.changed.connect(self.update_mini)
        live.finishing_started.connect(self.show_waiting)
        live.finished.connect(self.finished)
        live.copy_transcript.connect(self.copy_transcript)
        live.save_transcript.connect(self.save_transcript)
        live.mini_clicked.connect(self.toggle_mini)
        live.action_clicked.connect(self.live_action)
        live.translate.toggled.connect(lambda on: self.remember(translate=on))
        live.target_changed.connect(lambda code: self.remember(translate_to=code))
        live.on_top_action.setChecked(bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        self.live = live
        self.stack.addWidget(live)
        self.stack.setCurrentWidget(live)
        live.setFocus()
        self.update_mini()
        return live

    def drop_live(self) -> None:
        old, self.live = self.live, None
        if old is not None:
            self.stack.removeWidget(old)
            old.deleteLater()

    def live_action(self, name: str) -> None:
        actions = {"brief": self.show_brief, "start_over": self.start_over, "folder": self.open_folder,
                   "on_top": lambda: self.set_on_top(self.live.on_top_action.isChecked()),
                   "settings": self.edit_settings}
        actions[name]()

    def show_brief(self) -> None:
        if self.live is None or self.live.brief is None:
            return
        BriefDialog(self, self.live.meeting.name, self.live.brief.get("text", ""), self.live.brief.get("path", "")).exec()

    def confirm_start_over(self) -> bool:
        general = self.meeting.is_general if self.meeting else False
        dialog = ConfirmDialog(self, START_OVER_TITLE, START_OVER_TEXT.format(what=START_OVER_FORK[general]),
                               "Start over")
        return dialog.exec() == QDialog.DialogCode.Accepted

    def start_over(self) -> None:
        live = self.live
        if live is None or live.closed or live.finishing or self.restarting or self.choices is None:
            return
        if not self.confirm_start_over():
            return
        self.restarting = True
        live.set_controls(False)
        live.show_status("starting over…")
        meeting = live.meeting
        Background(self, meeting.discard, lambda ok, error: self.discarded(meeting, ok, error))

    def discarded(self, meeting: Meeting, ok, error) -> None:
        self.restarting = False
        if self.live is None or self.live.meeting is not meeting:
            return
        notice = "" if error is None and ok else (f"Could not delete the old meeting folder {meeting.folder}"
                                                  f"{f' ({error})' if error else ''}")
        choices = self.choices
        self.launch(replace(choices, prepare=not choices.general or bool(choices.agenda)), notice)

    def finish(self) -> None:
        if self.running():
            self.live.finish()

    def show_waiting(self) -> None:
        meeting = self.live.meeting
        self.summary_meeting = meeting
        self.summary_view.set_meeting(meeting.name, meeting.transcript.started_at, meeting.is_general)
        self.summary_view.set_waiting()
        self.stack.setCurrentWidget(self.summary_view)
        self.mini.close()

    def finished(self, text, error) -> None:
        live = self.live
        if live is None:
            return
        self.summary_meeting = live.meeting
        if text:
            QGuiApplication.clipboard().setText(text)
        meeting = live.meeting
        path = str(meeting.folder / "summary.md") if text else ""  # the folder has the meeting's final name now
        self.summary_view.set_meeting(meeting.name, meeting.transcript.started_at, meeting.is_general)
        self.summary_view.set_agenda(meeting.agenda_state()["items"])
        self.summary_view.set_summary(text, path, f"{error}" if error is not None else "", live.auto_finished)
        self.stack.setCurrentWidget(self.summary_view)
        self.mini.close()
        if self.closing:
            self.close()

    def new_meeting(self) -> None:
        self.drop_live()
        self.summary_meeting = None
        self.stack.setCurrentWidget(self.start_view)
        self.start_view.tree.setFocus()
        self.check_again_soon()
        self.install_waiting()

    def current_meeting(self) -> Meeting | None:
        return self.meeting or self.summary_meeting

    def copy_summary(self) -> None:
        if self.summary_view.text:
            QGuiApplication.clipboard().setText(self.summary_view.text)
            self.summary_view.banner.show_message("success", "Summary copied.")

    def copy_transcript(self) -> None:
        meeting = self.current_meeting()
        if meeting is None:
            self.say(NO_MEETING)
            return
        QGuiApplication.clipboard().setText(meeting.transcript_text())
        self.confirm("Transcript copied.")

    def confirm(self, text: str) -> None:
        if self.stack.currentWidget() is self.summary_view:
            self.summary_view.banner.show_message("success", text)
        elif self.live is not None:
            self.live.show_status(text)

    def save_transcript(self) -> None:
        meeting = self.current_meeting()
        if meeting is None:
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
        saved = self.settings.ui_state.get("save_dir")
        start = str(Path(saved if isinstance(saved, str) and saved else folder) / transcript_name(meeting.name))
        path, _ = QFileDialog.getSaveFileName(self, "Save transcript", start, TRANSCRIPT_FILTER)
        if not path:
            return
        try:
            Path(path).write_text(meeting.transcript_text() + "\n", encoding="utf-8")
        except OSError as error:
            if self.stack.currentWidget() is self.summary_view:
                self.summary_view.banner.show_message("danger", f"Could not save the transcript: {error}")
            elif self.live is not None:
                self.live.show_error(f"Could not save the transcript: {error}")
            return
        self.remember(save_dir=str(Path(path).parent))
        self.confirm(f"Transcript saved to {path}")

    def show_history(self) -> None:
        self.history_view.load()
        self.stack.setCurrentWidget(self.history_view)

    def back_to_start(self) -> None:
        self.stack.setCurrentWidget(self.start_view)
        self.start_view.tree.setFocus()
        self.check_again_soon()

    def open_folder(self) -> None:
        meeting = self.current_meeting()
        if meeting is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(meeting.folder)))

    def toggle_mini(self) -> None:
        if self.mini.isVisible():
            self.mini.close()
            return
        if not self.running():
            self.say(NO_MEETING)
            return
        saved = self.settings.ui_state.get("mini")
        point = QPoint(*saved) if isinstance(saved, list) and len(saved) == 2 and all(
            isinstance(value, int) for value in saved) else None
        self.mini.place(point)
        self.mini.show()
        self.update_mini()

    def update_mini(self) -> None:
        live = self.live
        if live is None:
            return
        state = NORMAL if live.acknowledged else live.state
        ask = live.ask_line()
        if ask:
            self.mini.show_line(ask, "", state, live.meeting.listening, False, ASK)
        else:
            line = live.line()
            source = SOURCE_LABELS.get(live.source, "") if live.say else ""
            self.mini.show_line(line or live.hero.line.text, source, state, live.meeting.listening,
                                not line or (live.busy and not live.browsing_hint))
        live.update_hint_navigation(self.mini.hint_navigation)
        live.mini.setChecked(self.mini.isVisible())

    def set_on_top(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()

    def remember(self, **values) -> None:
        self.settings.ui_state.pop("fast", None)
        self.settings.ui_state.update(values)
        try:
            self.settings.save_fields("ui_state")
        except (OSError, ValueError):
            return

    def restyle(self) -> None:
        theme.apply()
        if self.live is not None:
            self.live.restyle()
            self.live.set_translation_shown(self.live.translate.isChecked())

    def closeEvent(self, event) -> None:
        if self.running() and not self.closing:
            answer = QMessageBox.question(
                self, APP_NAME, "A meeting is still running. Finish it and write the summary before closing?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Yes:
                self.closing = True
                self.live.finish()
                event.ignore()
                return
            self.live.meeting.stop()
        if self.closing and self.running():
            event.ignore()
            return
        self.start_view.cancel_agenda_generation(background=False)
        if self.live is not None:
            self.live.meeting.cancel_agenda()
        self.mini.close()
        self.hotkeys.unregister_all()
        QApplication.instance().removeNativeEventFilter(self.hotkeys)
        if self.tray is not None:
            self.tray.hide()
        event.accept()
