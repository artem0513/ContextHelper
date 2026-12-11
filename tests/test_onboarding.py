import logging
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import io
import json
import subprocess
import sys
import time
import types
import urllib.error

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QWizard

from contexthelper import app as app_module
from contexthelper import secrets
from contexthelper.config import Settings
from contexthelper.engine import checks
from contexthelper.engine.checks import (CLAUDE_INSTALL_URL, CLAUDE_MISSING, CLAUDE_SIGN_IN, CLAUDE_SIGNED_OUT,
                                         Availability, EngineChoice, check_claude, check_codex)
from contexthelper.events import EventBus
from contexthelper.stt import openai_api
from contexthelper.ui.onboarding import CHECKING, OnboardingWizard, parse_names
from contexthelper.ui.window import MainWindow
from fakes import FakeEngine, ScriptedRecognizer, settings

APP = QApplication.instance() or QApplication([])
KEY = "OPENAI_API_KEY"
READY = Availability(True, "Agent CLI: /opt/agent\nVersion: 1.0\nSigned in.")
MISSING = Availability(False, "Agent CLI was not found.", "https://example.com/install")


def pump(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class Validator:
    def __init__(self, result=openai_api.KEY_OK):
        self.result = result
        self.keys = []

    def __call__(self, key):
        self.keys.append(key)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class AgentCheck:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.results[min(self.calls, len(self.results)) - 1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv(KEY, raising=False)
    monkeypatch.setattr(secrets, "SECRETS_FILE", tmp_path / "secrets.env")
    return tmp_path


def make_wizard(home, config=None, validator=None, check=None) -> OnboardingWizard:
    choices = [EngineChoice("fake", "Fake agent", "Fake", check or AgentCheck(READY)),
               EngineChoice("later", "Later agent", "Later")]
    wizard = OnboardingWizard(config or Settings(path=home / "settings.json"), choices, validator or Validator(),
                              home / "secrets.env")
    wizard.show()
    return wizard


def to_page(wizard: OnboardingWizard, page) -> None:
    while wizard.currentPage() is not page:
        wizard.next()


def finish(wizard: OnboardingWizard) -> None:
    to_page(wizard, wizard.names_page)
    wizard.button(QWizard.WizardButton.FinishButton).click()


def test_key_page_explains_the_key_and_finish_saves_it_with_the_other_lines_kept(home):
    (home / "secrets.env").write_text("OTHER=1\nOPENAI_API_KEY=sk-old\n", encoding="utf-8")
    wizard = make_wizard(home)
    page = wizard.key_page
    assert wizard.currentPage() is page
    text = " ".join(label.text() for label in page.findChildren(type(page.status)))
    assert "gpt-transcribe" in text and "your own Fake subscription" in text and "Later support is coming later" in text
    assert "platform.openai.com/api-keys" in text and str(home / "secrets.env") in text
    assert page.environment_note.isHidden()
    assert page.field.text() == "sk-old" and page.status.text() == "A key is already saved."
    assert page.field.echoMode() == QLineEdit.EchoMode.Password
    page.show_key.click()
    assert page.field.echoMode() == QLineEdit.EchoMode.Normal and page.show_key.text() == "Hide"
    page.show_key.click()
    assert page.field.echoMode() == QLineEdit.EchoMode.Password and page.show_key.text() == "Show"
    page.field.setText(" sk-new\n")
    finish(wizard)
    assert wizard.result() == QDialog.DialogCode.Accepted
    assert (home / "secrets.env").read_text(encoding="utf-8").splitlines() == ["OTHER=1", "OPENAI_API_KEY=sk-new"]
    assert secrets.get_secret(KEY) == "sk-new"


def test_an_unchanged_or_empty_key_is_not_written(home):
    path = home / "secrets.env"
    path.write_text("OPENAI_API_KEY=sk-old\n# note\n", encoding="utf-8")
    finish(make_wizard(home))
    assert path.read_text(encoding="utf-8") == "OPENAI_API_KEY=sk-old\n# note\n"
    path.unlink()
    finish(make_wizard(home))
    assert not path.exists()


@pytest.mark.parametrize("result, shown, tone", [
    (openai_api.KEY_OK, "Key OK.", "success"),
    (openai_api.KEY_REJECTED, "Key rejected: OpenAI does not accept it.", "danger"),
    (openai_api.KEY_OFFLINE, "No connection to OpenAI.", "danger"),
    ("HTTP 429", "Could not confirm the key: OpenAI answered HTTP 429.", "danger"),
    (RuntimeError("boom"), "Could not check the key (RuntimeError).", "danger"),
])
def test_check_shows_the_validator_result_without_the_key(home, result, shown, tone):
    validator = Validator(result)
    wizard = make_wizard(home, validator=validator)
    page = wizard.key_page
    page.field.setText("sk-secret-123")
    page.check_button.click()
    assert page.status.text() == CHECKING
    assert pump(lambda: page.status.text() != CHECKING)
    assert page.status.text().startswith(shown) and "sk-secret-123" not in page.status.text()
    assert page.status.property("tone") == tone
    assert validator.keys == ["sk-secret-123"]
    page.field.setText("sk-other")
    assert page.status.text() == "" and page.status.property("tone") is None
    wizard.reject()


def test_check_needs_a_key_and_ignores_a_result_for_an_older_key(home):
    validator = Validator()
    wizard = make_wizard(home, validator=validator)
    page = wizard.key_page
    page.check_button.click()
    assert page.status.text() == "Paste a key first." and validator.keys == []
    page.field.setText("sk-one")
    page.check_button.click()
    page.field.setText("sk-two")
    pump(lambda: False, timeout=0.3)
    assert validator.keys == ["sk-one"] and page.status.text() == ""
    wizard.reject()


def test_environment_key_is_detected_used_for_the_check_and_the_page_can_be_skipped(home, monkeypatch):
    monkeypatch.setenv(KEY, "sk-env")
    validator = Validator()
    wizard = make_wizard(home, validator=validator)
    page = wizard.key_page
    assert not page.environment_note.isHidden() and "environment wins" in page.environment_note.text.text()
    assert page.field.text() == ""
    page.check_button.click()
    assert pump(lambda: page.status.text() == "Key OK.")
    assert validator.keys == ["sk-env"]
    finish(wizard)
    assert wizard.result() == QDialog.DialogCode.Accepted and not (home / "secrets.env").exists()


def test_agent_page_offers_the_registry_checks_the_choice_and_codex_like_engines_wait(home):
    check = AgentCheck(MISSING, READY)
    wizard = make_wizard(home, check=check)
    page = wizard.agent_page
    assert [button.text() for button in page.buttons.values()] == ["Fake agent", "Later agent — coming later"]
    assert page.buttons["fake"].isChecked() and page.buttons["fake"].isEnabled()
    assert not page.buttons["later"].isEnabled() and not page.buttons["later"].isChecked()
    assert check.calls == 0
    wizard.next()
    assert wizard.currentPage() is page
    assert pump(lambda: page.status.text() == MISSING.text)
    assert not page.help.isHidden() and MISSING.help_url in page.help.text() and page.status.property("tone") == "danger"
    page.again.click()
    assert pump(lambda: page.status.text() == READY.text)
    assert page.help.isHidden() and page.status.property("tone") == "success" and check.calls == 2
    wizard.next()
    assert wizard.currentPage() is wizard.names_page


def test_agent_check_error_is_shown(home):
    def broken():
        raise OSError("cannot run")

    wizard = make_wizard(home, check=broken)
    wizard.next()
    assert pump(lambda: wizard.agent_page.status.text() == "Could not check: cannot run")
    wizard.reject()


def test_names_are_prefilled_and_saved_with_the_engine_and_the_rest_of_the_file_kept(home):
    path = home / "settings.json"
    path.write_text(json.dumps({"my_names": ["Old", "Старый"], "pause_s": 2.5}), encoding="utf-8")
    config = Settings.load(path)
    wizard = make_wizard(home, config)
    assert wizard.names_page.field.text() == "Old"
    assert wizard.names_page.field.placeholderText().startswith("e.g. ")
    to_page(wizard, wizard.names_page)
    wizard.names_page.field.setText("Alex, Алекс,  , Alex,Саша ")
    finish(wizard)
    assert config.engine == "fake" and config.my_names == ["Alex", "Алекс", "Саша"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"my_names": ["Alex", "Алекс", "Саша"], "pause_s": 2.5, "engine": "fake"}


def test_saving_without_editing_the_name_keeps_previous_manual_spellings(home):
    settings = Settings(path=home / "settings.json", my_names=["Alex", "Алекс", "Саша"])
    wizard = make_wizard(home, settings)
    to_page(wizard, wizard.names_page)
    finish(wizard)
    assert Settings.load(settings.path).my_names == ["Alex", "Алекс", "Саша"]


def test_cancel_saves_nothing(home):
    wizard = make_wizard(home)
    wizard.key_page.field.setText("sk-new")
    wizard.names_page.field.setText("Alex")
    wizard.reject()
    assert not (home / "settings.json").exists() and not (home / "secrets.env").exists()


def test_parse_names():
    assert parse_names(" Alex,Алекс , ,alex, Alex ") == ["Alex", "Алекс", "alex"]
    assert parse_names("") == []


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_key_check_lists_models_with_the_key(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen.update(url=request.full_url, method=request.get_method(), timeout=timeout,
                    auth=request.get_header("Authorization"))
        return Response()

    monkeypatch.setattr(openai_api.urllib.request, "urlopen", fake_urlopen)
    assert openai_api.check_key("sk-test") == openai_api.KEY_OK
    assert seen == {"url": "https://api.openai.com/v1/models", "method": "GET", "timeout": 10,
                    "auth": "Bearer sk-test"}


@pytest.mark.parametrize("error, expected", [
    (urllib.error.HTTPError(openai_api.MODELS_URL, 401, "Unauthorized", {}, io.BytesIO(b"")), "rejected"),
    (urllib.error.HTTPError(openai_api.MODELS_URL, 429, "Too Many Requests", {}, io.BytesIO(b"")), "HTTP 429"),
    (urllib.error.URLError("no route"), "offline"),
    (TimeoutError("timed out"), "offline"),
    (ConnectionResetError("reset"), "offline"),
    (ValueError("Invalid header value"), "rejected"),
])
def test_key_check_results(monkeypatch, error, expected):
    def fake_urlopen(request, timeout):
        raise error

    monkeypatch.setattr(openai_api.urllib.request, "urlopen", fake_urlopen)
    assert openai_api.check_key("sk-test") == expected


def completed(stdout: str = "", code: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def fake_cli(status, version=completed("2.1.329 (Claude Code)\n")):
    calls = []

    def run(args):
        calls.append(args)
        result = version if args[1:] == ["--version"] else status
        if isinstance(result, Exception):
            raise result
        return result

    return run, calls


def status(**values) -> subprocess.CompletedProcess:
    return completed(json.dumps(values), 0 if values.get("loggedIn") else 1)


def test_claude_check_reports_the_cli_and_the_subscription():
    run, calls = fake_cli(status(loggedIn=True, authMethod="claude.ai", subscriptionType="max"))
    result = check_claude(lambda: "/opt/bin/claude", run)
    assert result == Availability(True, "Claude Code CLI: /opt/bin/claude\nVersion: 2.1.329 (Claude Code)\n"
                                        "Signed in with your Claude subscription (max).")
    assert calls == [["/opt/bin/claude", "--version"], ["/opt/bin/claude", "auth", "status", "--json"]]
    run, _ = fake_cli(status(loggedIn=True, authMethod="oauth_token"))
    assert check_claude(lambda: "claude", run).text.endswith("Signed in with your Claude subscription.")


@pytest.mark.parametrize("answer, ready, line", [
    (status(loggedIn=False, authMethod="none"), False, CLAUDE_SIGNED_OUT),
    (status(loggedIn=True, authMethod="api_key"), False, "Signed in with api_key, not with a Claude subscription."),
    (completed("error: unknown command 'auth'", 1), True, CLAUDE_SIGN_IN),
    (completed("[]"), True, CLAUDE_SIGN_IN),
    (subprocess.TimeoutExpired(["claude"], 20), True, CLAUDE_SIGN_IN),
])
def test_claude_check_without_a_known_subscription_login(answer, ready, line):
    run, _ = fake_cli(answer)
    result = check_claude(lambda: "claude", run)
    assert result.ready is ready and line in result.text.splitlines()[-1] and result.help_url == ""


def test_claude_check_points_to_the_install_guide_when_the_cli_is_missing_or_broken():
    run, calls = fake_cli(status(loggedIn=True, authMethod="claude.ai"))
    assert check_claude(lambda: None, run) == Availability(False, CLAUDE_MISSING, CLAUDE_INSTALL_URL)
    assert calls == []
    run, _ = fake_cli(None, completed("", 1, "boom\n"))
    result = check_claude(lambda: "claude", run)
    assert not result.ready and result.text == "Found claude, but claude --version failed: boom"
    assert result.help_url == CLAUDE_INSTALL_URL
    run, _ = fake_cli(None, FileNotFoundError("gone"))
    result = check_claude(lambda: "claude", run)
    assert not result.ready and result.text.startswith("Found claude, but it does not start") and result.help_url


def test_claude_check_runs_the_cli_with_the_subscription_environment(monkeypatch):
    seen = {}

    def fake_run(args, **options):
        seen.update(args=args, **options)
        return completed("1.0")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    checks.run_cli(["claude", "--version"])
    assert seen["args"] == ["claude", "--version"] and "ANTHROPIC_API_KEY" not in seen["env"]
    assert seen["timeout"] == checks.CHECK_TIMEOUT_S and seen["stdin"] == subprocess.DEVNULL


def test_the_registry_offers_claude_and_codex():
    assert [(choice.name, choice.label) for choice in app_module.ENGINE_CHOICES] == [("claude", "Claude Code"),
                                                                                      ("codex", "Codex")]
    assert app_module.ENGINE_CHOICES[0].check is check_claude and app_module.ENGINE_CHOICES[1].check is check_codex
    assert set(app_module.ENGINES) == {choice.name for choice in app_module.ENGINE_CHOICES if choice.check}


@pytest.mark.parametrize("accepted", [True, False])
def test_run_setup_builds_the_wizard_from_the_registry(monkeypatch, accepted):
    built = {}

    class FakeWizard:
        def __init__(self, *args):
            built["args"] = args

        def exec(self):
            return QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected

    monkeypatch.setattr(app_module, "OnboardingWizard", FakeWizard)
    config = Settings()
    assert app_module.run_setup(config, "parent") is accepted
    assert built["args"] == (config, app_module.ENGINE_CHOICES, openai_api.check_key, secrets.SECRETS_FILE, "parent")


def test_setup_is_needed_without_an_engine_or_without_a_key(home, monkeypatch):
    assert app_module.needs_setup(Settings())
    assert app_module.needs_setup(Settings(engine="claude"))
    assert app_module.needs_setup(Settings(engine="unknown"))
    secrets.save_secret(KEY, "sk-file")
    assert not app_module.needs_setup(Settings(engine="claude"))
    assert app_module.needs_setup(Settings())
    (home / "secrets.env").unlink()
    monkeypatch.setenv(KEY, "sk-env")
    assert not app_module.needs_setup(Settings(engine="claude"))


def run_main(monkeypatch, path, accept=True):
    built = {"setup": []}

    class FakeWindow:
        def __init__(self, settings, bus, engine, recognizer, problem, open_settings=None, updater=None, engines=None):
            built.update(settings=settings, engine=engine, recognizer=recognizer, problem=problem,
                         open_settings=open_settings, engines=engines)

        def show(self):
            built["shown"] = True

    class FakeApp:
        @staticmethod
        def instance():
            return FakeApp()

        def setApplicationName(self, name):
            return None

        def exec(self):
            return 0

    def fake_setup(config, parent=None):
        built["setup"].append((config.my_names, parent))
        config.engine = "claude"
        return accept

    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)
    monkeypatch.setattr(app_module, "QApplication", FakeApp)
    monkeypatch.setattr(app_module, "run_setup", fake_setup)
    assert app_module.main(["--settings", str(path)]) == 0
    return built


def test_first_run_shows_the_wizard_before_the_window(home, monkeypatch):
    built = run_main(monkeypatch, home / "settings.json")
    assert built["setup"] == [([], None)] and built["shown"] and built["engine"].name == "claude"
    assert built["recognizer"] is None and "OPENAI_API_KEY is not set" in built["problem"]


def test_settings_with_names_but_no_engine_show_the_wizard_with_the_names(home, monkeypatch):
    secrets.save_secret(KEY, "sk-file")
    path = home / "settings.json"
    path.write_text(json.dumps({"my_names": ["Alex"]}), encoding="utf-8")
    built = run_main(monkeypatch, path)
    assert built["setup"] == [(["Alex"], None)]


def test_no_wizard_when_the_engine_and_the_key_are_set_and_settings_reopens_it(home, monkeypatch):
    secrets.save_secret(KEY, "sk-file")
    path = home / "settings.json"
    path.write_text(json.dumps({"engine": "claude"}), encoding="utf-8")
    built = run_main(monkeypatch, path)
    assert built["setup"] == [] and built["recognizer"].api_key == "sk-file" and built["problem"] is None
    recognizer, problem = built["open_settings"]("window")
    assert built["setup"] == [([], "window")] and recognizer.api_key == "sk-file" and problem is None
    built = run_main(monkeypatch, path, accept=False)
    assert built["open_settings"]("window") is None


def test_self_test_never_opens_the_wizard(home, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "soundcard", types.SimpleNamespace(all_microphones=lambda: [],
                                                                        all_speakers=lambda: []))
    monkeypatch.setattr(app_module, "ENGINES", {"claude": lambda models: FakeEngine()})
    monkeypatch.setattr(app_module, "trusted_certificates", lambda: 1)
    monkeypatch.setattr(app_module, "run_setup", lambda *args: pytest.fail("the wizard was opened"))
    path = home / "settings.json"
    path.write_text(json.dumps({"hotkeys": {"ask_now": "", "toggle_active": ""}}), encoding="utf-8")
    assert app_module.main(["--self-test", "--settings", str(path)]) == 0
    assert capsys.readouterr().out.strip().endswith("self-test ok " + app_module.VERSION)


def test_settings_button_opens_the_wizard_and_turns_recognition_on(tmp_path):
    calls = []
    recognizer = ScriptedRecognizer()
    answers = [None, (recognizer, None)]

    def open_settings(parent):
        calls.append(parent)
        return answers.pop(0)

    window = MainWindow(settings(tmp_path, hotkeys={}, sound=False), EventBus(), FakeEngine(), None,
                        "OPENAI_API_KEY is not set", open_settings=open_settings)
    assert pump(lambda: not window.start_view.loading)
    banner = window.start_view.key_banner
    assert not window.start_view.settings_button.isHidden()
    assert "OPENAI_API_KEY is not set" in banner.text.text() and not banner.isHidden()
    window.start_view.settings_button.click()
    assert calls == [window] and window.recognizer is None and not banner.isHidden()
    banner.button.click()
    assert calls == [window, window] and window.recognizer is recognizer and banner.isHidden()


def test_settings_button_is_hidden_without_a_settings_dialog(tmp_path):
    window = MainWindow(settings(tmp_path, hotkeys={}, sound=False), EventBus(), FakeEngine(), ScriptedRecognizer())
    assert pump(lambda: not window.start_view.loading)
    assert window.start_view.settings_button.isHidden() and window.start_view.key_banner.isHidden()


def test_the_app_log_is_set_up_once_and_lines_are_not_written_twice(tmp_path):
    app_module.setup_logging()
    app_module.setup_logging()
    logging.getLogger("contexthelper.test").info("one line")
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = (tmp_path / "logs" / "contexthelper.log").read_text(encoding="utf-8")
    assert text.count("one line") == 1
    assert sum(getattr(handler, "baseFilename", "") == str((tmp_path / "logs" / "contexthelper.log").absolute())
               for handler in logging.getLogger().handlers) == 1


def test_only_assistants_found_on_this_computer_are_offered_and_the_chosen_one_always(tmp_path, monkeypatch):
    settings = Settings(path=tmp_path / "settings.json")
    monkeypatch.setattr("contexthelper.engine.codex.CODEX_HOME", tmp_path / "codex")  # not the owner's config
    monkeypatch.setattr(app_module, "FINDERS", {"claude": lambda: None, "codex": lambda: "codex.exe"})
    built = app_module.build_engines(settings, "claude")
    assert sorted(built) == ["claude", "codex"] and built["claude"].import_from
    assert built["codex"].home == tmp_path / "codex"
    monkeypatch.setattr(app_module, "FINDERS", {"claude": lambda: "claude.exe", "codex": lambda: None})
    assert sorted(app_module.build_engines(settings, "claude")) == ["claude"]
