import os
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QRadioButton, QVBoxLayout,
                               QWidget, QWizard, QWizardPage)

from contexthelper.config import Settings
from contexthelper.secrets import read_secrets_file, save_secret
from contexthelper.stt.openai_api import KEY_NAME, KEY_OFFLINE, KEY_OK, KEY_REJECTED, MODEL
from contexthelper.ui import theme
from contexthelper.ui.background import Background
from contexthelper.ui.icon import app_icon
from contexthelper.ui.widgets import Banner, button, label, set_tone
from contexthelper.ui.window import APP_NAME

KEYS_URL = "https://platform.openai.com/api-keys"
NAMES_EXAMPLE = "e.g. Artem or Артем"
CHECKING = "Checking…"
LATER = "coming later"
WIZARD_SIZE = (640, 520)
BUTTON_WIDTH = 96
PAGE_MARGINS = (28, 24, 28, 8)
WIZARD_MARGINS = (0, 0, 12, 10)
STEPS = 3
BUTTON_TEXTS = {QWizard.WizardButton.NextButton: "Next", QWizard.WizardButton.BackButton: "Back",
                QWizard.WizardButton.FinishButton: "Save", QWizard.WizardButton.CancelButton: "Cancel"}
GAP = 12
KEY_RESULTS = {KEY_OK: ("Key OK.", True),
               KEY_REJECTED: ("Key rejected: OpenAI does not accept it. Copy the whole key again.", False),
               KEY_OFFLINE: ("No connection to OpenAI. Check the internet and try again; you can still save the key.",
                             False)}


def show_status(widget: QLabel, text: str, good: bool | None = None) -> None:
    widget.setText(text)
    set_tone(widget, None if good is None else "success" if good else "danger")


def link(url: str, text: str) -> QLabel:
    widget = QLabel(f'<a href="{url}">{text}</a>' if url else "")
    widget.setTextFormat(Qt.TextFormat.RichText)
    widget.setOpenExternalLinks(True)
    return widget


def plain_label(text: str = "", tone: str | None = None) -> QLabel:
    return label(text, "body", tone, wrap=True)


def page_header(layout: QVBoxLayout, title: str, step: int) -> None:
    layout.setContentsMargins(*PAGE_MARGINS)
    layout.setSpacing(GAP - 4)
    layout.addWidget(label(f"Step {step} of {STEPS}", "caption", "muted"))
    layout.addWidget(label(title, "title"))
    layout.addSpacing(GAP - 4)


def row(*widgets: QWidget) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget, 1 if isinstance(widget, QLineEdit) else 0)
    if not any(isinstance(widget, QLineEdit) for widget in widgets):
        layout.addStretch(1)
    return layout


def subscriptions(choices) -> str:
    now = " or ".join(choice.subscription for choice in choices if choice.check)
    later = ", ".join(choice.subscription for choice in choices if not choice.check)
    text = f"The assistant works through your own {now} subscription and needs no API key"
    return text + (f" ({later} support is {LATER})." if later else ".")


def parse_names(text: str) -> list[str]:
    return list(dict.fromkeys(name.strip() for name in text.split(",") if name.strip()))


class KeyPage(QWizardPage):
    def __init__(self, check: Callable[[str], str], choices, path: Path):
        super().__init__()
        self.check = check
        self.saved = read_secrets_file(path).get(KEY_NAME, "")
        self.environment = os.environ.get(KEY_NAME, "")
        self.checks = 0
        intro = plain_label(f"The OpenAI key is used only to turn the call into text ({MODEL}). "
                            f"{subscriptions(choices)}")
        self.environment_note = Banner(closable=False)
        if self.environment:
            self.environment_note.show_message("warning", f"{KEY_NAME} is set in the environment, so that key is "
                                                          "used: the environment wins over a key saved here. You can "
                                                          "skip this page.")
        self.field = QLineEdit(self.saved)
        self.field.setFixedHeight(theme.BUTTON_HEIGHT)
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("sk-…")
        self.field.textChanged.connect(self.key_changed)
        self.show_key = button("Show", "secondary")
        self.show_key.setCheckable(True)
        self.show_key.toggled.connect(self.toggle_key)
        self.check_button = button("Check", "tonal", "check", "Ask OpenAI whether it accepts the key")
        self.check_button.clicked.connect(self.start_check)
        self.status = plain_label("A key is already saved." if self.saved else "")
        where = plain_label(f"Save stores the key in {path}. Without a key the window still opens and you can "
                            "prepare and type questions, but the call is not heard.", "muted")
        theme.set_font(where, "caption")
        layout = QVBoxLayout(self)
        page_header(layout, "OpenAI key for speech recognition", 1)
        layout.addWidget(intro)
        layout.addWidget(self.environment_note)
        layout.addSpacing(GAP)
        layout.addWidget(label(f"OpenAI API key ({KEY_NAME})", "strong"))
        layout.addLayout(row(self.field, self.show_key, self.check_button))
        layout.addWidget(self.status)
        layout.addWidget(link(KEYS_URL, "Create or copy a key on the OpenAI API keys page"))
        layout.addSpacing(GAP)
        layout.addWidget(where)
        layout.addStretch(1)

    def key(self) -> str:
        return "".join(self.field.text().split())

    def key_changed(self) -> None:
        self.checks += 1
        show_status(self.status, "")

    def toggle_key(self, shown: bool) -> None:
        self.field.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.show_key.setText("Hide" if shown else "Show")

    def start_check(self) -> None:
        key = self.key() or self.environment
        if not key:
            show_status(self.status, "Paste a key first.", False)
            return
        self.checks += 1
        number = self.checks
        show_status(self.status, CHECKING)
        Background(self, lambda: self.check(key), lambda result, error: self.checked(number, result, error))

    def checked(self, number: int, result: str | None, error: Exception | None) -> None:
        if number != self.checks:
            return
        if error is not None:
            show_status(self.status, f"Could not check the key ({type(error).__name__}).", False)
            return
        show_status(self.status, *KEY_RESULTS.get(result, (f"Could not confirm the key: OpenAI answered {result}.",
                                                           False)))


