import threading
import time

import pytest

from contexthelper import prompts
from contexthelper.agenda import (ANSWERED, CHECK_EVERY_S, CHECK_WORDS, CURRENT, MARKED, MISSED, NO_SUGGESTIONS, OPEN, PARTIAL,
                                  SKIPPED, Agenda, Evaluator, says)
from contexthelper.engine.base import EngineError
from contexthelper.events import EventBus
from contexthelper.meeting import AGENDA_NOT_PREPARED, Meeting
from contexthelper.transcript import Utterance
from contexthelper.vad import Segmenter
from fakes import (BRIEF, CHECK, NOT_YET, SUGGEST, SUMMARY, FakeClock, FakeEngine, NullSource, Recorder, ScriptedRecognizer,
                   energy, session_info, settings, wait_for)

QUESTIONS = ["When do we freeze the release branch?", "Who owns the database migration?"]
ANSWERED_REPLY = "ITEM 1\nSTATUS: covered\nANSWER: Friday 18:00, after QA signs off.\nLEFT: -"
PARTIAL_REPLY = "ITEM 2\nSTATUS: partial\nANSWER: Maria owns it.\nLEFT: Who rolls it back at night?"
TICKS = 0.7
LONG_TALK = ("About the migration: Maria wrote the scripts last week, we tested them on staging, and the plan is to "
             "run them on Thursday night while traffic is low.")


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


def hint_session(engine):
    return next(session for session in engine.sessions if session.role == "review")


def statuses(state):
    return [item["status"] for item in state["items"]]


def checks(engine):
    return [text for session in engine.sessions for text in session.sent if text.startswith(CHECK)]


def coverage(item_id, status, answer="-", left="-"):
    return f"ITEM {item_id}\nSTATUS: {status}\nANSWER: {answer}\nLEFT: {left}"


@pytest.mark.parametrize("reply, expected", [
    ("ITEM 1\nASK: When is the freeze?\nQUESTIONS: date?; who decides?\nITEM 2\nASK: Who owns it?\nQUESTIONS: owner?",
     [("When is the freeze?", ["date?", "who decides?"]), ("Who owns it?", ["owner?"])]),
    ("Sure.\n**ITEM 1**\n**ASK:** Коли заморожуємо гілку?\n**QUESTIONS:**\n- дата?\n- хто вирішує?\n- ризик?\n- зайве?",
     [("Коли заморожуємо гілку?", ["дата?", "хто вирішує?", "ризик?"]), ("", [])]),
    ("1. ASK: First?\n   CRITERIA: a\n2. ASK: Second?\n   QUESTIONS: b; c", [("First?", ["a"]), ("Second?", ["b", "c"])]),
    ("ITEM 2\nASK: Second?\nITEM 1\nASK: First?", [("First?", []), ("Second?", [])]),
    ("ASK: only one\nASK: two\nASK: three", [("only one", []), ("two", [])]),
    ("no format at all", [("", []), ("", [])]),
    ("", [("", []), ("", [])]),
])
def test_agenda_replies_are_parsed_tolerantly(reply, expected):
    assert prompts.parse_agenda(reply, 2) == expected


@pytest.mark.parametrize("reply, expected", [
    (ANSWERED_REPLY + "\n\n" + PARTIAL_REPLY,
     {1: (prompts.COVERED, "Friday 18:00, after QA signs off.", []),
      2: (prompts.PARTIAL, "Maria owns it.", ["Who rolls it back at night?"])}),
    ("**ITEM 2:** Who owns the database migration?\n**Status:** Partially.\n**Answer:** only the owner\n**Left:**\n"
     "- Who rolls it back?\n- When?\n- Where?\n- Why?",
     {2: (prompts.PARTIAL, "only the owner", ["Who rolls it back?", "When?", "Where?"])}),
    ("ITEM 1\nSTATUS: not_discussed\nANSWER: -\nLEFT: anything", {1: (prompts.NOT_DISCUSSED, "", ["anything"])}),
    ("ITEM 1\nSTATUS: covered | partial | not_discussed\nSTATUS: covered\nANSWER: yes\nLEFT: -",
     {1: (prompts.COVERED, "yes", [])}),
    ("ITEM 1\nSTATUS: fully covered\nANSWER: yes\n\nITEM 2\nSTATUS: partly\nLEFT: Who?\nITEM 2\nSTATUS: covered",
     {1: (prompts.COVERED, "yes", []), 2: (prompts.PARTIAL, "", ["Who?"])}),
    ("ITEM 7\nSTATUS: covered\nANSWER: not ours", None),
    ("STATUS: covered\nANSWER: no item number", None),
    ("ITEM 1\nANSWER: no status", None),
    ("they did not talk about it", None),
    ("", None),
])
def test_coverage_replies_are_parsed_tolerantly(reply, expected):
    assert prompts.parse_coverage(reply, [1, 2]) == expected


