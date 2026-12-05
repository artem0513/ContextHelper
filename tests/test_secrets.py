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
