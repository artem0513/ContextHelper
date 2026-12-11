import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.ui.live import LiveView
from contexthelper.ui.window import MainWindow
from fakes import FakeEngine, NullSource, ScriptedRecognizer, settings


APP = QApplication.instance() or QApplication([])


def build(tmp_path, translate=False):
    meeting = Meeting(settings(tmp_path, hotkeys={}, sound=False), EventBus(), FakeEngine(), ScriptedRecognizer(),
                      NullSource(), None, "Hint history", "normal", "en")
    if translate:
        assert meeting.set_translation(True)
    return meeting


def send(live, kind, **data):
    assert live.handle(Event(live.meeting.id, kind, data))


def hint(live, index, say="Speak", **data):
    send(live, "hint", id=index, say=say, **{"why": "", "source": "general", "reason": "question", **data})


def test_previous_next_and_latest_follow_a_rapid_series_of_hints(tmp_path):
    live = LiveView(build(tmp_path))
    for index in range(1, 5):
        hint(live, index, f"Answer {index}")
    navigation = live.hero.hint_navigation
    assert live.hero.line.text == "Answer 4" and not navigation.isHidden()
    navigation.previous.click()
    navigation.previous.click()
    assert live.hero.line.text == "Answer 2" and navigation.position.text() == "2 / 4"
    navigation.next.click()
    assert live.hero.line.text == "Answer 3"
    navigation.latest.click()
    assert live.hero.line.text == "Answer 4" and not navigation.next.isEnabled()


def test_browsing_pins_a_hint_during_streaming_and_new_answers(tmp_path):
    live = LiveView(build(tmp_path))
    hint(live, 1, "First answer")
    send(live, "turn_started", reason="question")
    send(live, "hint_delta", reason="question", text="SAY: Second ans")
    assert live.hero.line.text == "Second ans"
    navigation = live.hero.hint_navigation
    assert navigation.previous.isEnabled()
    navigation.previous.click()
    send(live, "hint_delta", reason="question", text="wer")
    assert live.busy and live.hero.line.text == "First answer"
    hint(live, 2, "Second answer")
    hint(live, 3, "", why="The question was for someone else")
    hint(live, 4, "Third answer")
    assert live.hero.line.text == "First answer" and navigation.position.text() == "1 / 3"
    navigation.next.click()
    assert live.hero.line.text == "Second answer"
    navigation.latest.click()
    hint(live, 5, "Fourth answer")
    assert live.hero.line.text == "Fourth answer"


def test_hint_history_keeps_late_translations_reasons_and_sources(tmp_path):
    live = LiveView(build(tmp_path, translate=True))
    hint(live, 1, "First answer", why="first rationale", source="code", reason="hard")
    hint(live, 2, "Second answer", why="second rationale", source="log")
    send(live, "hint_translation", id=1, source="First answer", text="Первый ответ", language="ru")
    assert live.hero.line.text == "Second answer" and live.hero.translation.pending
    live.hero.hint_navigation.previous.click()
    assert live.hero.line.text == "First answer" and live.hero.why.full_text == "first rationale"
    assert live.hero.source.text() == "From the code" and not live.hero.reason.isHidden()
    assert live.hero.translation.text.text() == "Первый ответ" and not live.hero.translation.pending
    live.hero.hint_navigation.next.click()
    assert live.hero.source.text() == "From the decision log" and live.hero.reason.isHidden()


def test_mini_and_main_share_the_selected_hint(tmp_path):
    meeting = build(tmp_path)
    window = MainWindow(meeting.settings, meeting.bus, meeting.engine, meeting.recognizer, None)
    live = window.show_live(meeting)
    try:
        hint(live, 1, "First answer")
        hint(live, 2, "Second answer")
        assert window.mini.line.text == "Second answer"
        window.mini.hint_navigation.previous.click()
        assert window.mini.line.text == live.hero.line.text == "First answer"
        hint(live, 3, "Third answer")
        assert window.mini.line.text == "First answer"
        live.hero.hint_navigation.latest.click()
        assert window.mini.line.text == "Third answer"
    finally:
        meeting.discard()
        window.drop_live()
        window.close()