def test_a_coverage_reply_numbered_in_order_or_without_a_header_still_finds_its_items():
    renumbered = coverage(1, "partial", "Maria", "Rollback?") + "\n" + coverage(2, "covered", "Friday")
    assert prompts.parse_coverage(renumbered, [2, 4]) == {2: (prompts.PARTIAL, "Maria", ["Rollback?"]),
                                                          4: (prompts.COVERED, "Friday", [])}
    assert prompts.parse_coverage(coverage(2, "covered", "Friday"), [2, 4]) == {2: (prompts.COVERED, "Friday", [])}
    single = "STATUS: covered\nANSWER: 10k approved\nLEFT: -"
    assert prompts.parse_coverage(single, [3]) == {3: (prompts.COVERED, "10k approved", [])}
    assert prompts.parse_coverage("ITEM 1\n" + single, [3]) == {3: (prompts.COVERED, "10k approved", [])}
    assert prompts.parse_coverage(single, [3, 4]) is None


def test_agenda_prompts_name_the_items_the_format_and_the_language():
    text = prompts.agenda_prepare(QUESTIONS, "auto")
    assert "1. When do we freeze the release branch?" in text and "2. Who owns the database migration?" in text
    for part in ("ITEM 1", "ASK:", "QUESTIONS:", "1 to 3 short questions", "Do not use the SAY/WHY/SOURCE format",
                 "the language the owner wrote the item in", "read tools", "nothing extra"):
        assert part in text
    assert "in English" in prompts.agenda_prepare(QUESTIONS, "en") and "general knowledge" in prompts.agenda_prepare(
        QUESTIONS, "auto", general=True)
    items = [{"id": 1, "text": QUESTIONS[0], "questions": ["Date?", "Who decides?"], "status": CURRENT, "answer": "",
              "left": ["Date?", "Who decides?"]},
             {"id": 2, "text": QUESTIONS[1], "questions": ["Owner?", "Rollback?"], "status": PARTIAL,
              "answer": "Maria owns it", "left": ["Rollback?"]}]
    check = prompts.agenda_coverage(items, "[them 10:00:00] Friday")
    for part in (f"ITEM 1: {QUESTIONS[0]}", "- questions: Date?; Who decides?", f"ITEM 2: {QUESTIONS[1]}",
                 "- covered so far: Maria owns it", "- still open: Rollback?", "[them 10:00:00] Friday",
                 "STATUS: covered | partial | not_discussed", "ANSWER:", "LEFT:", "never add new ones"):
        assert part in check
    assert "covered so far" not in check.split("ITEM 2")[0] and "(no speech)" in prompts.agenda_coverage(items, "")
    status = prompts.agenda_status("When is the freeze?", ["Who decides?"], ["Who owns it?"])
    assert "to ask now: When is the freeze? (then: Who decides?)" in status and "still open: Who owns it?" in status
    assert "do not force it" in status and prompts.agenda_status("", [], []) == ""


def test_the_summary_prompt_gets_the_agenda_with_statuses_answers_and_open_questions():
    items = [{"text": QUESTIONS[0], "status": ANSWERED, "answer": "Friday"},
             {"text": QUESTIONS[1], "status": PARTIAL, "answer": "Maria", "left": ["Rollback?"]},
             {"text": "Budget", "status": SKIPPED, "answer": ""}, {"text": "Next steps", "status": MISSED, "answer": ""}]
    text = prompts.summary("[them 10:00:00] Friday", items)
    assert "## Agenda" in text and f"- {QUESTIONS[0]} (covered: Friday)" in text
    assert f"- {QUESTIONS[1]} (partly covered: Maria; still open: Rollback?)" in text and "- Budget (skipped)" in text
    assert "- Next steps (not discussed)" in text and text.index("## Agenda") < text.index("The full transcript")
    assert "## Agenda" not in prompts.summary("x")


def test_asking_is_recognized_by_the_content_words_even_in_other_words():
    assert says("Слухай, а коли ми заморожуємо релізну гілку?", "Коли заморожуємо релізну гілку?")
    assert says("so when do we freeze the release branch", QUESTIONS[0])
    assert not says("Let us talk about the budget", QUESTIONS[0])
    assert not says("", QUESTIONS[0])


