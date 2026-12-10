import pytest

from contexthelper.config import Settings
from contexthelper.transcript import Utterance
from contexthelper.triggers import (ACTIVE, ASKED, ATTENTION, PASSIVE, ActivatedContext, Alert, ModeChange, SendTurn,
                                    Triggers, compile_names, compile_topics, find, is_question)
from fakes import FakeClock

TOPICS = ["PROJ-142", "OrderService.cancelOrder", "миграция", "retry policy", "HTTPClient"]
NAMES = ["Artem", "Артем", "Артём", "Тёма"]
LONG = "we need to decide today how the order cancellation should behave when the payment gateway times out"


def make(**overrides):
    clock = FakeClock(0.0)
    settings = Settings(**{"topics": TOPICS, "my_names": NAMES, **overrides})
    return Triggers(settings, clock), clock


def them(text):
    return Utterance("them", text, 0.0, 1.0)


def me(text):
    return Utterance("me", text, 0.0, 1.0)


def heard(text, clock, speaker="them"):
    """A line that has just ended, as the clock stands."""
    return Utterance(speaker, text, clock.t - 1.0, clock.t)


def of(actions, kind):
    return [a for a in actions if isinstance(a, kind)]


def active(t, clock):
    assert t.on_toggle_active() == [ModeChange(ACTIVE, "toggle"), ActivatedContext("toggle")]
    assert t.turn_finished() == []
    return t


@pytest.mark.parametrize("text, name", [
    ("Artem, can you check?", "Artem"), ("ARTEM said so", "Artem"), ("that was artem's change", "Artem"),
    ("Артем, привет", "Артем"), ("у Артема был тикет", "Артем"), ("передай Артему", "Артем"),
    ("с Артемом обсудили", "Артем"), ("об Артеме", "Артем"), ("скажи Артемові", "Артем"),
    ("Артём, глянь", "Артём"), ("Тёма, ты тут?", "Тёма"), ("у ТЁМЫ всё готово", "Тёма"),
    ("а Тёме нормально?", "Тёма"), ("с Тёмой", "Тёма"),
])
def test_my_name_matches_case_and_inflections(text, name):
    assert find(compile_names(["Artem", "Артем", "Артём", "Тёма"]), text) == name


@pytest.mark.parametrize("text", [
    "Artemis is a mission", "Artemov wrote it", "Артемида", "Артемов отчёт", "тема созвона", "по теме", "темы нет",
    "партема", "тёмный режим",
])
def test_my_name_ignores_other_words(text):
    assert find(compile_names(["Artem", "Артем", "Артём", "Тёма"]), text) is None


@pytest.mark.parametrize("text, topic", [
    ("PROJ-142 is done", "PROJ-142"), ("what about proj 142", "PROJ-142"), ("PROJ142 again", "PROJ-142"),
    ("OrderService.cancelOrder throws", "OrderService.cancelOrder"),
    ("the order service cancel order call", "OrderService.cancelOrder"),
    ("in cancelOrder we retry", "OrderService.cancelOrder"), ("cancel order fails", "OrderService.cancelOrder"),
    ("the Order Service is slow", "OrderService.cancelOrder"),
    ("после миграции", "миграция"), ("про миграцию", "миграция"), ("с миграцией", "миграция"),
    ("the retry policy changed", "retry policy"), ("the http client", "HTTPClient"),
])
def test_topics_match_tickets_identifiers_and_inflections(text, topic):
    assert find(compile_topics(TOPICS), text) == topic


@pytest.mark.parametrize("text", [
    "PROJ-1420 is other", "PROJ-14 is other", "the order is late", "retry later", "мигрант", "policy only",
])
def test_topics_ignore_partial_matches(text):
    assert find(compile_topics(TOPICS), text) is None


def test_too_short_topics_are_ignored():
    assert compile_topics(["ab", " ", "UI"]) == []


@pytest.mark.parametrize("text", [
    "Is it done?", "so?", "Why did you change it", "So why is it slow", "Artem, why did you change it",
    "What if we roll back", "How did you test it", "Can you explain this", "Почему так", "Зачем нам это",
    "Как ты это проверил", "Артем, а как это работает", "Ты проверил ли логи", "А если откатить",
    "Чому впав тест", "Чи ти перевірив", "Що якщо відкотити", "Ок, так почему",
])
def test_questions_are_detected_in_en_ru_ua(text):
    assert is_question(text)


