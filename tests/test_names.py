import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from contexthelper.config import Settings
from contexthelper.events import EventBus
from contexthelper.meeting import Meeting
from contexthelper.names import generate_variants
from contexthelper.transcript import Utterance
from contexthelper.triggers import ASKED, Alert, Triggers, find
from contexthelper.ui.window import MainWindow
from fakes import FakeClock, FakeEngine, NullSource, ScriptedRecognizer, settings as fake_settings, wait_for


@pytest.mark.parametrize("entered", ["Artem", "Артем", "Артём"])
def test_one_name_has_local_variants_for_speech_and_addressee_detection(entered):
    settings = Settings(my_names=[entered])
    assert settings.my_names == [entered]
    assert {"Artem", "Артем", "Артём", "Тёма", "Artyom"} <= set(settings.address_names())
    triggers = Triggers(settings, FakeClock())
    assert find(triggers.names, "Тёма, что думаешь?") == "Тёма"
    assert find(triggers.names, "Обсудим тему на этом звонке?") is None


def test_legacy_manual_aliases_are_preserved():
    settings = Settings(my_names=["Artem", "Тёма", "Personal nickname"])
    assert settings.address_names() == settings.my_names


def test_saved_generated_aliases_follow_the_entered_name(tmp_path):
    path = tmp_path / "settings.json"
    settings = Settings(path=path, my_names=["明慧"], name_variants={"明慧": ["Minghui", "小慧"]})
    settings.save()
    reloaded = Settings.load(path)
    assert reloaded.address_names() == ["明慧", "Minghui", "小慧"]
    reloaded.my_names = ["美玲"]
    assert reloaded.address_names() == ["美玲"]


def test_generated_aliases_are_bounded_and_keep_names_in_other_scripts():
    reply = '```json\n["明慧", "Minghui", "小慧", "minghui", "hey", "123", null, "https://example.test/"]\n```'
    engine = FakeEngine(oneshot_replies=[reply])
    assert generate_variants(engine, "明慧") == ["Minghui", "小慧"]
    method, role, prompt = engine.calls[0]
    assert method == "oneshot" and role == "filter"
    assert prompt.endswith('Given name: "明慧"')


def test_a_known_name_or_a_saved_empty_result_needs_no_request():
    assert not Settings(my_names=["Артем"]).name_to_expand()
    assert not Settings(my_names=["明慧"], name_variants={"明慧": []}).name_to_expand()
    assert Settings(my_names=["明慧"], name_variants={"明慧": "damaged cache"}).name_to_expand() == "明慧"


def test_unavailable_codex_can_fall_back_to_the_selected_subscription_for_a_name():
    preferred = FakeEngine(oneshot_replies=[RuntimeError("not signed in")])
    selected = FakeEngine(oneshot_replies=['["Minghui"]'])
    assert generate_variants(preferred, "明慧", fallback=selected) == ["Minghui"]
    assert len(preferred.calls) == len(selected.calls) == 1


def test_background_name_generation_prefers_codex_and_saves_the_result(tmp_path):
    app = QApplication.instance() or QApplication([])
    entered = threading.Event()
    release = threading.Event()

    class CodexNames(FakeEngine):
        name = "codex"

        def oneshot(self, prompt, role):
            entered.set()
            assert release.wait(5)
            return super().oneshot(prompt, role)

    class Claude(FakeEngine):
        name = "claude"

    cfg = fake_settings(tmp_path, my_names=["明慧"], hotkeys={}, sound=False)
    cfg.save()
    claude = Claude()
    codex = CodexNames(oneshot_replies=['["Minghui", "小慧"]'])
    window = MainWindow(cfg, EventBus(), claude, None, open_settings=lambda parent: None,
                        engines={"claude": claude, "codex": codex})
    try:
        assert entered.wait(1)
        assert cfg.address_names() == ["明慧"]
        window.expand_name()
        release.set()

        def saved():
            app.processEvents()
            return cfg.address_names() == ["明慧", "Minghui", "小慧"]

        assert wait_for(saved)
        assert Settings.load(cfg.path).address_names() == cfg.address_names()
        assert len([call for call in codex.calls if call[0] == "oneshot"]) == 1
        assert not any(call[0] == "oneshot" for call in claude.calls)
    finally:
        release.set()
        window.close()


def test_a_response_for_an_earlier_name_does_not_override_the_settings(tmp_path):
    app = QApplication.instance() or QApplication([])
    cfg = fake_settings(tmp_path, my_names=["明慧"], hotkeys={}, sound=False)
    window = MainWindow(cfg, EventBus(), FakeEngine(), None)
    try:
        cfg.my_names = ["美玲"]
        window.names_ready("明慧", ["Minghui"], None)
        assert cfg.address_names() == ["美玲"]
        cfg.my_names = ["明慧"]
        assert cfg.address_names() == ["明慧", "Minghui"]
    finally:
        window.close()


def test_a_failed_name_lookup_can_retry_after_accepting_settings(tmp_path):
    app = QApplication.instance() or QApplication([])
    cfg = fake_settings(tmp_path, my_names=["明慧"], hotkeys={}, sound=False)
    engine = FakeEngine(oneshot_replies=[RuntimeError("unavailable"), '["Minghui"]'])
    window = MainWindow(cfg, EventBus(), engine, None, open_settings=lambda parent: (None, None))
    try:
        def finished_attempt():
            app.processEvents()
            return not window.name_requests

        assert wait_for(finished_attempt)
        assert len([call for call in engine.calls if call[0] == "oneshot"]) == 1
        window.edit_settings()
        assert wait_for(finished_attempt)
        assert cfg.address_names() == ["明慧", "Minghui"]
        assert len([call for call in engine.calls if call[0] == "oneshot"]) == 2
    finally:
        window.close()


@pytest.mark.parametrize(("updated", "ask"), [(["Minghui"], False), (["artem", "Minghui"], True)])
def test_name_changes_only_reset_recent_mentions_of_removed_names(updated, ask):
    triggers = Triggers(Settings(my_names=["Artem"]), FakeClock())
    triggers.on_utterance(Utterance("them", "Artem joined.", 0, 0))
    assert triggers.name_seen is not None
    triggers.set_names(updated)
    actions = triggers.on_utterance(Utterance("them", "What happened?", 0, 0))
    assert any(isinstance(action, Alert) and action.level == ASKED for action in actions) == ask


def test_a_running_meeting_receives_new_aliases_for_speech_and_future_answers(tmp_path):
    settings = fake_settings(tmp_path, my_names=["明慧"])
    engine = FakeEngine()
    meeting = Meeting(settings, EventBus(), engine, ScriptedRecognizer(), NullSource(), None,
                      "Test call", clock=FakeClock())
    try:
        assert meeting.converse("First question.", "test")
        settings.name_variants["明慧"] = ["Minghui", "小慧"]
        meeting.refresh_names()
        assert wait_for(lambda: find(meeting.triggers.names, "Minghui, what do you think?") == "Minghui")
        assert meeting.listener.keywords == ["明慧", "Minghui", "小慧"]
        assert meeting.converse("Second question.", "test")
        assert "Minghui" in engine.sessions[0].sent[-1] and "小慧" in engine.sessions[0].sent[-1]
    finally:
        meeting.finish()