def test_an_item_starts_with_itself_as_its_question_and_preparation_adds_the_questions():
    agenda = Agenda(QUESTIONS + ["  ", "Budget"])
    assert [item.text for item in agenda.items] == QUESTIONS + ["Budget"]
    assert statuses(agenda.payload()) == [CURRENT, OPEN, OPEN] and agenda.payload()["current"] == 1
    assert agenda.items[0].questions == agenda.items[0].left == [QUESTIONS[0]]
    agenda.prepared([("Freeze?", ["Date?", "Who decides?"]), ("", []), ("Money?", ["How much?"])])
    first, second, third = agenda.items
    assert (first.ask, first.questions, first.left) == ("Freeze?", ["Date?", "Who decides?"], ["Date?", "Who decides?"])
    assert (second.ask, second.questions) == (QUESTIONS[1], [QUESTIONS[1]]) and third.left == ["How much?"]


def test_their_answer_to_the_asked_item_is_checked_at_once_and_covered_moves_on():
    agenda = Agenda(QUESTIONS + ["Budget"])
    assert agenda.hear(Utterance("them", "Hello everyone", 0, 1), 0) is None and not agenda.heard
    assert agenda.hear(Utterance("me", "Let us start", 1, 2), 1) is None
    assert agenda.hear(Utterance("me", "When do we freeze the release branch?", 3, 5), 2) == 3
    agenda.asked(2, 3)
    assert agenda.due(True, 3, 0, 10) is None
    agenda.hear(Utterance("them", "Friday evening", 6, 7), 3)
    assert agenda.due(False, 4, 2, 11) is None
    assert agenda.due(True, 4, 2, 11) == (0, 4) and agenda.checking and agenda.due(True, 4, 2, 11) is None
    agenda.checked(agenda.changes, 4, {1: (prompts.COVERED, "Friday evening", [])})
    assert statuses(agenda.payload()) == [ANSWERED, CURRENT, OPEN] and agenda.items[0].answer == "Friday evening"
    assert not agenda.checking and agenda.payload()["current"] == 2 and agenda.checked_upto == 4
    assert agenda.items[0].left == []


def test_without_asking_the_talk_is_checked_after_enough_words_and_not_more_often_than_the_interval():
    agenda = Agenda(QUESTIONS)
    assert agenda.due(True, 3, CHECK_WORDS - 1, 0) is None
    assert agenda.due(True, 3, CHECK_WORDS, 0) == (0, 3)
    agenda.checked(agenda.changes, 3, {})
    assert agenda.checked_upto == 3 and statuses(agenda.payload()) == [CURRENT, OPEN]
    assert agenda.due(True, 3, CHECK_WORDS, CHECK_EVERY_S) is None
    assert agenda.due(True, 6, CHECK_WORDS, CHECK_EVERY_S - 1) is None
    assert agenda.due(True, 6, CHECK_WORDS, CHECK_EVERY_S) == (1, 6)


def test_partial_keeps_only_its_open_questions_and_an_empty_list_means_covered():
    agenda = Agenda(QUESTIONS + ["Budget"])
    agenda.prepared([("", ["Date?", "Who decides?"]), ("", ["Owner?", "Rollback?"]), ("", ["How much?"])])
    agenda.due(True, 2, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 2, {2: (prompts.PARTIAL, "Maria owns it", ["Rollback?"]),
                                       3: (prompts.NOT_DISCUSSED, "", ["How much?"])})
    second = agenda.items[1]
    assert statuses(agenda.payload()) == [CURRENT, PARTIAL, OPEN] and agenda.payload()["current"] == 1
    assert (second.answer, second.left) == ("Maria owns it", ["Rollback?"]) and agenda.items[2].answer == ""
    agenda.due(True, 4, CHECK_WORDS, CHECK_EVERY_S)
    agenda.checked(agenda.changes, 4, {1: (prompts.PARTIAL, "Friday", []), 2: (prompts.PARTIAL, "", ["Rollback?"])})
    assert statuses(agenda.payload()) == [ANSWERED, PARTIAL, CURRENT] and agenda.items[0].answer == "Friday"
    assert second.answer == "Maria owns it"


def test_a_partly_covered_current_item_asks_its_next_open_question_and_hears_it():
    agenda = Agenda(QUESTIONS[1:])
    agenda.prepared([("Who owns the migration?", ["Owner?", "Who rolls it back at night?"])])
    agenda.asked(0, 0, heard=True)
    agenda.due(True, 1, 3, 0)
    agenda.checked(agenda.changes, 1, {1: (prompts.PARTIAL, "Maria owns it", ["Who rolls it back at night?"])})
    item = agenda.items[0]
    assert (item.status, agenda.current, item.asked) == (PARTIAL, item, False)
    assert agenda.line(item) == "Who rolls it back at night?"
    assert agenda.hear(Utterance("me", "And who rolls it back at night?", 5, 6), 2) == 5