@pytest.mark.parametrize("text", [
    "That's why we did it.", "Вот почему мы так сделали.", "Как раз вчера закончил.", "Так как тесты упали, откатили.",
    "Сьогодні чи завтра.", "Я сделал миграцию.", "This is it.", "Мы сделали как-то так.", "",
])
def test_statements_are_not_questions(text):
    assert not is_question(text)


def test_passive_by_default_sends_nothing():
    t, clock = make()
    for second in range(0, 300, 10):
        clock.t = second
        assert t.on_speech("them", True, second) == []
        assert t.on_utterance(them(LONG)) == []
        assert t.on_speech("them", False, second + 5) == []
        assert t.on_tick(second + 9) == []
    assert t.mode == PASSIVE


def test_name_activates_with_attention_and_sends_context_after_the_question_pause():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    t.on_speech("them", False, 2.0)
    clock.t = 2.2
    assert t.on_utterance(them("Artem did the work last week")) == [ModeChange(ACTIVE, "name"),
                                                                    Alert(ATTENTION, "Artem")]
    assert t.on_tick(2.9) == []
    assert t.on_tick(3.0) == [ActivatedContext("name")]
    assert t.on_tick(30.0) == []


def test_name_and_question_give_asked_and_exactly_one_turn():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    t.on_speech("them", False, 3.0)
    clock.t = 4.5
    actions = t.on_utterance(them("Artem, why did you change the retry?"))
    assert actions == [ModeChange(ACTIVE, "name"), Alert(ASKED, "Artem"), ActivatedContext("name")]
    clock.t = 30.0
    assert t.on_tick(30.0) == []
    assert t.turn_finished() == []
    assert t.on_tick(60.0) == []


def test_question_in_the_next_utterance_after_my_name_is_asked():
    t, clock = make()
    assert of(t.on_utterance(them("Artem,")), Alert) == [Alert(ATTENTION, "Artem")]
    clock.t = 3.0
    assert of(t.on_utterance(them("can you explain the change?")), Alert) == [Alert(ASKED, "Artem")]


def test_question_two_utterances_after_my_name_is_not_asked():
    t, clock = make()
    t.on_utterance(them("Artem,"))
    t.on_utterance(them("and the backend team as well"))
    assert of(t.on_utterance(them("can you all explain it?")), Alert) == []


def test_question_long_after_my_name_is_not_asked():
    t, clock = make()
    t.on_utterance(them("Artem was here"))
    clock.t = 20.0
    assert of(t.on_utterance(them("why is it slow?")), Alert) == []


def test_question_right_after_my_topic_is_asked_with_the_topic():
    t, clock = make()
    actions = t.on_utterance(them("PROJ-142 is in review"))
    assert actions[:2] == [ModeChange(ACTIVE, "topic"), Alert(ATTENTION, "PROJ-142")]
    clock.t = 2.0
    assert of(t.on_utterance(them("so why is it blocked?")), Alert) == [Alert(ASKED, "PROJ-142")]


def test_asked_consumes_the_mention():
    t, clock = make()
    assert of(t.on_utterance(them("Artem, why?")), Alert) == [Alert(ASKED, "Artem")]
    assert of(t.on_utterance(them("and why now?")), Alert) == []


def test_attention_is_not_repeated_within_a_minute():
    t, clock = make()
    assert of(t.on_utterance(them("PROJ-142 first")), Alert) == [Alert(ATTENTION, "PROJ-142")]
    clock.t = 30.0
    assert of(t.on_utterance(them("PROJ-142 again")), Alert) == []
    clock.t = 91.0
    assert of(t.on_utterance(them("PROJ-142 later")), Alert) == [Alert(ATTENTION, "PROJ-142")]


def test_pause_rule_needs_min_words_and_pause_s():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 10.0)
    clock.t = 14.0
    assert t.on_utterance(them(LONG)) == []
    assert t.on_speech("them", False, 15.0) == []
    assert t.on_tick(16.5) == []
    assert t.on_tick(16.75) == [SendTurn(f"[them] {LONG}", "pause")]


def test_pause_rule_waits_for_min_words():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 10.0)
    clock.t = 11.0
    t.on_utterance(them("ok sounds good to me"))
    t.on_speech("them", False, 12.0)
    assert t.on_tick(100.0) == []


