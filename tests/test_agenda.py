import threading
import time

import pytest

from contexthelper import prompts
from contexthelper.agenda import ANSWERED, CURRENT, MARKED, OPEN, PARTIAL, SKIPPED, Agenda, Evaluator, says
from contexthelper.engine.base import EngineError
from contexthelper.events import EventBus
from contexthelper.meeting import AGENDA_NOT_PREPARED, Meeting
from contexthelper.transcript import Utterance
from contexthelper.vad import Segmenter
from fakes import (BRIEF, CHECK, NOT_YET, SUMMARY, FakeClock, FakeEngine, NullSource, Recorder, ScriptedRecognizer,
                   energy, session_info, settings, wait_for)

QUESTIONS = ["When do we freeze the release branch?", "Who owns the database migration?"]
ANSWERED_REPLY = "STATUS: answered\nANSWER: Friday 18:00, after QA signs off.\nFOLLOW_UP: -"
PARTIAL_REPLY = "STATUS: partial\nANSWER: Maria owns it.\nFOLLOW_UP: And who rolls it back at night?"
TICKS = 0.7


def build(tmp_path, agenda=QUESTIONS, general=False, engine=None, **overrides):
    bus = EventBus()
    recorder = Recorder(bus)
    engine = engine or FakeEngine()
    clock = FakeClock()
    meeting = Meeting(settings(tmp_path, **overrides), bus, engine, ScriptedRecognizer(), NullSource(),
                      None if general else session_info(tmp_path / "work"), "Release sync", "review", "en",
                      clock=clock, segmenter_factory=lambda: Segmenter(detector=energy), agenda=agenda)
    return meeting, engine, recorder, clock


def say(meeting, clock, speaker, text, seconds=2.0, after=2.0):
    meeting.on_speech(speaker, True, meeting.now())
    clock.advance(seconds)
    meeting.on_speech(speaker, False, meeting.now())
    meeting.on_utterance(Utterance(speaker, text, meeting.now() - seconds, meeting.now()))
    clock.advance(after)


def last(events):
    found = events.of("agenda")
    return found[-1] if found else {"items": [], "current": -1, "checking": False}


def press_asked(meeting, events):
    meeting.agenda_asked()
    assert wait_for(lambda: any(item["asked"] for item in last(events)["items"]))


def hint_session(engine):
    return next(session for session in engine.sessions if session.role == "review")


def statuses(state):
    return [item["status"] for item in state["items"]]


def checks(engine):
    return [text for session in engine.sessions for text in session.sent if text.startswith(CHECK)]


@pytest.mark.parametrize("reply, expected", [
    ("ITEM 1\nASK: When is the freeze?\nCRITERIA: date; who decides\nITEM 2\nASK: Who owns it?\nCRITERIA: owner",
     [("When is the freeze?", ["date", "who decides"]), ("Who owns it?", ["owner"])]),
    ("Sure.\n**ITEM 1**\n**ASK:** Коли заморожуємо гілку?\n**CRITERIA:**\n- дата\n- хто вирішує\n- ризик\n- зайве",
     [("Коли заморожуємо гілку?", ["дата", "хто вирішує", "ризик"]), ("", [])]),
    ("1. ASK: First?\n   CRITERIA: a\n2. ASK: Second?\n   CRITERIA: b; c", [("First?", ["a"]), ("Second?", ["b", "c"])]),
    ("ITEM 2\nASK: Second?\nITEM 1\nASK: First?", [("First?", []), ("Second?", [])]),
    ("ASK: only one\nASK: two\nASK: three", [("only one", []), ("two", [])]),
    ("no format at all", [("", []), ("", [])]),
    ("", [("", []), ("", [])]),
])
def test_agenda_replies_are_parsed_tolerantly(reply, expected):
    assert prompts.parse_agenda(reply, 2) == expected


