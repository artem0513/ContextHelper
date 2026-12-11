import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import ctypes
import json
import subprocess
import sys
import threading
import time
import types
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QSize, QStandardPaths, Qt
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog, QFileDialog, QPushButton, QWidget

from contexthelper import app as app_module
from contexthelper.audio import write_wav
from contexthelper.audio_source import FileAudioSource, SystemAudioSource
from contexthelper.engine.base import SessionInfo
from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.transcript import Utterance
from contexthelper.triggers import ASKED, ATTENTION, Alert
from contexthelper.ui import history as history_module
from contexthelper.ui import window as window_module
from contexthelper.ui.dialogs import NotesDialog
from contexthelper.ui.history import VoicesDialog
from contexthelper.ui.hotkeys import WM_HOTKEY, GlobalHotkeys
from contexthelper.ui.icon import CANVAS, app_icon, icon_image
from contexthelper.ui.live import (IDLE_LISTENING, NORMAL, NOTHING, THINKING, LiveView, limit_text, usage_chip,
                                   usage_text)
from contexthelper.ui.start import (COUNT_ROLE, ENGINE_ROLE, FAST, FULL, GENERAL, MAX_SAVED_AGENDAS, NO_SESSION,
                                    PATH_ROLE, PREPARE_TEXT, TIME_ROLE, StartView, friendly_time, group_sessions)
from contexthelper.ui.summary import SummaryView
from contexthelper.ui.window import GLOBAL_ONLY_ON_WINDOWS, MainWindow, transcript_name
from contexthelper.version import VERSION
from contexthelper.voices import People
from fakes import SUMMARY, FakeEngine, NullSource, ScriptedRecognizer, session_info, settings, silence

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 5, 23, 0)
BILLING, TOOLS, ARCHIVE = Path("D:/Work/billing"), Path("D:/Tools/ContextHelper"), Path("D:/Archive/crm")
SESSIONS = [SessionInfo("fake", "c2", ARCHIVE, "Старый отчёт", datetime(2026, 10, 1, 10, 0)),
            SessionInfo("fake", "a2", BILLING, "Ревью PR #318", datetime(2026, 12, 3, 9, 0)),
            SessionInfo("fake", "b1", TOOLS, "Setup screen", datetime(2026, 12, 4, 18, 40)),
            SessionInfo("fake", "a1", BILLING, "PROJ-142 retry policy", datetime(2026, 12, 5, 22, 33)),
            SessionInfo("fake", "c1", ARCHIVE, "Export contacts", datetime(2026, 11, 2, 10, 0))]
HINT = {"id": 1, "say": "We retry twice because the gateway times out.", "why": "decision log, PROJ-142",
        "source": "log", "raw": "", "reason": "question"}
USAGE = {"turns": 3, "input_tokens": 1234, "output_tokens": 312, "cache_read_tokens": 45210,
         "cache_write_tokens": 2105, "cost_usd": 0.42, "limit_kind": "seven_day", "limit_utilization": 0.34,
         "limit_resets_at": "2026-12-05T23:00:00", "limit_status": "allowed"}