def test_my_own_speech_sends_a_turn_only_after_my_pause_and_only_when_it_is_long_enough():
    t, clock = make()
    active(t, clock)
    t.on_speech("me", True, 1.0)
    clock.t = 5.0
    assert t.on_utterance(me(LONG)) == []
    assert t.on_utterance(me("Why did it fail?")) == []
    t.on_speech("me", False, 6.0)
    assert t.on_tick(7.0) == []
    assert t.on_tick(8.0) == [SendTurn(f"[me] {LONG}\n[me] Why did it fail?", "my_pause")]
    short, clock = make()
    active(short, clock)
    short.on_speech("me", True, 1.0)
    clock.t = 3.0
    assert short.on_utterance(me("Okay, sure, let me check")) == []
    short.on_speech("me", False, 3.0)
    assert short.on_tick(60.0) == []


def test_my_pause_waits_while_they_are_speaking():
    t, clock = make()
    active(t, clock)
    t.on_speech("me", True, 1.0)
    t.on_speech("me", False, 5.0)
    t.on_speech("them", True, 5.5)
    clock.t = 6.0
    assert t.on_utterance(me(LONG)) == []
    assert t.on_tick(9.0) == []


def test_question_rule_uses_question_pause():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 10.0)
    t.on_speech("them", False, 12.0)
    clock.t = 12.5
    assert t.on_utterance(them("Can you explain this")) == []
    assert t.on_tick(12.9) == []
    assert t.on_tick(13.0) == [SendTurn("[them] Can you explain this", "question")]


def test_monologue_sends_a_turn_and_restarts_from_the_send():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 1.0)
    sends = []
    for second in range(2, 100):
        clock.t = float(second)
        actions = []
        if second % 10 == 0:
            actions += t.on_speech("them", False, second - 0.5)
            actions += t.on_utterance(them(f"part {second}"))
            actions += t.on_speech("them", True, float(second))
        actions += t.on_tick(float(second))
        for action in of(actions, SendTurn):
            sends.append((second, action))
        if sends and sends[-1][0] == second - 1:
            assert t.turn_finished() == []
    assert [(second, a.reason) for second, a in sends] == [(46, "monologue"), (91, "monologue")]
    assert sends[0][1].text == "\n".join(f"[them] part {n}" for n in (10, 20, 30, 40))
    assert sends[1][1].text == "\n".join(f"[them] part {n}" for n in (50, 60, 70, 80, 90))


def test_a_long_pause_ends_the_monologue_run():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 1.0)
    t.on_speech("them", False, 30.0)
    t.on_speech("them", True, 32.0)
    clock.t = 33.0
    t.on_utterance(them("short"))
    assert t.on_tick(50.0) == []
    assert of(t.on_tick(77.0), SendTurn)[0].reason == "monologue"


def test_one_turn_in_flight_and_text_builds_up_for_the_next():
    t, clock = make()
    active(t, clock)
    clock.t = 10.0
    t.on_utterance(them("Why is the timeout so short?"))
    assert t.on_tick(11.0) == [SendTurn("[them] Why is the timeout so short?", "question")]
    clock.t = 12.0
    assert t.on_utterance(me("Because of the gateway")) == []
    assert t.on_utterance(them("And why two retries?")) == []
    assert t.on_tick(20.0) == []
    assert t.on_hotkey_ask() == []
    assert t.turn_finished() == [SendTurn("[me] Because of the gateway\n[them] And why two retries?", "hotkey")]


def test_built_up_question_is_sent_when_the_turn_finishes():
    t, clock = make()
    active(t, clock)
    clock.t = 10.0
    t.on_utterance(them("Why is the timeout so short?"))
    assert of(t.on_tick(11.0), SendTurn)
    clock.t = 12.0
    t.on_utterance(them("And why two retries?"))
    clock.t = 14.0
    assert t.turn_finished() == [SendTurn("[them] And why two retries?", "question")]


def test_hotkey_ask_in_active_mode_sends_now_even_with_few_words():
    t, clock = make()
    active(t, clock)
    clock.t = 5.0
    t.on_utterance(them("hmm"))
    assert t.on_hotkey_ask() == [SendTurn("[them] hmm", "hotkey")]
    assert t.on_hotkey_ask() == []
    assert t.turn_finished() == [SendTurn("", "hotkey")]


def test_hotkey_ask_in_passive_mode_activates_and_sends_context():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    assert t.on_hotkey_ask() == [ModeChange(ACTIVE, "hotkey"), ActivatedContext("hotkey")]


def test_toggle_switches_modes_and_drops_unsent_text():
    t, clock = make()
    active(t, clock)
    t.on_utterance(them(LONG))
    assert t.on_toggle_active() == [ModeChange(PASSIVE, "toggle")]
    assert t.pending == []
    assert t.on_tick(100.0) == []
    assert t.on_toggle_active() == [ModeChange(ACTIVE, "toggle"), ActivatedContext("toggle")]