class AgentPage(QWizardPage):
    def __init__(self, choices, selected: str):
        super().__init__()
        self.choices = {choice.name: choice for choice in choices}
        self.checks = 0
        intro = plain_label("The assistant suggests what to say. It reads a read-only fork of one of your working "
                            "sessions and runs on your own subscription.")
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        available = [choice.name for choice in choices if choice.check]
        selected = selected if selected in available else available[0]
        layout = QVBoxLayout(self)
        page_header(layout, "Assistant", 2)
        layout.addWidget(intro)
        layout.addSpacing(GAP)
        for choice in choices:
            radio = QRadioButton(choice.label if choice.check else f"{choice.label} — {LATER}")
            radio.setEnabled(choice.check is not None)
            radio.setChecked(choice.name == selected)
            radio.toggled.connect(lambda on: on and self.start_check())
            self.group.addButton(radio)
            self.buttons[choice.name] = radio
            layout.addWidget(radio)
        self.status = plain_label()
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.help = link("", "")
        self.again = button("Check again", "secondary", "refresh-cw")
        self.again.clicked.connect(self.start_check)
        layout.addSpacing(GAP)
        layout.addWidget(self.status)
        layout.addLayout(row(self.again, self.help))
        layout.addStretch(1)

    def choice(self):
        return next(self.choices[name] for name, button in self.buttons.items() if button.isChecked())

    def initializePage(self) -> None:
        self.start_check()

    def start_check(self) -> None:
        self.checks += 1
        number = self.checks
        show_status(self.status, CHECKING)
        self.help.hide()
        Background(self, self.choice().check, lambda result, error: self.checked(number, result, error))

    def checked(self, number: int, result, error: Exception | None) -> None:
        if number != self.checks:
            return
        if error is not None:
            show_status(self.status, f"Could not check: {error}", False)
            return
        show_status(self.status, result.text, result.ready)
        self.help.setText(f'<a href="{result.help_url}">How to install it</a>')
        self.help.setVisible(bool(result.help_url))


class NamesPage(QWizardPage):
    def __init__(self, names: list[str]):
        super().__init__()
        self.saved_names = list(names)
        intro = plain_label("Enter your given name once, in any language. ContextHelper adds common spellings "
                            "and nicknames so it can tell when people address you.")
        self.field = QLineEdit(names[0] if names else "")
        self.field.setFixedHeight(theme.BUTTON_HEIGHT)
        self.field.setPlaceholderText(NAMES_EXAMPLE)
        why = plain_label("When someone says one of these names and asks a question, the line card turns red and a "
                          "banner says \"You are being asked\".", "muted")
        layout = QVBoxLayout(self)
        page_header(layout, "Your name", 3)
        layout.addWidget(intro)
        layout.addSpacing(GAP)
        layout.addWidget(self.field)
        layout.addWidget(why)
        layout.addStretch(1)

    def names(self) -> list[str]:
        entered = parse_names(self.field.text())
        return self.saved_names if entered == self.saved_names[:1] else entered


class OnboardingWizard(QWizard):
    def __init__(self, settings: Settings, choices, check_key: Callable[[str], str], secrets_path: Path,
                 parent: QWidget | None = None):
        super().__init__(parent)
        theme.ensure()
        self.settings = settings
        self.secrets_path = secrets_path
        self.setWindowTitle(f"{APP_NAME} settings")
        self.setWindowIcon(app_icon())
        self.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.setOption(QWizard.WizardOption.NoDefaultButton, False)
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.key_page = KeyPage(check_key, choices, secrets_path)
        self.agent_page = AgentPage(choices, settings.engine)
        self.names_page = NamesPage(settings.my_names)
        for page in (self.key_page, self.agent_page, self.names_page):
            self.addPage(page)
        for which, text in BUTTON_TEXTS.items():
            self.setButtonText(which, text)
            self.button(which).setFixedHeight(theme.BUTTON_HEIGHT)
            self.button(which).setMinimumWidth(BUTTON_WIDTH)
            self.button(which).setCursor(Qt.CursorShape.PointingHandCursor)
            theme.set_property(self.button(which), "variant", "primary" if which in (
                QWizard.WizardButton.NextButton, QWizard.WizardButton.FinishButton) else "secondary")
        self.setContentsMargins(*WIZARD_MARGINS)
        self.resize(*WIZARD_SIZE)

    def accept(self) -> None:
        key = self.key_page.key()
        try:
            if key and key != self.key_page.saved:
                save_secret(KEY_NAME, key, self.secrets_path)
            self.settings.engine = self.agent_page.choice().name
            self.settings.my_names = self.names_page.names()
            self.settings.save_fields("engine", "my_names")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, self.windowTitle(), f"Could not save the settings: {error}")
            return
        super().accept()