def pump(predicate=lambda: False, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return predicate()


def config(tmp_path, **overrides):
    values = {"hotkeys": {}, "sound": False}
    values.update(overrides)
    return settings(tmp_path, **values)


def make_meeting(tmp_path, bus=None, engine=None, general=False, **overrides):
    return Meeting(config(tmp_path, **overrides), bus or EventBus(), engine or FakeEngine(), ScriptedRecognizer(),
                   NullSource(), None if general else session_info(tmp_path / "work"), "Sprint review", "review", "en")


def event(meeting, kind, **data):
    return Event(meeting.id, kind, data)


def make_window(tmp_path, bus=None, engine=None, recognizer="scripted", problem=None, open_settings=None,
                **overrides):
    recognizer = ScriptedRecognizer() if recognizer == "scripted" else recognizer
    window = MainWindow(config(tmp_path, **overrides), bus or EventBus(), engine or FakeEngine(), recognizer, problem,
                        open_settings=open_settings)
    window.make_source = lambda wav: NullSource()
    assert pump(lambda: not window.start_view.loading)
    return window


def picker(tmp_path, sessions):
    view = StartView(config(tmp_path), FakeEngine(), now=lambda: NOW)
    view.sessions_loaded(sessions, None)
    return view


def end(window):
    if window.meeting is not None:
        window.meeting.discard()


def test_hint_is_the_hero_with_why_and_source(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.hero.line.text == "Not listening. Notes and screenshots still work." and live.hero.footer.isHidden()
    assert live.handle(event(meeting, "hint", **HINT))
    assert live.hero.line.text == HINT["say"] and live.hero.line.tone == "text" and live.line() == HINT["say"]
    assert live.hero.why.full_text == "decision log, PROJ-142" and not live.hero.footer.isHidden()
    assert live.hero.source.text() == "From the decision log" and not live.hero.source_box.isHidden()
    live.handle(event(meeting, "hint", **{**HINT, "source": "code"}))
    assert live.hero.source.text() == "From the code"
    live.handle(event(meeting, "hint", **{**HINT, "source": "general", "reason": "hard"}))
    assert live.hero.source.text() == "General knowledge" and not live.hero.reason.isHidden()
    live.handle(event(meeting, "turn_started", chars=100, reason="question"))
    live.handle(event(meeting, "hint", **{**HINT, "id": 5, "say": "", "why": "for Maria", "source": "none"}))
    assert not live.busy and live.hero.stripe.isHidden() and live.hint_id == 1
    assert live.hero.line.text == HINT["say"] and live.hero.why.full_text == HINT["why"]
    assert live.hero.source.text() == "General knowledge"
    for reason in ("hotkey", "next", "manual", "hard"):
        live.handle(event(meeting, "hint", **{**HINT, "id": 6, "say": "", "why": "small talk", "source": "none",
                                              "reason": reason}))
        assert live.hero.line.text == NOTHING and live.hero.source_box.isHidden()
        assert live.hero.why.full_text == "small talk" and live.hint_id == 6


def test_a_line_that_is_not_for_me_shows_nothing_and_keeps_the_screen_as_it_was(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.handle(event(meeting, "hint", **{**HINT, "say": "", "why": "Felipe asked Maria"}))
    assert live.hero.line.text == "Not listening. Notes and screenshots still work." and live.hint_id is None
    assert live.hero.why.full_text == "" and live.hero.footer.isHidden()
    live.alert(ASKED, "Artem")
    live.acknowledge()
    live.handle(event(meeting, "hint", **{**HINT, "id": 2, "say": ""}))
    assert live.state == ASKED
    live.handle(event(meeting, "hint", **{**HINT, "id": 3}))
    assert live.state == NORMAL and live.hero.line.text == HINT["say"]


def test_streaming_shows_thinking_and_the_line_as_it_comes(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.handle(event(meeting, "turn_started", chars=500, reason="question"))
    assert live.busy and live.hero.status.full_text == THINKING and not live.hero.stripe.isHidden()
    live.handle(event(meeting, "hint_delta", text="Let me check.\nSAY: We retry tw", reason="question"))
    live.handle(event(meeting, "hint_delta", text="ice", reason="question"))
    assert live.hero.line.text == "We retry twice" and live.hero.line.tone == "muted"
    live.handle(event(meeting, "hint", **HINT))
    assert not live.busy and live.hero.stripe.isHidden() and live.hero.status.full_text == ""
    live.handle(event(meeting, "turn_started", chars=900, reason="prepare"))
    assert live.hero.status.full_text == "Preparing the brief…"
    live.handle(event(meeting, "brief", path="brief.md", text="## Brief", glossary={}))
    assert not live.busy and live.brief_action.isEnabled()
    live.handle(event(meeting, "turn_started", chars=100, reason="pause"))
    live.handle(event(meeting, "error", message="audio (me): device lost"))
    assert live.busy and not live.notice.isHidden() and live.notice.text.text() == "Audio (me): device lost"
    live.handle(event(meeting, "error", message="agent: claude exited (code 1)"))
    assert not live.busy and live.notice.text.text() == "The assistant had a problem: claude exited (code 1)"
    assert live.notice.button.text() == "Ask again" and live.hero.line.text == HINT["say"]
    calls = []
    meeting.ask_now = lambda: calls.append("ask")
    live.notice.button.click()
    assert calls == ["ask"] and live.notice.isHidden()


def test_attention_turns_the_card_amber_and_asked_pulses_it_red(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.state == NORMAL and live.hero.property("state") == NORMAL
    live.handle(event(meeting, "alert", level=ATTENTION, topic="PROJ-142"))
    assert live.hero.property("state") == ATTENTION and live.hero.topic.text() == "PROJ-142"
    assert live.hero.topic.property("chip") == "amber" and live.asked.isHidden() and not live.flash_timer.isActive()
    live.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    assert live.hero.property("state") == ASKED and live.flash_timer.isActive() and live.hero.property("pulse")
    assert not live.asked.isHidden() and live.asked.text.text() == "You are being asked — PROJ-142"
    while live.flash_timer.isActive():
        live.flash()
    assert not live.hero.property("pulse") and live.hero.property("state") == ASKED
    live.handle(event(meeting, "alert", level=ATTENTION, topic="other"))
    assert live.state == ASKED and live.topic == "PROJ-142"


def test_passive_mode_resets_the_alert(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.handle(event(meeting, "mode", mode="active", reason="name"))
    live.handle(event(meeting, "alert", level=ASKED, topic="Artem"))
    live.handle(event(meeting, "mode", mode="passive", reason="timeout"))
    assert live.state == NORMAL and not live.flash_timer.isActive() and live.asked.isHidden()
    assert live.hero.property("state") == NORMAL


@pytest.mark.parametrize("acknowledge_first", [False, True])
def test_alert_resets_after_a_hint_is_shown_and_acknowledged(tmp_path, acknowledge_first):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    if acknowledge_first:
        live.acknowledge()
        assert live.state == ASKED and live.asked.isHidden()
        live.handle(event(meeting, "hint", **HINT))
    else:
        live.handle(event(meeting, "hint", **HINT))
        assert live.state == ASKED and live.line() == HINT["say"]
        live.hero.clicked.emit()
    assert live.state == NORMAL and live.hero.property("state") == NORMAL


def test_mode_pill_shows_and_switches_the_mode(tmp_path):
    meeting = make_meeting(tmp_path)
    calls = []
    meeting.toggle_active = lambda: calls.append("toggle")
    live = LiveView(meeting)
    assert live.mode_pill.text() == "Passive" and not live.mode_pill.isChecked()
    live.handle(event(meeting, "mode", mode="active", reason="hotkey"))
    assert live.mode_pill.text() == "Active" and live.mode_pill.isChecked()
    live.mode_pill.click()
    assert calls == ["toggle"]
    live.handle(event(meeting, "mode", mode="passive", reason="hotkey"))
    assert live.mode_pill.text() == "Passive"


def test_usage_texts():
    now = datetime(2026, 12, 5, 21, 0)
    assert usage_text(USAGE, now) == ("3 turns · in 1.2k / out 312 · cache 45k read / 2.1k written · "
                                      "7-day limit 34%, resets 23:00")
    assert usage_text({**USAGE, "limit_resets_at": "2026-12-06T03:00:00"}, now).endswith("resets Sun 03:00")
    assert usage_text({**USAGE, "limit_kind": "five_hour", "limit_utilization": None, "limit_status": "rejected",
                       "limit_resets_at": None}, now).endswith("5-hour limit: rejected")
    assert usage_text({"turns": 1, "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000,
                       "cache_write_tokens": 50, "limit_kind": None}) == "1 turn · in 100 / out 10 · cache 1.0k read / 50 written"
    assert usage_text({"turns": 2, "input_tokens": 2_500_000}).startswith("2 turns · in 2.5M / out 0")
    assert usage_chip(USAGE) == "3 turns · 7-day limit 34%" and usage_chip({"turns": 1}) == "1 turn"
    assert limit_text({**USAGE, "limit_kind": "new_kind"}) == "new kind limit 34%" and limit_text({}) == ""


def test_usage_event_updates_the_chip(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.usage_label.text() == "No answers yet"
    live.handle(event(meeting, "usage", **USAGE))
    assert live.usage_label.text() == "3 turns · 7-day limit 34%"
    assert usage_text(USAGE) in live.usage_label.toolTip() and "$0.42" in live.usage_label.toolTip()


def test_events_for_another_meeting_are_ignored(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    for kind, data in (("hint", HINT), ("alert", {"level": ASKED, "topic": "x"}), ("mode", {"mode": "active"}),
                       ("usage", USAGE), ("utterance", {"index": 0, "speaker": "them", "text": "hi", "start": 0,
                                                        "end": 1}),
                       ("turn_started", {"chars": 1, "reason": "pause"}), ("error", {"message": "agent: x"}),
                       ("translation", {"index": 0, "speaker": "them", "source": "hi", "text": "привет"})):
        assert not live.handle(Event("another-meeting", kind, dict(data)))
    assert live.say == "" and live.state == NORMAL and live.mode_pill.text() == "Passive"
    assert live.usage_label.text() == "No answers yet" and live.transcript.lines == []
    assert not live.busy and live.notice.isHidden()


def test_utterances_go_to_the_transcript_as_plain_text(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.transcript.pages.currentWidget() is live.transcript.empty and not live.transcript.copy.isEnabled()
    live.handle(event(meeting, "utterance", index=0, speaker="them", text="Why <b>retry</b> twice?", start=3.0, end=5.0))
    live.handle(event(meeting, "utterance", index=1, speaker="me", text="Let me check.", start=6.0, end=7.0))
    live.handle(event(meeting, "utterance", index=2, speaker="me (typed)", text="which line?", start=8.0, end=8.0))
    lines = live.transcript.lines
    assert [(line.who.text(), line.text.text()) for line in lines] == [
        ("Them", "Why <b>retry</b> twice?"), ("Me", "Let me check."), ("Me (typed)", "which line?")]
    assert lines[0].text.textFormat() == Qt.TextFormat.PlainText and lines[0].who.property("tone") == "accent"
    assert lines[2].text.font().italic() and lines[1].who.property("tone") == "muted"
    assert live.transcript.count.text() == "3 lines" and live.transcript.copy.isEnabled()
    assert live.transcript.pages.currentWidget() is live.transcript.scroll


def test_a_line_that_comes_late_is_shown_at_its_time_with_its_translation_and_the_view_stays_at_the_bottom(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.resize(800, 500)
    live.show()
    live.translate.click()
    assert meeting.translation_enabled
    for number in range(30):
        live.handle(event(meeting, "utterance", index=number, speaker="them", text=f"Earlier line number {number}",
                          start=float(number), end=number + 0.8, translating=False))
    bar = live.transcript.scroll.verticalScrollBar()
    assert pump(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    live.handle(event(meeting, "utterance", index=30, speaker="them", text="Why do we retry twice here?", start=40.0,
                      end=42.0, translating=True))
    live.handle(event(meeting, "utterance", index=31, speaker="me", text="When do we freeze the branch?", start=37.0,
                      end=39.0, translating=False))
    live.handle(event(meeting, "utterance", index=32, speaker="me (typed)", text="same second", start=40.0, end=40.0,
                      translating=False))
    *_, held, them, typed = live.transcript.lines
    assert (held.index, them.index, typed.index) == (31, 30, 32)
    assert them.pending and them.block.isVisibleTo(live) and not held.block.isVisibleTo(live)
    live.handle(event(meeting, "translation", index=30, speaker="them", source="Why do we retry twice here?",
                      text="Почему мы повторяем дважды?", language="ru"))
    assert live.transcript.lines[-2] is them and them.block.text.text() == "Почему мы повторяем дважды?"
    assert live.transcript.plain_text().splitlines()[-3:] == [
        f"{held.time.text()} Me When do we freeze the branch?", f"{them.time.text()} Them Why do we retry twice here?",
        f"{typed.time.text()} Me (typed) same second"]
    assert [live.transcript.list.itemAt(number).widget() for number in range(3)] == live.transcript.lines[:3]
    assert live.transcript.list.itemAt(len(live.transcript.lines) - 1).widget() is typed
    assert pump(lambda: bar.value() == bar.maximum())
    bar.setValue(0)
    assert not live.transcript.stick
    live.handle(event(meeting, "utterance", index=33, speaker="me", text="Another late line", start=38.0, end=39.0,
                      translating=False))
    pump()
    assert bar.value() == 0 and [line.index for line in live.transcript.lines[-4:]] == [31, 33, 30, 32]
    live.close()
    meeting.discard()


def test_collapsed_transcript_shows_the_last_three_lines(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    live.resize(800, 700)
    live.show()
    for number in range(6):
        live.handle(event(meeting, "utterance", index=number, speaker="them", text=f"line {number}", start=number,
                          end=number + 1))
    assert all(line.isVisible() for line in live.transcript.lines)
    live.transcript.toggle.click()
    assert live.transcript.collapsed and not live.spacer.isHidden()
    assert [line.isVisible() for line in live.transcript.lines] == [False] * 3 + [True] * 3
    live.transcript.toggle.click()
    assert all(line.isVisible() for line in live.transcript.lines) and live.spacer.isHidden()
    live.close()


def test_buttons_drive_the_meeting_and_show_their_hotkeys(tmp_path):
    meeting = make_meeting(tmp_path, roles={"fake": {"hard": "big-model"}})
    calls = []
    meeting.ask_now = lambda: calls.append("ask")
    meeting.ask_hard = lambda: calls.append("hard")
    live = LiveView(meeting, {"ask_now": "Ctrl+Alt+Space", "toggle_active": "Ctrl+Alt+A"})
    live.ask.click()
    live.hard.click()
    assert calls == ["ask", "hard"]
    assert live.ask.key.text() == "Ctrl+Alt+Space" and "Ctrl+Alt+Space" in live.ask.toolTip()
    assert "big-model" in live.hard.toolTip() and "Ctrl+Alt+A" in live.mode_pill.toolTip()
    live.not_me.click()
    assert live.hero.status.full_text == "No alert to mark as not for me"
    meeting.last_alert = (Alert(ASKED, "PROJ-142"), 12.0)
    live.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    live.not_me.click()
    assert live.state == NORMAL
    record = json.loads((meeting.folder / "false_alarms.jsonl").read_text(encoding="utf-8"))
    assert record["topic"] == "PROJ-142"


def test_bus_events_from_a_worker_thread_reach_the_live_view_in_the_gui_thread(tmp_path):
    bus = EventBus()
    window = make_window(tmp_path, bus)
    meeting = make_meeting(tmp_path, bus)
    live = window.show_live(meeting)
    threads = []
    handle = live.handle

    def recording(item):
        threads.append(threading.current_thread())
        return handle(item)

    live.handle = recording
    worker = threading.Thread(target=lambda: bus.publish(event(meeting, "hint", **HINT)))
    worker.start()
    worker.join()
    assert live.say == ""
    assert pump(lambda: live.say == HINT["say"])
    assert threads and all(thread is threading.main_thread() for thread in threads)


def test_asked_alert_beeps_notifies_and_shows_the_banner_until_acknowledged(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(window_module, "beep", lambda: calls.append("beep"))
    window = make_window(tmp_path, sound=True)
    monkeypatch.setattr(window, "notify", lambda text: calls.append(text))
    meeting = make_meeting(tmp_path, window.bus)
    live = window.show_live(meeting)
    window.on_event(event(meeting, "alert", level=ATTENTION, topic="PROJ-142"))
    assert calls == [] and live.asked.isHidden() and live.state == ATTENTION
    window.on_event(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    assert calls == ["beep", "Sprint review: you are being asked about PROJ-142"]
    assert not live.asked.isHidden() and live.asked.text.text() == "You are being asked — PROJ-142"
    assert window.mini.state == ASKED
    window.on_event(event(meeting, "hint", **HINT))
    assert live.state == ASKED and window.mini.line.text == HINT["say"]
    window.stack.setCurrentWidget(window.start_view)
    window.answer_alert()
    assert live.asked.isHidden() and live.state == NORMAL and window.stack.currentWidget() is live
    assert window.mini.state == NORMAL


def test_beep_uses_the_system_sound_where_there_is_no_winsound(monkeypatch):
    calls = []
    monkeypatch.setattr(window_module, "winsound", None)
    monkeypatch.setattr(window_module, "QApplication", types.SimpleNamespace(beep=lambda: calls.append("beep")))
    window_module.beep()
    assert calls == ["beep"]


def test_asked_alert_without_sound_still_notifies(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(window_module, "beep", lambda: calls.append("beep"))
    window = make_window(tmp_path)
    monkeypatch.setattr(window, "notify", lambda text: calls.append(text))
    meeting = make_meeting(tmp_path, window.bus)
    live = window.show_live(meeting)
    window.on_event(event(meeting, "alert", level=ASKED, topic=""))
    assert calls == ["Sprint review: you are being asked"] and live.asked.text.text() == "You are being asked"
    window.on_event(event(meeting, "mode", mode="passive", reason="timeout"))
    assert live.asked.isHidden()


def test_flow_start_live_summary_and_back(tmp_path):
    me, them = tmp_path / "me.wav", tmp_path / "them.wav"
    write_wav(me, silence(0.3))
    write_wav(them, silence(0.3))
    bus = EventBus()
    engine = FakeEngine()
    window = make_window(tmp_path, bus, engine, language="en")
    view = window.start_view
    del window.make_source
    assert window.stack.currentWidget() is view and view.tree.topLevelItemCount() == 1
    assert view.selected_session().id == "work-session" and view.meeting_name() == "Meeting 1"
    assert view.primary.text() == PREPARE_TEXT and not view.secondary.isHidden()
    assert view.answers.value() == FULL
    view.audio.setCurrentIndex(view.audio.findData("files"))
    view.me_file.setText(str(me))
    view.them_file.setText(str(them))
    view.primary.click()
    live = window.live
    assert window.stack.currentWidget() is live and live.meeting.name == "Meeting 1"
    meeting = live.meeting
    assert (meeting.role, meeting.language, meeting.listener.language) == ("review", "en", "en")
    assert isinstance(meeting.source, FileAudioSource) and meeting.listening and not meeting.is_general
    assert live.state_label.text() == "Listening" and live.dot.tone == "danger"
    assert pump(lambda: live.prepared and live.brief is not None)
    assert "OrderService.cancelOrder retries twice." in live.brief["text"] and live.brief_action.isEnabled()
    assert live.brief["path"] == str(meeting.folder / "brief.md")
    QGuiApplication.clipboard().setText("")
    meeting.transcript.append(Utterance("them", "Should we keep the retry?", 0.0, 2.0))
    live.confirm_finish = lambda: True
    live.finish_button.click()
    assert live.finishing and not live.ask.isEnabled() and live.state_label.text() == "Finishing…"
    summary = window.summary_view
    assert window.stack.currentWidget() is summary and not summary.waiting.isHidden() and not summary.copy.isEnabled()
    assert summary.subtitle.text().startswith(f"Meeting 1 · {meeting.transcript.started_at:%d %b %Y}")
    assert pump(lambda: summary.text, timeout=30)
    assert summary.waiting.isHidden() and summary.copy.isEnabled()
    assert QGuiApplication.clipboard().text() == SUMMARY
    assert window.summary_view.text == SUMMARY and str(meeting.folder / "summary.md") in window.summary_view.path
    assert (meeting.folder / "summary.md").read_text(encoding="utf-8") == SUMMARY + "\n"
    assert window.summary_view.banner.text.text() == "The summary is on the clipboard."
    QGuiApplication.clipboard().setText("")
    window.summary_view.copy.click()
    assert QGuiApplication.clipboard().text() == SUMMARY
    assert summary.agenda.isHidden()
    window.summary_view.new.click()
    assert window.stack.currentWidget() is view and window.live is None
    assert view.meeting_name() == "Meeting 2"
    view.secondary.click()
    assert window.live is not None and window.live.meeting is not meeting and not window.live.preparing
    window.live.meeting.discard()


def test_saved_choices_are_restored(tmp_path):
    window = make_window(tmp_path)
    view = window.start_view
    view.answers.set_value(FAST)
    view.kind.set_value(GENERAL)
    view.primary.click()
    assert window.meeting.fast and window.live.fast.isChecked()
    assert window.settings.ui_state == {"kind": "general", "fast": True, "audio": "system",
                                        "session": "work-session", "agendas": {}}
    saved = json.loads(window.settings.path.read_text(encoding="utf-8"))["ui_state"]
    assert saved["kind"] == "general"
    end(window)
    again = make_window(tmp_path, ui_state=saved)
    assert again.start_view.kind.value() == GENERAL and again.start_view.answers.value() == FAST
    assert again.start_view.audio.currentData() == "system"


def test_general_meeting_needs_no_session_and_skips_the_brief(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    view.tree.clearSelection()
    view.kind.buttons[GENERAL].click()
    assert view.pages.currentIndex() == 1 and view.secondary.isHidden() and view.primary.text() == "Start"
    assert view.meeting_name() == "Meeting 1"
    view.primary.click()
    live = window.live
    assert live.meeting.is_general and live.meeting.session_info is None and live.meeting.name == "Meeting 1"
    assert live.meeting.role == "normal" and not live.meeting.fast
    assert not live.preparing and not live.brief_action.isVisible() and live.meeting.listening
    assert live.mode_pill.text() == "Active"
    window.summary_meeting = None
    end(window)
    assert not any(call[0] == "fork" for call in engine.calls)


def test_start_reports_missing_wav_files_and_missing_session(tmp_path):
    window = make_window(tmp_path)
    del window.make_source
    view = window.start_view
    assert view.me_row.isHidden() and view.them_row.isHidden()
    view.audio.setCurrentIndex(view.audio.findData("files"))
    assert not view.me_row.isHidden() and not view.them_row.isHidden()
    view.primary.click()
    assert window.live is None and view.message.text.text() == "Pick at least one WAV file (me or them)."
    assert not view.message.isHidden()
    view.me_file.setText(str(tmp_path / "missing.wav"))
    view.primary.click()
    assert window.live is None and view.message.text.text().startswith("WAV file not found")
    view.tree.clearSelection()
    view.primary.click()
    assert view.message.text.text() == NO_SESSION


def test_a_meeting_that_cannot_be_created_is_reported(tmp_path, monkeypatch):
    window = make_window(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("cannot create a meeting folder in X:\\meetings")
    monkeypatch.setattr(window_module, "Meeting", broken)
    window.start_view.secondary.click()
    assert window.live is None and window.stack.currentWidget() is window.start_view
    assert window.start_view.message.text.text() == "cannot create a meeting folder in X:\\meetings"


def test_copy_and_save_transcript_give_the_original_language(tmp_path, monkeypatch):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    meeting = window.meeting
    meeting.name = "Sprint: review"
    meeting.transcript.append(Utterance("them", "Why retry twice?", 1.0, 2.0))
    meeting.translations[0] = "Почему дважды?"
    QGuiApplication.clipboard().setText("")
    window.live.transcript.copy.setEnabled(True)
    window.live.transcript.copy.click()
    assert QGuiApplication.clipboard().text() == meeting.transcript_text()
    assert "Why retry twice?" in meeting.transcript_text() and "Почему" not in QGuiApplication.clipboard().text()
    QGuiApplication.clipboard().setText("")
    window.show()
    window.activateWindow()
    assert pump(lambda: QApplication.activeWindow() is window)
    QTest.keyClick(window, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert QGuiApplication.clipboard().text() == meeting.transcript_text()
    target = tmp_path / "out" / "saved.md"
    target.parent.mkdir()
    asked = []

    def save_dialog(parent, title, start, filters):
        asked.append(start)
        return str(target), filters.split(";;")[0]

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)
    window.save_transcript()
    assert Path(asked[0]).name == "Sprint_ review-transcript.md" == transcript_name("Sprint: review")
    assert target.read_text(encoding="utf-8") == meeting.transcript_text() + "\n"
    assert window.settings.ui_state["save_dir"] == str(target.parent)
    window.save_transcript()
    assert Path(asked[1]).parent == target.parent
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    window.save_transcript()
    window.hide()
    end(window)


def test_start_over_asks_first_then_discards_and_starts_a_new_meeting(tmp_path, monkeypatch):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    window.begin(False)
    first = window.meeting
    marker = first.folder / "marker.txt"
    marker.write_text("old", encoding="utf-8")
    answers = [QDialog.DialogCode.Rejected, QDialog.DialogCode.Accepted]
    shown = []

    def fake_exec(dialog):
        shown.append((dialog.heading.text(), dialog.text.text(), dialog.confirm.text(),
                      dialog.confirm.property("variant")))
        return answers.pop(0)

    monkeypatch.setattr(window_module.ConfirmDialog, "exec", fake_exec)
    window.live.start_over_action.trigger()
    assert window.meeting is first and marker.exists() and not first.finished
    assert shown[0] == ("Start over?", "This deletes the current transcript and starts a new assistant fork. The same "
                                       "settings are used.", "Start over", "danger")
    window.live.start_over_action.trigger()
    assert pump(lambda: window.meeting is not first, timeout=10)
    second = window.meeting
    assert not marker.exists() and first.finished and first.discarded
    assert (second.name, second.role, second.session_info.id) == (first.name, first.role, first.session_info.id)
    assert second.listening and window.live.preparing
    assert pump(lambda: window.live.prepared)
    end(window)


def test_translation_blocks_follow_the_toggle(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    live = window.live
    meeting = live.meeting
    assert not live.translate.isChecked() and not meeting.translation_enabled
    live.translate.click()
    assert meeting.translation_enabled and window.settings.ui_state["translate"] is True
    window.on_event(event(meeting, "utterance", index=0, speaker="them", text="Why do we retry twice here?",
                          start=1.0, end=2.0))
    window.on_event(event(meeting, "utterance", index=1, speaker="me", text="Because of the gateway.", start=3.0,
                          end=4.0))
    window.on_event(event(meeting, "utterance", index=2, speaker="them", text="Понятно, спасибо", start=5.0, end=6.0))
    them, me, russian = live.transcript.lines
    assert them.pending and them.block.isVisibleTo(live) and them.block.text.text() == "Translating…"
    assert not me.pending and not me.block.isVisibleTo(live) and not russian.block.isVisibleTo(live)
    window.on_event(event(meeting, "translation", index=0, speaker="them", source="Why do we retry twice here?",
                          text="Почему мы повторяем дважды?"))
    assert not them.pending and them.block.text.text() == "Почему мы повторяем дважды?"
    assert them.block.pill.text() == "RU" and them.block.text.textFormat() == Qt.TextFormat.PlainText
    window.on_event(event(meeting, "hint", **HINT))
    assert live.hero.translation.isVisibleTo(live) and live.hero.translation.pending
    window.on_event(event(meeting, "hint_translation", id=7, source="old", text="старое"))
    assert live.hero.translation.pending
    window.on_event(event(meeting, "hint_translation", id=1, source=HINT["say"], text="Мы повторяем дважды."))
    assert not live.hero.translation.pending and live.hero.translation.text.text() == "Мы повторяем дважды."
    assert live.hero.line.text == HINT["say"]
    live.translate.click()
    assert not meeting.translation_enabled and not them.block.isVisibleTo(live)
    assert not live.hero.translation.isVisibleTo(live)
    live.translate.click()
    assert them.block.isVisibleTo(live) and live.hero.translation.text.text() == "Мы повторяем дважды."
    window.on_event(event(meeting, "utterance", index=3, speaker="them", text="And what about the timeout?",
                          start=7.0, end=8.0))
    assert live.transcript.lines[3].pending
    window.on_event(event(meeting, "error", message="translation: limit reached"))
    assert not live.transcript.lines[3].pending and not live.transcript.lines[3].block.isVisibleTo(live)
    assert live.notice.text.text() == "Translation failed: limit reached"
    assert "Почему" not in meeting.transcript_text()
    end(window)


def test_mini_prompter_follows_the_line_and_remembers_its_place(tmp_path):
    window = make_window(tmp_path)
    window.toggle_mini()
    assert not window.mini.isVisible() and window.start_view.message.text.text() == "No meeting is running"
    window.start_view.secondary.click()
    live = window.live
    meeting = live.meeting
    live.mini.click()
    mini = window.mini
    assert mini.isVisible() and live.mini.isChecked()
    assert mini.windowFlags() & Qt.WindowType.WindowStaysOnTopHint and mini.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert mini.size() == QSize(440, 130) and mini.line.text == IDLE_LISTENING and mini.dot.tone == "danger"
    window.on_event(event(meeting, "hint", **HINT))
    assert mini.line.text == HINT["say"] and mini.source.text() == "From the decision log" and mini.line.tone == "text"
    window.on_event(event(meeting, "alert", level=ASKED, topic="Artem"))
    assert mini.state == ASKED
    mini.moved.emit(QPoint(120, 80))
    assert window.settings.ui_state["mini"] == [120, 80]
    opened = []
    mini.open_main.connect(lambda: opened.append(True))
    QTest.mouseClick(mini, Qt.MouseButton.LeftButton, pos=QPoint(200, 90))
    assert opened and live.state == ASKED and live.acknowledged
    assert pump(lambda: QApplication.activeWindow() is window)
    QTest.keyClick(mini, Qt.Key.Key_Escape)
    assert mini.isVisible()
    mini.activateWindow()
    assert pump(lambda: QApplication.activeWindow() is mini)
    QTest.keyClick(mini, Qt.Key.Key_Escape)
    assert not mini.isVisible() and not live.mini.isChecked()
    window.toggle_mini()
    assert mini.isVisible() and mini.pos() == QPoint(120, 80)
    window.toggle_mini()
    assert not mini.isVisible()
    end(window)


def test_brief_dialog_opens_no_links(tmp_path, monkeypatch):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    shown = []
    monkeypatch.setattr(window_module.BriefDialog, "exec", lambda dialog: shown.append(dialog) or 0)
    window.show_brief()
    assert shown == []
    window.live.brief = {"text": "## Brief\n- [link](https://example.com)", "path": "brief.md"}
    window.live.brief_action.setEnabled(True)
    window.live.brief_action.trigger()
    assert len(shown) == 1 and not shown[0].browser.openExternalLinks() and not shown[0].browser.openLinks()
    assert "link" in shown[0].browser.toPlainText() and shown[0].path.text() == "brief.md"
    end(window)


def test_friendly_time():
    now = datetime(2026, 12, 5, 23, 0)
    assert friendly_time(datetime(2026, 12, 5, 22, 33), now) == "today 22:33"
    assert friendly_time(datetime(2026, 12, 5, 0, 5), now) == "today 00:05"
    assert friendly_time(datetime(2026, 12, 4, 18, 40), now) == "yesterday 18:40"
    assert friendly_time(datetime(2026, 12, 4, 23, 50), datetime(2026, 12, 5, 0, 10)) == "yesterday 23:50"
    assert friendly_time(datetime(2026, 12, 3, 9, 0), now) == "Thu 3 Dec"
    assert friendly_time(datetime(2026, 11, 29, 9, 0), now) == "Sun 29 Nov"
    assert friendly_time(datetime(2026, 11, 28, 9, 0), now) == "28 Nov 2026"
    assert friendly_time(datetime(2025, 12, 31, 9, 0), now) == "31 Dec 2025"


def test_sessions_are_grouped_by_project_newest_first():
    groups = group_sessions(SESSIONS)
    assert [folder for folder, _ in groups] == [BILLING, TOOLS, ARCHIVE]
    assert [[session.id for session in sessions] for _, sessions in groups] == [["a1", "a2"], ["b1"], ["c1", "c2"]]
    assert [len(sessions) for _, sessions in group_sessions(SESSIONS + [
        SessionInfo("fake", "a3", Path(str(BILLING).upper()), "Same folder", datetime(2026, 12, 1))])] == [3, 1, 2]


def test_session_picker_shows_projects_with_their_sessions(tmp_path):
    view = picker(tmp_path, SESSIONS)
    tree = view.tree
    projects = [tree.topLevelItem(number) for number in range(tree.topLevelItemCount())]
    assert [project.text(0) for project in projects] == ["billing", "ContextHelper", "crm"]
    assert [project.data(0, COUNT_ROLE) for project in projects] == ["2 sessions", "1 session", "2 sessions"]
    assert projects[0].data(0, PATH_ROLE) == str(BILLING) and projects[0].toolTip(0) == str(BILLING)
    assert [project.isExpanded() for project in projects] == [True, True, False]
    rows = [[project.child(n).text(0) for n in range(project.childCount())] for project in projects]
    assert rows == [["PROJ-142 retry policy", "Ревью PR #318"], ["Setup screen"], ["Export contacts", "Старый отчёт"]]
    first = projects[0].child(0)
    assert first.data(0, TIME_ROLE) == "today 22:33" and projects[1].child(0).data(0, TIME_ROLE) == "yesterday 18:40"
    assert projects[2].child(1).data(0, TIME_ROLE) == "1 Oct 2026"
    assert first.toolTip(0) == "PROJ-142 retry policy\na1\n2026-12-05 22:33" and first.data(0, ENGINE_ROLE) is None
    assert view.selected_session().id == "a1" and first.isSelected()
    assert view.meeting_name() == "Meeting 1"
    assert view.count.text() == "5 sessions in 3 projects"
    view.sessions_loaded(SESSIONS + [SessionInfo("other", "x1", TOOLS, "Other engine", datetime(2026, 12, 5, 8))], None)
    assert tree.topLevelItem(1).child(0).data(0, ENGINE_ROLE) == "other"
    assert view.selected_session().id == "a1"
    view.sessions_loaded([], None)
    assert tree.topLevelItemCount() == 0 and view.count.text() == "No sessions found"
    assert view.selected_session() is None and view.meeting_name() == "Meeting 1"
    view.sessions_loaded(None, RuntimeError("cli missing"))
    assert view.message.text.text() == "Could not list your sessions: cli missing"


def test_the_remembered_session_is_selected(tmp_path):
    view = StartView(config(tmp_path), FakeEngine(), now=lambda: NOW)
    view.restore({"kind": "work", "fast": True, "audio": "files", "session": "b1"})
    view.sessions_loaded(SESSIONS, None)
    assert view.selected_session().id == "b1" and view.answers.value() == FAST
    assert view.audio.currentData() == "files" and not view.me_row.isHidden()
    view.restore({"kind": "bogus", "fast": 3, "mode": "review", "audio": None, "session": 5})
    assert view.kind.value() == "work" and view.answers.value() == FAST
    view.restore({"fast": False})
    assert view.answers.value() == FULL


def test_session_filter_expands_matching_projects_and_selects_a_match(tmp_path):
    view = picker(tmp_path, SESSIONS)
    billing, tools, archive = (view.tree.topLevelItem(number) for number in range(3))
    view.filter.setText("archive")
    assert billing.isHidden() and tools.isHidden() and not archive.isHidden() and archive.isExpanded()
    assert not archive.child(0).isHidden() and not archive.child(1).isHidden()
    assert view.selected_session().id == "c1"
    view.filter.setText("c2")
    assert archive.child(0).isHidden() and not archive.child(1).isHidden() and view.selected_session().id == "c2"
    view.filter.setText("ОТЧЁТ")
    assert view.selected_session().id == "c2"
    view.filter.setText("retry proj-142")
    assert not billing.isHidden() and billing.child(1).isHidden() and view.selected_session().id == "a1"
    view.filter.setText("nothing like this")
    assert all(project.isHidden() for project in (billing, tools, archive)) and view.selected_session() is None
    view.filter.setText("")
    assert not any(project.isHidden() for project in (billing, tools, archive))
    assert billing.isExpanded() and tools.isExpanded() and view.selected_session().id == "a1"
    view.filter.setText("c1")
    view.filter.setText("")
    assert view.selected_session().id == "c1" and archive.isExpanded()


def test_project_rows_are_not_sessions_and_a_double_click_picks_a_session(tmp_path):
    view = picker(tmp_path, SESSIONS)
    view.resize(800, 760)
    view.show()
    view.activateWindow()
    assert pump(lambda: view.isActiveWindow())
    tree = view.tree
    billing, tools = tree.topLevelItem(0), tree.topLevelItem(1)
    assert not billing.flags() & Qt.ItemFlag.ItemIsSelectable
    tree.setCurrentItem(tools)
    assert view.selected_session().id == "a1"
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(billing).center())
    assert view.selected_session().id == "a1" and not billing.isExpanded()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(billing).center())
    assert billing.isExpanded()
    point = tree.visualItemRect(tools.child(0)).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert view.selected_session().id == "b1" and not view.agenda_edit.hasFocus()
    QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert view.selected_session().id == "b1" and view.agenda_edit.hasFocus()
    view.close()


def test_there_is_no_language_choice_and_recognition_is_automatic(tmp_path):
    window = make_window(tmp_path)
    words = ("language", "english", "auto", "ru/ua", "en only")
    texts = [button.text().lower() for button in window.start_view.findChildren(QAbstractButton)]
    assert texts and not [text for text in texts if any(word in text for word in words)]
    window.start_view.secondary.click()
    live = window.live
    assert (live.meeting.language, live.meeting.listener.language) == ("auto", "auto")
    texts = [button.text().lower() for button in live.findChildren(QAbstractButton)]
    assert texts and not [text for text in texts if any(word in text for word in words)]
    end(window)


def test_missing_recognizer_shows_a_banner_and_the_meeting_does_not_listen(tmp_path):
    window = make_window(tmp_path, recognizer=None, problem="OPENAI_API_KEY is not set (environment)")
    banner = window.start_view.key_banner
    assert not banner.isHidden() and "OPENAI_API_KEY is not set" in banner.text.text()
    assert banner.button.text() == "Open settings" and window.start_view.primary.isEnabled()
    window.start_view.secondary.click()
    live = window.live
    assert not live.meeting.listening and live.state_label.text() == "Not listening"
    assert live.notice.text.text() == "Not listening: OPENAI_API_KEY is not set (environment)."
    assert live.notice.button.text() == "Open settings"
    window.set_recognizer(ScriptedRecognizer(), None)
    assert banner.isHidden() and live.notice.button.text() == "Start over"
    end(window)


@pytest.mark.skipif(sys.platform != "win32", reason="global hotkeys are Win32")
def test_window_hotkeys_drive_the_current_meeting_and_report_problems(tmp_path):
    window = make_window(tmp_path, hotkeys={"ask_now": "ctrl+alt+shift+f23", "launch": "ctrl+alt+l",
                                            "toggle_active": "ctrl+bogus"})
    try:
        native = QKeySequence("Ctrl+Alt+Shift+F23").toString(QKeySequence.SequenceFormat.NativeText)
        assert window.keys_text.startswith(f"Hotkeys: {native} answer")
        assert "unknown hotkey action 'launch'" in window.keys_text and "unknown key 'bogus'" in window.keys_text
        assert "Some hotkeys are not set" in window.start_view.message.text.text()
        window.on_hotkey("ask_now")
        assert window.start_view.message.text.text() == "No meeting is running"
        meeting = make_meeting(tmp_path, window.bus)
        calls = []
        meeting.ask_now = lambda: calls.append("ask")
        live = window.show_live(meeting)
        assert live.keys_label.full_text == window.keys_text and live.ask.key.text() == native
        number = next(iter(window.hotkeys.actions))
        ctypes.windll.user32.PostThreadMessageW(ctypes.windll.kernel32.GetCurrentThreadId(), WM_HOTKEY, number, 0)
        assert pump(lambda: calls == ["ask"], timeout=2)
    finally:
        window.hotkeys.unregister_all()
        APP.removeNativeEventFilter(window.hotkeys)


def test_window_shortcuts_work_where_global_hotkeys_do_not(tmp_path, monkeypatch):
    monkeypatch.setattr(GlobalHotkeys, "available", property(lambda self: False))
    monkeypatch.setattr(GlobalHotkeys, "register", lambda self, text, action: pytest.fail("global hotkey registered"))
    window = make_window(tmp_path, hotkeys={"ask_now": "ctrl+alt+q", "toggle_active": "ctrl+bogus"})
    native = QKeySequence("Ctrl+Alt+Q").toString(QKeySequence.SequenceFormat.NativeText)
    assert window.keys_text.startswith(f"Shortcuts in this window: {native} answer · not set: ")
    assert "unknown key 'bogus'" in window.keys_text and window.keys_text.endswith(GLOBAL_ONLY_ON_WINDOWS)
    assert [shortcut.key() for shortcut in window.shortcuts] == [QKeySequence("Ctrl+Alt+Q")]
    meeting = make_meeting(tmp_path, window.bus)
    calls = []
    meeting.ask_now = lambda: calls.append("ask")
    window.show_live(meeting)
    window.show()
    window.activateWindow()
    assert pump(lambda: QApplication.activeWindow() is window)
    QTest.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
    assert pump(lambda: calls == ["ask"], timeout=2)
    window.hide()


def test_window_title_size_and_version(tmp_path):
    window = make_window(tmp_path)
    assert window.windowTitle() == f"ContextHelper {VERSION}"
    assert window.size() == QSize(820, 720) and window.stack.minimumWidth() == 640
    assert window.minimumSizeHint().width() >= 640 and window.minimumSizeHint().height() >= 560


def test_system_audio_uses_the_devices_from_the_settings(tmp_path):
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer())
    source = window.make_source(None)
    assert isinstance(source, SystemAudioSource) and (source.mic, source.them) == (None, None)
    window = MainWindow(config(tmp_path, mic_device="Headset", them_device="BlackHole 16ch"), EventBus(),
                        FakeEngine(), ScriptedRecognizer())
    source = window.make_source(None)
    assert (source.mic, source.them) == ("Headset", "BlackHole 16ch")


def test_app_icon_is_a_speech_bubble_with_the_line_to_say_and_a_spark():
    image = icon_image(CANVAS)
    assert image.pixelColor(20, 20).alpha() == 0 and image.pixelColor(1000, 1000).alpha() == 0
    assert image.pixelColor(120, 512).name() != "#ffffff" and image.pixelColor(120, 512).alpha() == 255
    assert image.pixelColor(230, 650).name() == "#ffffff"
    assert image.pixelColor(400, 420).name() == "#f59e0b"
    assert image.pixelColor(792, 244).name() == "#fbbf24"
    sizes = app_icon().availableSizes()
    assert QSize(16, 16) in sizes and QSize(256, 256) in sizes


def test_the_committed_icon_png_matches_the_drawing():
    committed = QImage(str(ROOT / "packaging" / "icon.png")).convertToFormat(QImage.Format.Format_ARGB32)
    drawn = icon_image(CANVAS).convertToFormat(QImage.Format.Format_ARGB32)
    assert committed.size() == drawn.size() == QSize(CANVAS, CANVAS)
    for x in range(0, CANVAS, 32):
        for y in range(0, CANVAS, 32):
            a, b = committed.pixelColor(x, y), drawn.pixelColor(x, y)
            assert max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()),
                       abs(a.alpha() - b.alpha())) <= 2, (x, y)


def test_ui_package_never_names_the_claude_engine():
    for path in (ROOT / "contexthelper" / "ui").glob("*.py"):
        assert "claude" not in path.read_text(encoding="utf-8").lower(), path


def test_main_builds_the_window_from_settings_and_reports_a_missing_key(tmp_path, monkeypatch):
    built = {}

    class FakeWindow:
        def __init__(self, settings, bus, engine, recognizer, problem, open_settings=None, updater=None, engines=None):
            built.update(engine=engine, recognizer=recognizer, problem=problem, open_settings=open_settings,
                         engines=engines)

        def show(self):
            built["shown"] = True

    class FakeApp:
        @staticmethod
        def instance():
            return FakeApp()

        def setApplicationName(self, name):
            built["name"] = name

        def exec(self):
            return 0

    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)
    monkeypatch.setattr(app_module, "QApplication", FakeApp)
    monkeypatch.setattr(app_module, "run_setup", lambda settings, parent=None: built.update(setup=True))
    monkeypatch.setattr("contexthelper.stt.openai_api.get_secret", lambda name: None)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"roles": {"claude": {"hard": "big-model"}}}), encoding="utf-8")
    assert app_module.main(["--settings", str(path)]) == 0
    assert built["setup"] and callable(built["open_settings"])
    assert built["engine"].name == "claude" and built["engine"].models["hard"] == "big-model"
    assert built["recognizer"] is None and "OPENAI_API_KEY is not set" in built["problem"]
    assert built["shown"] and built["name"] == "ContextHelper"


def test_python_m_contexthelper_starts():
    done = subprocess.run([sys.executable, "-m", "contexthelper", "--help"], cwd=ROOT, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "--engine" in done.stdout and "--settings" in done.stdout


def fake_audio_backend(monkeypatch):
    module = types.SimpleNamespace(all_microphones=lambda: ["mic", "BlackHole 2ch"], all_speakers=lambda: ["speakers"])
    monkeypatch.setitem(sys.modules, "soundcard", module)
    monkeypatch.setattr(app_module, "ENGINES", {"claude": lambda models: FakeEngine()})
    monkeypatch.setattr(app_module, "trusted_certificates", lambda: 120)


def test_self_test_checks_the_model_the_audio_backend_and_the_window(tmp_path, monkeypatch, capsys):
    fake_audio_backend(monkeypatch)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"hotkeys": {"ask_now": "", "toggle_active": ""}}), encoding="utf-8")
    assert app_module.main(["--self-test", "--settings", str(path)]) == 0
    out = capsys.readouterr().out
    assert "120 CA certificates; audio: 2 inputs, 1 outputs; window: ContextHelper " + VERSION in out
    assert out.endswith(f"self-test ok {VERSION}\n")


def test_self_test_fails_with_the_error(tmp_path, monkeypatch, capsys):
    fake_audio_backend(monkeypatch)
    path = tmp_path / "settings.json"
    path.write_text('{"pause_s": "slow"}', encoding="utf-8")
    assert app_module.main(["--self-test", "--settings", str(path)]) == 1
    captured = capsys.readouterr()
    assert "self-test ok" not in captured.out
    assert captured.err.startswith("self-test failed: ValueError: ") and "pause_s: expected a number" in captured.err


def test_self_test_fails_without_trusted_certificates(tmp_path, monkeypatch, capsys):
    fake_audio_backend(monkeypatch)
    monkeypatch.setattr(app_module, "trusted_certificates", lambda: 0)
    assert app_module.main(["--self-test", "--settings", str(tmp_path / "settings.json")]) == 1
    assert "no trusted CA certificates" in capsys.readouterr().err


def test_trusted_certificates_are_counted():
    assert app_module.trusted_certificates() >= 0


def test_a_failed_translation_removes_the_translating_block(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    live = window.live
    meeting = live.meeting
    live.translate.click()
    window.on_event(event(meeting, "utterance", index=0, speaker="them", text="Why do we retry twice here?",
                          start=1.0, end=2.0))
    line = live.transcript.lines[0]
    assert line.pending and line.block.isVisibleTo(live)
    window.on_event(event(meeting, "translation", index=0, speaker="them", source="Why do we retry twice here?",
                          text="", failed=True))
    assert not line.pending and not line.block.isVisibleTo(live)
    window.on_event(event(meeting, "hint", **HINT))
    assert live.hero.translation.pending
    window.on_event(event(meeting, "hint_translation", id=1, source=HINT["say"], text="", failed=True))
    assert not live.hero.translation.pending and not live.hero.translation.isVisibleTo(live)
    assert live.hero.line.text == HINT["say"]


@pytest.mark.parametrize("broken", ["source", "translation", "prepare"])
def test_a_start_over_that_cannot_start_the_new_meeting_goes_back_to_the_start_screen(tmp_path, monkeypatch, broken):
    window = make_window(tmp_path)
    window.begin(False)
    first = window.meeting
    created = []
    create = window.create_meeting

    def tracking(choices):
        created.append(create(choices))
        return created[-1]

    def fail(*args):
        raise LookupError("no audio device 7")
    window.create_meeting = tracking
    if broken == "source":
        window.make_source = fail
    elif broken == "translation":
        monkeypatch.setattr(Meeting, "set_translation", fail)
    else:
        monkeypatch.setattr(LiveView, "prepare", fail)
    monkeypatch.setattr(window_module.ConfirmDialog, "exec", lambda dialog: QDialog.DialogCode.Accepted)
    window.live.start_over_action.trigger()
    assert pump(lambda: window.live is None and not window.restarting, timeout=10)
    assert first.discarded and window.stack.currentWidget() is window.start_view
    assert window.start_view.message.text.text() == "no audio device 7" and not window.start_view.message.isHidden()
    assert len(created) == (0 if broken == "source" else 1)
    assert pump(lambda: all(meeting.discarded for meeting in created) and not any((tmp_path / "meetings").iterdir()))
    assert not any(meeting.listening for meeting in created)
    monkeypatch.undo()
    window.make_source = lambda wav: NullSource()
    window.start_view.secondary.click()
    assert window.live is not None and window.meeting.listening and window.live.ask.isEnabled()
    end(window)


def test_a_live_view_ignores_actions_while_a_start_over_runs(tmp_path):
    meeting = make_meeting(tmp_path)
    calls = []
    for name in ("ask_now", "ask_hard", "toggle_active", "not_for_me", "prepare"):
        setattr(meeting, name, lambda n=name: calls.append(n) or True)
    live = LiveView(meeting)
    live.set_controls(False)
    for action in ("ask_now", "ask_hard", "toggle_active", "not_for_me"):
        live.run(action)
    for message in ("agent: boom", "prepare: boom"):
        live.show_error(message)
        live.notice_action()
    assert calls == [] and not live.ask.isEnabled()
    live.set_controls(True)
    live.run("ask_now")
    live.run("not_for_me")
    assert calls == ["ask_now", "not_for_me"]


def test_the_window_shows_translating_only_for_what_the_meeting_queued(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    live, meeting = window.live, window.meeting
    live.translate.click()
    window.on_event(event(meeting, "utterance", index=0, speaker="them", text="Why do we retry twice here?",
                          start=1.0, end=2.0, translating=False))
    window.on_event(event(meeting, "utterance", index=1, speaker="them", text="And what about the timeout?",
                          start=3.0, end=4.0, translating=True))
    first, second = live.transcript.lines
    assert not first.pending and not first.block.isVisibleTo(live)
    assert second.pending and second.block.isVisibleTo(live)
    window.on_event(event(meeting, "hint", **HINT, translating=False))
    assert not live.say_pending and not live.hero.translation.isVisibleTo(live)
    window.on_event(event(meeting, "hint", **{**HINT, "id": 2}, translating=True))
    assert live.say_pending and live.hero.translation.isVisibleTo(live)
    live.translate.click()
    window.on_event(event(meeting, "utterance", index=2, speaker="them", text="Can we ship it on Friday?",
                          start=5.0, end=6.0, translating=True))
    assert not live.transcript.lines[2].pending
    end(window)


@pytest.mark.parametrize("saved", [5, ["D:/x"], {"dir": "D:/x"}])
def test_a_remembered_save_folder_that_is_not_text_falls_back_to_documents(tmp_path, monkeypatch, saved):
    window = make_window(tmp_path, ui_state={"save_dir": saved})
    window.start_view.secondary.click()
    asked = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda parent, title, start, filters: asked.append(start) or ("", ""))
    window.save_transcript()
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
    assert asked == [str(Path(documents) / transcript_name(window.meeting.name))]
    end(window)


@pytest.mark.parametrize("relaunch_fails", [False, True])
def test_a_start_over_that_cannot_delete_the_old_folder_says_so_on_the_screen_that_follows(tmp_path, monkeypatch,
                                                                                         relaunch_fails):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    first = window.meeting
    window.settings.meetings_dir = tmp_path / "elsewhere"
    if relaunch_fails:
        def fail(wav):
            raise LookupError("no audio device 7")
        window.make_source = fail
    monkeypatch.setattr(window_module.ConfirmDialog, "exec", lambda dialog: QDialog.DialogCode.Accepted)
    window.live.start_over_action.trigger()
    assert pump(lambda: window.meeting is not first and not window.restarting, timeout=10)
    assert first.discarded and first.folder.is_dir()
    problem = f"Could not delete the old meeting folder {first.folder}"
    if relaunch_fails:
        assert window.live is None and window.stack.currentWidget() is window.start_view
        assert window.start_view.message.text.text() == f"{problem}. no audio device 7"
        assert not window.start_view.message.isHidden()
    else:
        live = window.live
        assert window.stack.currentWidget() is live and live.meeting.listening
        assert live.notice.text.text() == problem and live.notice.isVisibleTo(live)
        end(window)


QUESTIONS = ["When do we freeze the release branch?", "Who owns the database migration?",
             "Is the file limit checked on the server too?", "Budget for load tests", "Next steps"]


def agenda_state(current=3, checking=False, asked=True, statuses=("answered", "partial", "current", "skipped", "open")):
    items = []
    for number, (text, status) in enumerate(zip(QUESTIONS, statuses), 1):
        questions = {2: ["Who owns it?", "Who rolls it back?"], 5: ["Who does what?", "By when?"]}.get(number, [text])
        left = {2: ["Who rolls it back?"], 3: [f"{text} (spoken)", "Which limit?"]}.get(number, questions)
        items.append({"id": number, "text": text, "ask": f"{text} (spoken)" if number == 3 else text,
                      "questions": questions, "left": [] if status in ("answered", "skipped") else left,
                      "status": status, "answer": {1: "Friday 18:00", 2: "Maria owns it"}.get(number, ""),
                      "asked": number == 3 and asked})
    return {"items": items, "current": current, "checking": checking}


def agenda_meeting(tmp_path, bus=None, **overrides):
    return Meeting(config(tmp_path, **overrides), bus or EventBus(), FakeEngine(), ScriptedRecognizer(), NullSource(),
                   None, "Release sync", "review", "en", agenda=QUESTIONS)


def test_the_agenda_panel_shows_the_current_question_progress_and_the_checklist(tmp_path):
    meeting = agenda_meeting(tmp_path)
    live = LiveView(meeting)
    panel = live.agenda
    assert not panel.isHidden() and panel.progress.text() == "0 of 5 done"
    assert panel.line.text == QUESTIONS[0] and panel.caption.text() == "ASK" and panel.then.isHidden()
    assert panel.state.text() == "Bring it up when it fits" and len(panel.rows) == 4
    live.handle(event(meeting, "agenda", **agenda_state()))
    assert panel.progress.text() == "2 of 5 done" and panel.strip.statuses == ["answered", "partial", "current",
                                                                               "skipped", "open"]
    assert panel.line.text == f"{QUESTIONS[2]} (spoken)" and panel.question.full_text == f"3. {QUESTIONS[2]}"
    assert not panel.then.isHidden() and panel.then.full_text == "Then: Which limit?"
    assert panel.state.text() == "Waiting for their answer"
    answered, partial, skipped, waiting = panel.rows
    assert [row.item_id for row in panel.rows] == [1, 2, 4, 5]
    assert answered.answer.full_text == "Friday 18:00" and not answered.answer.isHidden()
    assert answered.text.property("tone") == "muted" and not answered.reopen.isHidden() and answered.chevron.isHidden()
    assert partial.answer.full_text == "Maria owns it" and not partial.chevron.isHidden() and not partial.expanded
    assert partial.details.isHidden() and skipped.icon.status == "skipped" and not skipped.reopen.isHidden()
    assert skipped.chevron.isHidden() and waiting.reopen.isHidden() and waiting.answer.isHidden()
    assert not waiting.chevron.isHidden() and waiting.details.isHidden()
    live.handle(event(meeting, "agenda", **agenda_state(checking=True)))
    assert panel.state.text() == "Checking what was covered…"
    live.handle(event(meeting, "agenda", **agenda_state(current=2)))
    assert panel.caption.text() == "FOLLOW-UP" and panel.line.text == "Who rolls it back?" and panel.then.isHidden()
    assert panel.question.full_text == "2. So far: Maria owns it" and panel.icon.status == "partial"
    assert panel.state.text() == "Partly covered"
    live.handle(event(meeting, "agenda", **agenda_state(current=None)))
    assert panel.line.isHidden() and panel.details.isHidden() and not panel.empty.isHidden()
    assert panel.empty.text() == "Your whole agenda is covered." and len(panel.rows) == 5
    assert live.ask_line() == ""


def test_an_agenda_row_opens_to_show_what_was_said_and_the_questions_still_to_ask(tmp_path):
    meeting = agenda_meeting(tmp_path)
    live = LiveView(meeting)
    live.resize(820, 900)
    live.show()
    live.handle(event(meeting, "agenda", **agenda_state()))
    panel = live.agenda
    closed = panel.rows[1].height()
    panel.rows[1].chevron.click()
    partial = panel.rows[1]
    assert partial.expanded and not partial.details.isHidden() and partial.height() > closed
    assert [line.full_text for line in partial.lines] == ["So far: Maria owns it", "• Who rolls it back?"]
    assert partial.lines[1].property("tone") == "amber"
    panel.rows[3].chevron.click()
    assert [line.full_text for line in panel.rows[3].lines] == ["• Who does what?", "• By when?"]
    live.handle(event(meeting, "agenda", **agenda_state(checking=True)))
    assert panel.rows[1].expanded and panel.rows[3].expanded
    panel.rows[1].chevron.click()
    assert not panel.rows[1].expanded and panel.rows[1].details.isHidden()
    live.close()


def test_the_agenda_buttons_rows_and_collapse_drive_the_meeting(tmp_path):
    meeting = agenda_meeting(tmp_path)
    calls = []
    meeting.agenda_skip = lambda: calls.append(("skip",))
    meeting.agenda_answered = lambda item_id: calls.append(("answered", item_id))
    meeting.agenda_reopen = lambda item_id: calls.append(("reopen", item_id))
    meeting.agenda_select = lambda item_id: calls.append(("select", item_id))
    live = LiveView(meeting)
    live.resize(820, 900)
    live.show()
    live.handle(event(meeting, "agenda", **agenda_state(asked=False)))
    panel = live.agenda
    assert not hasattr(panel, "asked_button")
    panel.answered_button.click()
    panel.skip_button.click()
    panel.rows[0].reopen.click()
    QTest.mouseClick(panel.rows[3], Qt.MouseButton.LeftButton, pos=QPoint(40, 10))
    assert calls == [("answered", 3), ("skip",), ("reopen", 1), ("select", 5)]
    panel.rows[3].chevron.click()
    assert len(calls) == 4
    assert pump(lambda: panel.scroll.isVisible())
    panel.toggle.click()
    assert panel.collapsed and panel.scroll.isHidden() and panel.divider.isHidden() and not panel.line.isHidden()
    panel.toggle.click()
    assert not panel.scroll.isHidden()
    live.set_controls(False)
    live.agenda_action(meeting.agenda_skip)
    QTest.mouseClick(panel.rows[3], Qt.MouseButton.LeftButton, pos=QPoint(40, 10))
    panel.rows[0].reopen.click()
    assert len(calls) == 4 and not panel.skip_button.isEnabled()
    live.close()


def test_the_summary_shows_the_agenda_with_open_questions_under_partial_and_missed_items(tmp_path):
    summary = SummaryView()
    assert summary.agenda.isHidden()
    state = agenda_state(current=None, statuses=("answered", "partial", "missed", "skipped", "missed"))
    summary.set_agenda(state["items"])
    agenda = summary.agenda
    assert not agenda.isHidden() and agenda.progress.text() == "1 of 5 covered"
    assert agenda.strip.statuses == ["answered", "partial", "missed", "skipped", "missed"]
    rows = agenda.list.rows
    assert [row.item_id for row in rows] == [1, 2, 3, 4, 5] and all(row.reopen.isHidden() for row in rows)
    assert [row.expanded for row in rows] == [False, True, True, False, True]
    assert [line.full_text for line in rows[2].lines] == [f"• {QUESTIONS[2]} (spoken)", "• Which limit?"]
    assert rows[2].icon.status == "missed" and rows[2].icon.toolTip() == "Not discussed"
    clicks = []
    rows[0].clicked.connect(clicks.append)
    QTest.mouseClick(rows[0], Qt.MouseButton.LeftButton, pos=QPoint(40, 10))
    assert clicks == []
    summary.set_waiting()
    assert summary.agenda.isHidden()


def test_a_meeting_without_agenda_has_no_panel(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.agenda.isHidden() and live.ask_line() == ""


def test_the_agenda_turn_shows_progress_and_the_mini_shows_the_ask_line(tmp_path):
    bus = EventBus()
    window = make_window(tmp_path, bus)
    meeting = agenda_meeting(tmp_path, bus)
    live = window.show_live(meeting)
    live.handle(event(meeting, "turn_started", chars=100, reason="agenda"))
    assert live.busy and live.hero.status.full_text == "Preparing your questions…"
    window.on_event(event(meeting, "agenda", **agenda_state(asked=False)))
    assert not live.busy
    window.toggle_mini()
    assert window.mini.say.text() == "ASK" and window.mini.line.text == f"{QUESTIONS[2]} (spoken)"
    assert window.mini.line.tone == "text"
    window.on_event(event(meeting, "hint", **HINT))
    assert window.mini.say.text() == "SAY" and window.mini.line.text == HINT["say"]
    window.on_event(event(meeting, "hint", **{**HINT, "id": 2, "say": ""}))
    assert window.mini.say.text() == "SAY" and window.mini.line.text == HINT["say"]
    window.on_event(event(meeting, "hint", **{**HINT, "id": 3, "say": "", "reason": "hotkey"}))
    assert window.mini.say.text() == "ASK"
    window.mini.close()
    meeting.discard()


def test_the_echo_hint_is_a_dismissible_banner(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    assert live.echo_banner.isHidden()
    live.handle(event(meeting, "echo", drops=3))
    assert not live.echo_banner.isHidden()
    assert live.echo_banner.text.text() == ("Your microphone hears the call. Duplicates are removed; headphones give "
                                            "cleaner results.")
    live.echo_banner.close_button.click()
    assert live.echo_banner.isHidden()


def test_the_translation_language_can_be_switched_and_is_remembered(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    live, meeting = window.live, window.meeting
    assert live.language.text() == "RU" and meeting.translation_target == "ru"
    assert "into Russian" in live.translate.toolTip()
    assert [action.text() for action in live.languages.actions()] == ["Russian", "Українська"]
    live.translate.click()
    window.on_event(event(meeting, "utterance", index=0, speaker="them", text="Why do we retry twice here?",
                          start=1.0, end=2.0, translating=True))
    line = live.transcript.lines[0]
    assert line.pending and line.block.pill.text() == "RU"
    live.languages.actions()[1].trigger()
    assert meeting.translation_target == "uk" and live.language.text() == "UA"
    assert window.settings.ui_state["translate_to"] == "uk" and "into Ukrainian" in live.translate.toolTip()
    assert not line.pending and live.languages.actions()[1].isChecked()
    window.on_event(event(meeting, "utterance", index=1, speaker="them", text="And what about the timeout?",
                          start=3.0, end=4.0, translating=True))
    assert live.transcript.lines[1].block.pill.text() == "UA"
    window.on_event(event(meeting, "translation", index=1, speaker="them", source="And what about the timeout?",
                          text="А що з таймаутом?", language="uk"))
    assert live.transcript.lines[1].block.text.text() == "А що з таймаутом?"
    window.on_event(event(meeting, "hint", **HINT, translating=True))
    window.on_event(event(meeting, "hint_translation", id=1, source=HINT["say"], text="Ми повторюємо двічі.",
                          language="uk"))
    assert live.hero.translation.pill.text() == "UA"
    end(window)
    again = make_window(tmp_path, ui_state={"translate_to": "uk"})
    again.start_view.secondary.click()
    assert again.meeting.translation_target == "uk" and again.live.language.text() == "UA"
    end(again)
    bad = make_window(tmp_path, ui_state={"translate_to": "de"}, translate_to="uk")
    bad.start_view.secondary.click()
    assert bad.meeting.translation_target == "uk"
    end(bad)


def test_the_start_screen_remembers_an_agenda_per_session(tmp_path):
    view = picker(tmp_path, SESSIONS)
    assert view.selected_session().id == "a1" and view.agenda() == []
    assert view.agenda_edit.placeholderText() == "What to go through: questions or topics, one per line (optional)"
    view.agenda_edit.setPlainText("  Freeze date?  \n\n Who owns the   migration? ")
    assert view.agenda() == ["Freeze date?", "Who owns the migration?"]
    view.tree.setCurrentItem(view.tree.topLevelItem(1).child(0))
    assert view.selected_session().id == "b1" and view.agenda() == []
    view.agenda_edit.setPlainText("Setup screen review?")
    view.kind.set_value(GENERAL)
    assert view.agenda() == []
    view.agenda_edit.setPlainText("General question?")
    view.kind.set_value("work")
    assert view.agenda() == ["Setup screen review?"]
    view.tree.setCurrentItem(view.tree.topLevelItem(0).child(0))
    assert view.agenda() == ["Freeze date?", "Who owns the migration?"]
    saved = view.choices()["agendas"]
    assert saved == {"b1": ["Setup screen review?"], "general": ["General question?"],
                     "a1": ["Freeze date?", "Who owns the migration?"]}
    again = StartView(config(tmp_path), FakeEngine(), now=lambda: NOW)
    again.restore({"kind": "work", "session": "b1", "agendas": {**saved, "bad": "text", "c1": [1, "Kept"]}})
    again.sessions_loaded(SESSIONS, None)
    assert again.agenda() == ["Setup screen review?"]
    again.tree.setCurrentItem(again.tree.topLevelItem(2).child(0))
    assert again.agenda() == ["Kept"]
    general = StartView(config(tmp_path), FakeEngine(), now=lambda: NOW)
    general.restore({"kind": "general", "agendas": saved})
    assert general.agenda() == ["General question?"]


def test_saved_agendas_keep_the_sessions_used_last(tmp_path):
    view = picker(tmp_path, SESSIONS)
    older = {f"old{number}": [f"Question {number}?"] for number in range(MAX_SAVED_AGENDAS)}
    view.restore({"kind": "work", "agendas": {"a1": ["Freeze date?"], **older}})
    assert view.selected_session().id == "a1" and view.agenda() == ["Freeze date?"]
    view.tree.setCurrentItem(view.tree.topLevelItem(1).child(0))
    assert view.selected_session().id == "b1"
    saved = view.choices()["agendas"]
    assert len(saved) == MAX_SAVED_AGENDAS and list(saved)[-1] == "a1" and "old0" not in saved


def test_starts_listening_with_an_agenda_generated_on_the_start_screen(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    view.generate_agenda_button.click()
    assert view.primary.isEnabled()
    assert pump(lambda: view.agenda() == ["PS carrier blocks QA", "PR review"])
    assert len(engine.forks) == 1 and engine.forks[0].closed
    assert engine.forks[0].source.id == view.selected_session().id
    view.primary.click()
    assert window.meeting.listening and pump(lambda: window.live.prepared)
    assert len(engine.forks) == 2 and len(engine.forks[1].sent) == 1  # only the brief
    assert window.meeting.agenda_state()["items"][0]["ask"] == "Felipe, can you set up the PS carrier?"
    end(window)


def test_start_agenda_generation_does_not_overwrite_edits_or_follow_a_source_switch(tmp_path):
    engine = FakeEngine()
    view = StartView(config(tmp_path), engine, now=lambda: NOW)
    view.sessions_loaded(SESSIONS, None)
    engine.hold.clear()
    try:
        view.generate_agenda_button.click()
        assert engine.turn_started.wait(5)
        assert not view.generate_agenda_button.isEnabled() and view.primary.isEnabled()
        view.agenda_edit.setPlainText("I added this while it was generating\nPR review")
        view.fill(view.selected_session().id)
        assert not view.generate_agenda_button.isEnabled()
    finally:
        engine.hold.set()
    assert pump(lambda: view.generate_agenda_button.isEnabled())
    assert view.agenda() == ["I added this while it was generating", "PR review", "PS carrier blocks QA"]
    engine.turn_started.clear()
    engine.hold.clear()
    try:
        view.generate_agenda_button.click()
        assert engine.turn_started.wait(5)
        view.kind.set_value(GENERAL)
        view.agenda_edit.setPlainText("A general topic")
        assert view.generate_agenda_button.isEnabled()
    finally:
        engine.hold.set()
    assert pump(lambda: engine.forks[-1].closed)
    pump(timeout=0.1)
    assert view.agenda() == ["A general topic"]
    assert view.saved_agendas()["a1"] == ["I added this while it was generating", "PR review", "PS carrier blocks QA"]


def test_the_window_starts_a_general_meeting_with_an_agenda_and_prepares_it(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    view.kind.buttons[GENERAL].click()
    view.agenda_edit.setPlainText("When do we freeze?\nWho owns the migration?")
    view.primary.click()
    live, meeting = window.live, window.meeting
    assert meeting.is_general and [item.text for item in meeting.agenda.items] == ["When do we freeze?",
                                                                                   "Who owns the migration?"]
    assert pump(lambda: live.prepared and live.agenda.line.text == "Question 1 said out loud?")
    assert window.settings.ui_state["agendas"] == {"general": ["When do we freeze?", "Who owns the migration?"]}
    assert engine.forks == [] and engine.sessions[0].sent[0].startswith("Meeting rules")
    end(window)
    plain = make_window(tmp_path, engine=FakeEngine())
    plain.start_view.kind.buttons[GENERAL].click()
    plain.start_view.agenda_edit.setPlainText("")
    plain.start_view.primary.click()
    assert not plain.live.preparing and not plain.live.prepared and plain.live.agenda.isHidden()
    end(plain)


def test_start_without_context_starts_a_general_meeting_and_keeps_the_agenda(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    assert not view.is_general() and view.secondary.text() == "Start without context"
    view.agenda_edit.setPlainText("When do we freeze?")
    view.secondary.click()
    meeting = window.meeting
    assert meeting.is_general and meeting.name == "Meeting 1" and engine.forks == [] and meeting.role == "normal"
    assert [item.text for item in meeting.agenda.items] == ["When do we freeze?"]
    assert not view.is_general()
    end(window)


def test_my_work_uses_the_strong_model_and_a_general_meeting_the_normal_one(tmp_path):
    view = StartView(config(tmp_path, roles={"fake": {"review": "opus", "normal": "sonnet"}}), FakeEngine(),
                     now=lambda: NOW)
    view.sessions_loaded(SESSIONS, None)
    assert view.role() == "review" and view.model_line.text() == "Model: opus"
    view.kind.set_value(GENERAL)
    assert view.role() == "normal" and view.model_line.text() == "Model: sonnet"
    assert view.role(general=False) == "review" and view.role(general=True) == "normal"
    assert not hasattr(view, "mode") and view.answers.buttons[FAST].text() == "Fast"
    assert "interview" in view.answers.buttons[FAST].toolTip()


def test_meetings_are_numbered_per_day_until_their_summary_names_them(tmp_path):
    window = make_window(tmp_path)
    view = window.start_view
    assert view.meeting_name() == "Meeting 1" and not hasattr(view, "name")
    view.secondary.click()
    assert window.meeting.is_general and window.meeting.name == "Meeting 1"
    second = make_window(tmp_path)
    assert second.start_view.meeting_name() == "Meeting 2"
    end(window)
    assert make_window(tmp_path).start_view.meeting_name() == "Meeting 1"


def test_the_summary_screen_shows_the_name_the_summary_gave_the_meeting(tmp_path):
    engine = FakeEngine(replies=["TITLE: Retry plan review\n## Decisions\n- Retry once a day."])
    window = make_window(tmp_path, engine=engine)
    window.start_view.secondary.click()
    meeting = window.meeting
    meeting.transcript.append(Utterance("them", "Let us retry once a day", 0.0, 2.0))
    window.live.confirm_finish = lambda: True
    window.live.finish_button.click()
    summary = window.summary_view
    assert pump(lambda: summary.text, timeout=30)
    assert summary.subtitle.text().startswith("Retry plan review · ") and meeting.name == "Retry plan review"
    assert meeting.folder.name.endswith("_Retry plan review") and summary.path.endswith("summary.md")
    assert Path(summary.path).parent == meeting.folder and Path(summary.path).exists()
    assert summary.text == "## Decisions\n- Retry once a day."


def test_the_live_bar_shows_which_context_the_assistant_uses(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    assert window.live.context.text() == "No context" and "does not read" in window.live.context.toolTip()
    end(window)
    window = make_window(tmp_path / "work")
    window.begin(False)
    session = window.meeting.session_info
    assert window.live.context.text().startswith("Context: ") and session.title in window.live.context.toolTip()
    end(window)


def other_computer(session_id="7aaecc", title="Task on the other computer"):
    return SessionInfo("fake", session_id, Path("imported"), title, datetime(2026, 12, 9, 15, 0), True)


def test_a_session_from_another_computer_shows_up_by_itself_and_is_named_in_the_live_bar(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    assert not hasattr(view, "import_button") and ("sync_imports",) in engine.calls
    assert not [b for b in view.findChildren(QPushButton) if "Import" in b.text()]
    assert pump(lambda: not view.syncing)  # the look after the list loaded is over
    engine.to_import = [other_computer()]
    view.import_timer.timeout.emit()
    assert pump(lambda: view.tree.topLevelItemCount() == 2 and not view.message.isHidden())
    assert view.message.text.text() == "“Task on the other computer” from another computer is in the list now."
    assert view.selected_session().id == "work-session"  # what the owner picked stays picked
    group = next(view.tree.topLevelItem(i) for i in range(2) if view.tree.topLevelItem(i).text(0) == "From another computer")
    assert "Downloads" in group.toolTip(0) and "Desktop" in group.toolTip(0)
    view.tree.setCurrentItem(group.child(0))
    window.begin(False)
    assert window.live.context.text() == "Context: Task on the other computer"
    assert "copied from another computer" in window.live.context.toolTip()
    end(window)


def test_a_newer_copy_refreshes_the_list_without_a_message_and_two_new_ones_are_counted(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    view = window.start_view
    engine.imported = [other_computer()]
    view.load_sessions()
    assert pump(lambda: view.tree.topLevelItemCount() == 2 and not view.syncing)
    loads = engine.calls.count(("list_sessions",))
    engine.to_import = [other_computer()]
    view.import_timer.timeout.emit()
    assert pump(lambda: engine.calls.count(("list_sessions",)) == loads + 1 and not view.loading and not view.syncing)
    assert view.message.isHidden()
    engine.to_import = [other_computer("a1"), other_computer("b2", "Second task")]
    view.import_timer.timeout.emit()
    assert pump(lambda: not view.message.isHidden())
    assert view.message.text.text() == "2 sessions from another computer are in the list now."


def test_no_look_for_sessions_from_another_computer_while_a_meeting_runs(tmp_path):
    engine = FakeEngine()
    window = make_window(tmp_path, engine=engine)
    assert pump(lambda: not window.start_view.syncing)
    window.begin(False)
    looks = engine.calls.count(("sync_imports",))
    window.start_view.import_timer.timeout.emit()
    pump(lambda: False, 0.2)
    assert engine.calls.count(("sync_imports",)) == looks
    end(window)


def test_finish_meeting_asks_first_and_cancel_keeps_the_meeting_running(tmp_path):
    window = make_window(tmp_path)
    window.begin(False)
    live = window.live
    asked = []
    live.confirm_finish = lambda: asked.append(True) or False
    live.finish_button.click()
    assert asked == [True] and not live.finishing and not live.closed and window.running()
    end(window)


def test_silence_warns_then_finishes_the_meeting_by_itself(tmp_path):
    window = make_window(tmp_path, auto_finish_silence_s=90)
    window.begin(False)
    live, meeting = window.live, window.meeting
    quiet = {"s": None}
    meeting.quiet_seconds = lambda: quiet["s"]
    live.tick()
    assert live.silence_banner.isHidden()
    quiet["s"] = 60.0
    live.tick()
    assert live.silence_banner.isHidden()
    quiet["s"] = 80.0
    live.tick()
    assert not live.silence_banner.isHidden()
    assert live.silence_banner.text.text() == "Nobody has spoken for 1 min 20 s. The meeting finishes in 10 s."
    kept = []
    meeting.keep_listening = lambda: kept.append(True)
    live.silence_banner.button.click()
    assert kept == [True] and live.silence_banner.isHidden()
    quiet["s"] = 90.0
    live.tick()
    assert live.finishing or live.closed
    summary = window.summary_view
    assert pump(lambda: summary.text, timeout=30)
    assert summary.banner.text.text().startswith("The meeting finished by itself after 1 min 30 s of silence.")


def test_silence_never_finishes_before_anyone_spoke_or_when_switched_off(tmp_path):
    window = make_window(tmp_path, auto_finish_silence_s=0)
    window.begin(False)
    window.meeting.quiet_seconds = lambda: 1000.0
    window.live.tick()
    assert not window.live.finishing and window.live.silence_banner.isHidden()
    end(window)


def test_what_should_i_ask_next_asks_the_assistant_for_the_next_question(tmp_path):
    window = make_window(tmp_path)
    window.begin(False)
    live = window.live
    assert live.next_button.text() == "What to ask next?" and "What should I ask next?" in live.next_button.toolTip()
    live.next_button.click()
    assert pump(lambda: live.say != "" or live.meeting.hints >= 1, timeout=10)
    assert "what should I ask next" in window.meeting.engine.forks[0].sent[-1]
    end(window)


def test_live_text_is_a_muted_preview_that_the_final_line_replaces_in_place(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    panel = live.transcript
    live.handle(event(meeting, "preview", speaker="them", phrase="0:5", text="We ship", start=5.0))
    [line] = panel.lines
    assert line.preview and line.text.property("tone") == "muted" and line.index is None
    assert panel.count.text() == "" and not panel.copy.isEnabled() and panel.plain_text() == ""
    live.handle(event(meeting, "preview", speaker="them", phrase="0:5", text="We ship on", start=5.0))
    assert panel.lines == [line] and line.text.text() == "We ship on …" and line.source == "We ship on"
    live.handle(event(meeting, "utterance", index=0, speaker="them", text="We ship on Friday.", start=5.0, end=7.0,
                      translating=False, phrase="0:5"))
    assert panel.lines == [line] and not line.preview and line.index == 0 and line.text.property("tone") is None
    assert line.text.text() == "We ship on Friday." == line.source and panel.count.text() == "1 line"
    live.handle(event(meeting, "preview", speaker="them", phrase="0:5", text="a late piece", start=5.0))
    assert panel.lines == [line] and line.text.text() == "We ship on Friday."
    live.handle(event(meeting, "preview", speaker="me", phrase="1:9", text="an echo", start=9.0))
    assert len(panel.lines) == 2
    live.handle(event(meeting, "preview_end", speaker="me", phrase="1:9"))
    assert panel.lines == [line]
    live.handle(event(meeting, "preview", speaker="me", phrase="1:9", text="late", start=9.0))
    assert panel.lines == [line]


def test_the_action_row_shows_icons_only_when_its_labels_do_not_fit(tmp_path):
    meeting = make_meeting(tmp_path)
    holder = QWidget()
    live = LiveView(meeting, {"ask_now": "Ctrl+Alt+Q"})
    live.setParent(holder)
    holder.resize(1600, 700)
    holder.show()
    live.setGeometry(0, 0, 1600, 700)
    assert pump(lambda: live.next_button.text() == "What to ask next?" and not live.compact_actions)
    live.setGeometry(0, 0, 600, 700)
    assert pump(lambda: live.compact_actions)
    assert live.next_button.text() == live.hard.text() == live.not_me.text() == ""
    assert "What should I ask next?" in live.next_button.toolTip() and "Not for me" in live.not_me.toolTip()
    live.setGeometry(0, 0, 1600, 700)
    assert pump(lambda: not live.compact_actions) and live.hard.text() == "Strong model"
    holder.close()
    meeting.discard()


def test_a_voice_label_names_every_line_of_that_voice_when_clicked(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    meeting.voices.assign(np.eye(8)[0], 3.0)
    live.handle(event(meeting, "utterance", index=0, speaker="them", text="Hello", start=1.0, end=2.0,
                      translating=False, voice="v1", who="Voice 1"))
    live.handle(event(meeting, "utterance", index=1, speaker="them", text="Again", start=3.0, end=4.0,
                      translating=False, voice="v1", who="Voice 1"))
    live.handle(event(meeting, "utterance", index=2, speaker="me", text="Hi", start=5.0, end=6.0, translating=False))
    first, second, mine = live.transcript.lines
    assert first.who.text() == "Voice 1" and "name this voice" in first.who.toolTip() and mine.who.text() == "Me"
    asked = []
    live.ask_name = lambda current: asked.append(current) or "Santiago"
    QTest.mouseClick(first.who, Qt.MouseButton.LeftButton)
    assert asked == [""]
    live.handle(event(meeting, "voices", labels=meeting.voices.labels()))
    assert first.who.text() == second.who.text() == "Santiago" and mine.who.text() == "Me"
    QTest.mouseClick(mine.who, Qt.MouseButton.LeftButton)
    assert asked == [""]


def test_a_named_live_caption_follows_the_voice_into_a_later_meeting(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    meeting.bus.subscribe(live.handle)
    other, named = np.eye(8)[:2]
    meeting.commit(Utterance("them", "Hello", 0.0, 3.0, vector=other))
    meeting.on_preview("them", "p2", "The checklist", 4.0)
    line = live.transcript.previews["p2"]
    assert not line.who.font().underline()
    meeting.commit(Utterance("them", "The checklist is ready", 4.0, 7.0, "p2", vector=named))
    assert live.transcript.lines[1] is line and line.who.text() == "Voice 2"
    assert line.who.font().underline()

    live.ask_name = lambda current: "Santiago"
    QTest.mouseClick(line.who, Qt.MouseButton.LeftButton)
    assert line.who.text() == "Santiago"
    assert People(meeting.settings.people_file).names() == ["Santiago"]

    later = make_meeting(tmp_path / "later", people_file=meeting.settings.people_file)
    later_live = LiveView(later)
    later.bus.subscribe(later_live.handle)
    later.commit(Utterance("them", "New topic", 0.0, 3.0, vector=named))
    later.commit(Utterance("them", "Checking in", 4.0, 7.0, vector=other))
    later.commit(Utterance("them", "Two things to discuss", 8.0, 11.0, vector=named))
    later.commit(Utterance("them", "Let's begin", 12.0, 15.0, vector=other))
    assert [(item.voice, item.who.text()) for item in later_live.transcript.lines] == [
        ("v1", "Santiago"), ("v2", "Voice 2"), ("v1", "Santiago"), ("v2", "Voice 2")]


def test_accepting_the_name_dialog_without_entering_a_name_keeps_the_voice_anonymous(tmp_path):
    meeting = make_meeting(tmp_path)
    live = LiveView(meeting)
    meeting.bus.subscribe(live.handle)
    meeting.commit(Utterance("them", "First topic", 0.0, 3.0, vector=np.eye(8)[0]))
    live.ask_name = lambda current: current
    QTest.mouseClick(live.transcript.lines[0].who, Qt.MouseButton.LeftButton)
    assert not meeting.settings.people_file.exists()
    assert live.transcript.lines[0].who.text() == "Voice 1"


class FakeUpdater:
    def __init__(self, update=None, fail=None):
        self.update, self.fail, self.started = update, fail, []

    def check(self):
        return self.update

    def download(self, update, progress=None):
        if progress is not None:
            progress(50, 100)
        if self.fail:
            raise RuntimeError(self.fail)
        return "C:/tmp/ContextHelper-Setup-9.9.9.exe"

    def start_install(self, installer):
        self.started.append(installer)


def an_update():
    return types.SimpleNamespace(version="9.9.9", notes="New things", url="u", name="n", size=100, sha256="x")


def test_a_newer_version_shows_a_banner_and_update_installs_it_and_quits(tmp_path, monkeypatch):
    updater = FakeUpdater(an_update())
    quits = []
    monkeypatch.setattr("contexthelper.ui.window.QApplication.quit", lambda: quits.append(True))
    monkeypatch.setattr("contexthelper.ui.window.on_mac", lambda: False)
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    banner = window.start_view.update_banner
    assert pump(lambda: not banner.isHidden())
    assert banner.text.text() == "New version 9.9.9 is ready to install." and banner.button.text() == "Update now"
    assert banner.property("banner") == "update" and banner.button.property("variant") == "primary"
    header = window.start_view.update_button
    assert not header.isHidden() and header.text() == "Update to 9.9.9"
    assert header.toolTip() == "Download and install version 9.9.9" and banner.toolTip() == ""
    assert not banner.link.isHidden() and banner.link.text() == "What's new"
    banner.button.click()
    assert header.isHidden()
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"])
    assert "Installing version 9.9.9" in banner.text.text()
    assert pump(lambda: quits == [True])


def test_a_failed_download_says_why_and_can_be_tried_again(tmp_path):
    updater = FakeUpdater(an_update(), fail="the downloaded installer does not match the release")
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    banner = window.start_view.update_banner
    assert pump(lambda: not banner.isHidden())
    banner.button.click()
    assert pump(lambda: "Could not update" in banner.text.text())
    assert banner.button.text() == "Try again" and updater.started == [] and not window.updating
    assert banner.button.property("variant") == "ghost" and not window.start_view.update_button.isHidden()


def test_no_banner_without_an_update_or_when_checks_are_off(tmp_path):
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), None,
                        updater=FakeUpdater(None))
    pump(lambda: False, 0.3)
    assert window.start_view.update_banner.isHidden() and window.start_view.update_button.isHidden()
    off = MainWindow(config(tmp_path / "off", check_updates=False), EventBus(), FakeEngine(), ScriptedRecognizer(),
                     None, updater=FakeUpdater(an_update()))
    pump(lambda: False, 0.3)
    assert off.start_view.update_banner.isHidden()


def test_update_waits_until_the_meeting_is_finished(tmp_path):
    updater = FakeUpdater(an_update())
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    assert pump(lambda: window.pending_update is not None)
    window.make_source = lambda wav: NullSource()
    window.begin(False)
    window.update_now()
    assert "Finish the meeting first" in window.start_view.update_banner.text.text() and updater.started == []
    end(window)


def test_the_fast_switch_in_the_call_changes_the_meeting_and_is_remembered(tmp_path):
    window = make_window(tmp_path)
    view = window.start_view
    view.secondary.click()
    live, meeting = window.live, window.meeting
    assert not live.fast.isChecked() and not meeting.fast and "interview" in live.fast.toolTip()
    live.fast.click()
    assert meeting.fast and live.fast.isChecked() and view.answers.value() == FAST
    assert window.settings.ui_state["fast"] is True
    live.fast.click()
    assert not meeting.fast and view.answers.value() == FULL and window.settings.ui_state["fast"] is False
    live.set_controls(False)
    assert not live.fast.isEnabled()
    live.set_controls(True)
    live.finishing = True
    live.fast.click()
    assert not live.fast.isChecked() and not meeting.fast
    live.finishing = False
    end(window)


def test_start_over_keeps_the_fast_choice_made_during_the_call(tmp_path):
    window = make_window(tmp_path)
    window.start_view.secondary.click()
    window.live.fast.click()
    assert window.choices.fast
    window.confirm_start_over = lambda: True
    first = window.meeting
    window.start_over()
    assert pump(lambda: window.meeting is not None and window.meeting is not first)
    assert window.meeting.fast and window.live.fast.isChecked()
    end(window)


def test_a_running_app_checks_again_and_a_closed_offer_comes_back_only_for_a_newer_version(tmp_path):
    updater = FakeUpdater(None)
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    banner, header = window.start_view.update_banner, window.start_view.update_button
    assert window.update_timer.isActive() and window.update_timer.interval() == window_module.UPDATE_CHECK_MS
    assert window_module.UPDATE_CHECK_MS == 60 * 60 * 1000
    pump(lambda: False, 0.2)
    assert banner.isHidden() and header.isHidden()
    updater.update = an_update()
    window.update_timer.timeout.emit()
    assert pump(lambda: not banner.isHidden() and not header.isHidden())
    banner.close_button.click()
    window.update_timer.timeout.emit()
    pump(lambda: False, 0.3)
    assert banner.isHidden() and not header.isHidden() and window.dismissed_update == "9.9.9"
    updater.update = types.SimpleNamespace(**{**vars(an_update()), "version": "9.9.10"})
    window.update_timer.timeout.emit()
    assert pump(lambda: not banner.isHidden() and "9.9.10" in banner.text.text())
    assert header.text() == "Update to 9.9.10"


def test_the_header_button_starts_the_update_too(tmp_path, monkeypatch):
    updater = FakeUpdater(an_update())
    monkeypatch.setattr("contexthelper.ui.window.QApplication.quit", lambda: None)
    monkeypatch.setattr("contexthelper.ui.window.on_mac", lambda: False)
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    header = window.start_view.update_button
    assert pump(lambda: not header.isHidden())
    window.start_view.update_banner.close_button.click()
    header.click()
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"])
    window.update_timer.timeout.emit()
    pump(lambda: False, 0.2)
    assert "Installing version 9.9.9" in window.start_view.update_banner.text.text()


def test_the_summary_screen_has_back_to_start_below_and_open_folder_beside_the_title(tmp_path):
    summary = SummaryView()
    assert summary.new.text() == "Back to start screen" and "start a new meeting" in summary.new.toolTip()
    assert summary.folder.text() == "Open folder"
    header = summary.layout().itemAt(0).layout().itemAt(0).layout()
    assert any(header.itemAt(number).widget() is summary.folder for number in range(header.count()))
    footer = summary.layout().itemAt(1).widget().layout()
    assert all(footer.itemAt(number).widget() is not summary.folder for number in range(footer.count()))


class FakeNotes:
    def __init__(self, answer):
        self.answer, self.shown = answer, []

    def __call__(self, update):
        self.shown.append(update.version)
        return self

    def exec(self):
        return self.answer


def test_whats_new_shows_the_notes_only_when_asked_and_can_start_the_update(tmp_path, monkeypatch):
    updater = FakeUpdater(an_update())
    monkeypatch.setattr("contexthelper.ui.window.QApplication.quit", lambda: None)
    monkeypatch.setattr("contexthelper.ui.window.on_mac", lambda: False)
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    banner = window.start_view.update_banner
    assert pump(lambda: not banner.isHidden())
    closed = FakeNotes(QDialog.DialogCode.Rejected)
    window.notes_dialog = closed
    banner.link.click()
    assert closed.shown == ["9.9.9"] and updater.started == [] and not window.updating
    accepted = FakeNotes(QDialog.DialogCode.Accepted)
    window.notes_dialog = accepted
    banner.link.click()
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"])
    assert banner.link.isHidden()


def test_the_notes_window_renders_the_notes_and_offers_update_now(tmp_path):
    dialog = NotesDialog(None, "9.9.9", "## Fixes\n- Voice labels no longer repeat.")
    assert dialog.windowTitle() == "What's new in 9.9.9"
    assert "Voice labels no longer repeat." in dialog.browser.toPlainText()
    assert dialog.update_button.text() == "Update now" and dialog.close_button.text() == "Close"
    dialog.update_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_an_update_without_notes_has_no_whats_new_link(tmp_path):
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None,
                        updater=FakeUpdater(types.SimpleNamespace(**{**vars(an_update()), "notes": "  "})))
    banner = window.start_view.update_banner
    assert pump(lambda: not banner.isHidden())
    assert banner.link.isHidden()


def past_meeting(root, name, summary=None, hints=None):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "transcript.md").write_text(f"# {name}\n\n- [them 10:00:01] Hello\n", encoding="utf-8")
    if summary is not None:
        (folder / "summary.md").write_text(summary, encoding="utf-8")
    if hints is not None:
        (folder / "hints.md").write_text(hints, encoding="utf-8")
    return folder


def test_past_meetings_are_read_from_their_folders_newest_first(tmp_path):
    root = tmp_path / "meetings"
    past_meeting(root, "2026-12-09_1729_Retry plan")
    past_meeting(root, "2026-12-10_1040_Алерты")
    past_meeting(root, "2026-12-10_1040_Алерты-2")
    (root / "notes").mkdir()
    (root / "2026-13-40_9999_bad date").mkdir()
    (root / "2026-12-10_1100_file.txt").write_text("x", encoding="utf-8")
    found = history_module.past_meetings(root)
    assert [(m.name, f"{m.when:%Y-%m-%d %H:%M}") for m in found] == [
        ("Алерты-2", "2026-12-10 10:40"), ("Алерты", "2026-12-10 10:40"), ("Retry plan", "2026-12-09 17:29")]
    assert history_module.past_meetings(tmp_path / "none") == []


def test_the_history_screen_shows_a_meetings_summary_transcript_and_suggestions(tmp_path):
    window = make_window(tmp_path)
    root = window.settings.meetings_dir
    past_meeting(root, "2026-12-09_1729_Retry plan", summary="## Decisions\n- Retry once a day.",
                 hints="- [17:30:01] (question) SAY: Once a day.")
    past_meeting(root, "2026-12-10_1040_Алерты")
    window.start_view.history_button.click()
    history = window.history_view
    assert window.stack.currentWidget() is history and history.list.count() == 2
    assert history.selected().name == "Алерты" and history.empty.isHidden()
    assert history.browser.toPlainText() == "No summary was written for this meeting." and not history.copy.isEnabled()
    history.list.setCurrentRow(1)
    assert "Retry once a day." in history.browser.toPlainText() and history.copy.isEnabled()
    history.pages.set_value("transcript")
    assert "Hello" in history.browser.toPlainText()
    history.pages.set_value("hints")
    assert "Once a day." in history.browser.toPlainText()
    QGuiApplication.clipboard().setText("")
    history.copy.click()
    assert QGuiApplication.clipboard().text() == "- [17:30:01] (question) SAY: Once a day."
    past_meeting(root, "2026-12-11_0900_Newest")
    history.load()
    assert history.list.count() == 3 and history.selected().name == "Retry plan"
    history.back_button.click()
    assert window.stack.currentWidget() is window.start_view


def test_with_no_meetings_the_history_screen_says_so(tmp_path):
    window = make_window(tmp_path)
    window.show_history()
    history = window.history_view
    assert not history.empty.isHidden() and history.list_card.isHidden() and history.sheet.isHidden()


def test_saved_voices_are_listed_and_can_be_forgotten_after_a_confirmation(tmp_path):
    people = People(tmp_path / "people.json")
    people.remember("Santiago", "m1", np.ones(8) / np.sqrt(8), 3)
    people.remember("Maria", "m1", np.eye(8)[0], 3)
    dialog = VoicesDialog(None, people)
    assert list(dialog.rows) == ["Maria", "Santiago"] and dialog.empty.isHidden()
    answers = [False, True]
    dialog.confirm = lambda name: answers.pop(0)
    dialog.rows["Maria"].forget.click()
    assert People(tmp_path / "people.json").names() == ["Maria", "Santiago"]
    dialog.rows["Maria"].forget.click()
    assert People(tmp_path / "people.json").names() == ["Santiago"] and list(dialog.rows) == ["Santiago"]
    empty = VoicesDialog(None, People(tmp_path / "nobody.json"))
    assert not empty.rows and not empty.empty.isHidden()


def test_generating_an_agenda_has_its_own_state_in_the_live_view(tmp_path):
    meeting = Meeting(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), NullSource(),
                      session_info(tmp_path / "work"), "Release sync", "review", "en")
    asked = []
    meeting.suggest_agenda = lambda: asked.append(True) or True
    live = LiveView(meeting)
    assert not live.suggest_box.isHidden() and live.suggest_button.isEnabled()
    assert live.suggest_button.text() == "Generate agenda"
    live.suggest_button.click()
    live.suggest_button.click()
    assert asked == [True] and not live.suggest_button.isEnabled()
    assert live.suggest_button.text() == "Generating agenda…" and not live.busy
    live.handle(event(meeting, "turn_started", chars=100, reason="manual"))
    meeting.agenda.add([("PS carrier", "Can you set it up?", ["When?"])])
    live.handle(event(meeting, "agenda", **meeting.agenda_state()))
    assert not live.suggest_button.isEnabled() and not live.agenda.isHidden() and live.busy
    live.handle(event(meeting, "agenda_suggested", error=""))
    assert live.suggest_button.isEnabled() and live.busy
    meeting.discard()


def test_generation_is_available_in_general_meetings_and_with_an_existing_agenda(tmp_path):
    general = LiveView(make_meeting(tmp_path, general=True))
    assert not general.suggest_box.isHidden() and general.suggest_button.isEnabled()
    with_agenda = LiveView(agenda_meeting(tmp_path / "agenda"))
    assert not with_agenda.suggest_box.isHidden() and with_agenda.suggest_button.isEnabled()
    meeting = Meeting(config(tmp_path / "work"), EventBus(), FakeEngine(), ScriptedRecognizer(), NullSource(),
                      session_info(tmp_path / "work"), "Release sync", "review", "en")
    live = LiveView(meeting)
    live.set_controls(False)
    assert not live.suggest_button.isEnabled()
    live.set_controls(True)
    assert live.suggest_button.isEnabled()
    meeting.discard()


def test_back_on_the_start_screen_the_app_checks_again_unless_it_just_did(tmp_path, monkeypatch):
    updater = FakeUpdater(None)
    checks = []
    original = updater.check
    updater.check = lambda: checks.append(True) or original()
    clock = [1000.0]
    monkeypatch.setattr(window_module, "monotonic", lambda: clock[0])
    window = MainWindow(config(tmp_path, auto_update=False), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    assert pump(lambda: checks == [True])
    window.show_history()
    window.history_view.back_button.click()
    pump(lambda: False, 0.2)
    assert checks == [True]
    clock[0] += window_module.UPDATE_RECHECK_S
    updater.update = an_update()
    window.show_history()
    window.history_view.back_button.click()
    assert pump(lambda: len(checks) == 2 and not window.start_view.update_banner.isHidden())
    clock[0] += window_module.UPDATE_RECHECK_S
    window.new_meeting()
    assert pump(lambda: len(checks) == 3)


def windows_updates(monkeypatch):
    quits = []
    monkeypatch.setattr("contexthelper.ui.window.QApplication.quit", lambda: quits.append(True))
    monkeypatch.setattr("contexthelper.ui.window.on_mac", lambda: False)
    return quits


def test_an_update_found_at_start_installs_by_itself_and_restarts(tmp_path, monkeypatch):
    quits = windows_updates(monkeypatch)
    updater = FakeUpdater(an_update())
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"] and quits == [True])
    assert "Installing version 9.9.9" in window.start_view.update_banner.text.text()


def test_an_hourly_check_only_offers_the_update(tmp_path, monkeypatch):
    windows_updates(monkeypatch)
    updater = FakeUpdater(None)
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    pump(lambda: False, 0.2)
    updater.update = an_update()
    window.update_timer.timeout.emit()
    assert pump(lambda: not window.start_view.update_banner.isHidden())
    pump(lambda: False, 0.2)
    assert updater.started == [] and window.start_view.update_banner.button.text() == "Update now"


@pytest.mark.parametrize("mac, auto", [(True, True), (False, False)])
def test_no_install_without_asking_on_macos_or_when_it_is_turned_off(tmp_path, monkeypatch, mac, auto):
    windows_updates(monkeypatch)
    monkeypatch.setattr("contexthelper.ui.window.on_mac", lambda: mac)
    updater = FakeUpdater(an_update())
    window = MainWindow(config(tmp_path, auto_update=auto), EventBus(), FakeEngine(), ScriptedRecognizer(), None,
                        updater=updater)
    assert pump(lambda: not window.start_view.update_banner.isHidden())
    pump(lambda: False, 0.2)
    assert updater.started == [] and window.start_view.update_banner.button.text() == "Update now"


def test_an_update_found_at_start_waits_for_the_meeting_and_installs_back_on_the_start_screen(tmp_path, monkeypatch):
    quits = windows_updates(monkeypatch)
    updater = FakeUpdater(an_update())
    original = updater.check
    gate = threading.Event()
    updater.check = lambda: gate.wait(5) and original()
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    window.make_source = lambda wav: NullSource()
    window.start_view.secondary.click()
    assert window.running()
    gate.set()
    assert pump(lambda: "installs by itself" in window.start_view.update_banner.text.text())
    pump(lambda: False, 0.2)
    assert updater.started == [] and quits == []
    window.live.confirm_finish = lambda: True
    window.live.finish_button.click()
    assert pump(lambda: window.summary_view.text or window.summary_view.new.isEnabled(), timeout=30)
    assert updater.started == []
    window.summary_view.new.click()
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"] and quits == [True])


def test_a_download_that_ends_during_a_meeting_installs_after_it(tmp_path, monkeypatch):
    quits = windows_updates(monkeypatch)
    updater = FakeUpdater(an_update())
    original = updater.download
    gate = threading.Event()
    updater.download = lambda update, progress=None: gate.wait(5) and original(update, progress)
    window = MainWindow(config(tmp_path), EventBus(), FakeEngine(), ScriptedRecognizer(), None, updater=updater)
    assert pump(lambda: window.updating)
    window.make_source = lambda wav: NullSource()
    window.start_view.secondary.click()
    gate.set()
    assert pump(lambda: window.ready_installer == "C:/tmp/ContextHelper-Setup-9.9.9.exe")
    assert updater.started == [] and quits == [] and not window.updating
    assert "installs by itself" in window.start_view.update_banner.text.text()
    window.live.confirm_finish = lambda: True
    window.live.finish_button.click()
    assert pump(lambda: window.summary_view.new.isEnabled(), timeout=30)
    window.summary_view.new.click()
    assert pump(lambda: updater.started == ["C:/tmp/ContextHelper-Setup-9.9.9.exe"] and quits == [True])


class OtherEngine(FakeEngine):
    name = "other"
    label = "Other"
    models = {"review": "other-strong", "hard": "other-hard"}

    def list_sessions(self, include_headless=False):
        self.calls.append(("list_sessions",))
        return [SessionInfo("other", "other-session", Path("other"), "Other task", datetime(2026, 12, 6, 9, 0))]


def two_assistants(tmp_path, **overrides):
    first, second = FakeEngine(), OtherEngine()
    engines = {"fake": first, "other": second}
    settings = config(tmp_path, **overrides)
    window = MainWindow(settings, EventBus(), engines.get(settings.engine, first), ScriptedRecognizer(), None,
                        engines=engines)
    window.make_source = lambda wav: NullSource()
    assert pump(lambda: not window.start_view.loading)
    return window, first, second


def test_one_assistant_shows_no_choice(tmp_path):
    assert make_window(tmp_path).start_view.assistant.isHidden()


def test_the_start_screen_switches_assistants_and_the_meeting_forks_with_the_chosen_one(tmp_path):
    window, first, second = two_assistants(tmp_path)
    view = window.start_view
    assert not view.assistant.isHidden()
    assert [button.text() for button in view.assistant.buttons.values()] == ["Fake", "Other"]
    assert view.selected_session().id == "work-session" and window.engine is first
    view.assistant.buttons["other"].click()
    assert pump(lambda: not view.loading and view.selected_session() is not None
                and view.selected_session().id == "other-session")
    assert window.engine is second
    view.sessions_loaded([session_info()], None, first)  # a list the first assistant sent late
    assert view.selected_session().id == "other-session"
    view.imports_synced([session_info()], None, first)  # sessions the first assistant found late
    assert view.message.isHidden()
    window.begin(True)  # with the brief, so the session is forked at once
    assert window.meeting.engine is second and window.meeting.session_info.id == "other-session"
    assert pump(lambda: ("fork", "other-session", "review") in second.calls)
    assert not any(call[0] == "fork" for call in first.calls)
    assert "(other-hard)" in window.live.hard.toolTip()  # the chosen assistant's own model
    saved = json.loads(window.settings.path.read_text(encoding="utf-8"))
    assert saved["engine"] == "other" and "engine" not in saved["ui_state"]  # one choice, as in Settings
    end(window)
    again, _, other = two_assistants(tmp_path / "again", engine="other")
    assert again.engine is other and again.start_view.assistant.value() == "other"
    assert again.start_view.selected_session().id == "other-session"
