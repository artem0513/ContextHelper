import json
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from contexthelper.engine import codex
from contexthelper.engine.base import EngineError, SessionInfo, TextDelta, TurnDone
from contexthelper.engine.checks import CODEX_API_KEY, CODEX_MISSING, CODEX_SIGNED_IN, CODEX_SIGNED_OUT, check_codex
from contexthelper.engine.claude_code import SECRET_PATHS
from contexthelper.engine.codex import CodexEngine, unsafe_policy

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_codex.py"
BASE = "01a20000-0000-7000-8000-000000000001"
NO_SUBAGENTS = codex.NO_SUBAGENTS


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "codex-home"
    path.mkdir()
    monkeypatch.setenv("FAKE_CODEX_HOME", str(path))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.delenv("FAKE_CODEX_MODE", raising=False)
    for name in codex.API_ENV:
        monkeypatch.setenv(name, "must-not-reach-codex")
    return path


@pytest.fixture
def engine(tmp_path, home, monkeypatch):
    made = CodexEngine(models={"review": "gpt-strong", "normal": "gpt-quick"}, executable="unused", codex_home=home,
                       own_threads=tmp_path / "codex-threads.txt", neutral_dir=tmp_path / "assistant")
    made.command = [sys.executable, str(FAKE)]
    monkeypatch.setattr(made, "server_args", lambda *args: None)
    return made


@pytest.fixture
def calls(tmp_path):
    def read():
        path = tmp_path / "calls.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return read


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


def base(repo) -> SessionInfo:
    return SessionInfo("codex", BASE, repo, "work on db.py", datetime.now())


def run(session, text="hello", images=()):
    events = list(session.send(text, images))
    done = [event for event in events if isinstance(event, TurnDone)]
    errors = [event for event in events if isinstance(event, EngineError)]
    return events, (done[0] if done else None), errors


def config_values(argv: list[str]) -> list[str]:
    return [argv[index + 1] for index, arg in enumerate(argv) if arg == "-c"]


def disabled(argv: list[str]) -> list[str]:
    return [argv[index + 1] for index, arg in enumerate(argv) if arg == "--disable"]


def test_a_fork_runs_hardened_answers_with_its_last_message_and_the_next_turn_continues_it(engine, calls, repo,
                                                                                          tmp_path):
    session = engine.fork(base(repo), "review")
    events, done, errors = run(session, "what does retry do?")
    assert errors == [] and done.text == "reply 1: what does retry do?"
    assert [event.text for event in events if isinstance(event, TextDelta)] == [done.text]  # not "I'll look at it."
    assert (done.usage.input_tokens, done.usage.cache_read_tokens, done.usage.model) == (200, 1000, "gpt-strong")
    call = calls()[0]
    argv = call["argv"]
    assert argv[:2] == ["exec", "--json"] and argv[-3:] == ["fork", BASE, "-"] and call["prompt"] == "what does retry do?"
    assert {"--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"} <= set(argv)
    assert argv[argv.index("-C") + 1] == str(repo) and argv[argv.index("-m") + 1] == "gpt-strong"
    settings = config_values(argv)
    assert {'approval_policy="never"', 'web_search="disabled"', 'model_reasoning_effort="medium"', NO_SUBAGENTS,
            f'default_permissions="{codex.PROFILE}"', f"permissions.{codex.PROFILE}.network={{enabled=false}}"} \
        <= set(settings)
    filesystem = next(value for value in settings if value.startswith(f"permissions.{codex.PROFILE}.filesystem="))
    assert '":root"="read"' in filesystem and '"~/.ssh"="deny"' in filesystem and '"~/.codex"="deny"' in filesystem
    assert '"**/.env"="deny"' in filesystem and '"write"' not in filesystem
    assert f'"{tmp_path.as_posix()}/**/.env"="deny"' in filesystem  # the projects next to this one too
    assert f'"glob_scan_max_depth"={codex.GLOB_SCAN_DEPTH}' in filesystem
    assert disabled(argv) == list(codex.OFF_FEATURES)  # a fork keeps the tools that read its code
    assert call["api_env"] == []  # the subscription, never the OpenAI key meant for speech
    assert session.id in engine.own_threads_file.read_text(encoding="utf-8").split() and session.turns == 1
    _, done, _ = run(session, "and again?")
    assert done.text == "reply 2: and again?" and calls()[1]["argv"][-3:] == ["resume", session.id, "-"]
    assert session.turns == 2


