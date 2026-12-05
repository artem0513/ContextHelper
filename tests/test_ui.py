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

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication

from contexthelper import app as app_module
from contexthelper.audio import write_wav
from contexthelper.audio_source import FileAudioSource, SystemAudioSource
from contexthelper.engine.base import SessionInfo
from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.transcript import Utterance
from contexthelper.triggers import ASKED, ATTENTION, Alert
from contexthelper.ui import window as window_module
from contexthelper.ui.card import (BACKGROUNDS, FLASH_BACKGROUND, NORMAL, NOTHING, PREPARING, WAITING, MeetingCard,
                                   themed, usage_text)
from contexthelper.ui.hotkeys import WM_HOTKEY, GlobalHotkeys
from contexthelper.ui.icon import CANVAS, app_icon, icon_image
from contexthelper.ui.setup import (COUNT_ROLE, ENGINE_COLUMN, NO_SESSION, PATH_ROLE, TIME_COLUMN, TITLE_COLUMN,
                                    SetupView, friendly_time, group_sessions)
from contexthelper.ui.window import GLOBAL_ONLY_ON_WINDOWS, MainWindow
from contexthelper.version import VERSION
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
HINT = {"say": "We retry twice because the gateway times out.", "why": "decision log, PROJ-142", "source": "log",
        "raw": "", "reason": "question"}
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


def make_meeting(tmp_path, bus=None, engine=None, **overrides):
    return Meeting(config(tmp_path, **overrides), bus or EventBus(), engine or FakeEngine(), ScriptedRecognizer(),
                   NullSource(), session_info(tmp_path / "work"), "Sprint review", "review", "en", color="#e8710a")


def event(meeting, kind, **data):
    return Event(meeting.id, kind, data)


def make_window(tmp_path, bus=None, engine=None, recognizer="scripted", problem=None, **overrides):
    recognizer = ScriptedRecognizer() if recognizer == "scripted" else recognizer
    window = MainWindow(config(tmp_path, **overrides), bus or EventBus(), engine or FakeEngine(), recognizer, problem)
    assert pump(lambda: window.setup.refresh.isEnabled())
    return window


def picker(tmp_path, sessions):
    view = SetupView(config(tmp_path), FakeEngine(), now=lambda: NOW)
    view.sessions_loaded(sessions, None)
    return view


