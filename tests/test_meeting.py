import copy
import json
import time
from datetime import datetime

import numpy as np
import pytest

from contexthelper.audio import SAMPLE_RATE
from contexthelper.audio_source import FileAudioSource
from contexthelper.engine.base import EngineError, LimitInfo
from contexthelper import meeting as meeting_module
from contexthelper.events import EventBus
from contexthelper.meeting import Meeting, folder_name
from contexthelper.transcript import Utterance
from contexthelper.triggers import find
from contexthelper.vad import Segmenter
from fakes import (ME_LEVEL, SUMMARY, FakeClock, FakeEngine, NullSource, Recorder, ScaledClock, ScriptedRecognizer,
                   energy, session_info, settings, silence, tone, wait_for)

LONG = "we need to decide today how the order cancellation should behave when the payment gateway times out"
ANSWER = "Let me check.\nSAY: We retry twice because the gateway times out.\nWHY: decision log, PROJ-142\nSOURCE: log"
TICKS = 0.7


def build(tmp_path, engine=None, recognizer=None, source=None, clock=None, language="en", **overrides):
    bus = EventBus()
    recorder = Recorder(bus)
    engine = engine or FakeEngine()
    clock = clock or FakeClock()
    meeting = Meeting(settings(tmp_path, **overrides), bus, engine, recognizer or ScriptedRecognizer(),
                      source or NullSource(), session_info(tmp_path / "work"), "Sprint review", "review", language,
                      clock=clock, segmenter_factory=lambda: Segmenter(detector=energy))
    return meeting, engine, recorder, clock


def say(meeting, clock, speaker, text, seconds=2.0, after=1.5):
    meeting.on_speech(speaker, True, meeting.now())
    clock.advance(seconds)
    meeting.on_speech(speaker, False, meeting.now())
    meeting.on_utterance(Utterance(speaker, text, meeting.now() - seconds, meeting.now()))
    clock.advance(after)


def sends(engine):
    return engine.forks[0].sent if engine.forks else []