def test_a_fork_whose_recorded_policy_is_not_read_only_is_stopped_before_its_answer(engine, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "unsafe")
    session = engine.fork(base(repo), "review")
    events, done, errors = run(session)
    assert done is None and not any(isinstance(event, TextDelta) for event in events)
    assert errors[0].fatal and "network enabled" in errors[0].message and session.dead
    assert run(session)[2][0].fatal


@pytest.mark.parametrize("context, problem", [
    ({"approval_policy": "on-request"}, "approval policy on-request"),
    ({"approval_policy": "never", "sandbox_policy": {"type": "workspace-write"}}, "sandbox workspace-write"),
    ({"approval_policy": "never", "sandbox_policy": {"type": "read-only"}, "active_permission_profile": None},
     "another permission profile"),
    ({"approval_policy": "never", "sandbox_policy": {"type": "read-only"},
      "active_permission_profile": {"id": codex.PROFILE},
      "permission_profile": {"network": "restricted", "file_system": {"entries": [{"access": "write"}]}}},
     "it may write files"),
    ({"approval_policy": "never", "sandbox_policy": {"type": "read-only"},
      "active_permission_profile": {"id": codex.PROFILE},
      "permission_profile": {"network": "restricted", "file_system": {"entries": [{"access": "read"}]}}}, ""),
])
def test_the_policy_check_names_what_is_wrong(context, problem):
    assert unsafe_policy(context) == problem


def test_a_failed_turn_says_why_and_only_a_fork_that_never_started_is_fatal(engine, repo, monkeypatch):
    session = engine.fork(base(repo), "review")
    run(session)
    monkeypatch.setenv("FAKE_CODEX_MODE", "fail")
    _, done, errors = run(session)
    assert done is None and errors[0].message == "codex: usage limit reached" and not errors[0].fatal
    monkeypatch.setenv("FAKE_CODEX_MODE", "crash")
    _, done, errors = run(engine.fork(base(repo), "review"))
    assert done is None and errors[0].fatal and "could not reach the model" in errors[0].message


def test_a_cli_that_lingers_after_its_answer_is_stopped_in_the_background(engine, repo, monkeypatch):
    session = engine.fork(base(repo), "review")
    assert run(session)[1].text == "reply 1: hello"
    monkeypatch.setenv("FAKE_CODEX_MODE", "linger")
    subprocesses = []
    popen = codex.subprocess.Popen

    def capture(*args, **kwargs):
        process = popen(*args, **kwargs)
        subprocesses.append(process)
        return process

    monkeypatch.setattr(codex.subprocess, "Popen", capture)
    try:
        _, done, errors = run(session)
        assert errors == [] and done.text == "reply 2: hello"
        assert subprocesses[0].poll() is None
    finally:
        session.close()
        session.archiving.join(10)
    assert subprocesses[0].poll() is not None


def test_a_cli_that_goes_quiet_is_stopped_with_a_message(engine, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "silent")
    engine.idle_timeout_s = 1
    _, done, errors = run(engine.fork(base(repo), "review"))
    assert done is None and errors[0].message == "codex: codex sent nothing for 1 s" and not errors[0].fatal


@pytest.mark.parametrize("method, args", [("send", ()), ("ask_once", ("hard",))])
def test_closing_a_lazy_fork_prevents_its_cli_from_launching(engine, calls, repo, method, args):
    session = engine.fork(base(repo), "review")
    pending = getattr(session, method)("Generate meeting agenda.", *args)
    session.close()  # cancelled before the worker started iterating the generator
    try:
        events = list(pending)
        assert events == [EngineError("The Codex session was stopped.", fatal=True)]
        assert calls() == []
    finally:
        if session.id:
            session.close()
            session.archiving.join(10)


def test_cancelling_a_fork_before_process_creation_prevents_its_launch(engine, calls, repo, monkeypatch):
    session = engine.fork(base(repo), "review")
    command = session.command

    def cancel_during_setup():
        session.close()
        return command()

    monkeypatch.setattr(session, "command", cancel_during_setup)
    _, done, errors = run(session)
    assert done is None and errors == [EngineError("The Codex session was stopped.", fatal=True)]
    assert calls() == []


def test_cancelling_during_first_policy_check_does_not_stop_codex(engine, repo, monkeypatch):
    session = engine.fork(base(repo), "review")
    verify = engine.unsafe_thread

    def archived_rollout(thread_id):
        session.close()
        session.archiving.join(10)
        engine.session_file(thread_id).unlink()  # the real Codex archive moves this file
        return verify(thread_id)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "unsafe_thread", archived_rollout)
        _, done, errors = run(session)
    assert done is None and errors == [EngineError("The Codex session was stopped.", fatal=True)]
    assert run(engine.fork(base(repo), "review"))[1] is not None


