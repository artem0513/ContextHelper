import copy
import json
import re
import threading
import time
from datetime import datetime

import numpy as np
import pytest

from contexthelper.audio import SAMPLE_RATE
from contexthelper.audio_source import FileAudioSource
from contexthelper.engine.base import EngineError, LimitInfo
from contexthelper import meeting as meeting_module
from contexthelper import prompts
from contexthelper.events import EventBus
from contexthelper.meeting import ECHO_FOUND, Meeting, folder_name
from contexthelper.transcript import Utterance
from contexthelper.translation import MAX_PENDING_LINES, mostly_latin
from contexthelper.triggers import find
from contexthelper.vad import Segmenter
from fakes import (ME_LEVEL, SUMMARY, TRANSLATE, FakeClock, FakeEngine, NullSource, Recorder, ScaledClock,
                   ScriptedRecognizer, energy, session_info, settings, silence, tone, wait_for)

LONG = "we need to decide today how the order cancellation should behave when the payment gateway times out"
ANSWER = "Let me check.\nSAY: We retry twice because the gateway times out.\nWHY: decision log, PROJ-142\nSOURCE: log"
TICKS = 0.7


def build(tmp_path, engine=None, recognizer=None, source=None, clock=None, language="en", general=False, **overrides):
    bus = EventBus()
    recorder = Recorder(bus)
    engine = engine or FakeEngine()
    clock = clock or FakeClock()
    meeting = Meeting(settings(tmp_path, **overrides), bus, engine, recognizer or ScriptedRecognizer(),
                      source or NullSource(), None if general else session_info(tmp_path / "work"), "Sprint review",
                      "review", language, clock=clock, segmenter_factory=lambda: Segmenter(detector=energy))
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
    assert events.of("utterance")[0] == {"index": 0, "speaker": "them", "text": LONG, "start": pytest.approx(0.0),
                                         "end": pytest.approx(2.0), "translating": False, "phrase": "", "voice": "", "who": ""}
    assert [u["index"] for u in events.of("utterance")] == [0, 1, 2, 3]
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
    assert events.of("hint") == [{"id": 1, "say": "We retry twice because the gateway times out.",
                                  "why": "decision log, PROJ-142", "source": "log", "raw": ANSWER,
                                  "reason": "activated", "translating": False}]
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


@pytest.mark.parametrize("request_kind", ["activate", "note"])
def test_codex_uses_one_turn_for_an_answer_after_passive_listening(tmp_path, request_kind):
    meeting, engine, events, clock = build(tmp_path)
    engine.name = "codex"
    try:
        meeting.prepare()
        meeting.start()
        say(meeting, clock, "them", "We agreed to ship on Friday", after=400)
        say(meeting, clock, "them", "Release notes are ready", after=5)
        if request_kind == "note":
            assert meeting.send_note("What did we agree?")
        else:
            meeting.toggle_active()
        assert wait_for(lambda: len(events.of("hint")) == 1)
        assert not any(call[0] == "oneshot" for call in engine.calls)
        assert len(sends(engine)) == 2  # brief, then the live answer
        assert "Earlier transcript" in sends(engine)[1]
        assert "We agreed to ship on Friday" in sends(engine)[1]
        assert "Release notes are ready" in sends(engine)[1]
    finally:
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


def test_a_dead_fork_that_answered_before_is_continued_with_its_memory(tmp_path):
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
    assert {"text": "the agent session ended; the next turn continues it"} in events.of("status")
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert engine.calls.count(("fork", "work-session", "review")) == 1
    assert ("resume", engine.forks[0].id, "review") in engine.calls and engine.forks[1].id == engine.forks[0].id
    assert not engine.forks[1].sent[0].startswith("Meeting rules")
    assert {"text": "continuing the assistant session"} in events.of("status")
    assert meeting.finish() == SUMMARY and engine.forks[1].closed


def test_a_fork_that_dies_before_its_first_answer_is_forked_again_with_the_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    engine.replies = [EngineError("claude exited (code 3): boom", fatal=True)]
    meeting.ask_now()
    assert wait_for(lambda: engine.forks and engine.forks[0].closed)
    assert {"text": "the agent session ended; the next turn forks it again"} in events.of("status")
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert engine.calls.count(("fork", "work-session", "review")) == 2 and not any(
        call[0] == "resume" for call in engine.calls)
    assert engine.forks[1].sent[0].startswith("Meeting rules")
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert not engine.forks[1].sent[1].startswith("Meeting rules")
    assert meeting.finish() == SUMMARY and engine.forks[1].closed