def test_covered_items_are_not_checked_again_and_nothing_is_checked_without_new_talk():
    agenda = Agenda(QUESTIONS)
    agenda.due(True, 2, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 2, {1: (prompts.COVERED, "Friday", []), 2: (prompts.COVERED, "Maria", [])})
    assert statuses(agenda.payload()) == [ANSWERED, ANSWERED] and agenda.unfinished() == []
    assert agenda.due(True, 9, 500, 1000) is None and agenda.rest(9) is None


def test_manual_skip_covered_reopen_and_select():
    agenda = Agenda(QUESTIONS + ["Budget"])
    agenda.prepared([("", ["Date?"]), ("", ["Owner?"]), ("", ["How much?"])])
    assert agenda.skip() and statuses(agenda.payload()) == [SKIPPED, CURRENT, OPEN]
    assert agenda.mark_answered(2) and statuses(agenda.payload()) == [SKIPPED, ANSWERED, CURRENT]
    assert agenda.items[1].answer == MARKED and agenda.items[1].left == []
    assert agenda.reopen(1) and statuses(agenda.payload()) == [OPEN, ANSWERED, CURRENT]
    assert agenda.select(1) and statuses(agenda.payload()) == [CURRENT, ANSWERED, OPEN]
    assert agenda.select(2) and statuses(agenda.payload()) == [OPEN, CURRENT, OPEN]
    assert agenda.items[1].answer == "" and agenda.items[1].left == ["Owner?"]
    assert not agenda.select(2) and not agenda.reopen(3) and not agenda.mark_answered(9)
    agenda.mark_answered(1)
    agenda.mark_answered(2)
    agenda.mark_answered(3)
    assert agenda.payload()["current"] is None and not agenda.skip()
    assert agenda.due(True, 5, 100, 0) is None


@pytest.mark.parametrize("change", [
    lambda agenda: agenda.skip(),
    lambda agenda: agenda.mark_answered(2),
    lambda agenda: agenda.reopen(1),
])
def test_a_check_that_was_running_when_the_owner_changed_the_agenda_is_dropped_and_read_again(change):
    agenda = Agenda(QUESTIONS)
    agenda.due(True, 3, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 3, {1: (prompts.PARTIAL, "Friday", ["Who decides?"])})
    span = agenda.due(True, 5, CHECK_WORDS, CHECK_EVERY_S)
    changes = agenda.changes
    assert span == (1, 5) and change(agenda)
    agenda.checked(changes, 5, {1: (prompts.COVERED, "stale", []), 2: (prompts.COVERED, "stale", [])})
    assert not agenda.checking and agenda.checked_upto == 3
    assert all(item.answer != "stale" for item in agenda.items)


def test_a_failed_check_changes_nothing():
    agenda = Agenda(QUESTIONS)
    agenda.due(True, 3, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 3, None)
    assert not agenda.checking and agenda.checked_upto == 0 and statuses(agenda.payload()) == [CURRENT, OPEN]


def test_at_the_end_what_nobody_talked_about_is_missed_and_partial_stays():
    agenda = Agenda(QUESTIONS + ["Budget", "Plan"])
    agenda.due(True, 2, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 2, {1: (prompts.COVERED, "Friday", []), 2: (prompts.PARTIAL, "Maria", ["Who?"])})
    agenda.skip()
    assert agenda.rest(2) is None and agenda.rest(4) == (0, 4)
    agenda.end()
    assert statuses(agenda.payload()) == [ANSWERED, PARTIAL, SKIPPED, MISSED] and agenda.current is None
    assert agenda.reopen(4) and agenda.items[3].status == CURRENT


def test_unrelated_speech_that_shares_some_words_does_not_count_as_asking():
    assert not says("the database migration went fine yesterday", QUESTIONS[1])
    assert says("and who owns the database migration", QUESTIONS[1])
    agenda = Agenda(QUESTIONS[1:])
    assert agenda.hear(Utterance("me", "The database migration went fine yesterday.", 1, 3), 0) is None
    assert agenda.hear(Utterance("me", "So who owns the database migration?", 4, 6), 1) == 4


def check_prompt():
    return prompts.agenda_coverage([{"id": 1, "text": QUESTIONS[0], "status": CURRENT}], "[them 10:00:00] Friday")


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


