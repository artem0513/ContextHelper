import logging

import pytest

from contexthelper import app


@pytest.fixture(autouse=True)
def private_log(tmp_path, monkeypatch):
    """Tests never write to the owner's real app log, and a log handler a test adds goes away with it."""
    monkeypatch.setattr(app, "LOG_FILE", tmp_path / "logs" / "contexthelper.log")
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in [handler for handler in root.handlers if handler not in before]:
        root.removeHandler(handler)
        handler.close()