def test_screenshots_are_named_in_the_text_because_codex_cannot_be_shown_them(engine, calls, repo):
    run(engine.fork(base(repo), "review"), "what is on the screen?", images=[b"png-1", b"png-2"])
    call = calls()[0]
    assert call["prompt"].startswith("[The owner attached 2 screenshot(s)") and "--image" not in call["argv"]
    assert call["prompt"].endswith("what is on the screen?")


def test_ask_once_forks_the_meeting_fork_without_saving_it(engine, calls, repo):
    session = engine.fork(base(repo), "review")
    run(session)
    events = list(session.ask_once("is this right?", "hard"))
    assert next(event for event in events if isinstance(event, TurnDone)).text == "reply 2: is this right?"
    argv = calls()[1]["argv"]
    assert argv[-3:] == ["fork", session.id, "-"] and "--ephemeral" in argv
    assert 'model_reasoning_effort="high"' in config_values(argv)
    assert engine.own_threads_file.read_text(encoding="utf-8").split() == [session.id]


def test_oneshot_and_a_general_session_run_in_the_empty_folder(engine, calls, tmp_path, monkeypatch):
    assert engine.oneshot("summarise", "normal") == "reply 1: summarise"
    oneshot = calls()[0]
    assert "--ephemeral" in oneshot["argv"] and oneshot["argv"][-1] == "-"
    assert Path(oneshot["argv"][oneshot["argv"].index("-C") + 1]) == tmp_path / "assistant"
    general = engine.new_session("normal")
    run(general, "remember 41")
    _, done, _ = run(general, "which number?")
    assert done.text == "reply 2: which number?" and calls()[2]["argv"][-3:] == ["resume", general.id, "-"]
    for call in calls()[:3]:  # without a working session nothing may run: what people say could ask for any file
        assert disabled(call["argv"]) == list(codex.OFF_FEATURES + codex.RUN_FEATURES)
        assert NO_SUBAGENTS in config_values(call["argv"])
    assert general.id in engine.own_threads_file.read_text(encoding="utf-8").split()  # never offered as a session
    monkeypatch.setenv("FAKE_CODEX_MODE", "fail")
    with pytest.raises(RuntimeError, match="usage limit reached"):
        engine.oneshot("again", "normal")


def test_a_closed_meeting_fork_leaves_the_codex_list_and_comes_back_when_the_meeting_resumes(engine, calls, repo,
                                                                                             home, monkeypatch):
    session = engine.fork(base(repo), "review")
    run(session)
    session.close()
    session.archiving.join(10)
    assert (home / "archived.txt").read_text(encoding="utf-8").split() == [session.id]
    monkeypatch.setenv("FAKE_CODEX_ARCHIVE_DELAY", "1")
    again = engine.resume(base(repo), session.id, "review")
    run(again)
    again.close()  # still archiving when the meeting resumes it: the unarchive waits for that
    again = engine.resume(base(repo), session.id, "review")
    _, done, errors = run(again, "where were we?")
    assert errors == [] and done.text == "reply 3: where were we?"
    assert [call["argv"][:2] for call in calls()[-3:]] == [["archive", session.id], ["unarchive", session.id],
                                                             ["exec", "--json"]]


def test_closing_while_unarchiving_keeps_the_own_thread_archived(engine, calls, repo, home, monkeypatch):
    session = engine.fork(base(repo), "review")
    assert run(session)[1] is not None
    session.close()
    session.archiving.join(10)
    resumed = engine.resume(base(repo), session.id, "review")
    unarchive = engine.unarchive

    def cancel_during_unarchive(thread_id):
        resumed.close()
        if resumed.archiving is not None:
            resumed.archiving.join(10)
        unarchive(thread_id)

    monkeypatch.setattr(engine, "unarchive", cancel_during_unarchive)
    _, done, errors = run(resumed)
    assert done is None and errors == [EngineError("The Codex session was stopped.", fatal=True)]
    resumed.archiving.join(10)
    assert (home / "archived.txt").read_text(encoding="utf-8").split() == [session.id]
    assert [call["argv"][0] for call in calls()] == ["exec", "archive", "unarchive", "archive"]


