import argparse
import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from contexthelper.config import Settings
from contexthelper.engine.claude_code import ClaudeCodeEngine
from contexthelper.events import EventBus
from contexthelper.stt.openai_api import OpenAIRecognizer
from contexthelper.ui.window import APP_NAME, MainWindow

ENGINES = {"claude": ClaudeCodeEngine}


def build_recognizer() -> tuple[OpenAIRecognizer | None, str | None]:
    try:
        return OpenAIRecognizer(), None
    except RuntimeError as error:
        return None, str(error)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contexthelper", description="Prompter for live calls.")
    parser.add_argument("--engine", choices=sorted(ENGINES), default="claude", help="agent engine (default: claude)")
    parser.add_argument("--settings", type=Path, help="settings.json (default: %%USERPROFILE%%\\.contexthelper)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    try:
        settings = Settings.load(args.settings)
    except ValueError as error:
        QMessageBox.critical(None, APP_NAME, f"Settings: {error}")
        return 1
    engine = ENGINES[args.engine](models=settings.models(args.engine))
    recognizer, problem = build_recognizer()
    window = MainWindow(settings, EventBus(), engine, recognizer, problem)
    window.show()
    return app.exec()
