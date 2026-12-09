import pytest

from contexthelper.config import Settings
from contexthelper.echo import MAX_HOLD_S, EchoFilter, echoes, normalized
from contexthelper.transcript import Utterance

THRESHOLD = 0.6


def me(text, start, end):
    return Utterance("me", text, start, end)


def them(text, start, end):
    return Utterance("them", text, start, end)


def make(**overrides):
    return EchoFilter(Settings(**{"echo_filter": True, **overrides}))


def test_text_is_compared_without_case_punctuation_or_russian_and_ukrainian_spelling():
    assert normalized("Привіт, Олено!") == normalized("привет олено")
    assert normalized("Ёлка — це ДОБРЕ...") == "елка це добре"


@pytest.mark.parametrize("line, heard", [
    ("Привіт.", ["Привет."]),
    ("Добре, тоді до завтра.", ["Добре, тоді до завтра!"]),
    ("Мы проверим отчёт после обеда.", ["Ми перевіримо звіт після обіду."]),
    ("We can ship it on Friday.", ["we can ship it on friday"]),
    ("тому міграцію запустимо після релізу", ["Ок, тому міграцію запустимо після релізу, а не до нього, і потім "
                                              "подивимося на метрики за тиждень."]),
    ("then we roll it back and check the queue", ["If it fails at night, then we roll it back", "and check the queue "
                                                                                                "in the morning."]),
])
def test_a_line_the_other_side_said_is_echo_whole_inside_a_longer_line_or_across_two(line, heard):
    assert echoes(line, heard, THRESHOLD)


@pytest.mark.parametrize("line, heard", [
    ("Скинь мені посилання на документ.", ["Ми ще чекаємо відповіді від клієнта."]),
    ("Can you send me the logs?", ["We deploy on Friday after the review."]),
    ("Добрий день, Олено, чути мене добре?", ["Добрий день."]),
    ("Я додав кешування в сервіс звітів, тому сторінка тепер відкривається вдвічі швидше.",
     ["Кава в офісі знову закінчилась."]),
    ("Так.", ["Я думаю, що так і зробимо завтра."]),
    ("", ["anything"]),
    ("anything", []),
])
def test_different_words_at_the_same_time_are_kept(line, heard):
    assert not echoes(line, heard, THRESHOLD)


def test_a_mine_line_held_first_is_dropped_when_their_line_arrives():
    echo = make()
    assert echo.add(me("Подивимось у четвер.", 10.0, 11.0)) == []
    assert echo.held and echo.drops == 0
    line = them("Подивимось у четвер.", 9.8, 11.2)
    assert echo.add(line) == [line]
    assert echo.held == [] and echo.drops == 1
    assert echo.release(100.0) == []


def test_a_mine_line_that_repeats_a_line_they_already_said_is_dropped_on_arrival():
    echo = make()
    line = them("Демо перенесемо на понеділок.", 20.0, 22.0)
    assert echo.add(line) == [line]
    assert echo.add(me("Демо перенесемо на понеділок.", 20.3, 22.4)) == []
    assert echo.drops == 1 and echo.held == []


def test_a_mine_line_is_committed_after_the_hold_when_nothing_matches():
    echo = make(echo_hold_s=4.0)
    line = me("Can you send me the logs?", 10.0, 12.0)
    assert echo.add(line) == []
    assert echo.release(15.9) == []
    assert echo.release(16.0) == [line] and echo.held == []


def test_talk_over_with_different_words_keeps_both_lines():
    echo = make()
    mine = me("Скинь мені посилання на документ.", 30.0, 32.0)
    theirs = them("Ми ще чекаємо відповіді від клієнта.", 30.5, 32.5)
    echo.add(mine)
    assert echo.add(theirs) == [theirs]
    assert echo.release(40.0) == [mine] and echo.drops == 0


def test_lines_far_apart_in_time_are_not_echo():
    echo = make(echo_window_s=8.0)
    echo.add(them("Okay, see you tomorrow.", 10.0, 11.0))
    line = me("Okay, see you tomorrow.", 30.0, 31.0)
    assert echo.add(line) == []
    assert echo.release(40.0) == [line] and echo.drops == 0


def test_a_mine_line_waits_while_their_overlapping_speech_goes_on():
    echo = make(echo_hold_s=4.0)
    echo.on_speech("them", True, 50.0)
    line = me("тому міграцію запустимо після релізу", 52.0, 55.0)
    echo.add(line)
    assert echo.release(70.0) == []
    echo.on_speech("them", False, 75.0)
    assert echo.release(78.0) == []
    long = them("Ок, тому міграцію запустимо після релізу, а не до нього, і потім подивимося на метрики.", 50.0, 75.0)
    assert echo.add(long) == [long] and echo.drops == 1


def test_their_speech_that_starts_after_the_line_does_not_hold_it():
    echo = make(echo_hold_s=4.0)
    line = me("Can you send me the logs?", 10.0, 12.0)
    echo.add(line)
    echo.on_speech("them", True, 13.0)
    assert echo.release(16.0) == [line]


def test_a_line_is_never_held_longer_than_the_cap():
    echo = make()
    echo.on_speech("them", True, 0.0)
    line = me("Can you send me the logs?", 1.0, 3.0)
    echo.add(line)
    assert echo.release(3.0 + MAX_HOLD_S - 1) == []
    assert echo.release(3.0 + MAX_HOLD_S) == [line]


def test_flush_gives_back_every_held_line():
    echo = make()
    first, second = me("first line here", 1.0, 2.0), me("second line here", 3.0, 4.0)
    echo.add(first)
    echo.add(second)
    assert echo.flush() == [first, second] and echo.held == []


def test_with_the_setting_off_and_for_typed_lines_nothing_is_held_or_dropped():
    echo = EchoFilter(Settings(echo_filter=False))
    theirs = them("Подивимось у четвер.", 1.0, 2.0)
    mine = me("Подивимось у четвер.", 1.0, 2.0)
    assert echo.add(theirs) == [theirs] and echo.add(mine) == [mine] and echo.drops == 0
    typed = Utterance("me (typed)", "Подивимось у четвер.", 1.5, 1.5)
    on = make()
    on.add(them("Подивимось у четвер.", 1.0, 2.0))
    assert on.add(typed) == [typed] and on.drops == 0


def test_old_lines_of_the_other_side_are_forgotten():
    echo = make(echo_window_s=8.0)
    echo.add(them("Okay.", 1.0, 2.0))
    echo.release(2.0 + 8.0 + MAX_HOLD_S + 1)
    assert echo.heard == []
