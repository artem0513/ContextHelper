import json
from pathlib import Path

import pytest

from contexthelper import config
from contexthelper.config import Settings


def test_missing_file_gives_defaults(tmp_path):
    settings = Settings.load(tmp_path / "settings.json")
    assert settings.my_names == []
    assert settings.topics == []
    assert (settings.pause_s, settings.question_pause_s, settings.min_words, settings.monologue_s) == (1.7, 1.0, 12, 45)
    assert (settings.passive_timeout_s, settings.active_context_s) == (240, 150)
    assert settings.filter_enabled is False and settings.sound is True and settings.language == "auto"
    assert settings.roles == config.default_roles()
    assert set(next(iter(settings.roles.values()))) == {"review", "normal", "filter", "hard"}
    assert settings.meetings_dir == Path.home() / ".contexthelper" / "meetings"
    assert settings.hotkeys == {"ask_now": "ctrl+alt+q", "toggle_active": "ctrl+alt+a"}
    assert settings.mic_device == "" and settings.them_device == ""
    assert settings.path == tmp_path / "settings.json"


def test_partial_file_keeps_defaults_merges_dicts_and_ignores_unknown_keys(tmp_path):
    engine = next(iter(config.default_roles()))
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"topics": ["PROJ-142"], "pause_s": 2, "min_words": 8, "filter_enabled": True,
                                "meetings_dir": str(tmp_path / "m"), "unknown": 1,
                                "roles": {engine: {"review": "custom"}, "other": {"normal": "x"}},
                                "hotkeys": {"ask_now": "ctrl+shift+space"}, "them_device": "BlackHole 16ch"}),
                    encoding="utf-8")
    settings = Settings.load(path)
    assert settings.them_device == "BlackHole 16ch" and settings.mic_device == ""
    assert settings.topics == ["PROJ-142"]
    assert settings.pause_s == 2.0 and isinstance(settings.pause_s, float)
    assert settings.min_words == 8 and settings.filter_enabled is True
    assert settings.meetings_dir == tmp_path / "m"
    assert settings.roles[engine] == {**config.default_roles()[engine], "review": "custom"}
    assert settings.models("other") == {"normal": "x"} and settings.models("missing") == {}
    assert settings.hotkeys == {"ask_now": "ctrl+shift+space", "toggle_active": "ctrl+alt+a"}
    assert settings.my_names == config.default_names()
    assert not hasattr(settings, "unknown")


def test_save_and_load_round_trip(tmp_path):
    settings = Settings(topics=["DB-7", "миграция"], language="en", sound=False, meetings_dir=tmp_path / "m")
    path = settings.save(tmp_path / "sub" / "settings.json")
    assert path == tmp_path / "sub" / "settings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "path" not in data and data["meetings_dir"] == str(tmp_path / "m") and data["topics"][1] == "миграция"
    loaded = Settings.load(path)
    assert loaded == settings
    loaded.pause_s = 2.5
    loaded.save()
    assert Settings.load(path).pause_s == 2.5


def test_engine_is_empty_until_chosen_and_save_fields_keeps_the_rest_of_the_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"my_names": ["Old"], "pause_s": 2.5, "future_option": [1]}), encoding="utf-8-sig")
    settings = Settings.load(path)
    assert settings.engine == "" and settings.my_names == ["Old"]
    settings.engine, settings.my_names, settings.min_words = "claude", ["Alex", "Саша"], 99
    assert settings.save_fields("engine", "my_names") == path
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"my_names": ["Alex", "Саша"], "pause_s": 2.5, "future_option": [1], "engine": "claude"}
    assert Settings.load(path).engine == "claude"
    fresh = Settings(path=tmp_path / "new" / "settings.json", engine="claude")
    fresh.save_fields("engine")
    assert json.loads(fresh.path.read_text(encoding="utf-8")) == {"engine": "claude"}
    path.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError, match="expected a JSON object"):
        settings.save_fields("engine")


@pytest.mark.parametrize("value, expected", [("auto", "auto"), ("en", "en"), ("ru", "auto")])
def test_language_is_auto_or_english_and_the_old_ru_means_auto(tmp_path, value, expected):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"language": value, "sound": False}), encoding="utf-8")
    settings = Settings.load(path)
    assert settings.language == expected and settings.sound is False
    settings.save()
    assert json.loads(path.read_text(encoding="utf-8"))["language"] == expected


def test_translation_goes_to_russian_or_ukrainian(tmp_path):
    path = tmp_path / "settings.json"
    assert Settings.load(path).translate_to == "ru"
    for target in ("ru", "uk"):
        path.write_text(json.dumps({"translate_to": target}), encoding="utf-8")
        assert Settings.load(path).translate_to == target


def test_the_echo_filter_is_on_by_default_and_can_be_tuned(tmp_path):
    path = tmp_path / "settings.json"
    settings = Settings.load(path)
    assert (settings.echo_filter, settings.echo_hold_s, settings.echo_window_s, settings.echo_start_offset_s,
            settings.echo_similarity) == (True, 4.0, 8.0, 0.5, 0.7)
    path.write_text(json.dumps({"echo_filter": False, "echo_hold_s": 3, "echo_similarity": 0.8,
                                "echo_start_offset_s": 0}), encoding="utf-8")
    settings = Settings.load(path)
    assert settings.echo_filter is False and settings.echo_hold_s == 3.0 and settings.echo_similarity == 0.8
    assert settings.echo_start_offset_s == 0.0


def test_defaults_are_not_shared_between_instances():
    first, second = Settings(), Settings()
    first.my_names.append("X")
    first.roles[next(iter(first.roles))]["review"] = "changed"
    assert second.my_names == config.default_names() and second.roles == config.default_roles()


@pytest.mark.parametrize("content, key", [
    ("{not json", ""), ("[1, 2]", ""), ('{"pause_s": "slow"}', "pause_s"), ('{"min_words": 2.5}', "min_words"),
    ('{"sound": 1}', "sound"), ('{"my_names": ["a", 1]}', "my_names"), ('{"roles": []}', "roles"),
    ('{"pause_s": true}', "pause_s"), ('{"meetings_dir": ""}', "meetings_dir"), ('{"language": "de"}', "language"),
    ('{"language": 1}', "language"), ('{"translate_to": "de"}', "translate_to"),
    ('{"translate_to": ""}', "translate_to"), ('{"translate_to": 1}', "translate_to"),
    ('{"echo_similarity": 0}', "echo_similarity"), ('{"echo_similarity": 1.5}', "echo_similarity"),
    ('{"echo_filter": "yes"}', "echo_filter"), ('{"echo_hold_s": -1}', "echo_hold_s"),
    ('{"echo_window_s": -0.5}', "echo_window_s"), ('{"echo_start_offset_s": -1}', "echo_start_offset_s"),
    ('{"echo_hold_s": NaN}', "echo_hold_s"), ('{"echo_window_s": "long"}', "echo_window_s"),
])
def test_invalid_file_is_reported_with_the_path(tmp_path, content, key):
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        Settings.load(path)
    assert str(path) in str(error.value) and key in str(error.value)
