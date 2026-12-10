import argparse
import logging
import logging.handlers
import ssl
import sys
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from contexthelper.config import HOME, Settings
from contexthelper.engine.checks import EngineChoice, check_claude, check_codex
from contexthelper.engine.claude_code import ClaudeCodeEngine, find_claude
from contexthelper.engine.codex import CodexEngine, find_codex
from contexthelper.events import EventBus
from contexthelper.secrets import SECRETS_FILE, get_secret
from contexthelper.stt.openai_api import KEY_NAME, OpenAIRecognizer, check_key
from contexthelper.stt.live import LiveCaptions
from contexthelper.updates import Updater
from contexthelper.ui.onboarding import OnboardingWizard
from contexthelper.ui.window import APP_NAME, MainWindow
from contexthelper.vad import FRAME, SileroVad
from contexthelper.version import VERSION

ENGINES = {"claude": ClaudeCodeEngine, "codex": CodexEngine}
FINDERS = {"claude": find_claude, "codex": find_codex}
ENGINE_CHOICES = [EngineChoice("claude", "Claude Code", "Claude", check_claude),
                  EngineChoice("codex", "Codex", "Codex", check_codex)]
DEFAULT_ENGINE = "claude"
SELF_TEST_FRAMES = 4
SELF_TEST_WAIT_S = 10.0
SELF_TEST_STEP_S = 0.02
SPEECH = 0.5
VOICE_DIM = 512
LOG_FILE = HOME / "logs" / "contexthelper.log"
LOG_BYTES = 1_000_000
LOG_BACKUPS = 3
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"
CHECK_LIVE_SECONDS = 2.0
CHECK_LIVE_WAIT_S = 15.0
CHECK_TONE_HZ = 440.0
CHECK_TONE_LEVEL = 0.2


def build_recognizer() -> tuple[OpenAIRecognizer | None, str | None]:
    try:
        return OpenAIRecognizer(), None
    except RuntimeError as error:
        return None, str(error)


def chosen_engine(settings: Settings) -> str:
    return settings.engine if settings.engine in ENGINES else DEFAULT_ENGINE


def build_engines(settings: Settings, chosen: str) -> dict:
    """The assistants whose CLI is on this computer, and the chosen one in any case (it then says what is missing)."""
    engines = {}
    for name, engine_class in ENGINES.items():
        if name == chosen or FINDERS[name]():
            options = {"import_from": settings.import_folders} if name == "claude" else {}
            engines[name] = engine_class(models=settings.models(name), **options)
    return engines


def needs_setup(settings: Settings) -> bool:
    return settings.engine not in ENGINES or not get_secret(KEY_NAME)


def run_setup(settings: Settings, parent: QWidget | None = None) -> bool:
    wizard = OnboardingWizard(settings, ENGINE_CHOICES, check_key, SECRETS_FILE, parent)
    return wizard.exec() == QDialog.DialogCode.Accepted


def trusted_certificates() -> int:
    return ssl.create_default_context().cert_store_stats()["x509_ca"]


def setup_logging() -> None:
    """Warnings go to stderr and to a small rotating file, so a problem in the windowed app can be read later.
    Only errors and service events are logged, never what was said in a call."""
    logging.basicConfig(level=logging.WARNING, format=LOG_FORMAT)
    logging.getLogger("contexthelper").setLevel(logging.INFO)
    target = str(Path(LOG_FILE).absolute())
    if any(getattr(handler, "baseFilename", None) == target for handler in logging.getLogger().handlers):
        return  # set up already: a second handler would write every line twice
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS,
                                                       encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(handler)