def test_prepare_writes_brief_and_glossary_and_sets_topics_and_keywords(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert meeting.prepare()
    assert engine.calls == [("fork", "work-session", "review")]
    prompt = sends(engine)[0]
    assert "Sprint review" in prompt and str(tmp_path / "work" / ".contexthelper" / "decisions.md") in prompt
    assert (meeting.folder / "brief.md").read_text(encoding="utf-8") == "## PROJ-142\n- OrderService.cancelOrder " \
                                                                         "retries twice.\n"
    glossary = {"names": ["Maria"], "tickets": ["PROJ-142"], "terms": ["OrderService.cancelOrder"]}
    assert json.loads((meeting.folder / "glossary.json").read_text(encoding="utf-8")) == glossary
    assert events.of("brief") == [{"path": str(meeting.folder / "brief.md"), "glossary": glossary,
                                   "text": "## PROJ-142\n- OrderService.cancelOrder retries twice."}]
    assert meeting.listener.keywords == ["Artem", "Артем", "Артём", "Тёма", "Maria", "PROJ-142",
                                         "OrderService.cancelOrder"]
    assert wait_for(lambda: find(meeting.triggers.topics, "the cancel order method") == "OrderService.cancelOrder")
    assert events.of("hint") == [] and events.of("hint_delta") == []
    assert events.of("turn_started") == [{"chars": len(prompt), "reason": "prepare"}]
    assert events.of("usage")[-1]["turns"] == 1
    assert meeting.folder.name.endswith("_Sprint review") and (meeting.folder / "transcript.md").exists()
    meeting.finish()


def test_passive_mode_records_but_sends_nothing(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    for _ in range(3):
        say(meeting, clock, "them", LONG, after=10)
    say(meeting, clock, "me", "ok", after=60)
    time.sleep(TICKS)
    assert len(sends(engine)) == 1
    assert events.of("mode") == [] and events.of("alert") == []
    assert len(events.of("utterance")) == 4
    assert events.of("utterance")[0] == {"speaker": "them", "text": LONG, "start": pytest.approx(0.0),
                                         "end": pytest.approx(2.0)}
    lines = (meeting.folder / "transcript.md").read_text(encoding="utf-8").splitlines()
    assert sum(1 for line in lines if line.startswith("- [them ")) == 3
    meeting.finish()


def test_name_and_question_alert_asked_and_one_turn_with_a_parsed_hint(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    engine.replies = [ANSWER]
    meeting.start()
    say(meeting, clock, "them", "Artem, why did you change the retry policy?")
    assert wait_for(lambda: events.of("hint"))
    assert events.of("mode") == [{"mode": "active", "reason": "name"}]
    assert events.of("alert") == [{"level": "asked", "topic": "Artem"}]
    assert events.of("hint") == [{"say": "We retry twice because the gateway times out.",
                                  "why": "decision log, PROJ-142", "source": "log", "raw": ANSWER,
                                  "reason": "activated"}]
    assert "".join(d["text"] for d in events.of("hint_delta")) == ANSWER
    assert "Artem, why did you change the retry policy?" in sends(engine)[1]
    assert sends(engine)[1].startswith("You are now following the call live")
    clock.advance(30)
    time.sleep(TICKS)
    assert len(sends(engine)) == 2
    usage = events.of("usage")[-1]
    assert (usage["turns"], usage["input_tokens"], usage["output_tokens"]) == (2, 200, 20)
    assert (usage["cache_read_tokens"], usage["cache_write_tokens"]) == (2000, 100)
    assert usage["cost_usd"] == pytest.approx(0.02) and usage["limit_kind"] is None
    assert json.loads((meeting.folder / "usage.json").read_text(encoding="utf-8")) == usage
    meeting.finish()


def test_text_built_up_during_a_running_turn_goes_into_the_next_turn(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: len(events.of("hint")) == 1)
    engine.hold.clear()
    engine.turn_started.clear()
    say(meeting, clock, "them", "Why is the timeout so short?")
    assert engine.turn_started.wait(5)
    say(meeting, clock, "them", "And the second retry, why was it needed?")
    say(meeting, clock, "me", "Let me check that")
    time.sleep(TICKS)
    assert len(sends(engine)) == 3
    engine.hold.set()
    assert wait_for(lambda: len(sends(engine)) == 4)
    assert "Why is the timeout so short?" in sends(engine)[2]
    assert "a question was asked" in sends(engine)[3]
    assert "And the second retry, why was it needed?" in sends(engine)[3]
    assert "[me " in sends(engine)[3] and "Let me check that" in sends(engine)[3]
    assert "timeout so short" not in sends(engine)[3]
    assert wait_for(lambda: len(events.of("hint")) == 3)
    assert [h["reason"] for h in events.of("hint")] == ["activated", "question", "question"]
    meeting.finish()


def test_activation_sends_the_recent_window_and_a_summary_of_the_passive_part(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday", after=400)
    say(meeting, clock, "them", "Release notes are ready", after=5)
    meeting.toggle_active()
    assert wait_for(lambda: len(sends(engine)) == 2)
    oneshots = [c for c in engine.calls if c[0] == "oneshot"]
    assert len(oneshots) == 1 and oneshots[0][1] == "filter" and "We agreed to ship on Friday" in oneshots[0][2]
    assert "- earlier: small talk" in sends(engine)[1]
    assert "Release notes are ready" in sends(engine)[1]
    assert "We agreed to ship on Friday" not in sends(engine)[1]
    meeting.finish()


def test_finish_writes_the_summary_from_the_fork_only(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    original = copy.deepcopy(meeting.session_info)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday", after=400)
    say(meeting, clock, "them", "Artem, is the migration done?")
    assert wait_for(lambda: events.of("hint"))
    text = meeting.finish()
    assert text == SUMMARY
    assert (meeting.folder / "summary.md").read_text(encoding="utf-8") == SUMMARY + "\n"
    assert events.of("summary") == [{"path": str(meeting.folder / "summary.md"), "text": SUMMARY}]
    summary_prompt = sends(engine)[-1]
    assert summary_prompt.startswith("The call is over")
    assert "We agreed to ship on Friday" in summary_prompt
    assert "Artem, is the migration done?" in summary_prompt
    assert summary_prompt.index("We agreed to ship on Friday") < summary_prompt.index("Artem, is the migration done?")
    assert [c for c in engine.calls if c[0] != "oneshot"] == [("fork", "work-session", "review")]
    assert all(c[1] == "filter" for c in engine.calls if c[0] == "oneshot")
    assert len(engine.forks) == 1 and engine.forks[0].closed and engine.forks[0].asked == []
    assert meeting.session_info == original
    assert meeting.source.stopped == 1 and events.of("status")[-1] == {"text": "finished"}
    assert json.loads((meeting.folder / "usage.json").read_text(encoding="utf-8"))["turns"] == 3
    assert meeting.finish() is None
    meeting.ask_now()
    meeting.toggle_active()
    meeting.ask_hard()
    assert len(sends(engine)) == 3


def test_finish_without_speech_does_not_fork(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert meeting.finish() == "No speech was recorded."
    assert engine.calls == [] and (meeting.folder / "summary.md").exists()


def test_not_for_me_records_the_last_alert_with_context(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert not meeting.not_for_me()
    meeting.start()
    say(meeting, clock, "them", "Artem from the other team did it")
    assert wait_for(lambda: events.of("alert"))
    assert meeting.not_for_me()
    record = json.loads((meeting.folder / "false_alarms.jsonl").read_text(encoding="utf-8"))
    assert (record["level"], record["topic"], record["meeting"]) == ("attention", "Artem", "Sprint review")
    assert "Artem from the other team did it" in record["context"] and record["mode"] == "active"
    meeting.finish()


def test_ask_hard_asks_once_with_the_hard_role_on_the_last_turn(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "Artem, why did you change the retry policy?")
    assert wait_for(lambda: events.of("hint"))
    engine.replies = [ANSWER]
    meeting.ask_hard()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    text, role = engine.forks[0].asked[0]
    assert role == "hard" and "Artem, why did you change the retry policy?" in text
    assert events.of("hint")[-1]["reason"] == "hard" and events.of("hint")[-1]["source"] == "log"
    assert len(sends(engine)) == 2
    meeting.finish()


def test_filter_skips_a_turn_and_carries_its_text_forward(tmp_path):
    engine = FakeEngine(oneshot_replies=["NO", "YES"])
    meeting, engine, events, clock = build(tmp_path, engine=engine, filter_enabled=True)
    meeting.prepare()
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: len(events.of("hint")) == 1)
    say(meeting, clock, "them", "Is lunch at noon?")
    assert wait_for(lambda: {"text": "skipped by the filter (question)"} in events.of("status"))
    assert len(sends(engine)) == 2
    say(meeting, clock, "them", "And why did the retry change?")
    assert wait_for(lambda: len(sends(engine)) == 3)
    assert "Is lunch at noon?" in sends(engine)[2] and "And why did the retry change?" in sends(engine)[2]
    assert [c[1] for c in engine.calls if c[0] == "oneshot"] == ["filter", "filter"]
    meeting.finish()


def test_text_held_back_by_the_filter_goes_into_the_next_activation(tmp_path):
    engine = FakeEngine(oneshot_replies=["NO"])
    meeting, engine, events, clock = build(tmp_path, engine=engine, filter_enabled=True)
    meeting.prepare()
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: len(events.of("hint")) == 1)
    say(meeting, clock, "them", "Is lunch at noon?")
    assert wait_for(lambda: {"text": "skipped by the filter (question)"} in events.of("status"))
    meeting.toggle_active()
    meeting.toggle_active()
    assert wait_for(lambda: len(sends(engine)) == 3)
    assert sends(engine)[2].startswith("You are now following the call live")
    assert "Is lunch at noon?" in sends(engine)[2]
    meeting.finish()


def test_engine_errors_are_published_and_the_meeting_goes_on(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    engine.replies = [EngineError("rate limited")]
    engine.limit = LimitInfo("seven_day", 0.42, datetime(2026, 12, 8, 10, 0), "allowed_warning")
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: {"message": "agent: rate limited"} in events.of("error"))
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert events.of("hint")[0]["reason"] == "hotkey" and events.of("hint")[0]["say"] == ""
    usage = events.of("usage")[-1]
    assert (usage["limit_kind"], usage["limit_utilization"], usage["limit_status"]) == ("seven_day", 0.42,
                                                                                        "allowed_warning")
    assert usage["limit_resets_at"] == "2026-12-08T10:00:00" and usage["turns"] == 2
    assert len(engine.forks) == 1 and not engine.forks[0].closed
    meeting.finish()


def test_a_dead_fork_is_closed_and_the_next_turn_forks_again_with_the_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    engine.replies = [EngineError("claude sent nothing for 180 s", fatal=True)]
    meeting.ask_hard()
    assert wait_for(lambda: {"message": "agent: claude sent nothing for 180 s"} in events.of("error"))
    assert len(engine.forks) == 1 and not engine.forks[0].closed
    engine.replies = [EngineError("claude exited (code 3): boom", fatal=True)]
    meeting.ask_now()
    assert wait_for(lambda: {"message": "agent: claude exited (code 3): boom"} in events.of("error"))
    assert wait_for(lambda: engine.forks[0].closed)
    assert {"text": "the agent session ended; the next turn forks it again"} in events.of("status")
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert len(engine.forks) == 2 and engine.calls.count(("fork", "work-session", "review")) == 2
    assert engine.forks[1].sent[0].startswith("Meeting rules")
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert not engine.forks[1].sent[1].startswith("Meeting rules")
    assert meeting.finish() == SUMMARY and engine.forks[1].closed


def test_finish_stops_a_turn_that_does_not_end_and_writes_the_full_summary_on_a_new_fork(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting_module, "JOIN_S", 1.0)
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    engine.hold.clear()
    meeting.ask_now()
    assert engine.turn_started.wait(5)
    stuck = engine.forks[0]

    def close():
        stuck.closed = True
        engine.hold.set()
    stuck.close = close
    assert meeting.finish() == SUMMARY
    assert stuck.closed and len(engine.forks) == 2
    assert {"message": "agent: the running turn did not finish in time; stopping it"} in events.of("error")
    summary_prompt = engine.forks[1].sent[-1]
    assert summary_prompt.startswith("The call is over") and "We agreed to ship on Friday" in summary_prompt


def test_finish_returns_without_a_summary_when_the_turn_never_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting_module, "JOIN_S", 0.2)
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    engine.hold.clear()
    meeting.ask_now()
    assert engine.turn_started.wait(5)
    started = time.monotonic()
    try:
        assert meeting.finish() is None
        assert time.monotonic() - started < 5
        assert {"message": "agent: the running turn did not stop; no summary was written"} in events.of("error")
        assert engine.forks[0].closed and not (meeting.folder / "summary.md").exists()
        assert events.of("status")[-1] == {"text": "finished"}
    finally:
        engine.hold.set()


def test_first_turn_without_prepare_forks_lazily_and_carries_the_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert sends(engine)[0].startswith("Meeting rules") and "You are now following" in sends(engine)[0]
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert not sends(engine)[1].startswith("Meeting rules")
    meeting.finish()


def test_audio_feed_end_to_end_with_a_recognition_error(tmp_path):
    recognizer = ScriptedRecognizer(them=["Artem, why two retries?"], me=["I can explain that part"], fail={1})
    meeting, engine, events, clock = build(tmp_path, recognizer=recognizer, language="auto")
    meeting.prepare()
    meeting.start()
    them = np.concatenate([silence(0.5), tone(1.5), silence(1.0), tone(2.0), silence(3.0)])
    block = SAMPLE_RATE // 10
    for start in range(0, len(them), block):
        clock.advance(0.1)
        meeting.on_audio("them", them[start:start + block])
    assert wait_for(lambda: events.of("hint"))
    assert events.of("error") == [{"message": "recognition (them): HTTP 500"}]
    assert events.of("alert") == [{"level": "asked", "topic": "Artem"}]
    assert recognizer.calls[1]["language"] is None and "PROJ-142" in recognizer.calls[1]["keywords"]
    me = np.concatenate([tone(1.5, ME_LEVEL), silence(1.0)])
    for start in range(0, len(me), block):
        clock.advance(0.1)
        meeting.on_audio("me", me[start:start + block])
    assert wait_for(lambda: len(events.of("utterance")) == 2)
    assert recognizer.calls[-1]["language"] is None and events.of("utterance")[-1]["speaker"] == "me"
    meeting.finish()


def test_file_audio_source_end_to_end(tmp_path):
    recognizer = ScriptedRecognizer(them=["Artem, why did you change the retry policy?"])
    source = FileAudioSource(them=np.concatenate([silence(0.5), tone(2.0)]), speed=8, tail_s=3.0)
    meeting, engine, events, clock = build(tmp_path, recognizer=recognizer, source=source, clock=ScaledClock(8))
    meeting.prepare()
    meeting.start()
    assert source.wait(5)
    assert wait_for(lambda: events.of("hint"))
    assert events.of("alert") == [{"level": "asked", "topic": "Artem"}]
    assert meeting.finish() == SUMMARY


PNG, PNG2 = b"\x89PNG\r\n\x1a\nfirst", b"\x89PNG\r\n\x1a\nsecond"
NOTE = "Андрей спрашивает: почему ты добавил эту строку?"


def test_send_note_queues_one_manual_turn_with_the_note_the_images_and_the_new_transcript(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: len(events.of("hint")) == 1)
    say(meeting, clock, "them", "Let me share my screen")
    time.sleep(TICKS)
    assert len(sends(engine)) == 2
    assert meeting.send_note(f"  {NOTE} ", [PNG, PNG2])
    assert wait_for(lambda: len(events.of("hint")) == 2)
    prompt = sends(engine)[2]
    assert prompt.startswith("The owner typed a note during the call and attached 2 screenshots")
    assert "Let me share my screen" in prompt and NOTE in prompt and "Grep for the exact text" in prompt
    assert "[me (typed)" not in prompt
    assert engine.forks[0].images == [[], [], [PNG, PNG2]]
    assert events.of("hint")[-1]["reason"] == "manual"
    assert (meeting.folder / "screenshots" / "001.png").read_bytes() == PNG
    assert (meeting.folder / "screenshots" / "002.png").read_bytes() == PNG2
    line = f"{NOTE} [screenshots/001.png, screenshots/002.png]"
    typed = events.of("utterance")[-1]
    assert (typed["speaker"], typed["text"]) == ("me (typed)", line)
    lines = (meeting.folder / "transcript.md").read_text(encoding="utf-8").splitlines()
    assert lines[-1].startswith("- [me (typed) ") and lines[-1].endswith(f"] {line}")
    clock.advance(30)
    time.sleep(TICKS)
    assert len(sends(engine)) == 3
    assert meeting.finish() == SUMMARY
    assert f"] {line}" in sends(engine)[-1]


def test_a_note_during_a_running_turn_waits_for_it_and_keeps_the_transcript(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    meeting.toggle_active()
    assert wait_for(lambda: len(events.of("hint")) == 1)
    engine.hold.clear()
    engine.turn_started.clear()
    say(meeting, clock, "them", "Why is the timeout so short?")
    assert engine.turn_started.wait(5)
    say(meeting, clock, "them", "Here is the diff on my screen")
    assert meeting.send_note("which line does he mean?", [PNG])
    say(meeting, clock, "them", "And why the second retry?")
    time.sleep(TICKS)
    assert len(sends(engine)) == 3
    engine.hold.set()
    assert wait_for(lambda: len(events.of("hint")) == 3)
    manual = sends(engine)[3]
    assert manual.startswith("The owner typed a note") and "which line does he mean?" in manual
    assert "Here is the diff on my screen" in manual and "And why the second retry?" in manual
    assert "timeout so short" not in manual
    assert engine.forks[0].images[3] == [PNG]
    clock.advance(30)
    time.sleep(TICKS)
    assert len(sends(engine)) == 4
    say(meeting, clock, "them", "Is that clear now?")
    assert wait_for(lambda: len(events.of("hint")) == 4)
    assert "Is that clear now?" in sends(engine)[4] and "second retry" not in sends(engine)[4]
    assert [h["reason"] for h in events.of("hint")] == ["activated", "question", "manual", "question"]
    meeting.finish()


def test_a_note_in_passive_mode_activates_and_the_summary_sees_the_typed_line(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday", after=400)
    say(meeting, clock, "them", "Look at line 12 of db.py", after=5)
    assert meeting.send_note("what does he ask about?")
    assert wait_for(lambda: len(events.of("hint")) == 1)
    assert events.of("mode") == [{"mode": "active", "reason": "manual"}]
    prompt = sends(engine)[1]
    assert prompt.startswith("The owner typed a note during the call. Answer")
    assert "- earlier: small talk" in prompt and "Look at line 12 of db.py" in prompt
    assert "We agreed to ship on Friday" not in prompt
    assert prompt.count("what does he ask about?") == 1 and "screenshot" not in prompt
    assert engine.forks[0].images[1] == [] and not (meeting.folder / "screenshots").exists()
    assert meeting.finish() == SUMMARY
    assert "] what does he ask about?" in sends(engine)[-1]


def test_an_empty_note_is_ignored_and_a_finished_meeting_takes_none(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert not meeting.send_note("   ")
    assert not meeting.send_note("", [])
    meeting.finish()
    assert not meeting.send_note("late", [PNG])
    assert engine.calls == [] and events.of("utterance") == []
    assert not (meeting.folder / "screenshots").exists()


def test_meeting_folders_are_named_by_time_and_safe_name(tmp_path):
    when = datetime(2026, 12, 5, 10, 7)
    assert folder_name('Sprint: review/1?', when) == "2026-12-05_1007_Sprint_ review_1"
    assert folder_name("..", when) == "2026-12-05_1007_meeting"
    first, *_ = build(tmp_path)
    second, *_ = build(tmp_path)
    assert first.folder != second.folder and first.id != second.id
    assert second.folder.name.startswith(first.folder.name)
    first.finish()
    second.finish()


@pytest.mark.parametrize("language, expected", [("en", "en"), ("auto", "auto"), ("ru", "auto"), ("de", "auto")])
def test_only_english_pins_the_language_everything_else_is_automatic(tmp_path, language, expected):
    recognizer = ScriptedRecognizer(them=["Hello"])
    meeting, engine, events, clock = build(tmp_path, recognizer=recognizer, language=language)
    assert (meeting.language, meeting.listener.language) == (expected, expected)
    them = np.concatenate([tone(1.5), silence(1.0)])
    for start in range(0, len(them), SAMPLE_RATE // 10):
        clock.advance(0.1)
        meeting.on_audio("them", them[start:start + SAMPLE_RATE // 10])
    assert wait_for(lambda: events.of("utterance"))
    assert recognizer.calls[0]["language"] == (expected if expected == "en" else None)
    meeting.finish()
