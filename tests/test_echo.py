import pytest

from contexthelper.config import Settings
from contexthelper.echo import MAX_HOLD_S, EchoFilter, echoes, normalized
from contexthelper.transcript import Utterance

OFFSET = 0.5
THRESHOLD = 0.7
LONG = "Ок, тому міграцію запустимо після релізу, а не до нього, і потім подивимося на метрики за тиждень."


def me(text, start, end):
    return Utterance("me", text, start, end)


def them(text, start, end):
    return Utterance("them", text, start, end)


def make(**overrides):
    return EchoFilter(Settings(**{"echo_filter": True, **overrides}))


def echo(line, *heard):
    return echoes(line, list(heard), OFFSET, THRESHOLD)


def test_text_is_compared_without_case_punctuation_or_russian_and_ukrainian_spelling():
    assert normalized("Привіт, Олено!") == normalized("привет олено")
    assert normalized("Ёлка — це ДОБРЕ...") == "елка це добре"


@pytest.mark.parametrize("line, heard", [
    (me("Привіт.", 10.1, 10.9), [them("Привет.", 10.0, 10.8)]),
    (me("Так.", 10.1, 10.8), [them("Так.", 10.0, 10.7)]),
    (me("Добре, тоді до завтра.", 5.1, 7.0), [them("Добре, тоді до завтра!", 5.0, 7.0)]),
    (me("Мы проверим отчёт после обеда.", 3.0, 5.4), [them("Ми перевіримо звіт після обіду.", 3.1, 5.5)]),
    (me("We can ship it on Friday.", 0.2, 2.6), [them("we can ship it on friday", 0.0, 2.5)]),
    (me("тому міграцію запустимо після релізу", 50.4, 52.4), [them(LONG, 50.0, 56.4)]),
    (me("then we roll it back and check the queue", 2.2, 6.6),
     [them("If it fails at night, then we roll it back", 0.0, 4.4),
      them("and check the queue in the morning.", 4.4, 7.4)]),
])
def test_a_line_said_at_the_same_time_with_the_same_words_is_echo(line, heard):
    assert echo(line, *heard)


@pytest.mark.parametrize("line, heard", [
    (me("So the deployment fails on staging?", 12.6, 14.6), [them("The deployment fails on staging.", 10.0, 12.4)]),
    (me("So the deployment fails on staging?", 12.2, 14.2), [them("The deployment fails on staging.", 10.0, 12.4)]),
    (me("Because QA is late?", 4.3, 5.6), [them("We moved the release to Friday because QA is late.", 0.0, 4.0)]),
    (me("Так.", 11.0, 11.5), [them("Так.", 10.0, 10.7)]),
    (me("Yes.", 2.1, 2.6), [them("Yes.", 1.0, 1.7)]),
    (me("Ні.", 20.0, 20.7), [them("Добре, ні, давай без цього, ні.", 18.0, 21.0)]),
    (me("Ми деплоїмо в п'ятницю, і я сьогодні напишу нотатки до релізу.", 0.0, 5.0),
     [them("Ми деплоїмо в п'ятницю.", 0.0, 2.0)]),
    (me("Скинь мені посилання на документ.", 30.0, 32.0), [them("Ми ще чекаємо відповіді від клієнта.", 30.5, 32.5)]),
    (me("Добрий день, Олено, чути мене добре?", 1.0, 3.5), [them("Добрий день.", 1.0, 2.0)]),
    (me("міграцію запустимо після релізу", 54.0, 55.6), [them(LONG, 50.0, 56.4)]),
    (me("Okay, see you tomorrow.", 30.0, 31.0), [them("Okay, see you tomorrow.", 10.0, 11.0)]),
    (me("", 1.0, 2.0), [them("anything", 1.0, 2.0)]),
    (me("anything", 1.0, 2.0), []),
])
def test_read_backs_replies_talk_over_and_own_words_are_kept(line, heard):
    assert not echo(line, *heard)


def test_a_mine_line_held_first_is_dropped_when_their_line_arrives():
    filter_ = make()
    assert filter_.add(me("Подивимось у четвер.", 10.0, 11.0)) == []
    assert filter_.held and filter_.drops == 0
    line = them("Подивимось у четвер.", 9.8, 11.2)
    assert filter_.add(line) == [line]
    assert filter_.held == [] and filter_.drops == 1
    assert filter_.release(100.0) == []