def check_live() -> int:
    """Open a live text session, stream a short tone and report what came back: a check of the network, TLS and the
    websocket library inside the installed app."""
    try:
        recognizer = OpenAIRecognizer()
    except RuntimeError as error:
        print(f"live text check failed: {error}")
        return 1
    errors: list[str] = []
    done = threading.Event()
    live = recognizer.live_captions(lambda phrase, text: None, lambda message: (errors.append(message), done.set()))
    seconds = np.arange(int(CHECK_LIVE_SECONDS * 16000)) / 16000
    live.begin("check")
    live.append((CHECK_TONE_LEVEL * np.sin(2 * np.pi * CHECK_TONE_HZ * seconds)).astype(np.float32), 16000)
    live.commit()
    deadline = time.monotonic() + CHECK_LIVE_WAIT_S
    while time.monotonic() < deadline and not done.is_set():
        if live.socket is not None and not live.awaiting:
            break
        time.sleep(0.1)
    connected = live.socket is not None
    live.close()
    if errors or not connected:
        print(f"live text check failed: {errors[0] if errors else 'no connection within the time limit'}")
        return 1
    print("live text ok: connected, audio streamed and committed")
    return 0


def self_test(settings_path: Path | None, engine_name: str | None) -> int:
    try:
        settings = Settings.load(settings_path)
        engine_name = engine_name or chosen_engine(settings)
        vad = SileroVad()
        speech = max(vad(np.zeros(FRAME, dtype=np.float32)) for _ in range(SELF_TEST_FRAMES))
        if speech >= SPEECH:
            raise RuntimeError(f"the VAD model hears speech in silence ({speech:.2f})")
        certificates = trusted_certificates()
        if not certificates:
            raise RuntimeError("no trusted CA certificates, so HTTPS to the recognizer would fail")
        import soundcard
        import websockets.sync.client  # noqa: F401  live text needs it inside the installed app
        from contexthelper.voices import VoiceModel
        voice = VoiceModel().vector(np.random.default_rng(0).normal(0, 0.05, 32000).astype(np.float32))
        if voice is None or len(voice) != VOICE_DIM:
            raise RuntimeError("the voice model gave no voice vector")
        standard_secrets = __import__("secrets")
        if not hasattr(standard_secrets, "token_bytes"):
            raise RuntimeError("the standard secrets module is hidden by another module, so live text cannot connect")

        inputs, outputs = soundcard.all_microphones(), soundcard.all_speakers()
        app = QApplication.instance() or QApplication(sys.argv[:1])
        engine = ENGINES[engine_name](models=settings.models(engine_name))
        window = MainWindow(settings, EventBus(), engine, None, "self-test")
        deadline = time.monotonic() + SELF_TEST_WAIT_S
        while window.start_view.loading and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(SELF_TEST_STEP_S)
        window.close()
    except Exception as error:
        print(f"self-test failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"vad {speech:.3f} on silence; voice model ok; {certificates} CA certificates; audio: {len(inputs)} inputs, "
          f"{len(outputs)} outputs; window: {window.windowTitle()}")
    print(f"self-test ok {VERSION}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contexthelper", description="Prompter for live calls.")
    parser.add_argument("--engine", choices=sorted(ENGINES),
                        help=f"agent engine (default: the one chosen in the settings, else {DEFAULT_ENGINE})")
    parser.add_argument("--settings", type=Path, help="settings.json (default: ~/.contexthelper/settings.json)")
    parser.add_argument("--self-test", action="store_true",
                        help="check the settings, the VAD model, HTTPS certificates, the audio backend and the "
                        "window, then exit")
    parser.add_argument("--check-live", action="store_true",
                        help="open a live text session with the OpenAI key, stream a short tone, report, then exit")
    args = parser.parse_args(argv)
    setup_logging()
    if args.self_test:
        return self_test(args.settings, args.engine)
    if args.check_live:
        return check_live()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    try:
        settings = Settings.load(args.settings)
    except ValueError as error:
        QMessageBox.critical(None, APP_NAME, f"Settings: {error}")
        return 1
    if needs_setup(settings):
        run_setup(settings)
    engine_name = args.engine or chosen_engine(settings)
    engines = build_engines(settings, engine_name)
    recognizer, problem = build_recognizer()
    updater = Updater(settings.update_url) if getattr(sys, "frozen", False) else None
    window = MainWindow(settings, EventBus(), engines[engine_name], recognizer, problem,
                        open_settings=lambda parent: build_recognizer() if run_setup(settings, parent) else None,
                        updater=updater, engines=engines)
    window.show()
    return app.exec()