@pytest.mark.parametrize("reply, expected", [
    (ANSWERED_REPLY, (prompts.ANSWERED, "Friday 18:00, after QA signs off.", "")),
    (PARTIAL_REPLY, (prompts.PARTIAL, "Maria owns it.", "And who rolls it back at night?")),
    ("**Status:** Partially.\n**Answer:** only the owner\n**Follow-up:** And the rollback?",
     (prompts.PARTIAL, "only the owner", "And the rollback?")),
    ("STATUS: not_yet\nANSWER: -\nFOLLOW_UP: anything", (prompts.NOT_YET, "", "")),
    ("STATUS: answered\nANSWER: yes\nFOLLOW_UP: Why?", (prompts.ANSWERED, "yes", "")),
    ("they did not answer", (prompts.NOT_YET, "", "")),
    ("", (prompts.NOT_YET, "", "")),
])
def test_answer_checks_are_parsed_and_default_to_not_yet(reply, expected):
    assert prompts.parse_check(reply) == expected


def test_agenda_prompts_name_the_questions_the_format_and_the_language():
    text = prompts.agenda_prepare(QUESTIONS, "auto")
    assert "1. When do we freeze the release branch?" in text and "2. Who owns the database migration?" in text
    for part in ("ITEM 1", "ASK:", "CRITERIA:", "1 to 3 short points", "Do not use the SAY/WHY/SOURCE format",
                 "the language the owner wrote the question in", "read tools"):
        assert part in text
    assert "in English" in prompts.agenda_prepare(QUESTIONS, "en") and "general knowledge" in prompts.agenda_prepare(
        QUESTIONS, "auto", general=True)
    check = prompts.agenda_check(QUESTIONS[0], "When is the freeze?", ["date"], "[them 10:00:00] Friday", "earlier")
    for part in (QUESTIONS[0], "When is the freeze?", "A good answer covers: date", "[them 10:00:00] Friday",
                 "STATUS: answered | partial | not_yet", "ANSWER:", "FOLLOW_UP:", "earlier"):
        assert part in check
    assert "what the question asks" in prompts.agenda_check(QUESTIONS[0], QUESTIONS[0], [], "")
    assert "asked it as" not in prompts.agenda_check(QUESTIONS[0], QUESTIONS[0], [], "")
    status = prompts.agenda_status("When is the freeze?", "", ["Who owns it?"])
    assert "to ask now: When is the freeze?" in status and "still open: Who owns it?" in status
    assert "do not force it" in status and prompts.agenda_status("", "", []) == ""


def test_the_summary_prompt_gets_the_agenda_with_statuses_and_answers():
    items = [{"text": QUESTIONS[0], "status": ANSWERED, "answer": "Friday"},
             {"text": QUESTIONS[1], "status": PARTIAL, "answer": "Maria"},
             {"text": "Budget", "status": SKIPPED, "answer": ""}, {"text": "Next steps", "status": OPEN, "answer": ""}]
    text = prompts.summary("[them 10:00:00] Friday", items)
    assert "## Agenda" in text and f"- {QUESTIONS[0]} (answered: Friday)" in text
    assert f"- {QUESTIONS[1]} (partly answered: Maria)" in text and "- Budget (skipped)" in text
    assert "- Next steps (not asked)" in text and text.index("## Agenda") < text.index("The full transcript")
    assert "## Agenda" not in prompts.summary("x")


def test_asking_is_recognized_by_the_content_words_even_in_other_words():
    assert says("Слухай, а коли ми заморожуємо релізну гілку?", "Коли заморожуємо релізну гілку?")
    assert says("so when do we freeze the release branch", QUESTIONS[0])
    assert not says("Let us talk about the budget", QUESTIONS[0])
    assert not says("", QUESTIONS[0])