def test_a_check_now_runs_on_the_caller_and_not_beside_a_running_check_or_after_close():
    engine = FakeEngine()
    engine.check_replies = [ANSWERED_REPLY, RuntimeError("broken pipe")]
    errors = []
    evaluator = Evaluator(engine, errors.append, 5)
    assert evaluator.ask_now(check_prompt()) == ANSWERED_REPLY
    assert evaluator.ask_now(check_prompt()) is None and errors == ["agenda: broken pipe"]
    engine.check_hold.clear()
    replies = []
    assert evaluator.check(check_prompt(), replies.append) and engine.check_started.wait(5)
    assert evaluator.ask_now(check_prompt()) is None
    engine.check_hold.set()
    evaluator.wait(5)
    assert replies == [NOT_YET]
    assert evaluator.close() and evaluator.ask_now(check_prompt()) is None


def test_prepare_on_a_fork_asks_for_the_phrasing_right_after_the_brief(tmp_path):
    meeting, engine, events, clock = build(tmp_path)
    assert meeting.prepare()
    sent = engine.forks[0].sent
    assert len(sent) == 2 and "cheat sheet" in sent[0] and sent[1].startswith("Before the call the owner wrote down")
    assert not sent[1].startswith("Meeting rules")
    state = meeting.agenda_state()
    assert [item["ask"] for item in state["items"]] == ["Question 1 said out loud?", "Question 2 said out loud?"]
    assert state["items"][0]["questions"] == state["items"][0]["left"] == ["point 1a?", "point 1b?"]
    assert last(events) == state and [e["reason"] for e in events.of("turn_started")] == ["prepare", "agenda"]
    meeting.finish()