def test_hint_is_shown_big_with_why_and_source_tag(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    assert card.hint.text() == WAITING and card.tag.isHidden()
    assert card.handle(event(meeting, "hint", **HINT))
    assert card.hint.text() == "Say: We retry twice because the gateway times out."
    assert card.why.text() == "decision log, PROJ-142" and not card.why.isHidden()
    assert card.tag.text() == "from the log" and not card.tag.isHidden()
    card.handle(event(meeting, "hint", **{**HINT, "source": "code"}))
    assert card.tag.text() == "my reading of the code"
    card.handle(event(meeting, "hint", **{**HINT, "say": "", "why": "small talk", "source": "none"}))
    assert card.hint.text() == NOTHING and card.tag.isHidden() and card.why.text() == "small talk"


def test_streaming_shows_preparing_until_the_hint_arrives(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    card.handle(event(meeting, "turn_started", chars=500, reason="question"))
    assert card.busy and card.stream_label.text() == PREPARING and not card.stream_label.isHidden()
    card.handle(event(meeting, "hint_delta", text="Let me check.\nSAY: We retry tw", reason="question"))
    card.handle(event(meeting, "hint_delta", text="ice", reason="question"))
    assert card.stream_label.text() == f"{PREPARING} We retry twice"
    card.handle(event(meeting, "hint", **HINT))
    assert not card.busy and card.stream_label.isHidden()
    card.handle(event(meeting, "turn_started", chars=900, reason="prepare"))
    assert card.stream_label.text() == "preparing the brief…"
    card.handle(event(meeting, "brief", path="brief.md", text="## Brief", glossary={}))
    assert not card.busy and card.stream_label.isHidden()
    card.handle(event(meeting, "turn_started", chars=100, reason="pause"))
    card.handle(event(meeting, "error", message="audio (me): device lost"))
    assert card.busy and card.error.text().endswith("audio (me): device lost") and not card.error.isHidden()
    card.handle(event(meeting, "error", message="agent: claude exited (code 1)"))
    assert not card.busy and card.stream_label.isHidden()
    assert card.hint.text() == "Say: We retry twice because the gateway times out."


def test_attention_turns_the_card_yellow_and_asked_flashes_it_red(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    assert card.state == NORMAL and card.background == themed(BACKGROUNDS[NORMAL])
    card.handle(event(meeting, "alert", level=ATTENTION, topic="PROJ-142"))
    assert card.state == ATTENTION and card.background == themed(BACKGROUNDS[ATTENTION])
    assert card.background in card.styleSheet() and not card.flash_timer.isActive()
    card.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    assert card.state == ASKED and card.flash_timer.isActive()
    assert card.background == themed(FLASH_BACKGROUND)
    while card.flash_timer.isActive():
        card.flash()
    assert card.background == themed(BACKGROUNDS[ASKED])
    card.handle(event(meeting, "alert", level=ATTENTION, topic="other"))
    assert card.state == ASKED and card.topic == "PROJ-142"


def test_passive_mode_resets_the_alert_colours(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    card.handle(event(meeting, "mode", mode="active", reason="name"))
    card.handle(event(meeting, "alert", level=ASKED, topic="Artem"))
    card.handle(event(meeting, "mode", mode="passive", reason="timeout"))
    assert card.state == NORMAL and not card.flash_timer.isActive()
    assert card.background == themed(BACKGROUNDS[NORMAL])


@pytest.mark.parametrize("acknowledge_first", [False, True])
def test_alert_resets_after_a_hint_is_shown_and_acknowledged(tmp_path, acknowledge_first):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    card.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    if acknowledge_first:
        card.acknowledge()
        assert card.state == ASKED
        card.handle(event(meeting, "hint", **HINT))
    else:
        card.handle(event(meeting, "hint", **HINT))
        assert card.state == ASKED and card.line() == "Say: We retry twice because the gateway times out."
        card.acknowledge()
    assert card.state == NORMAL and card.background == themed(BACKGROUNDS[NORMAL])


def test_mode_indicator_and_toggle_text(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    assert card.mode_label.text() == "PASSIVE" and card.toggle.text() == "Go active"
    card.handle(event(meeting, "mode", mode="active", reason="hotkey"))
    assert card.mode_label.text() == "ACTIVE" and card.toggle.text() == "Go passive"
    card.handle(event(meeting, "mode", mode="passive", reason="hotkey"))
    assert card.mode_label.text() == "PASSIVE"


def test_usage_text():
    now = datetime(2026, 12, 5, 21, 0)
    assert usage_text(USAGE, now) == ("3 turns · in 1.2k / out 312 · cache 45k read / 2.1k written · "
                                      "seven day limit 34%, resets 23:00")
    assert usage_text({**USAGE, "limit_resets_at": "2026-12-06T03:00:00"}, now).endswith("resets Sun 03:00")
    assert usage_text({**USAGE, "limit_kind": "five_hour", "limit_utilization": None, "limit_status": "rejected",
                       "limit_resets_at": None}, now).endswith("five hour limit: rejected")
    assert usage_text({"turns": 1, "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 1000,
                       "cache_write_tokens": 50, "limit_kind": None}) == "1 turn · in 100 / out 10 · cache 1.0k read / 50 written"
    assert usage_text({"turns": 2, "input_tokens": 2_500_000}).startswith("2 turns · in 2.5M / out 0")


def test_usage_event_updates_the_counter(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    card.handle(event(meeting, "usage", **USAGE))
    assert card.usage.text() == usage_text(USAGE)
    assert "0.42" in card.usage.toolTip()


def test_events_for_another_meeting_are_ignored(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    for kind, data in (("hint", HINT), ("alert", {"level": ASKED, "topic": "x"}), ("mode", {"mode": "active"}),
                       ("usage", USAGE), ("utterance", {"speaker": "them", "text": "hi", "start": 0, "end": 1}),
                       ("turn_started", {"chars": 1, "reason": "pause"}), ("error", {"message": "agent: x"})):
        assert not card.handle(Event("another-meeting", kind, dict(data)))
    assert card.hint.text() == WAITING and card.state == NORMAL and card.mode_label.text() == "PASSIVE"
    assert card.usage.text() == "no agent turns yet" and card.transcript.toPlainText() == ""
    assert not card.busy and card.error.isHidden()


def test_utterances_go_to_the_transcript(tmp_path):
    meeting = make_meeting(tmp_path)
    card = MeetingCard(meeting)
    card.handle(event(meeting, "utterance", speaker="them", text="Why <b>retry</b> twice?", start=3.0, end=5.0))
    card.handle(event(meeting, "utterance", speaker="me", text="Let me check.", start=6.0, end=7.0))
    lines = card.transcript.toPlainText().splitlines()
    assert lines[0].endswith("them Why <b>retry</b> twice?") and lines[1].endswith("me Let me check.")


def test_buttons_drive_the_meeting(tmp_path):
    meeting = make_meeting(tmp_path, roles={"fake": {"hard": "big-model"}},
                           hotkeys={"ask_now": "ctrl+alt+space"})
    calls = []
    meeting.ask_now = lambda: calls.append("ask")
    meeting.toggle_active = lambda: calls.append("toggle")
    meeting.ask_hard = lambda: calls.append("hard")
    card = MeetingCard(meeting)
    card.ask.click()
    card.toggle.click()
    card.hard.click()
    assert calls == ["ask", "toggle", "hard"]
    assert "big-model" in card.hard.toolTip() and "ctrl+alt+space" in card.ask.toolTip()
    card.not_me.click()
    assert card.status.text() == "no alert to mark as not for me"
    meeting.last_alert = (Alert(ASKED, "PROJ-142"), 12.0)
    card.handle(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    card.not_me.click()
    assert card.state == NORMAL
    record = json.loads((meeting.folder / "false_alarms.jsonl").read_text(encoding="utf-8"))
    assert record["topic"] == "PROJ-142"


def test_bus_events_from_a_worker_thread_reach_the_card_in_the_gui_thread(tmp_path):
    bus = EventBus()
    window = make_window(tmp_path, bus)
    meeting = make_meeting(tmp_path, bus)
    card = window.add_card(meeting)
    threads = []
    handle = card.handle

    def recording(item):
        threads.append(threading.current_thread())
        return handle(item)

    card.handle = recording
    worker = threading.Thread(target=lambda: bus.publish(event(meeting, "hint", **HINT)))
    worker.start()
    worker.join()
    assert card.hint.text() == WAITING
    assert pump(lambda: card.hint.text().startswith("Say:"))
    assert threads and all(thread is threading.main_thread() for thread in threads)


def test_asked_alert_beeps_notifies_and_shows_the_banner_until_answered(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(window_module, "beep", lambda: calls.append("beep"))
    window = make_window(tmp_path, sound=True)
    monkeypatch.setattr(window, "notify", lambda text: calls.append(text))
    meeting = make_meeting(tmp_path, window.bus)
    card = window.add_card(meeting)
    window.on_event(event(meeting, "alert", level=ATTENTION, topic="PROJ-142"))
    assert calls == [] and window.banner.isHidden() and card.state == ATTENTION
    window.on_event(event(meeting, "alert", level=ASKED, topic="PROJ-142"))
    assert calls == ["beep", "Sprint review: you are being asked about PROJ-142"]
    assert not window.banner.isHidden()
    assert window.banner.title.text() == "You are being asked — Sprint review: PROJ-142"
    assert window.banner.full_line == PREPARING
    window.on_event(event(meeting, "turn_started", chars=10, reason="question"))
    assert window.banner.full_line == PREPARING
    window.on_event(event(meeting, "hint", **HINT))
    assert window.banner.full_line == "Say: We retry twice because the gateway times out."
    assert card.state == ASKED
    window.tabs.setCurrentWidget(window.setup)
    window.banner.clicked.emit()
    assert window.banner.isHidden() and card.state == NORMAL
    assert window.tabs.currentWidget() is window.cards_scroll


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
    window.add_card(meeting)
    window.on_event(event(meeting, "alert", level=ASKED, topic=""))
    assert calls == ["Sprint review: you are being asked"]
    window.on_event(event(meeting, "mode", mode="passive", reason="timeout"))
    assert window.banner.isHidden()


def test_finish_puts_the_summary_on_the_clipboard_and_shows_the_path(tmp_path):
    bus = EventBus()
    engine = FakeEngine()
    window = make_window(tmp_path, bus, engine)
    meeting = make_meeting(tmp_path, bus, engine)
    meeting.transcript.append(Utterance("them", "Should we keep the retry?", 0.0, 2.0))
    card = window.add_card(meeting)
    QGuiApplication.clipboard().setText("")
    assert window.setup.finish.isEnabled()
    window.setup.finish.click()
    assert card.finishing and not card.ask.isEnabled()
    assert pump(lambda: card.closed, timeout=10)
    assert QGuiApplication.clipboard().text() == SUMMARY
    path = meeting.folder / "summary.md"
    assert path.read_text(encoding="utf-8") == SUMMARY + "\n"
    assert not card.summary.isHidden() and str(path) in card.summary.text()
    assert card.mode_label.text() == "FINISHED"
    assert not window.setup.finish.isEnabled() and window.setup.prepare.isEnabled()
    assert window.setup.tree.isEnabled()


def test_setup_creates_the_meeting_prepares_the_brief_starts_and_finishes(tmp_path):
    me, them = tmp_path / "me.wav", tmp_path / "them.wav"
    write_wav(me, silence(0.3))
    write_wav(them, silence(0.3))
    bus = EventBus()
    engine = FakeEngine()
    window = make_window(tmp_path, bus, engine, language="en")
    assert window.setup.tree.topLevelItemCount() == 1
    assert window.setup.selected_session().id == "work-session"
    assert window.setup.fork.full_text == "Fork: Working session — work"
    assert not window.setup.finish.isEnabled()
    window.setup.name.setText("Standup")
    window.setup.review.setChecked(True)
    window.setup.files.setChecked(True)
    window.setup.me_file.setText(str(me))
    window.setup.them_file.setText(str(them))
    window.setup.prepare.click()
    card = window.current_card()
    assert card is not None and card.meeting.name == "Standup"
    assert (card.meeting.role, card.meeting.language, card.meeting.listener.language) == ("review", "en", "en")
    assert isinstance(card.meeting.source, FileAudioSource)
    assert pump(lambda: card.prepared and window.brief.toPlainText())
    assert "OrderService.cancelOrder retries twice." in window.brief.toPlainText()
    assert "##" not in window.brief.toPlainText()
    assert window.tabs.currentWidget() is window.brief_page
    assert window.brief_path.text() == str(card.meeting.folder / "brief.md")
    assert not window.setup.prepare.isEnabled() and window.setup.start.isEnabled()
    assert not window.setup.tree.isEnabled() and not window.setup.name.isEnabled()
    window.setup.start.click()
    assert card.meeting.listening and not window.setup.start.isEnabled()
    assert window.tabs.currentWidget() is window.cards_scroll
    window.setup.finish.click()
    assert pump(lambda: card.closed, timeout=30)
    assert window.setup.start.isEnabled() and window.setup.name.isEnabled()
    window.setup.prepare.click()
    assert window.current_card() is not card and window.cards == [window.current_card()]
    assert pump(lambda: window.current_card().prepared)
    window.current_card().meeting.finish()


def test_setup_reports_missing_wav_files_and_missing_session(tmp_path):
    window = make_window(tmp_path)
    assert window.setup.me_row.isHidden() and window.setup.them_row.isHidden()
    window.setup.files.setChecked(True)
    assert not window.setup.me_row.isHidden() and not window.setup.them_row.isHidden()
    window.setup.prepare.click()
    assert window.cards == [] and window.setup.message.text() == "Pick at least one WAV file (me or them)."
    window.setup.me_file.setText(str(tmp_path / "missing.wav"))
    window.setup.prepare.click()
    assert window.cards == [] and window.setup.message.text().startswith("WAV file not found")
    window.setup.tree.clearSelection()
    assert window.setup.fork.full_text == NO_SESSION
    window.setup.prepare.click()
    assert window.setup.message.text() == "Pick a working session first."


def test_start_reports_a_meeting_that_cannot_be_created_in_the_status_bar(tmp_path, monkeypatch):
    window = make_window(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("cannot create a meeting folder in X:\\meetings")
    monkeypatch.setattr(window_module, "Meeting", broken)
    window.setup.start.click()
    assert window.cards == []
    assert window.statusBar().currentMessage() == "cannot create a meeting folder in X:\\meetings"
    assert window.setup.message.text() == "cannot create a meeting folder in X:\\meetings"
    assert window.setup.start.isEnabled()


def test_brief_links_do_not_open_anything(tmp_path):
    window = make_window(tmp_path)
    assert not window.brief.openExternalLinks() and not window.brief.openLinks()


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
    assert [project.text(TITLE_COLUMN) for project in projects] == ["billing", "ContextHelper", "crm"]
    assert [project.data(TITLE_COLUMN, COUNT_ROLE) for project in projects] == ["2 sessions", "1 session", "2 sessions"]
    assert projects[0].data(TITLE_COLUMN, PATH_ROLE) == str(BILLING) and projects[0].toolTip(TITLE_COLUMN) == str(BILLING)
    assert [project.isExpanded() for project in projects] == [True, True, False]
    rows = [[project.child(n).text(TITLE_COLUMN) for n in range(project.childCount())] for project in projects]
    assert rows == [["PROJ-142 retry policy", "Ревью PR #318"], ["Setup screen"], ["Export contacts", "Старый отчёт"]]
    first = projects[0].child(0)
    assert first.text(TIME_COLUMN) == "today 22:33" and projects[1].child(0).text(TIME_COLUMN) == "yesterday 18:40"
    assert projects[2].child(1).text(TIME_COLUMN) == "1 Oct 2026"
    assert first.toolTip(TITLE_COLUMN) == "PROJ-142 retry policy\na1"
    assert tree.isColumnHidden(ENGINE_COLUMN)
    assert view.selected_session().id == "a1" and first.isSelected()
    assert view.fork.full_text == "Fork: PROJ-142 retry policy — billing"
    assert view.count.text() == "5 sessions in 3 projects"
    view.sessions_loaded(SESSIONS + [SessionInfo("other", "x1", TOOLS, "Other engine", datetime(2026, 12, 5, 8))], None)
    assert not tree.isColumnHidden(ENGINE_COLUMN) and tree.topLevelItem(1).child(0).text(ENGINE_COLUMN) == "other"
    assert view.selected_session().id == "a1"
    view.sessions_loaded([], None)
    assert tree.topLevelItemCount() == 0 and view.count.text() == "No sessions found"
    assert view.selected_session() is None and view.fork.full_text == NO_SESSION


def test_session_filter_expands_matching_projects_and_selects_a_match(tmp_path):
    view = picker(tmp_path, SESSIONS)
    billing, tools, archive = (view.tree.topLevelItem(number) for number in range(3))
    view.filter.setText("archive")
    assert billing.isHidden() and tools.isHidden() and not archive.isHidden() and archive.isExpanded()
    assert not archive.child(0).isHidden() and not archive.child(1).isHidden()
    assert view.selected_session().id == "c1"
    assert view.fork.full_text == "Fork: Export contacts — crm"
    view.filter.setText("c2")
    assert archive.child(0).isHidden() and not archive.child(1).isHidden() and view.selected_session().id == "c2"
    view.filter.setText("ОТЧЁТ")
    assert view.selected_session().id == "c2"
    view.filter.setText("retry proj-142")
    assert not billing.isHidden() and billing.child(1).isHidden() and view.selected_session().id == "a1"
    view.filter.setText("nothing like this")
    assert all(project.isHidden() for project in (billing, tools, archive)) and view.selected_session() is None
    assert view.fork.full_text == NO_SESSION
    view.filter.setText("")
    assert not any(project.isHidden() for project in (billing, tools, archive))
    assert billing.isExpanded() and tools.isExpanded() and view.selected_session().id == "a1"
    view.filter.setText("c1")
    view.filter.setText("")
    assert view.selected_session().id == "c1" and archive.isExpanded()


def test_project_rows_are_not_sessions_and_a_double_click_picks_a_session(tmp_path):
    view = picker(tmp_path, SESSIONS)
    view.resize(600, 600)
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
    arrow = QPoint(tree.indentation() // 2, tree.visualItemRect(billing).center().y())
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
    assert not billing.isExpanded() and view.selected_session().id == "a1"
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
    assert billing.isExpanded()
    point =tree.visualItemRect(tools.child(0)).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert view.selected_session().id == "b1" and not view.name.hasFocus()
    QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert view.selected_session().id == "b1" and view.name.hasFocus()
    assert view.fork.full_text == "Fork: Setup screen — ContextHelper"
    view.close()


def test_there_is_no_language_choice_and_recognition_is_automatic(tmp_path):
    window = make_window(tmp_path)
    words = ("language", "english", "auto", "ru/ua", "en only")
    texts = [button.text().lower() for button in window.setup.findChildren(QAbstractButton)]
    assert texts and not [text for text in texts if any(word in text for word in words)]
    window.setup.prepare.click()
    card = window.current_card()
    assert (card.meeting.language, card.meeting.listener.language) == ("auto", "auto")
    texts = [button.text().lower() for button in card.findChildren(QAbstractButton)]
    assert texts and not [text for text in texts if any(word in text for word in words)]
    assert pump(lambda: card.prepared)
    card.meeting.finish()


def test_missing_recognizer_shows_a_message_and_disables_start(tmp_path):
    window = make_window(tmp_path, recognizer=None, problem="OPENAI_API_KEY is not set (environment)")
    assert not window.notice.isHidden() and "OPENAI_API_KEY is not set" in window.notice.text()
    assert window.setup.prepare.isEnabled() and not window.setup.start.isEnabled()


@pytest.mark.skipif(sys.platform != "win32", reason="global hotkeys are Win32")
def test_window_hotkeys_drive_the_current_meeting_and_report_problems(tmp_path):
    window = make_window(tmp_path, hotkeys={"ask_now": "ctrl+alt+shift+f23", "launch": "ctrl+alt+l",
                                            "toggle_active": "ctrl+bogus"})
    try:
        text = window.hotkey_label.text()
        assert text.startswith("Hotkeys: ctrl+alt+shift+f23 ask")
        assert "unknown hotkey action 'launch'" in text and "unknown key 'bogus'" in text
        meeting = make_meeting(tmp_path, window.bus)
        calls = []
        meeting.ask_now = lambda: calls.append("ask")
        window.add_card(meeting)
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
    text = window.hotkey_label.text()
    assert text.startswith(f"Shortcuts in this window: {native} ask · not set: ")
    assert "unknown key 'bogus'" in text and text.endswith(GLOBAL_ONLY_ON_WINDOWS)
    assert [shortcut.key() for shortcut in window.shortcuts] == [QKeySequence("Ctrl+Alt+Q")]
    meeting = make_meeting(tmp_path, window.bus)
    calls = []
    meeting.ask_now = lambda: calls.append("ask")
    window.add_card(meeting)
    window.show()
    window.activateWindow()
    assert pump(lambda: QApplication.activeWindow() is window)
    QTest.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
    assert pump(lambda: calls == ["ask"], timeout=2)
    window.hide()


def test_window_title_shows_the_version(tmp_path):
    assert make_window(tmp_path).windowTitle() == f"ContextHelper {VERSION}"


def test_system_audio_uses_the_devices_from_the_settings(tmp_path):
    window = make_window(tmp_path)
    source = window.make_source()
    assert isinstance(source, SystemAudioSource) and (source.mic, source.them) == (None, None)
    window = make_window(tmp_path, mic_device="Headset", them_device="BlackHole 16ch")
    source = window.make_source()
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
        def __init__(self, settings, bus, engine, recognizer, problem, open_settings=None):
            built.update(engine=engine, recognizer=recognizer, problem=problem, open_settings=open_settings)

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
