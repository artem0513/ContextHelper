import argparse
import logging
import ssl
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from contexthelper.config import Settings
from contexthelper.engine.checks import EngineChoice, check_claude
from contexthelper.engine.claude_code import ClaudeCodeEngine
from contexthelper.events import EventBus
from contexthelper.secrets import SECRETS_FILE, get_secret
from contexthelper.stt.openai_api import KEY_NAME, OpenAIRecognizer, check_key
from contexthelper.ui.onboarding import OnboardingWizard
from contexthelper.ui.window import APP_NAME, MainWindow
from contexthelper.vad import FRAME, SileroVad
from contexthelper.version import VERSION

ENGINES = {"claude": ClaudeCodeEngine}
ENGINE_CHOICES = [EngineChoice("claude", "Claude Code", "Claude", check_claude),
                  EngineChoice("codex", "Codex", "Codex")]
DEFAULT_ENGINE = "claude"
SELF_TEST_FRAMES = 4
SELF_TEST_WAIT_S = 10.0
SELF_TEST_STEP_S = 0.02
SPEECH = 0.5


def build_recognizer() -> tuple[OpenAIRecognizer | None, str | None]:
    try:
        return OpenAIRecognizer(), None
    except RuntimeError as error:
        return None, str(error)


def chosen_engine(settings: Settings) -> str:
    return settings.engine if settings.engine in ENGINES else DEFAULT_ENGINE


def needs_setup(settings: Settings) -> bool:
    return settings.engine not in ENGINES or not get_secret(KEY_NAME)


def run_setup(settings: Settings, parent: QWidget | None = None) -> bool:
    wizard = OnboardingWizard(settings, ENGINE_CHOICES, check_key, SECRETS_FILE, parent)
    return wizard.exec() == QDialog.DialogCode.Accepted


def trusted_certificates() -> int:
    return ssl.create_default_context().cert_store_stats()["x509_ca"]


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

        inputs, outputs = soundcard.all_microphones(), soundcard.all_speakers()
        app = QApplication.instance() or QApplication(sys.argv[:1])
        engine = ENGINES[engine_name](models=settings.models(engine_name))
        window = MainWindow(settings, EventBus(), engine, None, "self-test")
        deadline = time.monotonic() + SELF_TEST_WAIT_S
        while not window.setup.refresh.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(SELF_TEST_STEP_S)
        window.close()
    except Exception as error:
        print(f"self-test failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"vad {speech:.3f} on silence; {certificates} CA certificates; audio: {len(inputs)} inputs, "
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
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if args.self_test:
        return self_test(args.settings, args.engine)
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
    engine = ENGINES[engine_name](models=settings.models(engine_name))
    recognizer, problem = build_recognizer()
    window = MainWindow(settings, EventBus(), engine, recognizer, problem,
                        open_settings=lambda parent: build_recognizer() if run_setup(settings, parent) else None)
    window.show()
    return app.exec()
