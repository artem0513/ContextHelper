from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QMainWindow, QMessageBox, QScrollArea,
                               QSizePolicy, QSystemTrayIcon, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from contexthelper.audio_source import AudioSource, FileAudioSource, SystemAudioSource
from contexthelper.config import Settings
from contexthelper.engine.base import AgentEngine
from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.stt.base import Recognizer
from contexthelper.triggers import ASKED
from contexthelper.ui.card import HOTKEY_ACTIONS, MeetingCard, dim, plain_label, scaled, themed
from contexthelper.ui.hotkeys import GlobalHotkeys, key_sequence
from contexthelper.ui.icon import app_icon
from contexthelper.ui.setup import START_TIP, SetupView
from contexthelper.version import VERSION

try:
    import winsound
except ImportError:
    winsound = None

APP_NAME = "ContextHelper"
MEETING_COLORS = ("#4c8bf5", "#e8710a", "#12a4b8", "#9334e6", "#d01884", "#188038")
ACTION_LABELS = {"ask_now": "ask", "toggle_active": "active/passive", "ask_hard": "strong model",
                 "not_for_me": "not for me"}
NOTICE_COLORS = ("#fff1b8", "#4a3d00")
BANNER_COLOR = "#c62828"
BANNER_SCALE = 1.2
WINDOW_SIZE = (600, 720)
NOTIFY_MS = 10000
MESSAGE_MS = 4000
GLOBAL_ONLY_ON_WINDOWS = "global hotkeys work only on Windows"


def beep() -> None:
    if winsound is not None:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    else:
        QApplication.beep()