def test_a_mine_line_that_repeats_a_line_they_already_said_is_dropped_on_arrival():
    filter_ = make()
    line = them("Демо перенесемо на понеділок.", 20.0, 22.0)
    assert filter_.add(line) == [line]
    assert filter_.add(me("Демо перенесемо на понеділок.", 20.3, 22.4)) == []
    assert filter_.drops == 1 and filter_.held == []


def test_a_mine_line_is_committed_after_the_hold_when_nothing_matches():
    filter_ = make(echo_hold_s=4.0)
    line = me("Can you send me the logs?", 10.0, 12.0)
    assert filter_.add(line) == []
    assert filter_.release(15.9) == []
    assert filter_.release(16.0) == [line] and filter_.held == []


def test_a_read_back_and_a_short_confirmation_after_their_line_are_committed():
    filter_ = make(echo_hold_s=4.0)
    question = them("The deployment fails on staging.", 10.0, 12.4)
    assert filter_.add(question) == [question]
    read_back = me("So the deployment fails on staging?", 12.6, 14.6)
    assert filter_.add(read_back) == []
    yes = them("Yes.", 15.0, 15.7)
    assert filter_.add(yes) == [yes]
    confirmation = me("Yes.", 16.1, 16.6)
    assert filter_.add(confirmation) == []
    assert filter_.release(30.0) == [read_back, confirmation] and filter_.drops == 0


def test_talk_over_with_different_words_keeps_both_lines():
    filter_ = make()
    mine = me("Скинь мені посилання на документ.", 30.0, 32.0)
    theirs = them("Ми ще чекаємо відповіді від клієнта.", 30.5, 32.5)
    filter_.add(mine)
    assert filter_.add(theirs) == [theirs]
    assert filter_.release(40.0) == [mine] and filter_.drops == 0


def test_a_mine_line_waits_while_their_overlapping_speech_goes_on():
    filter_ = make(echo_hold_s=4.0)
    filter_.on_speech("them", True, 50.0)
    line = me("тому міграцію запустимо після релізу", 50.4, 52.4)
    filter_.add(line)
    assert filter_.release(60.0) == []
    filter_.on_speech("them", False, 56.4)
    assert filter_.release(60.0) == []
    long = them(LONG, 50.0, 56.4)
    assert filter_.add(long) == [long] and filter_.drops == 1


def test_their_speech_that_starts_after_the_line_does_not_hold_it():
    filter_ = make(echo_hold_s=4.0)
    line = me("Can you send me the logs?", 10.0, 12.0)
    filter_.add(line)
    filter_.on_speech("them", True, 13.0)
    assert filter_.release(16.0) == [line]


def test_a_line_is_never_held_longer_than_the_cap():
    filter_ = make()
    filter_.on_speech("them", True, 0.0)
    line = me("Can you send me the logs?", 1.0, 3.0)
    filter_.add(line)
    assert filter_.release(3.0 + MAX_HOLD_S - 1) == []
    assert filter_.release(3.0 + MAX_HOLD_S) == [line]


def test_flush_gives_back_every_held_line_and_later_lines_pass_at_once():
    filter_ = make()
    first, second = me("first line here", 1.0, 2.0), me("second line here", 3.0, 4.0)
    filter_.add(first)
    filter_.add(second)
    assert filter_.flush() == [first, second] and filter_.held == []
    late = me("a late line", 5.0, 6.0)
    assert filter_.add(late) == [late] and filter_.held == []


def test_with_the_setting_off_and_for_typed_lines_nothing_is_held_or_dropped():
    filter_ = EchoFilter(Settings(echo_filter=False))
    theirs = them("Подивимось у четвер.", 1.0, 2.0)
    mine = me("Подивимось у четвер.", 1.0, 2.0)
    assert filter_.add(theirs) == [theirs] and filter_.add(mine) == [mine] and filter_.drops == 0
    typed = Utterance("me (typed)", "Подивимось у четвер.", 1.5, 1.5)
    on = make()
    on.add(them("Подивимось у четвер.", 1.0, 2.0))
    assert on.add(typed) == [typed] and on.drops == 0


def test_old_lines_of_the_other_side_are_forgotten():
    filter_ = make(echo_window_s=8.0)
    filter_.add(them("Okay.", 1.0, 2.0))
    filter_.release(2.0 + 8.0 + MAX_HOLD_S + 1)
    assert filter_.heard == []