def test_passive_timeout_is_refreshed_by_name_topic_and_my_talk():
    t, clock = make(passive_timeout_s=240)
    t.on_utterance(them("Artem, hi"))
    assert of(t.on_tick(1.0), ActivatedContext)
    t.turn_finished()
    assert of(t.on_tick(239.0), ModeChange) == []
    clock.t = 100.0
    t.on_utterance(them("about PROJ-142"))
    assert of(t.on_tick(339.0), ModeChange) == []
    clock.t = 300.0
    t.on_utterance(me("I finished it yesterday"))
    assert of(t.on_tick(539.0), ModeChange) == []
    assert t.on_tick(540.0) == [ModeChange(PASSIVE, "timeout")]
    assert t.mode == PASSIVE


def test_i_start_talking_activates_but_short_replies_do_not():
    t, clock = make()
    assert t.on_utterance(me("Да.")) == []
    assert t.on_utterance(me("Ok, sure")) == []
    assert t.on_utterance(me("I finished the migration yesterday")) == [ModeChange(ACTIVE, "me"),
                                                                       ActivatedContext("me")]


def test_activation_waits_while_they_are_still_talking():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    clock.t = 3.0
    assert t.on_utterance(them("Artem, about the migration")) == [ModeChange(ACTIVE, "name"),
                                                                   Alert(ATTENTION, "Artem")]
    assert t.on_tick(10.0) == []
    assert t.on_speech("them", False, 12.0) == []
    assert t.on_tick(12.5) == []
    assert t.on_tick(13.0) == [ActivatedContext("name")]


def test_activation_falls_back_to_the_monologue_limit():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    clock.t = 3.0
    t.on_utterance(them("Artem, let me explain the whole thing"))
    assert t.on_tick(44.0) == []
    assert t.on_tick(45.0) == [ActivatedContext("name")]


def test_activation_is_deferred_while_a_turn_is_in_flight():
    t, clock = make(passive_timeout_s=60)
    active(t, clock)
    clock.t = 10.0
    t.on_utterance(them("Why?"))
    assert of(t.on_tick(11.0), SendTurn)
    assert t.on_tick(61.0) == [ModeChange(PASSIVE, "timeout")]
    clock.t = 62.0
    assert of(t.on_utterance(them("Artem, one more thing")), ActivatedContext) == []
    clock.t = 63.0
    assert t.turn_finished() == [ActivatedContext("name")]


def test_hotkey_ask_skips_the_wait_of_a_pending_activation():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    clock.t = 3.0
    t.on_utterance(them("Artem, about the migration"))
    assert t.on_hotkey_ask() == [ActivatedContext("name")]


def test_a_note_in_passive_mode_activates_and_is_sent_at_once():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    assert t.on_note() == [ModeChange(ACTIVE, "manual"), ActivatedContext("manual")]


def test_a_note_waits_for_the_turn_in_flight_and_carries_the_built_up_text():
    t, clock = make()
    active(t, clock)
    clock.t = 10.0
    t.on_utterance(them("Why is the timeout so short?"))
    assert of(t.on_tick(11.0), SendTurn)
    assert t.on_note() == []
    t.on_utterance(them("Look at this line?"))
    assert t.turn_finished() == [SendTurn("[them] Look at this line?", "manual")]
    assert t.turn_finished() == []


def test_a_note_skips_the_wait_of_a_pending_activation():
    t, clock = make()
    t.on_speech("them", True, 0.0)
    clock.t = 3.0
    t.on_utterance(them("Artem, about the migration"))
    assert t.on_note() == [ActivatedContext("name")]


def test_set_topics_replaces_the_topics():
    t, clock = make()
    t.set_topics(["DB-7"])
    assert t.on_utterance(them("PROJ-142 is done")) == []
    assert of(t.on_utterance(them("DB-7 is done")), Alert) == [Alert(ATTENTION, "DB-7")]


def test_turn_text_uses_the_injected_formatter_and_keeps_order():
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=[]), clock, format_block=lambda us: " | ".join(u.speaker for u in us))
    t.on_toggle_active()
    t.turn_finished()
    t.on_utterance(me("first"))
    t.on_utterance(them("second"))
    assert t.on_hotkey_ask() == [SendTurn("me | them", "hotkey")]


