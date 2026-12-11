import json
import sys
import threading
from pathlib import Path

import pytest

from contexthelper.engine import codex
from contexthelper.engine.base import EngineError, TextDelta, TurnDone
from contexthelper.engine.codex import CodexEngine
from test_engine_codex import base
from fakes import wait_for


@pytest.fixture
def streaming_engine(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    home.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("FAKE_CODEX_HOME", str(home))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "calls.jsonl"))
    host_codex = Path.home() / ".codex"
    path_is_absent = codex.path_is_absent
    monkeypatch.setattr(codex, "path_is_absent",
                        lambda path: path.parent == host_codex or path_is_absent(path))
    engine = CodexEngine(executable="unused", codex_home=home, own_threads=tmp_path / "own.txt",
                         neutral_dir=tmp_path / "neutral", idle_timeout_s=3)
    engine.command = [sys.executable, str(Path(__file__).parent / "fixtures" / "fake_codex_rpc.py")]
    return engine, project


def recorded(tmp_path):
    return [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]


def close(session):
    session.close()
    if session.archiving:
        session.archiving.join(10)


def test_fork_streams_answer_fragments_before_completion_and_reuses_the_process(streaming_engine, tmp_path):
    engine, project = streaming_engine
    session = engine.fork(base(project), "normal")
    try:
        for text in ("first", "second"):
            events = list(session.send(text))
            assert [event.text for event in events if isinstance(event, TextDelta)] == ["SAY: ", text]
            assert events[-1].text == f"SAY: {text}"
            assert isinstance(events[-1], TurnDone)
            assert events[-1].usage.output_tokens == 4
        requests = recorded(tmp_path)
        assert [x["method"] for x in requests if "method" in x].count("thread/fork") == 1
        assert len({x["pid"] for x in requests if x.get("method") == "turn/start"}) == 1
        assert session.turns == 2
    finally:
        close(session)
    assert recorded(tmp_path)[-1]["argv"] == ["archive", session.id]


def test_unverified_fork_receipt_aborts_before_sending_meeting_text(streaming_engine, tmp_path, monkeypatch):
    engine, project = streaming_engine
    monkeypatch.setenv("FAKE_CODEX_RPC_MODE", "unsafe")
    session = engine.fork(base(project), "normal")
    try:
        events = list(session.send("do not send this"))
        assert len(events) == 1 and isinstance(events[0], EngineError) and events[0].fatal
        assert all(x.get("method") != "turn/start" for x in recorded(tmp_path))
        assert engine.stopped
    finally:
        close(session)


def test_a_user_exec_rule_keeps_the_hardened_exec_path(streaming_engine, tmp_path):
    engine, project = streaming_engine
    rules = engine.home / "rules"
    rules.mkdir()
    (rules / "test.rules").write_text("# rule fixture", encoding="utf-8")
    session = engine.fork(base(project), "normal")
    try:
        events = list(session.send("hello"))
        assert isinstance(events[-1], TurnDone)
        assert recorded(tmp_path)[0]["argv"][:2] == ["exec", "--json"]
    finally:
        close(session)


def test_text_is_available_while_the_process_is_still_generating(streaming_engine, tmp_path, monkeypatch):
    engine, project = streaming_engine
    gate = tmp_path / "finish"
    monkeypatch.setenv("FAKE_CODEX_RPC_GATE", str(gate))
    session = engine.fork(base(project), "normal")
    try:
        turn = session.send("live")
        assert next(turn) == TextDelta("SAY: ")
        gate.touch()
        assert list(turn)[-1].text == "SAY: live"
    finally:
        gate.touch()
        close(session)


def test_live_output_waits_for_the_current_turn_policy(streaming_engine, tmp_path, monkeypatch):
    engine, project = streaming_engine
    monkeypatch.setenv("FAKE_CODEX_RPC_MODE", "unsafe_turn")
    session = engine.fork(base(project), "normal")
    try:
        events = list(session.send("hello"))
        assert isinstance(events[0], EngineError) and events[0].fatal
        assert "network enabled" in events[0].message and len(events) == 1
    finally:
        close(session)


@pytest.mark.parametrize("mode", ["mcp", "wrong_user"])
def test_unverified_server_config_keeps_the_hardened_exec_path(streaming_engine, tmp_path, monkeypatch, mode):
    engine, project = streaming_engine
    monkeypatch.setenv("FAKE_CODEX_RPC_MODE", mode)
    session = engine.fork(base(project), "normal")
    try:
        assert isinstance(list(session.send("hello"))[-1], TurnDone)
        requests = recorded(tmp_path)
        assert any(x.get("argv", [])[:2] == ["exec", "--json"] for x in requests)
        assert not any(x.get("method") == "thread/fork" for x in requests)
    finally:
        close(session)


def test_cancellation_archives_a_fork_announced_before_its_reply(streaming_engine, tmp_path, monkeypatch):
    engine, project = streaming_engine
    monkeypatch.setenv("FAKE_CODEX_RPC_MODE", "cancel")
    session = engine.fork(base(project), "normal")
    worker = threading.Thread(target=lambda: list(session.send("hello")))
    worker.start()
    try:
        assert wait_for(lambda: session.id, timeout=1.5)
    finally:
        close(session)
        worker.join(10)
    assert not worker.is_alive()
    requests = recorded(tmp_path)
    assert requests[-1]["argv"] == ["archive", session.id]
    assert not any(x.get("argv", [])[:2] == ["exec", "--json"] for x in requests)