def test_the_flow_goes_from_asked_to_answered_and_to_the_next_question():
    agenda = Agenda(QUESTIONS + ["  ", "Budget"])
    assert [item.text for item in agenda.items] == QUESTIONS + ["Budget"]
    assert statuses(agenda.payload()) == [CURRENT, OPEN, OPEN] and agenda.payload()["current"] == 1
    assert agenda.hear(Utterance("them", "Hello everyone", 0, 1), 0) is None and not agenda.heard
    assert agenda.hear(Utterance("me", "Let us start", 1, 2), 1) is None
    assert agenda.hear(Utterance("me", "When do we freeze the release branch?", 3, 5), 2) == 3
    agenda.asked(2, 3)
    assert agenda.due(True, 3) is None
    agenda.hear(Utterance("them", "Friday evening", 6, 7), 3)
    assert agenda.due(False, 4) is None
    item = agenda.due(True, 4)
    assert item.id == 1 and agenda.checking and agenda.due(True, 4) is None
    agenda.checked(1, agenda.epoch, prompts.ANSWERED, "Friday evening", "")
    assert statuses(agenda.payload()) == [ANSWERED, CURRENT, OPEN] and agenda.items[0].answer == "Friday evening"
    assert not agenda.checking and agenda.payload()["current"] == 2


def test_partial_shows_a_follow_up_and_not_yet_changes_nothing():
    agenda = Agenda(QUESTIONS)
    agenda.asked(0, 0)
    agenda.hear(Utterance("them", "Not sure yet", 1, 2), 0)
    agenda.due(True, 1)
    agenda.checked(1, agenda.epoch, prompts.NOT_YET, "", "")
    assert statuses(agenda.payload()) == [CURRENT, OPEN] and agenda.due(True, 1) is None
    agenda.hear(Utterance("them", "Not sure yet", 1, 2), 0)
    assert agenda.due(True, 1) is None
    agenda.hear(Utterance("them", "Maria owns it", 3, 4), 1)
    agenda.due(True, 2)
    agenda.checked(1, agenda.epoch, prompts.PARTIAL, "Maria owns it", "And the rollback?")
    item = agenda.items[0]
    assert (item.status, item.answer, item.follow_up, agenda.current) == (PARTIAL, "Maria owns it", "And the rollback?",
                                                                          item)
    assert agenda.hear(Utterance("me", "So who rolls it back at night then?", 5, 6), 2) is None
    agenda.hear(Utterance("them", "Ivan does", 7, 8), 3)
    assert agenda.due(True, 4).id == 1
    agenda.checked(1, agenda.epoch, prompts.ANSWERED, "Maria owns it; Ivan rolls back", "")
    assert statuses(agenda.payload()) == [ANSWERED, CURRENT]


def test_manual_skip_answered_reopen_and_select():
    agenda = Agenda(QUESTIONS + ["Budget"])
    assert agenda.skip() and statuses(agenda.payload()) == [SKIPPED, CURRENT, OPEN]
    assert agenda.mark_answered(2) and statuses(agenda.payload()) == [SKIPPED, ANSWERED, CURRENT]
    assert agenda.items[1].answer == MARKED
    assert agenda.reopen(1) and statuses(agenda.payload()) == [OPEN, ANSWERED, CURRENT]
    assert agenda.select(1) and statuses(agenda.payload()) == [CURRENT, ANSWERED, OPEN]
    assert agenda.select(2) and statuses(agenda.payload()) == [OPEN, CURRENT, OPEN] and agenda.items[1].answer == ""
    assert not agenda.select(2) and not agenda.reopen(3) and not agenda.mark_answered(9)
    agenda.mark_answered(1)
    agenda.mark_answered(2)
    agenda.mark_answered(3)
    assert agenda.payload()["current"] is None and not agenda.skip()
    assert agenda.due(True, 0) is None


def test_a_result_for_a_question_that_is_no_longer_current_is_ignored():
    agenda = Agenda(QUESTIONS)
    agenda.asked(0, 0, heard=True)
    agenda.due(True, 0)
    epoch = agenda.epoch
    agenda.skip()
    agenda.checked(1, epoch, prompts.ANSWERED, "late", "")
    assert statuses(agenda.payload()) == [SKIPPED, CURRENT] and not agenda.checking and agenda.items[0].answer == ""