def test_a_general_meeting_prepares_only_the_agenda_with_its_rules(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.replies = ["I could not do that."]
    assert meeting.prepare()
    sent = engine.sessions[0].sent
    assert len(sent) == 1 and sent[0].startswith("Meeting rules") and "no access to the owner's code" in sent[0]
    assert [item["ask"] for item in meeting.agenda_state()["items"]] == QUESTIONS
    assert [item["questions"] for item in meeting.agenda_state()["items"]] == [[text] for text in QUESTIONS]
    assert engine.forks == [] and not (meeting.folder / "brief.md").exists()
    meeting.finish()


def test_a_meeting_without_agenda_prepares_no_extra_turn_and_checks_nothing(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=())
    assert meeting.prepare() and len(engine.forks[0].sent) == 1
    assert events.of("agenda") == [] and not meeting.has_agenda
    general, general_engine, general_events, general_clock = build(tmp_path, agenda=(), general=True)
    assert general.prepare() and general_engine.calls == []
    general.start()
    say(general, general_clock, "them", LONG_TALK, after=3)
    time.sleep(TICKS)
    assert checks(general_engine) == [] and general_events.of("agenda") == []
    meeting.finish()
    general.finish()
    assert checks(general_engine) == [] and general_events.of("agenda") == []


@pytest.mark.parametrize("general", [True, False])
def test_a_failed_preparation_keeps_the_items_as_written_in_both_kinds_of_meeting(tmp_path, general):
    meeting, engine, events, clock = build(tmp_path, general=general)
    engine.replies = ([] if general else [BRIEF]) + [EngineError("overloaded")]
    assert meeting.prepare()
    state = meeting.agenda_state()
    assert [item["ask"] for item in state["items"]] == QUESTIONS and last(events) == state
    assert [item["left"] for item in state["items"]] == [[text] for text in QUESTIONS]
    assert [e["message"] for e in events.of("error")] == ["agent: overloaded", AGENDA_NOT_PREPARED]
    assert len(events.of("brief")) == (0 if general else 1)
    meeting.finish()


PREPARED = [("", [QUESTIONS[0]]), ("", ["Who owns it?", "Who rolls it back at night?"]), ("", ["How much?"])]


def test_their_answer_after_my_question_and_a_pause_is_checked_on_a_separate_cheap_session(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    meeting.agenda.prepared(PREPARED)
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
    assert f"ITEM 1: {QUESTIONS[0]}" in prompt and f"ITEM 2: {QUESTIONS[1]}" in prompt
    assert "We freeze it on Friday at six" in prompt and "Hi all" in prompt
    checker = next(s for s in engine.sessions if any(t.startswith(CHECK) for t in s.sent))
    assert checker.role == "filter" and all(not t.startswith(CHECK) for t in engine.sessions[0].sent)
    say(meeting, clock, "me", "And who owns the database migration?")
    say(meeting, clock, "them", "Maria owns it.", after=3)
    assert wait_for(lambda: statuses(last(events)) == [ANSWERED, PARTIAL])
    second = last(events)["items"][1]
    assert (second["answer"], second["left"], second["asked"]) == ("Maria owns it.", ["Who rolls it back at night?"],
                                                                   False)
    assert last(events)["current"] == 2 and len(checks(engine)) == 2
    assert f"ITEM 1: {QUESTIONS[0]}" not in checks(engine)[1] and "Hi all" not in checks(engine)[1]
    say(meeting, clock, "them", "Yes.", after=3)
    clock.advance(60)
    time.sleep(TICKS)
    assert len(checks(engine)) == 2
    meeting.finish()


def test_talk_about_an_item_nobody_asked_is_checked_after_enough_words(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [PARTIAL_REPLY]
    meeting.start()
    say(meeting, clock, "them", "Good morning.")
    time.sleep(TICKS)
    assert checks(engine) == []
    say(meeting, clock, "them", LONG_TALK, after=3)
    assert wait_for(lambda: statuses(last(events)) == [CURRENT, PARTIAL])
    assert "Maria wrote the scripts" in checks(engine)[0] and last(events)["items"][1]["answer"] == "Maria owns it."
    say(meeting, clock, "them", LONG_TALK, after=3)
    time.sleep(TICKS)
    assert len(checks(engine)) == 1
    meeting.finish()


def test_only_one_check_runs_at_a_time_and_new_speech_goes_into_the_next_one(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_hold.clear()
    engine.check_replies = [NOT_YET, ANSWERED_REPLY]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?")
    say(meeting, clock, "them", "Let me think about the freeze date.", after=3)
    assert engine.check_started.wait(5)
    assert wait_for(lambda: last(events)["checking"])
    say(meeting, clock, "them", "Okay, Friday at six.", after=3)
    say(meeting, clock, "me", "When do we freeze the release branch, you said Friday?", after=0.5)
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


def test_buttons_skip_covered_reopen_and_select_through_the_meeting(tmp_path):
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
    meeting.finish()
    assert statuses(last(events)) == [MISSED, ANSWERED, MISSED]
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
    assert "(then:" not in prompt
    meeting.agenda_skip()
    meeting.agenda_skip()
    assert wait_for(lambda: last(events)["current"] is None)
    meeting.ask_now()
    assert wait_for(lambda: len(events.of("hint")) == 2)
    assert "has an agenda" not in hint_session(engine).sent[1]
    meeting.finish()


def test_the_last_check_runs_when_the_call_ends_and_the_summary_gets_the_final_agenda(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=QUESTIONS + ["Budget"], general=True)
    meeting.agenda.prepared(PREPARED)
    engine.check_replies = [ANSWERED_REPLY, PARTIAL_REPLY]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?")
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: events.of("agenda") and statuses(last(events))[0] == ANSWERED)
    say(meeting, clock, "them", "Maria owns it.", after=0)
    assert meeting.finish() == SUMMARY
    assert len(checks(engine)) == 2 and "Maria owns it." in checks(engine)[1]
    assert f"ITEM 1: {QUESTIONS[0]}" not in checks(engine)[1]
    assert statuses(last(events)) == [ANSWERED, PARTIAL, MISSED] and last(events)["current"] is None
    prompt = hint_session(engine).sent[-1]
    assert prompt.startswith("The call is over") and "## Agenda" in prompt
    assert f"- {QUESTIONS[0]} (covered: Friday 18:00, after QA signs off.)" in prompt
    assert f"- {QUESTIONS[1]} (partly covered: Maria owns it.; still open: Who rolls it back at night?)" in prompt
    assert "- Budget (not discussed)" in prompt and "Friday 18:00" not in meeting.transcript_text()
    quiet, quiet_engine, quiet_events, _ = build(tmp_path, general=True)
    text = quiet.finish()
    assert text.startswith("No speech was recorded.") and f"- {QUESTIONS[0]} (not discussed)" in text
    assert quiet_engine.calls == [] and statuses(last(quiet_events)) == [MISSED, MISSED]


def test_a_failed_last_check_still_marks_the_rest_and_writes_the_summary(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [EngineError("overloaded")]
    meeting.start()
    say(meeting, clock, "them", "Friday at six.", after=0)
    assert meeting.finish() == SUMMARY
    assert {"message": "agenda: overloaded"} in events.of("error")
    assert statuses(last(events)) == [MISSED, MISSED]


def test_a_failed_check_is_reported_and_the_question_stays(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [EngineError("overloaded")]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?")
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
    say(meeting, clock, "me", "When do we freeze the release branch?")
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
    say(meeting, clock, "me", "When do we freeze the release branch?")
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


def test_a_check_result_after_the_owner_reopened_an_item_is_dropped_and_the_talk_is_read_again(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = [coverage(1, "partial", "Friday", "Who decides?"),
                            coverage(1, "covered", "stale") + "\n" + coverage(2, "covered", "stale"),
                            coverage(2, "partial", "Maria", "Rollback?")]
    meeting.start()
    say(meeting, clock, "me", "When do we freeze the release branch?")
    say(meeting, clock, "them", "Friday, I think.", after=3)
    assert wait_for(lambda: statuses(last(events)) == [PARTIAL, OPEN])
    engine.check_hold.clear()
    engine.check_started.clear()
    say(meeting, clock, "me", "Who decides?")
    say(meeting, clock, "them", "Ivan decides, and Maria owns the migration.", after=3)
    assert engine.check_started.wait(5)
    assert wait_for(lambda: last(events)["checking"])
    meeting.agenda_reopen(1)
    assert wait_for(lambda: last(events)["items"][0]["status"] == CURRENT)
    engine.check_hold.set()
    assert wait_for(lambda: not last(events)["checking"])
    assert all(item["answer"] != "stale" for item in last(events)["items"])
    clock.advance(60)
    say(meeting, clock, "them", LONG_TALK, after=3)
    assert wait_for(lambda: len(checks(engine)) == 3)
    assert "Ivan decides" in checks(engine)[2]
    assert wait_for(lambda: statuses(last(events)) == [CURRENT, PARTIAL])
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
    say(meeting, clock, "me", "When do we freeze the release branch?")
    say(meeting, clock, "them", "Friday at six.", after=3)
    assert wait_for(lambda: checks(engine))
    meeting.finish()
    assert wait_for(lambda: not any(t.name == "agenda" and t.is_alive() for t in threading.enumerate()))


def test_the_check_after_their_answer_runs_once_and_then_the_normal_limits_apply_again():
    agenda = Agenda(QUESTIONS)
    agenda.asked(0, 1)
    agenda.hear(Utterance("them", "Hm, let me see", 2, 3), 1)
    assert agenda.due(True, 2, 3, 0) == (0, 2) and not agenda.items[0].asked
    agenda.checked(agenda.changes, 2, {1: (prompts.NOT_DISCUSSED, "", [])})
    for index, at in ((2, 5), (3, 6), (4, 7)):
        agenda.hear(Utterance("them", "ok", at, at + 0.5), index)
        assert agenda.due(True, index + 1, 1, at) is None
    assert agenda.hear(Utterance("me", "So when do we freeze the release branch?", 8, 9), 5) == 8


def test_open_questions_a_check_made_up_are_dropped_and_the_items_own_wording_is_kept():
    agenda = Agenda(QUESTIONS)
    agenda.prepared([("", ["When is the freeze?", "Who decides the date?"]), ("", ["Who owns the migration?"])])
    agenda.due(True, 2, CHECK_WORDS, 0)
    agenda.checked(agenda.changes, 2, {1: (prompts.PARTIAL, "Friday", ["who decides on the date", "A new topic?"]),
                                       2: (prompts.PARTIAL, "Maria?", ["What about the budget?"])})
    first, second = agenda.items
    assert (first.status, first.left) == (PARTIAL, ["Who decides the date?"])
    assert (second.status, second.left, second.answer) == (PARTIAL, ["Who owns the migration?"], "Maria?")


def test_a_reply_without_a_result_leaves_that_part_of_the_call_to_the_next_check(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    engine.check_replies = ["I am not sure what you mean.", coverage(2, "covered", "Maria owns it")]
    meeting.start()
    say(meeting, clock, "them", LONG_TALK, after=3)
    assert wait_for(lambda: len(checks(engine)) == 1 and not last(events)["checking"])
    assert statuses(last(events)) == [CURRENT, OPEN] and meeting.agenda.checked_upto == 0
    clock.advance(60)
    say(meeting, clock, "them", LONG_TALK.replace("Thursday", "Friday"), after=3)
    assert wait_for(lambda: statuses(last(events)) == [CURRENT, ANSWERED])
    assert checks(engine)[1].count("Maria wrote the scripts") == 2
    meeting.finish()


def test_the_last_check_keeps_the_other_items_of_the_inbox(tmp_path):
    meeting, engine, events, clock = build(tmp_path, general=True)
    marker = ("speech", "them", False, 0.0)
    meeting.inbox.put(("checked", meeting.agenda.changes, 0, [1, 2], None))
    meeting.inbox.put(marker)
    meeting.last_agenda_check()
    assert meeting.inbox.get_nowait() == marker and meeting.inbox.empty()
    assert statuses(last(events)) == [MISSED, MISSED]


def test_points_from_the_session_are_added_after_the_written_ones_and_one_becomes_current():
    agenda = Agenda([])
    agenda.add([("PS carrier", "Felipe, can you set it up?", ["Who?", "When?"]), ("  ", "x", []), ("PR", "", [])])
    assert [(item.id, item.text, item.ask, item.questions, item.left) for item in agenda.items] == [
        (1, "PS carrier", "Felipe, can you set it up?", ["Who?", "When?"], ["Who?", "When?"]),
        (2, "PR", "PR", ["PR"], ["PR"])]
    assert agenda.payload()["current"] == 1
    written = Agenda(["Budget"])
    written.skip()
    written.add([("PR", "Review?", ["This week?"])])
    assert [(item.id, item.status) for item in written.items] == [(1, SKIPPED), (2, CURRENT)]


def test_an_agenda_from_the_session_uses_a_separate_read_only_fork(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=())
    assert not meeting.has_agenda
    meeting.prepare()
    meeting.suggest_agenda()
    assert wait_for(lambda: events.of("agenda") and len(last(events)["items"]) == 2)
    assert len(engine.forks) == 2 and meeting.has_agenda
    main, draft = engine.forks
    assert draft.closed and draft.source is meeting.session_info
    assert len(main.sent) == 1 and "cheat sheet" in main.sent[0]
    assert draft.sent[0].startswith(SUGGEST)
    state = last(events)
    assert [item["text"] for item in state["items"]] == ["PS carrier blocks QA", "PR review"]
    assert state["items"][0]["ask"] == "Felipe, can you set up the PS carrier?" and state["current"] == 1
    assert [e["reason"] for e in events.of("turn_started")] == ["prepare"]
    meeting.finish()


def test_without_points_in_the_answer_the_owner_is_told(tmp_path):
    meeting, engine, events, clock = build(tmp_path, agenda=())
    engine.replies = [BRIEF, "There is nothing to discuss."]
    meeting.prepare()
    meeting.suggest_agenda()
    assert wait_for(lambda: {"error": NO_SUGGESTIONS} in events.of("agenda_suggested"))
    assert not meeting.has_agenda
    meeting.finish()
    meeting.suggest_agenda()
    assert len(engine.forks) == 2  # brief and summary share the main fork


def test_general_agenda_generation_keeps_capturing_and_answering_while_the_request_waits(tmp_path):
    class AgendaEngine(FakeEngine):
        requested = threading.Event()
        release = threading.Event()

        def reply(self, text):
            if text.startswith(SUGGEST):
                self.requested.set()
                assert self.release.wait(5)
            yield from super().reply(text)

    engine = AgendaEngine()
    meeting, _, events, clock = build(tmp_path, general=True, engine=engine, agenda=["PR review"])
    meeting.start()
    try:
        say(meeting, clock, "them", "We should give QA the release candidate on Thursday.")
        assert meeting.suggest_agenda()
        assert engine.requested.wait(5)
        assert not meeting.suggest_agenda()
        draft = engine.sessions[0]
        assert "QA the release candidate on Thursday" in draft.sent[0] and "PR review" in draft.sent[0]
        assert meeting.listening and "[them " in meeting.transcript.block(meeting.transcript.utterances())
        say(meeting, clock, "them", "Meanwhile we can start manual testing.")
        assert meeting.send_note("Which test should I run first?")
        assert wait_for(lambda: any(session.turns and any("Which test should I run first?" in text
                                                         for text in session.sent)
                                   for session in engine.sessions if session is not draft))
        assert any("manual testing" in row["text"] for row in events.of("utterance"))
        assert not events.of("agenda_suggested")
        engine.release.set()
        assert wait_for(lambda: events.of("agenda_suggested"))
        assert draft.closed and engine.forks == []
        assert [item["text"] for item in last(events)["items"]] == ["PR review", "PS carrier blocks QA"]
    finally:
        engine.release.set()
        meeting.discard()


def test_discard_closes_a_pending_agenda_fork_and_ignores_a_late_result(tmp_path):
    meeting, engine, events, _ = build(tmp_path, agenda=())
    engine.hold.clear()
    finalized = threading.Event()
    try:
        assert meeting.suggest_agenda() and engine.turn_started.wait(5)
        draft = engine.forks[0]
        close = draft.close

        def remember_close():
            if draft.closed:
                finalized.set()
            close()

        draft.close = remember_close
        assert not draft.closed and meeting.discard() and draft.closed
    finally:
        engine.hold.set()
    assert finalized.wait(5)
    assert not meeting.has_agenda and not events.of("agenda_suggested")