def test_utterances_without_vad_measure_silence_from_arrival():
    t, clock = make()
    active(t, clock)
    clock.t = 10.0
    t.on_utterance(them(LONG))
    assert t.on_tick(11.5) == []
    assert t.on_tick(11.75) == [SendTurn(f"[them] {LONG}", "pause")]


def test_stay_active_starts_active_sends_on_the_normal_rules_and_never_times_out():
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=TOPICS, my_names=NAMES, passive_timeout_s=240), clock, stay_active=True)
    assert t.mode == ACTIVE
    for second in (0.0, 100.0, 500.0, 1000.0):
        assert t.on_tick(second) == []
    t.on_speech("them", True, 1000.0)
    t.on_speech("them", False, 1002.0)
    clock.t = 1002.5
    assert t.on_utterance(heard("Artem, can you explain gRPC", clock)) == [Alert(ASKED, "Artem")]
    assert t.on_tick(1003.0) == [SendTurn("[them] Artem, can you explain gRPC", "question")]
    assert t.turn_finished() == []
    assert t.on_tick(5000.0) == [] and t.mode == ACTIVE
    assert t.on_toggle_active() == [ModeChange(PASSIVE, "toggle")]
    assert t.on_hotkey_ask() == [ModeChange(ACTIVE, "hotkey"), ActivatedContext("hotkey")]


def test_what_to_ask_next_is_its_own_request_in_both_modes():
    t, clock = make()
    assert t.on_hotkey_ask("next") == [ModeChange(ACTIVE, "next"), ActivatedContext("next")]
    assert t.turn_finished() == []
    t.on_utterance(them("We moved the release to Friday"))
    assert t.on_hotkey_ask("next") == [SendTurn("[them] We moved the release to Friday", "next")]


def test_a_question_put_to_someone_else_by_name_is_not_my_question():
    t, clock = make()
    t.on_utterance(them("Artem fixed the build yesterday."))
    clock.t = 3.0
    assert of(t.on_utterance(them("Maria, could you check the logs?")), Alert) == []
    clock.t = 6.0
    t.on_utterance(them("Thanks to Artem we have the dashboard."))
    clock.t = 8.0
    assert of(t.on_utterance(them("Question, sorry. What is the plan for the release, Oleksii?")), Alert) == []
    clock.t = 11.0
    assert of(t.on_utterance(them("Олег, а ты что думаешь, Артем прав?")), Alert) == [Alert(ATTENTION, "Артем")]


def test_a_question_that_calls_me_or_the_group_is_still_mine():
    t, clock = make()
    t.on_utterance(them("Maria told me about the migration."))
    clock.t = 3.0
    assert of(t.on_utterance(them("And how about you, Artem?")), Alert) == [Alert(ASKED, "Artem")]
    clock.t = 70.0
    t.on_utterance(them("Artem and Maria, both of you joined last week."))
    clock.t = 73.0
    assert of(t.on_utterance(heard("Okay. So do you guys have access to Jira?", clock)), Alert) == [
        Alert(ASKED, "Artem")]
    clock.t = 140.0
    assert of(t.on_utterance(heard("Тёма, Маша говорит, что готово?", clock)), Alert) == [Alert(ASKED, "Тёма")]


@pytest.mark.parametrize("text", [
    "Tell me about your experience with Kafka.", "Explain the difference between a process and a thread.",
    "Okay, describe how the retry works.", "Walk me through the deploy.", "Give us an example.",
    "Расскажите про ваш последний проект.", "Ну, объясни, как это работает.", "Розкажіть про себе.",
])
def test_a_request_to_tell_or_explain_counts_as_a_question(text):
    assert is_question(text)


@pytest.mark.parametrize("text", ["I will explain it later.", "We describe it in the doc.", "Он расскажет потом."])
def test_telling_words_in_the_middle_of_a_statement_are_not_a_question(text):
    assert not is_question(text)


def test_fast_answers_go_to_questions_only_and_sooner():
    t, clock = make()
    t.fast = True
    active(t, clock)
    t.on_speech("them", True, 10.0)
    t.on_speech("them", False, 12.0)
    clock.t = 12.2
    assert t.on_utterance(them("Can you explain this")) == []
    assert t.on_tick(12.4) == []
    assert t.on_tick(12.5) == [SendTurn("[them] Can you explain this", "question")]
    t.turn_finished()
    t.on_speech("them", True, 20.0)
    clock.t = 30.0
    t.on_utterance(them(LONG))
    t.on_speech("them", False, 30.0)
    assert t.on_tick(40.0) == [] and t.on_tick(100.0) == []
    t.on_speech("me", True, 101.0)
    clock.t = 105.0
    t.on_utterance(me(LONG))
    t.on_speech("me", False, 105.0)
    assert t.on_tick(120.0) == []
    t.fast = False
    assert of(t.on_tick(121.0), SendTurn)[0].reason == "pause"