def test_a_continued_fork_that_dies_again_before_answering_makes_the_next_turn_fork_anew(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    engine.replies = [EngineError("claude exited (code 3): boom", fatal=True),
                      EngineError("prompt is too long", fatal=True)]
    meeting.ask_now()
    assert wait_for(lambda: engine.forks[0].closed)
    meeting.ask_now()
    assert wait_for(lambda: len(engine.forks) == 2 and engine.forks[1].closed)
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert [call[0] for call in engine.calls if call[0] in ("fork", "resume")] == ["fork", "resume", "fork"]
    assert engine.forks[2].sent[0].startswith("Meeting rules")
    meeting.finish()


def test_a_dead_general_session_starts_a_new_one_with_the_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    engine.replies = [EngineError("claude exited (code 3): boom", fatal=True)]
    meeting.ask_now()
    assert wait_for(lambda: engine.sessions[0].closed)
    assert {"text": "the agent session ended; the next turn starts a new one"} in events.of("status")
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert engine.sessions[1].sent[0].startswith("Meeting rules") and not any(
        call[0] == "resume" for call in engine.calls)
    meeting.finish()


def test_hints_md_records_how_long_each_turn_took(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    say(meeting, clock, "them", "Can you explain the retry?", after=2.5)
    assert wait_for(lambda: events.of("hint"))
    line = (meeting.folder / meeting_module.HINTS_FILE).read_text(encoding="utf-8").splitlines()[0]
    assert re.search(r"\(question; \d+\.\d s after speech, first word \d+\.\d s, done \d+\.\d s\) SAY:", line)
    meeting.finish()
    assert meeting_module.timing_text(None, None, 2.04) == "done 2.0 s"
    assert meeting_module.timing_text(1.26, 0.8, 3.0) == "1.3 s after speech, first word 0.8 s, done 3.0 s"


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
    assert events.of("error") == [{"message": "recognition (them): HTTP 500. That phrase was skipped."}]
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


GENERAL_ANSWER = ("SAY: REST is simpler; gRPC is faster for service calls.\nWHY: gRPC uses HTTP/2 and binary messages\n"
                  "SOURCE: general")
GENERAL_SAY = "REST is simpler; gRPC is faster for service calls."
LINES = ["We should ship the release on Friday", "The payment gateway still times out",
         "Can we move the demo to Monday"]


def agent_sends(engine, role="review"):
    return next((s.sent for s in engine.sessions if s.role == role), [])


def translation_sends(engine):
    return [text.splitlines()[-1] for s in engine.sessions if s.role == "filter" for text in s.sent]


def translated(text):
    return "RU " + text


def test_a_general_meeting_needs_no_brief_starts_active_and_answers_with_the_general_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    assert meeting.is_general and meeting.mode == "active"
    assert meeting.prepare()
    assert engine.calls == [] and not (meeting.folder / "brief.md").exists()
    meeting.start()
    clock.advance(300)
    time.sleep(TICKS)
    assert engine.calls == [] and events.of("mode") == []
    engine.replies = [GENERAL_ANSWER]
    say(meeting, clock, "them", "How is gRPC different from REST?")
    assert wait_for(lambda: events.of("hint"))
    assert engine.calls == [("new_session", "review")] and engine.forks == []
    first = agent_sends(engine)[0]
    assert first.startswith("Meeting rules") and "no access to the owner's code" in first and "git" not in first
    assert "How is gRPC different from REST?" in first and "a question was asked" in first
    hint = events.of("hint")[0]
    assert (hint["id"], hint["say"], hint["source"], hint["reason"]) == (1, GENERAL_SAY, "general", "question")
    clock.advance(300)
    time.sleep(TICKS)
    assert len(agent_sends(engine)) == 1 and events.of("mode") == []
    say(meeting, clock, "them", "And which one streams better?")
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert not agent_sends(engine)[1].startswith("Meeting rules") and "which one streams" in agent_sends(engine)[1]
    assert {"text": "starting the assistant"} in events.of("status")
    assert meeting.finish() == SUMMARY
    summary_prompt = agent_sends(engine)[-1]
    assert summary_prompt.startswith("The call is over")
    assert "How is gRPC different from REST?" in summary_prompt and "which one streams better" in summary_prompt
    assert engine.sessions[0].closed and engine.forks == []
    assert (meeting.folder / "summary.md").read_text(encoding="utf-8") == SUMMARY + "\n"


def test_a_general_meeting_still_alerts_and_takes_notes_screenshots_and_hard_questions(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    say(meeting, clock, "them", "Artem, can you explain what gRPC is?")
    assert wait_for(lambda: events.of("hint"))
    assert events.of("alert") == [{"level": "asked", "topic": "Artem"}] and events.of("mode") == []
    assert meeting.send_note("what is on the screen?", [PNG])
    assert wait_for(lambda: len(events.of("hint")) == 2)
    note = agent_sends(engine)[1]
    assert note.startswith("The owner typed a note") and "general knowledge" in note and "Grep" not in note
    assert engine.sessions[0].images == [[], [PNG]]
    meeting.ask_hard()
    assert wait_for(lambda: len(events.of("hint")) == 3)
    text, role = engine.sessions[0].asked[0]
    assert role == "hard" and text.startswith("Meeting rules") and "no access to the owner's code" in text
    assert "Think it through" in text and "Artem, can you explain what gRPC is?" in text
    assert "what is on the screen?" in text
    assert engine.calls == [("new_session", "review")]
    meeting.finish()


def test_transcript_text_and_path_work_during_and_after_the_meeting(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.on_utterance(Utterance("them", "We agreed to ship on Friday", 5.0, 7.0))
    meeting.on_utterance(Utterance("me", "Yes", 1.0, 2.0))
    clock.advance(10)
    assert meeting.send_note("which line?", [PNG])
    at = meeting.transcript.clock
    expected = (f"{at(1.0)} Me: Yes\n{at(5.0)} Them: We agreed to ship on Friday\n"
                f"{at(10.0)} Me (typed): which line? [screenshots/001.png]")
    assert meeting.transcript_text() == expected
    assert re.fullmatch(r"\d\d:\d\d:\d\d Me: Yes", meeting.transcript_text().splitlines()[0])
    assert meeting.transcript_path == meeting.folder / "transcript.md" and meeting.transcript_path.is_file()
    assert meeting.finish() == SUMMARY
    assert meeting.transcript_text() == expected and meeting.transcript_path.is_file()


def test_discard_stops_closes_the_agent_and_translation_and_removes_only_its_own_folder(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    sibling, *_ = build(tmp_path)
    keep = tmp_path / "meetings" / "notes.txt"
    keep.write_text("keep", encoding="utf-8")
    meeting.prepare()
    meeting.start()
    assert meeting.set_translation(True)
    say(meeting, clock, "them", "Artem, why did you change the retry policy?")
    assert wait_for(lambda: events.of("hint") and events.of("translation"))
    assert meeting.discard()
    assert not meeting.folder.exists() and sibling.folder.is_dir() and keep.read_text(encoding="utf-8") == "keep"
    assert meeting.source.stopped == 1 and not meeting.listening and not meeting.translation_enabled
    assert engine.forks[0].closed and [s.role for s in engine.sessions] == ["filter"] and engine.sessions[0].closed
    assert events.of("status")[-1] == {"text": "discarded"} and events.of("summary") == []
    assert events.of("error") == []
    sent, utterances = len(sends(engine)), len(events.of("utterance"))
    assert meeting.discard()
    assert meeting.finish() is None and not meeting.prepare() and not meeting.send_note("late")
    assert not meeting.set_translation(True)
    meeting.on_utterance(Utterance("them", "late words from the call", 50.0, 51.0))
    meeting.ask_now()
    meeting.ask_hard()
    time.sleep(TICKS)
    assert len(sends(engine)) == sent and len(engine.forks) == 1 and len(events.of("utterance")) == utterances
    assert not meeting.folder.exists() and events.of("error") == []
    sibling.finish()


def test_discard_ends_a_running_turn_without_a_summary(tmp_path, monkeypatch):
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
    started = time.monotonic()
    assert meeting.discard()
    assert time.monotonic() - started < 5
    assert stuck.closed and len(engine.forks) == 1 and not meeting.folder.exists()
    assert events.of("summary") == []


def test_discard_after_finish_removes_the_folder_and_a_folder_outside_the_meetings_dir_is_kept(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert meeting.finish() == "No speech was recorded."
    assert meeting.discard() and not meeting.folder.exists()
    other, _, other_events, _ = build(tmp_path)
    other.settings.meetings_dir = tmp_path / "elsewhere"
    assert not other.discard()
    assert other.folder.is_dir() and other_events.of("error")[-1]["message"].startswith("not deleted:")


@pytest.mark.parametrize("text, expected", [
    ("Why did you change the retry policy?", True), ("Вася said the build is green", True),
    ("Почему ты поменял retry policy в OrderService?", False), ("Чому ти змінив цей метод?", False),
    ("Ok thanks", False), ("PROJ-142 123 456", False), ("", False)])
def test_only_mostly_latin_lines_of_a_few_words_need_a_translation(text, expected):
    assert mostly_latin(text) == expected


def test_a_short_english_say_line_still_counts():
    assert mostly_latin("Agreed.", 1) and not mostly_latin("Согласен.", 1) and not mostly_latin("-", 1)


def test_translation_runs_on_its_own_cheap_session_in_order_and_is_never_written(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    assert not meeting.translation_enabled
    say(meeting, clock, "them", "This line comes before translation is on")
    assert meeting.set_translation(True) and meeting.translation_enabled
    engine.translation_hold.clear()
    for line in LINES:
        say(meeting, clock, "them", line)
    engine.translation_hold.set()
    assert wait_for(lambda: len(events.of("translation")) == 3)
    assert events.of("translation") == [{"index": i + 1, "speaker": "them", "source": line, "text": translated(line),
                                         "language": "ru"}
                                        for i, line in enumerate(LINES)]
    assert meeting.translations == {i + 1: translated(line) for i, line in enumerate(LINES)}
    assert translation_sends(engine) == LINES
    assert [s.role for s in engine.sessions] == ["filter"] and ("new_session", "filter") in engine.calls
    assert not any(text.startswith(TRANSLATE) for text in sends(engine))
    assert "RU " not in meeting.transcript_text() and all(line in meeting.transcript_text() for line in LINES)
    assert "RU " not in (meeting.folder / "transcript.md").read_text(encoding="utf-8")
    assert meeting.finish() == SUMMARY
    assert engine.sessions[0].closed and "RU " not in sends(engine)[-1]
    assert "RU " not in (meeting.folder / "transcript.md").read_text(encoding="utf-8")
    assert "RU " not in meeting.transcript_text()
    assert not meeting.set_translation(True)


def test_russian_ukrainian_short_and_my_own_lines_are_not_translated(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    for line in ("Почему ты поменял retry policy в OrderService?", "Чому ти змінив цей метод?", "OK thanks"):
        say(meeting, clock, "them", line)
    engine.replies = ["SAY: Мы повторяем дважды из-за таймаутов.\nWHY: решение\nSOURCE: log"]
    say(meeting, clock, "me", LINES[1])
    assert wait_for(lambda: events.of("hint"))
    say(meeting, clock, "them", LINES[0])
    assert wait_for(lambda: events.of("translation"))
    time.sleep(TICKS)
    assert [t["source"] for t in events.of("translation")] == [LINES[0]]
    assert translation_sends(engine) == [LINES[0]] and events.of("hint_translation") == []
    meeting.finish()


def test_a_hint_say_line_is_translated_before_the_queued_lines_and_does_not_wait_for_them(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    meeting.set_translation(True)
    engine.translation_hold.clear()
    say(meeting, clock, "them", LINES[0])
    assert engine.translation_started.wait(5)
    say(meeting, clock, "them", LINES[1])
    engine.replies = [ANSWER]
    meeting.toggle_active()
    assert wait_for(lambda: events.of("hint"))
    assert events.of("translation") == []
    engine.translation_hold.set()
    assert wait_for(lambda: len(events.of("translation")) == 2 and events.of("hint_translation"))
    say_line = "We retry twice because the gateway times out."
    assert translation_sends(engine) == [LINES[0], say_line, LINES[1]]
    assert events.of("hint_translation") == [{"id": 1, "source": say_line, "text": translated(say_line),
                                              "language": "ru"}]
    assert meeting.say_translation == events.of("hint_translation")[0]
    assert [kind for kind in events.kinds() if kind in ("translation", "hint_translation")] == [
        "translation", "hint_translation", "translation"]
    meeting.finish()


def test_turning_translation_off_drops_the_queue_and_stops_new_lines(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    engine.translation_hold.clear()
    say(meeting, clock, "them", LINES[0])
    assert engine.translation_started.wait(5)
    say(meeting, clock, "them", LINES[1])
    assert meeting.set_translation(False) and not meeting.translation_enabled
    engine.translation_hold.set()
    say(meeting, clock, "them", LINES[2])
    time.sleep(TICKS)
    assert events.of("translation") == [] and translation_sends(engine) == [LINES[0]]
    assert wait_for(lambda: engine.sessions[0].closed) and len(engine.sessions) == 1
    assert events.of("error") == []
    assert meeting.set_translation(True)
    say(meeting, clock, "them", "Let us talk about the budget now")
    assert wait_for(lambda: events.of("translation"))
    assert [t["source"] for t in events.of("translation")] == ["Let us talk about the budget now"]
    assert len(engine.sessions) == 2 and not engine.sessions[1].closed
    meeting.finish()
    assert engine.sessions[1].closed


def test_translation_errors_are_reported_and_a_lost_session_is_replaced(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    original = engine.new_session
    started = []

    def new_session(role):
        started.append(role)
        if len(started) == 1:
            raise RuntimeError("the assistant was not found")
        return original(role)
    engine.new_session = new_session
    engine.translation_replies = [EngineError("overloaded"), EngineError("the process ended", fatal=True)]
    meeting.start()
    meeting.set_translation(True)
    for line in LINES + ["Let us talk about the budget now"]:
        say(meeting, clock, "them", line)
    assert wait_for(lambda: any(not t.get("failed") for t in events.of("translation")))
    done = events.of("translation")
    assert [t["source"] for t in done if not t.get("failed")] == ["Let us talk about the budget now"]
    assert [t["source"] for t in done if t.get("failed")] == LINES and all(t["text"] == "" for t in done[:3])
    assert len(meeting.translations) == 1
    assert [e["message"] for e in events.of("error")] == ["translation: the assistant was not found",
                                                          "translation: overloaded", "translation: the process ended"]
    assert [s.closed for s in engine.sessions] == [True, False]
    say(meeting, clock, "them", "Artem, can you check the logs?")
    assert wait_for(lambda: events.of("hint"))
    meeting.finish()
    assert all(s.closed for s in engine.sessions)


def test_a_general_meeting_translates_on_a_second_session_apart_from_the_hint_session(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    meeting.set_translation(True)
    engine.replies = [GENERAL_ANSWER]
    say(meeting, clock, "them", "How is gRPC different from REST?")
    assert wait_for(lambda: events.of("hint_translation") and events.of("translation"))
    assert sorted(s.role for s in engine.sessions) == ["filter", "review"]
    assert not any(text.startswith(TRANSLATE) for text in agent_sends(engine))
    assert sorted(translation_sends(engine)) == sorted(["How is gRPC different from REST?", GENERAL_SAY])
    assert events.of("hint_translation") == [{"id": 1, "source": GENERAL_SAY, "text": translated(GENERAL_SAY),
                                              "language": "ru"}]
    assert meeting.discard()
    assert all(s.closed for s in engine.sessions)


def test_discard_during_a_running_prepare_leaves_no_files_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting_module, "JOIN_S", 1.0)
    meeting, engine, events, clock = build(tmp_path)
    engine.hold.clear()
    result = []
    thread = threading.Thread(target=lambda: result.append(meeting.prepare()))
    thread.start()
    assert engine.turn_started.wait(5)
    assert meeting.discard()
    assert engine.forks[0].closed and not meeting.folder.exists()
    engine.hold.set()
    thread.join(5)
    assert result == [False] and not meeting.folder.exists()
    assert events.of("brief") == [] and events.of("error") == []


def test_an_empty_translation_is_reported_as_failed_so_the_window_can_stop_waiting(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    engine.translation_replies = ["", "   "]
    meeting.start()
    meeting.set_translation(True)
    for line in LINES[:2]:
        say(meeting, clock, "them", line)
    assert wait_for(lambda: len(events.of("translation")) == 2)
    assert all(t.get("failed") and t["text"] == "" for t in events.of("translation"))
    assert meeting.translations == {}
    assert not events.of("error")
    meeting.finish()


def test_a_summary_that_cannot_be_written_is_reported_and_the_sessions_are_still_closed(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    say(meeting, clock, "them", LINES[0])
    assert wait_for(lambda: events.of("translation"))
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    (meeting.folder / "summary.md").mkdir()
    assert meeting.finish() is None
    message = events.of("error")[-1]["message"]
    assert message.startswith("finish: could not write the summary: ") and "summary.md" in message
    assert engine.forks[0].closed and engine.sessions[0].closed
    assert events.of("summary") == [] and events.of("status")[-1] == {"text": "finished"}
    assert json.loads((meeting.folder / "usage.json").read_text(encoding="utf-8")) == events.of("usage")[-1]
    assert meeting.finish() is None


def test_only_the_newest_queued_lines_wait_for_a_translation_and_the_say_line_is_never_dropped(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    engine.translation_hold.clear()
    lines = [f"Queued line {number} about the release plan" for number in range(MAX_PENDING_LINES + 4)]
    say(meeting, clock, "them", lines[0])
    assert engine.translation_started.wait(5)
    for line in lines[1:-1]:
        say(meeting, clock, "them", line)
    assert [t["source"] for t in events.of("translation")] == lines[1:3]
    engine.replies = [ANSWER]
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    say(meeting, clock, "them", lines[-1])
    failed = events.of("translation")
    assert [t["source"] for t in failed] == lines[1:4]
    assert all(t["failed"] and t["text"] == "" for t in failed) and events.of("hint_translation") == []
    engine.translation_hold.set()
    say_line = "We retry twice because the gateway times out."
    assert wait_for(lambda: len(events.of("translation")) == len(lines) and events.of("hint_translation"))
    assert translation_sends(engine) == [lines[0], say_line] + lines[4:]
    assert events.of("hint_translation") == [{"id": 1, "source": say_line, "text": translated(say_line),
                                              "language": "ru"}]
    assert meeting.translations == {index: translated(lines[index]) for index in [0] + list(range(4, len(lines)))}
    meeting.finish()


def test_the_events_say_whether_a_line_was_queued_for_translation(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    say(meeting, clock, "them", LINES[0])
    assert meeting.set_translation(True)
    say(meeting, clock, "them", LINES[1])
    say(meeting, clock, "them", "Понятно, спасибо большое")
    say(meeting, clock, "me", LINES[2])
    assert meeting.send_note("which line?")
    assert [u["translating"] for u in events.of("utterance")] == [False, True, False, False, False]
    assert wait_for(lambda: events.of("translation"))
    assert [t["index"] for t in events.of("translation")] == [1]
    engine.replies = [ANSWER]
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint") and events.of("hint_translation"))
    assert events.of("hint")[0]["translating"] is True
    meeting.translator.add = lambda text, done, first=False: False
    say(meeting, clock, "them", "Let us talk about the budget now")
    assert events.of("utterance")[-1]["translating"] is True
    assert events.of("translation")[-1] == {"index": 5, "speaker": "them", "source": "Let us talk about the budget now",
                                            "text": "", "language": "ru", "failed": True}
    meeting.finish()


def test_turning_translation_off_closes_an_idle_translation_session(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    say(meeting, clock, "them", LINES[0])
    assert wait_for(lambda: events.of("translation"))
    session = engine.sessions[0]
    assert not session.closed
    assert meeting.set_translation(False)
    assert wait_for(lambda: session.closed) and meeting.translator.session is None
    say(meeting, clock, "them", LINES[1])
    time.sleep(TICKS)
    assert len(engine.sessions) == 1 and events.of("error") == []
    meeting.finish()


def test_finish_does_not_wait_for_a_translation_in_flight(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.set_translation(True)
    engine.translation_hold.clear()
    say(meeting, clock, "them", LINES[0])
    assert engine.translation_started.wait(5)
    session = engine.sessions[0]

    def close():
        session.closed = True
        engine.translation_replies = [EngineError("claude exited (code 1)", fatal=True)]
        engine.translation_hold.set()
    session.close = close
    started = time.monotonic()
    assert meeting.finish() == SUMMARY
    assert time.monotonic() - started < 5 and session.closed
    assert events.of("translation") == [] and events.of("error") == []


def test_discard_before_prepare_forks_makes_no_fork(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    result = []
    meeting.turn_lock.acquire()
    thread = threading.Thread(target=lambda: result.append(meeting.prepare()))
    thread.start()
    try:
        assert wait_for(lambda: {"text": "preparing the brief"} in events.of("status"))
        assert meeting.discard()
    finally:
        meeting.turn_lock.release()
    thread.join(5)
    assert result == [False] and engine.forks == [] and meeting.agent is None
    assert events.of("error") == [] and not meeting.folder.exists()


def test_a_fork_that_finishes_starting_after_discard_is_closed(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    fork = engine.fork
    forking, release = threading.Event(), threading.Event()

    def slow_fork(session, role):
        forking.set()
        release.wait(5)
        return fork(session, role)
    engine.fork = slow_fork
    result = []
    thread = threading.Thread(target=lambda: result.append(meeting.prepare()))
    thread.start()
    assert forking.wait(5)
    assert meeting.discard()
    release.set()
    thread.join(5)
    assert result == [False] and len(engine.forks) == 1 and engine.forks[0].closed and engine.forks[0].sent == []
    assert meeting.agent is None and events.of("error") == [] and not meeting.folder.exists()


def test_not_for_me_and_a_late_note_do_nothing_after_discard(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    say(meeting, clock, "them", "Artem from the other team did it")
    assert wait_for(lambda: events.of("alert"))
    assert meeting.discard()
    assert not meeting.not_for_me() and not meeting.folder.exists()
    other, _, other_events, _ = build(tmp_path)
    save = other.save_screenshots

    def discard_first(images):
        other.discard()
        return save(images)
    other.save_screenshots = discard_first
    assert not other.send_note("which line?", [PNG])
    assert not other.folder.exists() and other_events.of("utterance") == [] and other_events.of("error") == []


def test_a_usage_file_that_cannot_be_written_does_not_lose_the_hint(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    (meeting.folder / "usage.json").mkdir()
    meeting.start()
    say(meeting, clock, "them", "Artem, can you check the logs?")
    assert wait_for(lambda: events.of("hint"))
    say(meeting, clock, "them", "Artem, and why did the retry fail?")
    assert wait_for(lambda: len(events.of("hint")) == 2)
    errors = [e["message"] for e in events.of("error") if e["message"].startswith("usage:")]
    assert len(errors) == 1 and "usage.json" in errors[0]
    assert events.of("usage")[-1]["turns"] >= 2
    meeting.finish()
    assert all(s.closed for s in engine.sessions)


ECHOED = "Подивимось у четвер, коли закінчимо тести."


def test_echo_of_their_line_is_dropped_in_either_order_and_reported_once(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=True)
    meeting.start()
    at = meeting.now()
    meeting.on_utterance(Utterance("me", ECHOED, at, at + 2))
    meeting.on_utterance(Utterance("them", ECHOED, at - 0.2, at + 2.1))
    clock.advance(10)
    meeting.on_utterance(Utterance("them", "Привет, вы меня видите?", at + 10, at + 11))
    meeting.on_utterance(Utterance("me", "Привіт, ви мене бачите?", at + 10.1, at + 11.2))
    clock.advance(10)
    meeting.on_utterance(Utterance("them", "We ship it on Friday.", at + 20, at + 21))
    meeting.on_utterance(Utterance("me", "We ship it on Friday.", at + 20, at + 21))
    clock.advance(10)
    time.sleep(TICKS)
    assert [u["speaker"] for u in events.of("utterance")] == ["them"] * 3
    assert "Me:" not in meeting.transcript_text()
    assert "[me " not in (meeting.folder / "transcript.md").read_text(encoding="utf-8")
    assert events.of("status").count({"text": meeting_module.ECHO_FOUND}) == 1
    assert events.of("echo") == [{"drops": 3}]
    meeting.on_utterance(Utterance("them", "One more line.", at + 30, at + 31))
    meeting.on_utterance(Utterance("me", "One more line.", at + 30, at + 31))
    assert events.of("echo") == [{"drops": 3}]
    meeting.finish()


def test_my_own_words_are_committed_after_the_hold_and_only_they_activate(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=True)
    meeting.prepare()
    meeting.start()
    at = meeting.now()
    meeting.on_utterance(Utterance("them", "We need to decide how the retry should behave", at, at + 2))
    meeting.on_utterance(Utterance("me", "We need to decide how the retry should behave", at + 0.1, at + 2.2))
    clock.advance(12)
    time.sleep(TICKS)
    assert events.of("mode") == [] and [u["speaker"] for u in events.of("utterance")] == ["them"]
    say(meeting, clock, "me", "I can explain why I added the second retry", after=1.0)
    time.sleep(TICKS)
    assert events.of("mode") == [] and len(events.of("utterance")) == 1
    clock.advance(4)
    assert wait_for(lambda: events.of("mode"))
    assert events.of("mode") == [{"mode": "active", "reason": "me"}]
    assert events.of("utterance")[-1]["text"] == "I can explain why I added the second retry"
    meeting.finish()


def test_talk_over_typed_notes_and_finish_keep_my_lines(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=True)
    meeting.start()
    at = meeting.now()
    meeting.on_utterance(Utterance("them", "We deploy on Friday after the review.", at, at + 2))
    meeting.on_utterance(Utterance("me", "Can you send me the logs first?", at + 0.5, at + 2.5))
    assert meeting.send_note("We deploy on Friday after the review.")
    meeting.on_utterance(Utterance("me", "And who owns the rollback plan?", at + 3, at + 4))
    assert meeting.finish() == SUMMARY
    text = meeting.transcript_text()
    assert "Me: Can you send me the logs first?" in text and "Me: And who owns the rollback plan?" in text
    assert "Me (typed): We deploy on Friday after the review." in text
    assert "And who owns the rollback plan?" in sends(engine)[-1] and events.of("echo") == []


def test_a_line_that_comes_while_finish_stops_the_threads_is_in_the_summary_and_later_lines_are_kept(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=True)
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    at = meeting.now()
    stop_threads = meeting.stop_threads

    def late_line_then_stop():
        meeting.on_utterance(Utterance("me", "I will update the release notes", at, at + 2))
        return stop_threads()
    meeting.stop_threads = late_line_then_stop
    assert meeting.finish() == SUMMARY
    assert "I will update the release notes" in sends(engine)[-1]
    assert "Me: I will update the release notes" in meeting.transcript_text()
    meeting.on_utterance(Utterance("me", "One more thing after the end", at + 3, at + 4))
    assert "Me: One more thing after the end" in meeting.transcript_text()


def test_with_the_echo_filter_off_my_lines_are_committed_at_once(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=False)
    at = meeting.now()
    meeting.on_utterance(Utterance("them", ECHOED, at, at + 2))
    meeting.on_utterance(Utterance("me", ECHOED, at, at + 2))
    assert [u["speaker"] for u in events.of("utterance")] == ["them", "me"]
    meeting.finish()


def test_the_translation_target_can_switch_to_ukrainian_for_new_lines(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    assert meeting.translation_target == "ru" and meeting.set_translation(True)
    engine.translation_hold.clear()
    say(meeting, clock, "them", LINES[0])
    assert engine.translation_started.wait(5)
    say(meeting, clock, "them", LINES[1])
    assert meeting.set_translation_target("uk") and meeting.translation_target == "uk"
    assert events.of("translation") == [{"index": 1, "speaker": "them", "source": LINES[1], "text": "",
                                         "language": "ru", "failed": True}]
    engine.translation_hold.set()
    say(meeting, clock, "them", LINES[2])
    assert wait_for(lambda: len(events.of("translation")) == 3)
    done = {t["index"]: t for t in events.of("translation") if not t.get("failed")}
    assert (done[0]["language"], done[2]["language"]) == ("ru", "uk")
    prompts_sent = [text for s in engine.sessions if s.role == "filter" for text in s.sent]
    assert "natural spoken Russian" in prompts_sent[0] and "natural spoken Ukrainian" in prompts_sent[-1]
    assert not meeting.set_translation_target("de") and meeting.translation_target == "uk"
    meeting.finish()
    assert not meeting.set_translation_target("ru")


def test_a_translation_send_that_raises_closes_that_session_and_the_next_line_uses_a_new_one(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    engine.translation_replies = [OSError("the pipe to the assistant broke")]
    meeting.start()
    meeting.set_translation(True)
    say(meeting, clock, "them", LINES[0])
    assert wait_for(lambda: events.of("translation"))
    assert events.of("translation")[0].get("failed")
    assert any("the pipe to the assistant broke" in e["message"] for e in events.of("error"))
    first = [s for s in engine.sessions if s.role == "filter"][-1]
    assert wait_for(lambda: first.closed)
    say(meeting, clock, "them", LINES[1])
    assert wait_for(lambda: any(not t.get("failed") for t in events.of("translation")))
    latest = [s for s in engine.sessions if s.role == "filter"][-1]
    assert latest is not first and not latest.closed
    meeting.finish()


def test_a_session_from_another_computer_is_briefed_from_the_conversation_not_the_code(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.session_info.imported = True
    assert meeting.is_copy and not meeting.reads_code and not meeting.is_general
    assert meeting.prepare()
    prompt = sends(engine)[0]
    assert prompts.COPY_NOTE in prompt and "git diff" not in prompt and "decision log" not in prompt
    assert prompts.COPY_NOTE in meeting.meeting_rules()
    meeting.finish()


def test_what_to_ask_next_in_passive_mode_sends_the_request_and_logs_the_hint(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We moved the release to Friday", after=2)
    meeting.ask_next()
    assert wait_for(lambda: events.of("hint"))
    assert events.of("hint")[0]["reason"] == "next"
    prompt = sends(engine)[-1]
    assert "what should I ask next" in prompt and "We moved the release to Friday" in prompt
    hints = (meeting.folder / "hints.md").read_text(encoding="utf-8")
    assert "(next; " in hints and ") SAY: " in hints and "| WHY: " in hints and "| SOURCE: " in hints
    meeting.finish()


def test_quiet_seconds_start_with_the_first_voice_and_keep_listening_resets_them(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    assert meeting.quiet_seconds() is None
    meeting.keep_listening()
    assert meeting.quiet_seconds() is None
    say(meeting, clock, "them", "Hello there", after=1)
    assert wait_for(lambda: meeting.quiet_seconds() is not None)
    clock.advance(30)
    assert meeting.quiet_seconds() >= 30
    meeting.keep_listening()
    assert meeting.quiet_seconds() < 1
    meeting.finish()


def test_an_echo_ends_its_live_preview_and_the_final_line_carries_its_phrase(tmp_path):
    meeting, engine, events, clock = build(tmp_path, echo_filter=True)
    meeting.start()
    meeting.on_preview("them", "0:1", "We ship", 0.0)
    meeting.on_utterance(Utterance("them", "We ship on Friday for sure", 0.0, 2.0, "0:1"))
    meeting.on_utterance(Utterance("me", "We ship on Friday for sure", 0.2, 2.1, "0:3"))
    assert wait_for(lambda: events.of("utterance"))
    assert events.of("preview") == [{"speaker": "them", "phrase": "0:1", "text": "We ship", "start": 0.0}]
    assert events.of("utterance")[0]["phrase"] == "0:1"
    assert events.of("preview_end") == [{"speaker": "me", "phrase": "0:3"}]
    meeting.finish()
    meeting.on_preview("them", "0:9", "after the end", 30.0)
    assert len(events.of("preview")) == 1


def voice(*values):
    vector = np.zeros(8)
    vector[:len(values)] = values
    return vector / np.linalg.norm(vector)


def test_lines_of_the_other_side_get_voice_labels_and_a_name_reaches_the_transcript(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.commit(Utterance("them", "We moved the release", 0.0, 3.0, vector=voice(1, 0.1)))
    meeting.commit(Utterance("them", "I can take the migration", 4.0, 7.0, vector=voice(0, 1)))
    meeting.commit(Utterance("them", "And the tests too", 8.0, 10.0, vector=voice(1, 0.2)))
    lines = events.of("utterance")
    assert [(u["voice"], u["who"]) for u in lines] == [("v1", "Voice 1"), ("v2", "Voice 2"), ("v1", "Voice 1")]
    assert "[them Voice 2 " in meeting.transcript.block(meeting.transcript.utterances())
    meeting.rename_voice("v1", "Santiago")
    assert events.of("voices")[-1] == {"labels": {"v1": "Santiago", "v2": "Voice 2"}}
    block = meeting.transcript.block(meeting.transcript.utterances())
    assert "[them Santiago " in block and "We moved the release" in block
    meeting.finish()
    text = (meeting.folder / "transcript.md").read_text(encoding="utf-8")
    assert text.startswith("# Sprint review (") and text.count("[them Santiago ") == 2 and "[them Voice 2 " in text


def test_a_microphone_line_in_the_voice_of_the_other_side_is_dropped_as_bleed(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.start()
    meeting.commit(Utterance("them", "Santiago speaking here", 0.0, 3.0, vector=voice(1, 0.1)))
    meeting.commit(Utterance("me", "Santiago speaking here", 0.1, 3.0, "0:9", vector=voice(1, 0.15)))
    meeting.commit(Utterance("me", "This is really me", 5.0, 8.0, vector=voice(0, 0, 1)))
    assert [u["text"] for u in events.of("utterance")] == ["Santiago speaking here", "This is really me"]
    assert events.of("preview_end") == [{"speaker": "me", "phrase": "0:9"}]
    assert wait_for(lambda: {"text": ECHO_FOUND} in events.of("status"))
    meeting.finish()


def test_meetings_are_numbered_from_one_every_day_and_a_taken_number_is_skipped(tmp_path):
    root = tmp_path / "meetings"
    day = datetime(2026, 12, 10, 15, 0)
    assert meeting_module.day_name(root, day) == "Meeting 1"
    for name in ("2026-12-09_0900_Meeting 1", "2026-12-09_1000_Meeting 2", "2026-12-10_0900_Meeting 1",
                 "2026-12-10_0930_Meeting 3", "2026-12-10_1000_Retro"):
        (root / name).mkdir(parents=True)
    (root / "2026-12-10_1100_notes.txt").write_text("x", encoding="utf-8")
    assert meeting_module.day_name(root, day) == "Meeting 4"
    assert meeting_module.day_name(root, datetime(2026, 12, 11, 9, 0)) == "Meeting 1"
    assert folder_name("Meeting 4", day) == "2026-12-10_1500_Meeting 4"


def test_the_rules_carry_my_names_and_a_group_call_is_named_in_the_turn(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.voices.people = lambda: 3
    meeting.start()
    say(meeting, clock, "them", "What do we do with the failed invoices?")
    assert wait_for(lambda: events.of("hint"))
    sent = engine.sessions[0].sent[0]
    assert "The others call the owner Artem, Артем, Артём or Тёма." in sent
    assert "This is a group call: 3 people on the other side so far." in sent
    assert prompts.FAST_ANSWER not in sent
    meeting.finish()


def test_fast_answers_can_be_switched_on_and_off_during_the_call(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    meeting.set_fast(True)
    assert meeting.fast and wait_for(lambda: meeting.triggers.fast)
    assert {"text": "fast answers on"} in events.of("status")
    say(meeting, clock, "them", "Can you explain the retry?")
    assert wait_for(lambda: events.of("hint"))
    assert prompts.FAST_ANSWER in engine.sessions[0].sent[-1]
    say(meeting, clock, "them", LONG, after=5)
    time.sleep(TICKS)
    assert len(events.of("hint")) == 1
    meeting.set_fast(False)
    assert wait_for(lambda: not meeting.triggers.fast)
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert prompts.FAST_ANSWER not in engine.sessions[0].sent[-1]
    meeting.finish()
    meeting.set_fast(True)
    assert not meeting.fast


def test_a_meeting_can_start_with_fast_answers(tmp_path):
    meeting = Meeting(settings(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), NullSource(), None, "Quick",
                      "normal", "en", clock=FakeClock(), fast=True)
    assert meeting.fast and meeting.triggers.fast
    meeting.discard()


def test_after_a_dead_fork_the_summary_is_written_on_a_fresh_fork(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    meeting.prepare()
    meeting.start()
    say(meeting, clock, "them", "We agreed to ship on Friday")
    engine.replies = [EngineError("claude exited (code 3): boom", fatal=True)]
    meeting.ask_now()
    assert wait_for(lambda: engine.forks[0].closed)
    assert meeting.finish() == SUMMARY
    assert [call[0] for call in engine.calls if call[0] in ("fork", "resume")] == ["fork", "fork"]
    assert len(engine.forks[1].sent) == 1
    assert engine.forks[1].sent[-1].startswith("The call is over")


def test_the_summary_file_and_text_have_no_lone_bullets(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    engine.replies = ["## Decisions\n- Ship on Friday.\n\n## What to change\n- -\n\n## What I promised\n-"]
    meeting.start()
    say(meeting, clock, "them", "We ship on Friday")
    text = meeting.finish()
    assert text == "## Decisions\n- Ship on Friday.\n\n## What to change\n—\n\n## What I promised\n—"
    assert (meeting.folder / "summary.md").read_text(encoding="utf-8") == text + "\n"


def test_a_voice_named_in_one_meeting_is_recognised_by_name_in_the_next(tmp_path):
    first, _, events, _ = build(tmp_path)
    first.commit(Utterance("them", "We moved the release", 0.0, 3.0, vector=voice(1, 0.1)))
    first.commit(Utterance("them", "I can take the migration", 4.0, 7.0, vector=voice(0, 1)))
    first.rename_voice("v1", "Felipe")
    first.rename_voice("v1", "Santiago")
    first.commit(Utterance("them", "And the tests too", 8.0, 10.0, vector=voice(1, 0.2)))
    first.finish()
    saved = json.loads((tmp_path / "people.json").read_text(encoding="utf-8"))["people"]
    assert list(saved) == ["Santiago"] and saved["Santiago"][first.id]["count"] == 2
    second, _, later, _ = build(tmp_path / "later", people_file=tmp_path / "people.json")
    second.commit(Utterance("them", "Hi all, quick update", 0.0, 3.0, vector=voice(1, 0.15)))
    assert [u["who"] for u in later.of("utterance")] == ["Voice 1"]
    second.commit(Utterance("them", "The release moved to Friday", 4.0, 7.0, vector=voice(1, 0.12)))
    assert later.of("voices")[-1] == {"labels": {"v1": "Santiago"}}
    assert [u["who"] for u in later.of("utterance")] == ["Voice 1", "Santiago"]
    second.finish()
    text = (second.folder / "transcript.md").read_text(encoding="utf-8")
    assert text.count("[them Santiago ") == 2
    saved = json.loads((tmp_path / "people.json").read_text(encoding="utf-8"))["people"]
    assert list(saved["Santiago"]) == [first.id]


def test_without_remembering_voices_nothing_is_saved_or_recognised(tmp_path):
    meeting, _, events, _ = build(tmp_path, remember_voices=False)
    meeting.commit(Utterance("them", "We moved the release", 0.0, 3.0, vector=voice(1, 0.1)))
    meeting.rename_voice("v1", "Santiago")
    meeting.finish()
    assert not (tmp_path / "people.json").exists() and meeting.people is None


def test_the_summary_names_the_meeting_and_its_folder(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    engine.replies = ["TITLE: Алерты и доступ к логам\n## Decisions\n- Добавить в группы."]
    meeting.start()
    say(meeting, clock, "them", "Добавим тебя в группы алертов")
    old = meeting.folder
    assert meeting.finish() == "## Decisions\n- Добавить в группы."
    assert meeting.name == "Алерты и доступ к логам" and not old.exists()
    assert meeting.folder == old.parent / f"{old.name.rsplit('_', 1)[0]}_Алерты и доступ к логам"
    assert (meeting.folder / "summary.md").read_text(encoding="utf-8") == "## Decisions\n- Добавить в группы.\n"
    transcript = (meeting.folder / "transcript.md").read_text(encoding="utf-8")
    assert transcript.startswith("# Алерты и доступ к логам (") and "Добавим тебя в группы алертов" in transcript
    assert events.of("renamed") == [{"name": "Алерты и доступ к логам", "folder": str(meeting.folder)}]
    assert meeting.transcript_path == meeting.folder / "transcript.md"


def test_a_taken_name_gets_a_number_and_no_title_keeps_the_day_name(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    engine.replies = ["TITLE: Retro\n## Decisions\n- x"]
    meeting.start()
    say(meeting, clock, "them", "Let us start the retro")
    (meeting.folder.parent / meeting_module.folder_name("Retro", meeting.started)).mkdir()
    meeting.finish()
    assert meeting.folder.name.endswith("_Retro-2") and meeting.name == "Retro"
    plain, plain_engine, plain_events, plain_clock = build(tmp_path / "plain")
    plain.start()
    say(plain, plain_clock, "them", "Let us start")
    folder = plain.folder
    plain.finish()
    assert plain.folder == folder and plain.name == "Sprint review" and plain_events.of("renamed") == []


def test_a_folder_that_cannot_be_renamed_keeps_its_name(tmp_path, monkeypatch):
    meeting, engine, events, clock = build(tmp_path)
    engine.replies = ["TITLE: Retro\n## Decisions\n- x"]
    meeting.start()
    say(meeting, clock, "them", "Let us start the retro")
    folder = meeting.folder

    def locked(self, target):
        raise PermissionError("the folder is in use")
    monkeypatch.setattr(type(folder), "rename", locked)
    assert meeting.finish() == "## Decisions\n- x"
    assert meeting.folder == folder and meeting.name == "Sprint review" and events.of("renamed") == []


def test_a_discarded_meeting_takes_back_the_voices_it_saved(tmp_path):
    kept, _, _, _ = build(tmp_path)
    kept.commit(Utterance("them", "We moved the release", 0.0, 3.0, vector=voice(1, 0.1)))
    kept.rename_voice("v1", "Santiago")
    kept.finish()
    meeting, _, _, _ = build(tmp_path / "second", people_file=tmp_path / "people.json")
    meeting.commit(Utterance("them", "I can take the migration", 0.0, 3.0, vector=voice(0, 1)))
    meeting.rename_voice("v1", "Maria")
    meeting.commit(Utterance("them", "Me too", 4.0, 7.0, vector=voice(1, 0.1)))
    meeting.rename_voice("v2", "Santiago")
    assert sorted(json.loads((tmp_path / "people.json").read_text(encoding="utf-8"))["people"]) == ["Maria",
                                                                                                    "Santiago"]
    assert meeting.discard()
    saved = json.loads((tmp_path / "people.json").read_text(encoding="utf-8"))["people"]
    assert list(saved) == ["Santiago"] and list(saved["Santiago"]) == [kept.id]


def test_the_folder_rename_tries_again_when_a_file_is_briefly_in_use(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting_module, "RENAME_WAIT_S", 0.01)
    meeting, engine, events, clock = build(tmp_path)
    engine.replies = ["TITLE: Retro\n## Decisions\n- x"]
    meeting.start()
    say(meeting, clock, "them", "Let us start the retro")
    rename = type(meeting.folder).rename
    tries = []

    def busy_once(self, target):
        tries.append(target)
        if len(tries) == 1:
            raise PermissionError("in use by another process")
        return rename(self, target)
    monkeypatch.setattr(type(meeting.folder), "rename", busy_once)
    meeting.finish()
    assert len(tries) == 2 and meeting.name == "Retro" and meeting.folder.name.endswith("_Retro")


def test_a_folder_name_is_read_back_the_way_it_was_written(tmp_path):
    when = datetime(2026, 12, 10, 10, 40)
    assert meeting_module.folder_parts(folder_name("Алерты: доступ", when)) == (when, "Алерты_ доступ")
    assert meeting_module.folder_parts("notes") is None
    assert meeting_module.folder_parts("2026-13-40_9999_bad") is None
