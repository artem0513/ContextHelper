import os
import stat

import pytest

from contexthelper import secrets


def test_environment_wins_over_file(tmp_path, monkeypatch):
    path = tmp_path / "secrets.env"
    path.write_text("OPENAI_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "from-env")
    assert secrets.get_secret("OPENAI_API_KEY", path) == "from-env"


def test_file_is_used_when_environment_is_missing_or_empty(tmp_path, monkeypatch):
    path = tmp_path / "secrets.env"
    path.write_text("# keys\n\n  OPENAI_API_KEY = sk-test=abc  \n# OPENAI_API_KEY=commented\nOTHER=1\n",
                    encoding="utf-8-sig")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert secrets.get_secret("OPENAI_API_KEY", path) == "sk-test=abc"
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert secrets.get_secret("OPENAI_API_KEY", path) == "sk-test=abc"
    assert secrets.get_secret("OTHER", path) == "1"


def test_missing_name_or_file_gives_none(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXTHELPER_TEST_SECRET", raising=False)
    path = tmp_path / "secrets.env"
    assert secrets.get_secret("CONTEXTHELPER_TEST_SECRET", path) is None
    path.write_text("CONTEXTHELPER_TEST_SECRET=\nbroken line\n", encoding="utf-8")
    assert secrets.get_secret("CONTEXTHELPER_TEST_SECRET", path) is None


def test_default_file_is_in_user_profile():
    assert secrets.SECRETS_FILE.parts[-2:] == (".contexthelper", "secrets.env")


def test_save_replaces_the_key_keeps_other_lines_and_drops_duplicates(tmp_path):
    path = tmp_path / "secrets.env"
    path.write_text("# keys\nOTHER=1\n OPENAI_API_KEY = old\n\n# OPENAI_API_KEY=commented\nOPENAI_API_KEY=older\n"
                    "LAST=2\n", encoding="utf-8-sig")
    assert secrets.save_secret("OPENAI_API_KEY", "sk-new", path) == path
    assert path.read_text(encoding="utf-8").splitlines() == [
        "# keys", "OTHER=1", "OPENAI_API_KEY=sk-new", "", "# OPENAI_API_KEY=commented", "LAST=2"]
    assert secrets.read_secrets_file(path) == {"OTHER": "1", "OPENAI_API_KEY": "sk-new", "LAST": "2"}


def test_save_appends_the_key_and_creates_the_folder(tmp_path):
    path = tmp_path / "home" / ".contexthelper" / "secrets.env"
    secrets.save_secret("OPENAI_API_KEY", "sk-first", path)
    assert path.read_text(encoding="utf-8") == "OPENAI_API_KEY=sk-first\n"
    path.write_text("OTHER=1", encoding="utf-8")
    secrets.save_secret("OPENAI_API_KEY", "sk-second", path)
    assert path.read_text(encoding="utf-8") == "OTHER=1\nOPENAI_API_KEY=sk-second\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_saved_file_is_readable_only_by_the_owner(tmp_path):
    path = tmp_path / "secrets.env"
    path.write_text("OTHER=1\n", encoding="utf-8")
    path.chmod(0o644)
    secrets.save_secret("OPENAI_API_KEY", "sk-test", path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