@pytest.mark.parametrize("change", [
    lambda agenda: agenda.select(2) and agenda.select(1),
    lambda agenda: agenda.reopen(1),
    lambda agenda: agenda.asked(0, 0),
])
def test_a_result_started_before_the_question_was_picked_again_reopened_or_asked_again_is_ignored(change):
    agenda = Agenda(QUESTIONS)
    agenda.asked(0, 0, heard=True)
    agenda.due(True, 0)
    agenda.checked(1, agenda.epoch, prompts.PARTIAL, "Maria owns it", "And the rollback?")
    agenda.asked(0, 0, heard=True)
    item = agenda.due(True, 0)
    epoch = agenda.epoch
    assert change(agenda) and agenda.current is item
    agenda.checked(1, epoch, prompts.ANSWERED, "stale", "")
    assert agenda.current is item and item.status in (CURRENT, PARTIAL) and item.answer != "stale"
    assert not agenda.checking


def test_unrelated_speech_that_shares_some_words_does_not_count_as_asking():
    assert not says("the database migration went fine yesterday", QUESTIONS[1])
    assert says("and who owns the database migration", QUESTIONS[1])
    agenda = Agenda(QUESTIONS[1:])
    assert agenda.hear(Utterance("me", "The database migration went fine yesterday.", 1, 3), 0) is None
    assert agenda.hear(Utterance("me", "So who owns the database migration?", 4, 6), 1) == 4


@pytest.mark.parametrize("reply, expected", [
    ("STATUS: answered | partial | not_yet\nANSWER: -\nFOLLOW_UP: -", (prompts.NOT_YET, "", "")),
    ("STATUS: answered | partial | not_yet\nSTATUS: partial\nANSWER: Maria owns it\nFOLLOW_UP: And the rollback?",
     (prompts.PARTIAL, "Maria owns it", "And the rollback?")),
])
def test_a_status_that_repeats_the_template_choices_is_not_an_answer(reply, expected):
    assert prompts.parse_check(reply) == expected


def check_prompt():
    return prompts.agenda_check(QUESTIONS[0], QUESTIONS[0], [], "[them 10:00:00] Friday")


def test_a_check_asked_for_from_the_result_of_the_previous_one_is_accepted():
    engine = FakeEngine()
    engine.check_replies = [NOT_YET, ANSWERED_REPLY]
    evaluator = Evaluator(engine, lambda message: None, 5)
    replies, accepted = [], []

    def first(reply):
        replies.append(reply)
        accepted.append(evaluator.check(check_prompt(), replies.append))
    assert evaluator.check(check_prompt(), first)
    assert wait_for(lambda: len(replies) == 2)
    assert accepted == [True] and replies == [NOT_YET, ANSWERED_REPLY]
    assert evaluator.close()


def test_a_check_session_that_raised_is_closed_and_the_next_check_starts_a_new_one():
    engine = FakeEngine()
    engine.check_replies = [RuntimeError("broken pipe"), ANSWERED_REPLY]
    errors, replies = [], []
    evaluator = Evaluator(engine, errors.append, 5)
    assert evaluator.check(check_prompt(), replies.append)
    assert wait_for(lambda: len(replies) == 1)
    assert replies == [None] and errors == ["agenda: broken pipe"]
    assert len(engine.sessions) == 1 and engine.sessions[0].closed and evaluator.session is None
    assert evaluator.check(check_prompt(), replies.append)
    assert wait_for(lambda: len(replies) == 2)
    assert replies[1] == ANSWERED_REPLY and len(engine.sessions) == 2 and not engine.sessions[1].closed
    assert evaluator.close() and engine.sessions[1].closed