class Banner(QFrame):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("banner")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Bring the window forward and show the line")
        self.full_line = ""
        self.title = plain_label()
        scaled(self.title, BANNER_SCALE, QFont.Weight.Bold)
        self.line = plain_label(wrap=False)
        self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scaled(self.line, BANNER_SCALE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        layout.addWidget(self.title)
        layout.addWidget(self.line)
        self.setStyleSheet(f"QFrame#banner {{ background: {BANNER_COLOR}; border-radius: 8px; }} "
                           "QFrame#banner QLabel { color: white; }")

    def show_line(self, text: str) -> None:
        self.full_line = text
        self.elide()

    def elide(self) -> None:
        self.line.setText(self.line.fontMetrics().elidedText(self.full_line, Qt.TextElideMode.ElideRight,
                                                             self.line.width()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.elide()

    def mouseReleaseEvent(self, event) -> None:
        if self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    events = Signal(object)

    def __init__(self, settings: Settings, bus: EventBus, engine: AgentEngine, recognizer: Recognizer | None,
                 recognizer_error: str | None = None,
                 open_settings: Callable[[QWidget], tuple[Recognizer | None, str | None] | None] | None = None):
        super().__init__()
        self.settings = settings
        self.bus = bus
        self.engine = engine
        self.open_settings = open_settings
        self.cards: list[MeetingCard] = []
        self.created = 0
        self.closing = False
        self.alert_card: MeetingCard | None = None
        self.shortcuts: list[QShortcut] = []
        self.setWindowTitle(f"{APP_NAME} {VERSION}")
        self.setWindowIcon(app_icon())
        self.resize(*WINDOW_SIZE)

        self.notice = plain_label()
        self.banner = Banner()
        self.banner.clicked.connect(self.answer_alert)
        self.banner.hide()

        self.setup = SetupView(settings, engine)
        self.setup.prepare_clicked.connect(self.prepare)
        self.setup.start_clicked.connect(self.start)
        self.setup.finish_clicked.connect(self.finish)
        self.setup.settings_clicked.connect(self.edit_settings)
        self.setup.settings_button.setVisible(open_settings is not None)
        self.set_recognizer(recognizer, recognizer_error)

        self.placeholder = plain_label("No meeting yet. Pick a working session in Setup, then press Prepare or Start.")
        dim(self.placeholder, True)
        cards_page = QWidget()
        self.cards_layout = QVBoxLayout(cards_page)
        self.cards_layout.setContentsMargins(0, 4, 0, 0)
        self.cards_layout.addWidget(self.placeholder)
        self.cards_layout.addStretch(1)
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.cards_scroll.setWidget(cards_page)

        self.brief_path = plain_label()
        self.brief_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dim(self.brief_path, True)
        self.brief = QTextBrowser()
        self.brief.setOpenExternalLinks(False)
        self.brief.setOpenLinks(False)
        self.brief.setPlaceholderText("Press Prepare in Setup to get a short brief from the working session.")
        self.brief_page = QWidget()
        brief_layout = QVBoxLayout(self.brief_page)
        brief_layout.addWidget(self.brief_path)
        brief_layout.addWidget(self.brief, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.setup, "Setup")
        self.tabs.addTab(self.cards_scroll, "Meeting")
        self.tabs.addTab(self.brief_page, "Brief")
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 4)
        layout.addWidget(self.notice)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.hotkey_label = plain_label(wrap=False)
        self.hotkey_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.statusBar().addWidget(self.hotkey_label, 1)
        self.on_top = QCheckBox("Always on top")
        self.on_top.toggled.connect(self.set_on_top)
        self.statusBar().addPermanentWidget(self.on_top)

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(APP_NAME)
            self.tray.messageClicked.connect(self.answer_alert)
            self.tray.activated.connect(self.tray_activated)
            self.tray.show()

        self.hotkeys = GlobalHotkeys()
        QApplication.instance().installNativeEventFilter(self.hotkeys)
        self.register_hotkeys()
        self.events.connect(self.on_event, Qt.ConnectionType.QueuedConnection)
        bus.subscribe(self.events.emit)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.scheme_changed)
        self.restyle()
        self.update_setup()
        self.setup.load_sessions()

    def set_recognizer(self, recognizer: Recognizer | None, problem: str | None) -> None:
        self.recognizer = recognizer
        self.notice.setText(f"Speech recognition is off: {problem}. Prepare works; Start needs the key: add it with "
                            "Settings… in the Setup tab." if problem else "")
        self.notice.setVisible(bool(problem))
        self.setup.start.setToolTip(START_TIP if recognizer else
                                    "Speech recognition is off; see the message at the top")

    def edit_settings(self) -> None:
        result = self.open_settings(self)
        if result is not None:
            self.set_recognizer(*result)
            self.update_setup()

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
            name = text if is_global else sequence.toString(QKeySequence.SequenceFormat.NativeText)
            if problem:
                problems.append(problem)
            else:
                working.append(f"{name} {ACTION_LABELS[action]}")
        title = "Hotkeys: " if is_global else "Shortcuts in this window: "
        parts = ([title + ", ".join(working)] if working else []) + (
            ["not set: " + "; ".join(problems)] if problems else []) + ([] if is_global else [GLOBAL_ONLY_ON_WINDOWS])
        self.hotkey_label.setText(" · ".join(parts))
        self.hotkey_label.setToolTip("\n".join(parts))

    def on_hotkey(self, action: str) -> None:
        card = self.current_card()
        if card is None or card.closed:
            self.statusBar().showMessage("No meeting is running", MESSAGE_MS)
            return
        card.run(action)

    def on_event(self, event: Event) -> None:
        owner = None
        for card in self.cards:
            if card.handle(event):
                owner = card
                break
        if owner is None:
            return
        if event.kind == "alert" and event.data.get("level") == ASKED:
            self.asked(owner, event.data.get("topic", ""))
        elif event.kind == "brief":
            self.show_brief(event.data)
        self.update_banner()

    def asked(self, card: MeetingCard, topic: str) -> None:
        self.alert_card = card
        if self.settings.sound:
            beep()
        self.notify(f"{card.meeting.name}: you are being asked" + (f" about {topic}" if topic else ""))
        QApplication.alert(self)

    def notify(self, text: str) -> None:
        if self.tray is not None:
            self.tray.showMessage(APP_NAME, text, QSystemTrayIcon.MessageIcon.Warning, NOTIFY_MS)

    def update_banner(self) -> None:
        card = self.alert_card
        if card is None or card.state != ASKED or card.acknowledged or card.closed:
            self.banner.hide()
            return
        topic = f": {card.topic}" if card.topic else ""
        self.banner.title.setText(f"You are being asked — {card.meeting.name}{topic}")
        self.banner.show_line(card.line())
        self.banner.show()

    def answer_alert(self) -> None:
        self.bring_forward()
        self.tabs.setCurrentWidget(self.cards_scroll)
        card = self.alert_card
        if card is not None:
            self.cards_scroll.ensureWidgetVisible(card)
            card.acknowledge()
        self.update_banner()

    def tray_activated(self, reason) -> None:
        self.bring_forward()

    def bring_forward(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_brief(self, data: dict) -> None:
        self.brief.setMarkdown(data.get("text", ""))
        self.brief_path.setText(data.get("path", ""))
        if self.tabs.currentWidget() is self.setup:
            self.tabs.setCurrentWidget(self.brief_page)

    def current_card(self) -> MeetingCard | None:
        return self.cards[-1] if self.cards else None

    def card_changed(self) -> None:
        self.update_banner()
        self.update_setup()
        if self.closing and all(card.closed for card in self.cards):
            self.close()

    def update_setup(self) -> None:
        card = self.current_card()
        can_listen = self.recognizer is not None
        if card is None or card.closed:
            self.setup.lock(False)
            self.setup.set_buttons(True, can_listen, False)
            return
        self.setup.lock(True)
        busy = card.finishing
        self.setup.set_buttons(not (card.preparing or card.prepared or busy),
                               can_listen and not card.meeting.listening and not busy, not busy)

    def ensure_card(self) -> MeetingCard | None:
        card = self.current_card()
        if card is not None and not card.closed:
            return card
        session = self.setup.selected_session()
        if session is None:
            self.setup.say("Pick a working session first.")
            return None
        try:
            source = self.make_source()
            meeting = Meeting(self.settings, self.bus, self.engine, self.recognizer, source, session,
                              self.setup.meeting_name(), self.setup.role(), self.settings.language,
                              color=MEETING_COLORS[self.created % len(MEETING_COLORS)])
        except (OSError, ValueError, RuntimeError) as error:
            self.setup.say(str(error))
            self.statusBar().showMessage(str(error), MESSAGE_MS)
            return None
        self.created += 1
        self.setup.say(f"Meeting folder: {meeting.folder}")
        return self.add_card(meeting)

    def make_source(self) -> AudioSource:
        files = self.setup.wav_files()
        if files is None:
            return SystemAudioSource(self.settings.mic_device or None, self.settings.them_device or None)
        me, them = files
        if me is None and them is None:
            raise ValueError("Pick at least one WAV file (me or them).")
        for path in (me, them):
            if path is not None and not path.is_file():
                raise ValueError(f"WAV file not found: {path}")
        return FileAudioSource(me=me, them=them)

    def add_card(self, meeting: Meeting) -> MeetingCard:
        for old in [card for card in self.cards if card.closed]:
            self.cards.remove(old)
            if self.alert_card is old:
                self.alert_card = None
            old.hide()
            old.deleteLater()
        card = MeetingCard(meeting)
        card.changed.connect(self.card_changed)
        self.cards.append(card)
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
        self.placeholder.hide()
        self.brief.clear()
        self.brief_path.clear()
        self.update_setup()
        return card

    def prepare(self) -> None:
        card = self.ensure_card()
        if card is not None:
            card.prepare()

    def start(self) -> None:
        if self.recognizer is None:
            self.setup.say("Speech recognition is off; see the message at the top.")
            return
        card = self.ensure_card()
        if card is not None:
            card.start()
            self.tabs.setCurrentWidget(self.cards_scroll)

    def finish(self) -> None:
        card = self.current_card()
        if card is not None and not card.closed:
            card.finish()

    def set_on_top(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()

    def scheme_changed(self, scheme) -> None:
        QTimer.singleShot(0, self.restyle)

    def restyle(self) -> None:
        self.notice.setStyleSheet(f"background: {themed(NOTICE_COLORS)}; border-radius: 6px; padding: 6px 8px;")
        for card in self.cards:
            card.restyle()

    def closeEvent(self, event) -> None:
        running = [card for card in self.cards if not card.closed]
        if running and not self.closing:
            answer = QMessageBox.question(
                self, APP_NAME, "A meeting is still running. Finish it and write the summary before closing?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Yes:
                self.closing = True
                for card in running:
                    card.finish()
                event.ignore()
                return
            for card in running:
                card.meeting.stop()
        if self.closing and running:
            event.ignore()
            return
        self.hotkeys.unregister_all()
        QApplication.instance().removeNativeEventFilter(self.hotkeys)
        if self.tray is not None:
            self.tray.hide()
        event.accept()