def write_threads(home: Path, rows: list[tuple]) -> None:
    connection = sqlite3.connect(home / "state_5.sqlite")
    connection.execute("CREATE TABLE threads (id TEXT, cwd TEXT, name TEXT, title TEXT, first_user_message TEXT, "
                       "updated_at INTEGER, source TEXT, archived INTEGER)")
    connection.executemany("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    connection.commit()
    connection.close()


def test_sessions_come_from_the_codex_thread_list(engine, home):
    now = int(time.time())
    engine.remember_thread("fork-1")
    write_threads(home, [
        ("app-1", "\\\\?\\D:\\work\\repo", "Fix the retry", "first words", "first words", now - 60, "vscode", 0),
        ("cli-1", "D:\\work\\other", "", "", "  run the   tests ", (now - 120) * 1000, "cli", 0),
        ("script-1", "D:\\work\\repo", "", "", "a script", now - 30, "exec", 0),
        ("old-1", "D:\\work\\repo", "Done", "", "", now - 10, "vscode", 1),
        ("fork-1", "D:\\work\\repo", "", "", "meeting rules", now - 5, "vscode", 0),
        ("sub-1", "D:\\work\\repo", "", "", "subagent", now - 5, '{"subagent": {}}', 0)])
    listed = engine.list_sessions()
    assert [(s.id, str(s.project_dir), s.title) for s in listed] == [
        ("app-1", "D:\\work\\repo", "Fix the retry"), ("cli-1", "D:\\work\\other", "run the tests")]
    assert listed[1].updated == datetime.fromtimestamp(now - 120)
    assert [s.id for s in engine.list_sessions(include_headless=True)] == ["script-1", "app-1", "cli-1"]


def test_without_a_readable_thread_list_the_session_files_are_read(engine, home):
    (home / "state_5.sqlite").write_text("not a database", encoding="utf-8")
    sessions = home / "sessions" / "2026" / "12" / "10"
    sessions.mkdir(parents=True)
    (home / codex.THREAD_NAMES).write_text(json.dumps({"id": "app-2", "thread_name": "Named in the app"}) + "\n",
                                           encoding="utf-8")
    for thread_id, source in (("app-2", "vscode"), ("app-3", "vscode"), ("script-2", "exec")):
        lines = [{"type": "session_meta", "payload": {"id": thread_id, "cwd": "D:\\work\\repo", "source": source}},
                 {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                     {"type": "input_text", "text": "# AGENTS.md instructions for D:\\work"},
                     {"type": "input_text", "text": "<environment_context>...</environment_context>"}]}},
                 {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                     {"type": "input_text", "text": f"request of {thread_id}"}]}}]
        (sessions / f"rollout-2026-12-10T10-00-00-{thread_id}.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    titles = {s.id: s.title for s in engine.list_sessions()}
    assert titles == {"app-2": "Named in the app", "app-3": "request of app-3"}


def test_models_come_from_the_settings_else_from_the_owners_codex_config(home, tmp_path):
    (home / "config.toml").write_text('model = "gpt-owner"\nservice_tier = "priority"\n[windows]\nsandbox = "unelevated"\n',
                                      encoding="utf-8")
    engine = CodexEngine(models={"hard": "gpt-big", "normal": ""}, executable="unused", codex_home=home)
    assert engine.models == {"review": "gpt-owner", "normal": "gpt-owner", "filter": "gpt-owner", "hard": "gpt-big"}
    args = engine.exec_args(tmp_path, "gpt-owner", "low", tmp_path)
    assert 'service_tier="priority"' in config_values(args)
    if codex.WINDOWS:  # the profile was measured to hold only in the elevated sandbox, whatever the owner uses
        assert 'windows.sandbox="elevated"' in config_values(args)
    bare = CodexEngine(executable="unused", codex_home=tmp_path / "none")
    assert "-m" not in bare.exec_args(tmp_path, "", "low", tmp_path) and bare.models["review"] == ""


def test_codex_is_found_on_the_path_first(monkeypatch):
    monkeypatch.setattr(codex.shutil, "which", lambda name: "C:/tools/codex.exe" if name == "codex" else None)
    assert codex.find_codex() == "C:/tools/codex.exe"


@pytest.mark.parametrize("status, ready, text", [
    ("Logged in using ChatGPT", True, CODEX_SIGNED_IN),
    ("Logged in using an API key - sk-...", False, CODEX_API_KEY),
    ("Not logged in", False, CODEX_SIGNED_OUT)])
def test_the_setup_check_wants_codex_signed_in_with_chatgpt(status, ready, text):
    class Result:
        stdout, stderr = status, ""
    found = check_codex(find=lambda: "codex", run=lambda args: Result())
    assert (found.ready, found.text) == (ready, text)
    assert check_codex(find=lambda: None).text == CODEX_MISSING


def test_after_one_session_was_not_read_only_codex_does_not_run_again(engine, calls, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "unsafe")
    run(engine.fork(base(repo), "review"))
    monkeypatch.delenv("FAKE_CODEX_MODE")
    for session in (engine.fork(base(repo), "review"), engine.new_session("normal")):
        _, done, errors = run(session)
        assert done is None and errors[0].fatal and "network enabled" in errors[0].message
    with pytest.raises(RuntimeError, match="Codex was stopped"):
        engine.oneshot("hello", "filter")
    assert len(calls()) == 1


def test_every_place_the_claude_fork_keeps_from_reading_is_kept_from_codex_too():
    homes, files = codex.home_secrets(), codex.secret_files()
    assert "~/.codex" in homes and not any("*" in path for path in homes)
    for path in SECRET_PATHS:
        if path.startswith(codex.ANYWHERE):
            assert "**/" + path[len(codex.ANYWHERE):] in files, path
        else:
            covered = codex.HOME_FILE_PATTERNS.get(path) or (path.removesuffix("/**"),)
            assert set(covered) <= set(homes), path


def test_the_patterns_reach_the_folder_around_the_project_but_never_a_drive_or_the_home_folder(tmp_path):
    home = Path.home()
    assert codex.scan_folder(tmp_path / "work" / "repo") == (tmp_path / "work").absolute()
    assert codex.scan_folder(Path(Path.cwd().anchor) / "repo") is None
    assert codex.scan_folder(home / "repo") is None
    assert codex.scan_folder(home.parent / "repo") is None
    assert codex.scan_folder(None) is None


def test_the_cli_is_looked_up_again_when_the_store_app_was_updated(tmp_path, monkeypatch):
    engine = CodexEngine(executable=str(tmp_path / "old" / "codex.exe"), codex_home=tmp_path)
    new = tmp_path / "new" / "codex.exe"
    new.parent.mkdir()
    new.write_text("", encoding="utf-8")
    monkeypatch.setattr(codex, "find_codex", lambda: str(new))
    assert engine.cli() == [str(new)]
    assert codex.package_version("OpenAI.Codex_26.1204.1.0_x64__x") > \
        codex.package_version("OpenAI.Codex_26.999.9.0_x64__x")


def test_closing_a_session_stops_its_one_off_question(engine, repo, monkeypatch):
    session = engine.fork(base(repo), "review")
    run(session)
    monkeypatch.setenv("FAKE_CODEX_MODE", "silent")
    results = []
    asking = threading.Thread(target=lambda: results.extend(session.ask_once("hard one", "hard")))
    asking.start()
    deadline = time.monotonic() + 10
    while not (session.children and session.children[0].process) and time.monotonic() < deadline:
        time.sleep(0.05)
    session.close()
    asking.join(10)
    assert not asking.is_alive() and isinstance(results[-1], EngineError)


def test_a_codex_that_does_not_start_is_not_ready():
    def broken(args):
        raise OSError("bad image")
    found = check_codex(find=lambda: "codex", run=broken)
    assert not found.ready and "does not start" in found.text


def test_the_newest_store_codex_is_used_and_a_broken_package_key_is_skipped(tmp_path, monkeypatch):
    import types
    roots = {}
    for name in ("OpenAI.Codex_26.999.9.0_x64__a", "OpenAI.Codex_26.1204.1.0_x64__b"):
        cli = tmp_path / name / codex.PACKAGE_CLI
        cli.parent.mkdir(parents=True)
        cli.write_text("", encoding="utf-8")
        roots[name] = str(tmp_path / name)
    names = ["Other.App_1.0_x64__c", "OpenAI.Codex_27.1.0.0_x64__broken", *roots]

    class Key:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def open_key(parent, name):
        return Key(name)

    def enum_key(key, index):
        if index >= len(names):
            raise OSError("no more")
        return names[index]

    def query(key, value):
        if key.name not in roots:
            raise OSError("no PackageRootFolder")
        return roots[key.name], 1
    fake = types.SimpleNamespace(HKEY_CURRENT_USER=0, OpenKey=open_key, EnumKey=enum_key, QueryValueEx=query)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert codex.store_codex() == str(tmp_path / "OpenAI.Codex_26.1204.1.0_x64__b" / codex.PACKAGE_CLI)