def test_in_a_group_call_a_pause_gets_a_turn_only_soon_after_the_owner_spoke_or_was_named():
    people = [1]
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=TOPICS, my_names=NAMES), clock, people=lambda: people[0])
    active(t, clock)
    people[0] = 3
    t.on_speech("them", True, 10.0)
    clock.t = 14.0
    t.on_utterance(them(LONG))
    t.on_speech("them", False, 15.0)
    assert t.on_tick(17.0) == []
    clock.t = 20.0
    assert of(t.on_utterance(me("Let me add one thing here")), SendTurn)[0].reason == "pause"
    t.turn_finished()
    t.on_speech("them", True, 90.0)
    clock.t = 95.0
    t.on_utterance(them(LONG))
    t.on_speech("them", False, 95.0)
    assert t.on_tick(97.0) == [] and t.on_tick(130.0) == []
    clock.t = 131.0
    named = t.on_utterance(them("By the way, Artem did the migration last week, so we are fine there."))
    assert of(named, SendTurn)[0].reason == "pause"


def test_in_a_group_call_a_question_still_goes_to_the_assistant():
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=TOPICS, my_names=NAMES), clock, people=lambda: 3)
    active(t, clock)
    t.on_speech("them", True, 10.0)
    t.on_speech("them", False, 12.0)
    clock.t = 12.5
    t.on_utterance(them("What do we do with the failed invoices?"))
    assert t.on_tick(13.5) == [SendTurn("[them] What do we do with the failed invoices?", "question")]


@pytest.mark.parametrize("group, fast", [(True, False), (False, True)])
def test_talk_that_gets_no_turn_of_its_own_keeps_only_the_recent_part(group, fast):
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=TOPICS, my_names=NAMES, active_context_s=150.0), clock,
                 people=lambda: 3 if group else 1)
    t.fast = fast
    active(t, clock)
    for start in range(100, 400, 20):
        clock.t = float(start + 5)
        t.on_speech("them", True, float(start))
        t.on_speech("them", False, float(start + 5))
        assert of(t.on_utterance(Utterance("them", f"{LONG} {start}", float(start), float(start + 5))), SendTurn) == []
    clock.t = 420.0
    t.on_speech("them", False, 420.0)
    turn = of(t.on_utterance(Utterance("them", "What do we do with the failed invoices?", 418.0, 420.0)), SendTurn)
    assert turn and turn[0].reason == "question"
    assert f"{LONG} 380" in turn[0].text and f"{LONG} 280" in turn[0].text and f"{LONG} 260" not in turn[0].text


def test_in_a_group_call_the_follow_up_after_a_question_to_me_by_name_gets_a_turn():
    clock = FakeClock(0.0)
    t = Triggers(Settings(topics=TOPICS, my_names=NAMES), clock, people=lambda: 3)
    active(t, clock)
    t.on_speech("them", True, 10.0)
    t.on_speech("them", False, 12.0)
    clock.t = 12.5
    asked = t.on_utterance(them("Artem, can you check the logs?"))
    assert Alert(ASKED, "Artem") in asked
    assert of(t.on_tick(13.5), SendTurn)[0].reason == "question"
    t.turn_finished()
    t.on_speech("them", True, 25.0)
    t.on_speech("them", False, 28.0)
    clock.t = 28.0
    follow = t.on_utterance(them(LONG))
    assert of(follow + t.on_tick(30.0), SendTurn)[0].reason == "pause"


def test_a_question_whose_text_came_late_gets_no_answer_of_its_own_but_goes_with_the_next_turn():
    t, clock = make()
    active(t, clock)
    t.on_speech("them", True, 10.0)
    t.on_speech("them", False, 12.0)
    clock.t = 30.0
    late = Utterance("them", "Artem, why did the deploy fail?", 10.0, 12.0)
    assert of(t.on_utterance(late), Alert) == [Alert(ASKED, "Artem")]
    assert t.on_tick(31.0) == []
    clock.t = 40.0
    t.on_speech("them", True, 38.0)
    t.on_speech("them", False, 40.0)
    turn = of(t.on_utterance(heard("And what do we do now?", clock)) + t.on_tick(41.0), SendTurn)
    assert turn[0].reason == "question" and "why did the deploy fail" in turn[0].text