def test_prepare_on_a_fork_asks_for_the_phrasing_right_after_the_brief(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert meeting.prepare()
    sent = engine.forks[0].sent
    assert len(sent) == 2 and "cheat sheet" in sent[0] and sent[1].startswith("Before the call the owner wrote down")
    assert not sent[1].startswith("Meeting rules")
    state = meeting.agenda_state()
    assert [item["ask"] for item in state["items"]] == ["Question 1 said out loud?", "Question 2 said out loud?"]
    assert state["items"][0]["criteria"] == ["point 1a", "point 1b"] and last(events) == state
    assert [e["reason"] for e in events.of("turn_started")] == ["prepare", "agenda"]
    meeting.finish()


def test_a_general_meeting_prepares_only_the_agenda_with_its_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.replies = ["I could not do that."]
    assert meeting.prepare()
    sent = engine.sessions[0].sent
    assert len(sent) == 1 and sent[0].startswith("Meeting rules") and "no access to the owner's code" in sent[0]
    assert [item["ask"] for item in meeting.agenda_state()["items"]] == QUESTIONS
    assert [item["criteria"] for item in meeting.agenda_state()["items"]] == [[], []]
    assert engine.forks == [] and not (meeting.folder / "brief.md").exists()
    meeting.finish()


def test_a_meeting_without_agenda_prepares_no_extra_turn(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=())
    assert meeting.prepare() and len(engine.forks[0].sent) == 1
    assert events.of("agenda") == [] and not meeting.has_agenda
    general, general_engine, _, _ = build(tmp_path, agenda=(), general=True)
    assert general.prepare() and general_engine.calls == []
    meeting.finish()
    general.finish()


@pytest.mark.parametrize("general", [True, False])
def test_a_failed_preparation_keeps_the_questions_as_written_in_both_kinds_of_meeting(tmp_path, general):
    meeting, engine, events, clock = build(tmp_path, general=general)
    engine.replies = ([] if general else [BRIEF]) + [EngineError("overloaded")]
    assert meeting.prepare()
    state = meeting.agenda_state()
    assert [item["ask"] for item in state["items"]] == QUESTIONS and last(events) == state
    assert [item["criteria"] for item in state["items"]] == [[], []]
    assert [e["message"] for e in events.of("error")] == ["agent: overloaded", AGENDA_NOT_PREPARED]
    assert len(events.of("brief")) == (0 if general else 1)
    meeting.finish()


def test_their_answer_after_my_question_and_a_pause_is_checked_on_a_separate_cheap_session(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [ANSWERED_REPLY, PARTIAL_REPLY]
    meeting.start()
    say(meeting, clock, "them", "Hi all, shall we start?")
    say(meeting, clock, "me", "When do we freeze the release branch?")
    assert wait_for(lambda: events.of("agenda") and last(events)["items"][0]["asked"])
    say(meeting, clock, "them", "We freeze it on Friday at six, after QA signs off.", after=3)
    assert wait_for(lambda: statuses(last(events)) == [ANSWERED, CURRENT])
    first = last(events)["items"][0]
    assert first["answer"] == "Friday 18:00, after QA signs off." and last(events)["current"] == 2
    prompt = checks(engine)[0]
    assert QUESTIONS[0] in prompt and "We freeze it on Friday at six" in prompt and "Hi all" not in prompt
    checker = next(s for s in engine.sessions if any(t.startswith(CHECK) for t in s.sent))
    assert checker.role == "filter" and all(not t.startswith(CHECK) for t in engine.sessions[0].sent)
    say(meeting, clock, "me", "And who owns the database migration?")
    say(meeting, clock, "them", "Maria owns it.", after=3)
    assert wait_for(lambda: statuses(last(events)) == [ANSWERED, PARTIAL])
    second = last(events)["items"][1]
    assert (second["answer"], second["follow_up"]) == ("Maria owns it.", "And who rolls it back at night?")
    assert last(events)["current"] == 2 and len(checks(engine)) == 2
    clock.advance(60)
    time.sleep(TICKS)
    assert len(checks(engine)) == 2
    meeting.finish()


def test_only_one_check_runs_at_a_time_and_new_speech_goes_into_the_next_one(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_hold.clear()
    engine.check_replies = ["STATUS: not_yet\nANSWER: -\nFOLLOW_UP: -", ANSWERED_REPLY]
    meeting.start()
    press_asked(meeting, events)
    say(meeting, clock, "them", "Let me think about the freeze date.", after=3)
    assert engine.check_started.wait(5)
    assert wait_for(lambda: last(events)["checking"])
    say(meeting, clock, "them", "Okay, Friday at six.", after=3)
    say(meeting, clock, "them", "After QA signs off.", after=3)
    time.sleep(TICKS)
    assert len(checks(engine)) == 1
    engine.replies = ["SAY: Good, Friday it is.\nWHY: they answered\nSOURCE: general"]
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    engine.check_hold.set()
    assert wait_for(lambda: statuses(last(events))[0] == ANSWERED)
    assert len(checks(engine)) == 2 and "After QA signs off." in checks(engine)[1]
    assert "Okay, Friday at six." in checks(engine)[1] and "think about the freeze" in checks(engine)[1]
    meeting.finish()


def test_buttons_skip_mark_answered_reopen_and_select_through_the_meeting(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=QUESTIONS + ["Budget"], general=True)
    meeting.start()
    meeting.agenda_skip()
    assert wait_for(lambda: events.of("agenda") and statuses(last(events)) == [SKIPPED, CURRENT, OPEN])
    meeting.agenda_answered(2)
    assert wait_for(lambda: statuses(last(events)) == [SKIPPED, ANSWERED, CURRENT])
    assert last(events)["items"][1]["answer"] == MARKED
    meeting.agenda_reopen(1)
    assert wait_for(lambda: statuses(last(events)) == [OPEN, ANSWERED, CURRENT])
    meeting.agenda_select(1)
    assert wait_for(lambda: statuses(last(events)) == [CURRENT, ANSWERED, OPEN])
    press_asked(meeting, events)
    meeting.finish()
    count = len(events.of("agenda"))
    meeting.agenda_skip()
    time.sleep(TICKS)
    assert len(events.of("agenda")) == count


def test_hint_turns_carry_the_agenda_status(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    say(meeting, clock, "them", "How is the release going?")
    assert wait_for(lambda: events.of("hint"))
    prompt = hint_session(engine).sent[0]
    assert f"to ask now: {QUESTIONS[0]}" in prompt and f"still open: {QUESTIONS[1]}" in prompt
    meeting.agenda_skip()
    meeting.agenda_skip()
    assert wait_for(lambda: last(events)["current"] is None)
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert "own questions" not in hint_session(engine).sent[1]
    meeting.finish()


def test_the_summary_gets_the_agenda_and_a_silent_meeting_lists_it(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [ANSWERED_REPLY]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?")
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: events.of("agenda") and statuses(last(events))[0] == ANSWERED)
    assert meeting.finish() == SUMMARY
    prompt = hint_session(engine).sent[-1]
    assert prompt.startswith("The call is over") and "## Agenda" in prompt
    assert f"- {QUESTIONS[0]} (answered: Friday 18:00, after QA signs off.)" in prompt
    assert f"- {QUESTIONS[1]} (not answered yet)" in prompt
    assert "Friday 18:00" not in meeting.transcript_text()
    quiet, quiet_engine, _, _ = build(tmp_path, general=True)
    text = quiet.finish()
    assert text.startswith("No speech was recorded.") and f"- {QUESTIONS[0]} (not answered yet)" in text
    assert quiet_engine.calls == []


def test_a_failed_check_is_reported_and_the_question_stays(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [EngineError("overloaded")]
    meeting.start()
    press_asked(meeting, events)
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: {"message": "agenda: overloaded"} in events.of("error"))
    assert wait_for(lambda: not last(events)["checking"])
    assert statuses(last(events)) == [CURRENT, OPEN]
    meeting.finish()
    assert all(s.closed for s in engine.sessions)


def test_discard_closes_a_running_check(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_hold.clear()
    meeting.start()
    press_asked(meeting, events)
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert engine.check_started.wait(5)
    checker = engine.sessions[-1]

    def close():
        checker.closed = True
        engine.check_hold.set()
    checker.close = close
    started = time.monotonic()
    assert meeting.discard()
    assert time.monotonic() - started < 5 and checker.closed and not meeting.folder.exists()


def test_a_check_never_waits_for_a_hint_turn(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [ANSWERED_REPLY]
    meeting.start()
    engine.hold.clear()
    meeting.ask_now()
    assert engine.turn_started.wait(5)
    press_asked(meeting, events)
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: events.of("agenda") and statuses(last(events))[0] == ANSWERED)
    assert events.of("hint") == []
    engine.hold.set()
    assert wait_for(lambda: events.of("hint"))
    meeting.finish()


def test_transcript_text_and_file_stay_without_agenda_text(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    say(meeting, clock, "them", "Friday at six.")
    meeting.agenda_answered(1)
    assert wait_for(lambda: events.of("agenda"))
    expected = f"{meeting.transcript.clock(0.0)} Them: Friday at six."
    assert meeting.transcript_text() == expected
    assert "marked by you" not in meeting.transcript_path.read_text(encoding="utf-8")
    meeting.finish()


@pytest.mark.parametrize("change", [
    lambda meeting: (meeting.agenda_select(2), meeting.agenda_select(1)),
    lambda meeting: meeting.agenda_reopen(1),
])
def test_a_check_result_after_the_question_was_picked_again_or_reopened_is_ignored(tmp_path, change):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [PARTIAL_REPLY, ANSWERED_REPLY]
    meeting.start()
    press_asked(meeting, events)
    say(meeting, clock, "them", "Maria owns it.", after=3)
    assert wait_for(lambda: statuses(last(events)) == [PARTIAL, OPEN])
    engine.check_hold.clear()
    engine.check_started.clear()
    say(meeting, clock, "them", "And Ivan rolls it back at night.", after=3)
    assert engine.check_started.wait(5)
    assert wait_for(lambda: last(events)["checking"])
    change(meeting)
    assert wait_for(lambda: last(events)["current"] == 1 and not last(events)["items"][0]["asked"])
    engine.check_hold.set()
    assert wait_for(lambda: not last(events)["checking"])
    time.sleep(TICKS)
    state = last(events)
    assert state["current"] == 1 and state["items"][0]["status"] != ANSWERED and len(checks(engine)) == 2
    meeting.finish()


def test_the_check_the_hint_and_the_summary_see_my_held_question_before_their_answer(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True, echo_filter=True)
    engine.check_replies = [ANSWERED_REPLY]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?", after=0.5)
    say(meeting, clock, "them", "We freeze it on Friday at six.", after=6)
    assert wait_for(lambda: checks(engine))
    assert [u["speaker"] for u in events.of("utterance")] == ["them", "me"]

    def in_order(text):
        return text.index("When do we freeze the release branch?") < text.index("We freeze it on Friday at six.")
    assert in_order(checks(engine)[0])
    meeting.ask_now()
    assert wait_for(lambda: events.of("hint"))
    assert in_order(hint_session(engine).sent[0])
    assert meeting.finish() == SUMMARY
    assert in_order(hint_session(engine).sent[-1]) and in_order(meeting.transcript_text())


def test_threads_stop_after_finish(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.start()
    press_asked(meeting, events)
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: checks(engine))
    meeting.finish()
    assert wait_for(lambda: not any(t.name == "agenda" and t.is_alive() for t in threading.enumerate()))
