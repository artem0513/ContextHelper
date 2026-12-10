import base64
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from contexthelper.engine import claude_code
from contexthelper.engine.base import EngineError, LimitInfo, LimitUpdate, SessionInfo, TextDelta, TurnDone, Usage
from contexthelper.engine.claude_code import (FORK_TOOLS, ClaudeCodeEngine, last_cost, parse_limit, unsafe_start,
                                              user_content)

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"
GIT_READ = ["Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)", "Bash(git blame:*)"]
DENIED_TOOLS = ["Write", "Edit", "NotebookEdit", "Bash(git *--output*)", "Bash(git *--ext-diff*)",
                "Bash(git *--no-index*)", "Bash(git *--contents*)"]
SECRETS = ["~/.contexthelper/**", "~/.ssh/**", "~/.claude/**", "~/.codex/**", "~/.aws/**", "~/.azure/**", "~/.gnupg/**", "~/.kube/**",
           "~/.docker/**", "~/.config/gh/**", "~/.config/gcloud/**", "~/AppData/Roaming/GitHub CLI/**",
           "~/AppData/Roaming/gcloud/**", "~/.git-credentials", "~/.netrc", "~/.npmrc", "~/.pypirc", "~/.nuget/**",
           "~/AppData/Roaming/NuGet/**", "~/.m2/settings*.xml", "~/.gradle/gradle.properties", "~/.cargo/credentials*",
           "~/.terraform.d/**", "//**/.env",
           "//**/*.env", "//**/.env.*", "//**/secrets.*", "//**/*.pem", "//**/*.key", "//**/*.pfx", "//**/*.p12",
           "//**/id_rsa*", "//**/id_ed25519*"]
DENIED = DENIED_TOOLS + [f"Read({path})" for path in SECRETS]
PROVIDER_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "OPENAI_API_KEY")


def write_jsonl(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records), encoding="utf-8")
    return path


def values(argv: list[str], name: str) -> list[str]:
    start = argv.index(name) + 1
    end = next((i for i in range(start, len(argv)) if argv[i].startswith("--")), len(argv))
    return argv[start:end]


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


@pytest.fixture
def engine(tmp_path, repo, monkeypatch):
    projects = tmp_path / "projects"
    write_jsonl(projects / "C--work-repo" / "base-1.jsonl", [
        {"type": "user", "cwd": str(repo), "message": {"role": "user", "content": "work on db.py"}},
        {"type": "cost-state", "sessionId": "base-1", "totalCostUSD": 1.5},
        {"type": "cost-state", "sessionId": "base-1", "totalCostUSD": 2.0}])
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_TURNS", str(tmp_path / "turns.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_PROJECTS", str(projects))
    for name in PROVIDER_ENV:
        monkeypatch.setenv(name, "must-not-reach-claude")
    monkeypatch.delenv("FAKE_CLAUDE_MODE", raising=False)
    engine = ClaudeCodeEngine(projects_dir=projects, forks_file=tmp_path / "forks.txt",
                              neutral_dir=tmp_path / "assistant")
    engine.command = [sys.executable, str(FAKE)]
    return engine


@pytest.fixture
def calls(tmp_path):
    def read():
        return [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    return read


@pytest.fixture
def turns(tmp_path):
    def read():
        return [json.loads(line) for line in (tmp_path / "turns.jsonl").read_text(encoding="utf-8").splitlines()]
    return read


@pytest.fixture
def fork(engine, repo):
    sessions = []

    def make(role="normal"):
        session = engine.fork(SessionInfo("claude", "base-1", repo, "work on db.py", datetime.now()), role)
        sessions.append(session)
        return session
    yield make
    for session in sessions:
        session.close()


def test_fork_runs_in_the_project_with_read_only_tools_and_no_mcp_hooks_or_api_key(fork, calls, repo):
    session = fork()
    list(session.send("hello"))
    call = calls()[0]
    argv = call["argv"]
    assert argv[:8] == ["-p", "--resume", "base-1", "--fork-session", "--session-id", session.id, "--model", "sonnet"]
    assert values(argv, "--tools") == ["Read,Grep,Glob,Bash"]
    assert values(argv, "--allowedTools") == ["Read", "Grep", "Glob"] + GIT_READ
    assert values(argv, "--disallowedTools") == DENIED
    assert values(argv, "--permission-mode") == ["dontAsk"]
    assert values(argv, "--permission-prompts") == ["none"]
    assert values(argv, "--setting-sources") == ["user"]
    assert "--strict-mcp-config" in argv and values(argv, "--mcp-config") == ['{"mcpServers":{}}']
    assert json.loads(values(argv, "--settings")[0]) == {"disableAllHooks": True}
    assert values(argv, "--input-format") == ["stream-json"] and values(argv, "--output-format") == ["stream-json"]
    assert "--verbose" in argv and "--include-partial-messages" in argv
    granted = [arg for arg in argv if arg not in DENIED]
    assert not [arg for arg in granted if any(word in arg for word in
                                              ("Write", "Edit", "mcp__", "bypass", "dangerously", "acceptEdits"))]
    assert "hello" not in argv
    assert Path(call["cwd"]) == repo
    assert call["env"] == dict.fromkeys(PROVIDER_ENV)


def test_send_streams_text_then_turn_done_with_usage_and_per_turn_cost(fork, calls):
    session = fork()
    events = list(session.send("hello"))
    assert [type(event) for event in events] == [TextDelta, TextDelta, LimitUpdate, TurnDone]
    assert "".join(event.text for event in events[:2]) == "reply 1: hello"
    assert events[2].info == LimitInfo("seven_day", 0.9, datetime.fromtimestamp(1796684400), "allowed_warning")
    assert events[3] == TurnDone("reply 1: hello", Usage(3, 7, 100, 20, 0.25, "claude-fake-1"), [])
    assert session.model == "claude-fake-1"
    second = list(session.send("please create a file"))[-1]
    assert second.text == "reply 2: please create a file"
    assert second.usage.cost_usd == 0.25
    assert second.denied_tools == ["Bash"]
    assert len(calls()) == 1


def image_block(data: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.b64encode(data).decode("ascii")}}


def test_user_content_is_plain_text_or_images_first_then_text():
    assert user_content("hello") == "hello"
    assert user_content("hello", []) == "hello"
    assert user_content("which line?", [b"\x89PNG one", b"\x89PNG two"]) == [
        image_block(b"\x89PNG one"), image_block(b"\x89PNG two"), {"type": "text", "text": "which line?"}]


def test_send_with_images_writes_image_blocks_and_text_only_turns_stay_plain(fork, turns):
    session = fork()
    events = list(session.send("why this line?", [b"\x89PNG shot"]))
    assert events[-1].text == "reply 1: why this line? [1 images]"
    assert list(session.send("and now?"))[-1].text == "reply 2: and now?"
    assert [turn["content"] for turn in turns()] == [
        [image_block(b"\x89PNG shot"), {"type": "text", "text": "why this line?"}], "and now?"]


def test_ask_once_passes_the_images_to_the_child(fork, turns):
    session = fork()
    list(session.send("hello"))
    events = list(session.ask_once("look", "hard", [b"\x89PNG a"]))
    assert events[-1].text == "reply 1: look [1 images]"
    assert turns()[-1]["content"] == [image_block(b"\x89PNG a"), {"type": "text", "text": "look"}]
    assert turns()[-1]["session"] != session.id


def test_parse_limit_reads_kind_utilization_reset_and_status():
    info = parse_limit({"status": "rejected", "resetsAt": 1796684400, "rateLimitType": "five_hour",
                        "utilization": 1.0, "overageStatus": "rejected"})
    assert info == LimitInfo("five_hour", 1.0, datetime.fromtimestamp(1796684400), "rejected")
    assert parse_limit({"status": "allowed"}) == LimitInfo("", None, None, "allowed")


def test_second_send_during_a_turn_is_rejected(fork):
    session = fork()
    first = session.send("one")
    assert isinstance(next(first), TextDelta)
    with pytest.raises(RuntimeError):
        next(session.send("two"))
    assert list(first)[-1].text == "reply 1: one"
    assert list(session.send("three"))[-1].text == "reply 2: three"


def test_abandoned_turn_does_not_leak_into_the_next_one(fork):
    session = fork()
    first = session.send("one")
    next(first)
    first.close()
    events = list(session.send("two"))
    assert "".join(event.text for event in events if isinstance(event, TextDelta)) == "reply 2: two"
    assert events[-1].text == "reply 2: two"


@pytest.mark.parametrize("mode, expected", [("die", "claude exited (code 3): boom: lost connection"),
                                            ("exit", "claude exited (code 1): No conversation found")])
def test_process_death_gives_engine_error(fork, monkeypatch, mode, expected):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    session = fork()
    events = list(session.send("hello"))
    assert len(events) == 1 and isinstance(events[0], EngineError) and events[0].fatal
    assert events[0].message.startswith(expected)
    again = list(session.send("again"))
    assert len(again) == 1 and again[0].fatal and again[0].message.startswith(expected)


def test_a_turn_with_no_events_times_out_stops_the_process_and_the_session_stays_dead(fork, monkeypatch, engine):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    engine.idle_timeout_s = 0.5
    session = fork()
    started = time.monotonic()
    events = list(session.send("hello"))
    assert time.monotonic() - started < 10
    assert len(events) == 1 and events[0].fatal
    assert events[0].message.startswith("claude sent nothing for 0.5 s")
    assert session.process.poll() is not None
    again = list(session.send("again"))
    assert len(again) == 1 and again[0].fatal and again[0].message.startswith("claude exited")


def test_error_result_gives_engine_error(fork, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    session = fork()
    events = list(session.send("hello"))
    assert events[-1] == EngineError("model overloaded")
    assert not events[-1].fatal
    assert session.turns == 0


def test_assistant_text_is_used_when_there_are_no_partial_messages(fork, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "nopartial")
    events = list(fork().send("hello"))
    assert [event for event in events if isinstance(event, TextDelta)] == [TextDelta("reply 1: hello")]


def test_ask_once_forks_the_fork_on_the_role_model_and_leaves_the_main_fork_running(fork, calls):
    session = fork()
    list(session.send("hello"))
    events = list(session.ask_once("hard question", "hard"))
    assert events[-1] == TurnDone("reply 1: hard question", Usage(3, 7, 100, 20, 0.25, "claude-fake-1"), [])
    child = calls()[1]["argv"]
    assert child[:4] == ["-p", "--resume", session.id, "--fork-session"]
    assert values(child, "--model") == ["opus"]
    assert "--no-session-persistence" in child
    assert values(child, "--tools") == ["Read,Grep,Glob,Bash"]
    assert values(child, "--allowedTools") == ["Read", "Grep", "Glob"] + GIT_READ
    assert values(child, "--disallowedTools") == DENIED
    assert values(child, "--setting-sources") == ["user"]
    assert session.process.poll() is None
    assert list(session.send("after"))[-1].text == "reply 2: after"


def test_ask_once_before_the_first_turn_forks_the_working_session(fork, calls):
    session = fork()
    assert list(session.ask_once("quick", "filter"))[-1].text == "reply 1: quick"
    assert calls()[0]["argv"][:3] == ["-p", "--resume", "base-1"]


def test_oneshot_has_no_tools_no_session_and_runs_in_an_empty_folder(engine, calls, repo, monkeypatch):
    assert engine.oneshot("summarise this", "filter") == "summary of 14 chars"
    call = calls()[0]
    argv = call["argv"]
    assert argv[:3] == ["-p", "--model", "haiku"]
    assert "--no-session-persistence" in argv and "--resume" not in argv
    assert values(argv, "--tools") == [""]
    assert values(argv, "--setting-sources") == ["user"]
    assert "--strict-mcp-config" in argv and values(argv, "--mcp-config") == ['{"mcpServers":{}}']
    assert json.loads(values(argv, "--settings")[0]) == {"disableAllHooks": True}
    assert values(argv, "--output-format") == ["json"]
    assert call["stdin"] == "summarise this"
    assert call["files"] == [] and Path(call["cwd"]) == engine.neutral_folder and not any(engine.neutral_folder.iterdir())
    assert call["env"] == dict.fromkeys(PROVIDER_ENV)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    with pytest.raises(RuntimeError):
        engine.oneshot("summarise this", "filter")


def test_new_session_has_no_history_no_tools_no_saved_session_and_runs_in_an_empty_folder(engine, calls, repo,
                                                                                          tmp_path):
    session = engine.new_session("filter")
    try:
        events = list(session.send("hello"))
        assert events[-1] == TurnDone("reply 1: hello", Usage(3, 7, 100, 20, 0.25, "claude-fake-1"), [])
        second = list(session.send("and now?"))[-1]
        assert second.text == "reply 2: and now?" and second.usage.cost_usd == 0.25
    finally:
        session.close()
    assert len(calls()) == 1
    call = calls()[0]
    argv = call["argv"]
    assert argv[:3] == ["-p", "--model", "haiku"]
    assert not {"--resume", "--fork-session", "--session-id", "--allowedTools", "--disallowedTools"} & set(argv)
    assert "--no-session-persistence" in argv and values(argv, "--tools") == [""]
    assert values(argv, "--setting-sources") == ["user"]
    assert "--strict-mcp-config" in argv and values(argv, "--mcp-config") == ['{"mcpServers":{}}']
    assert json.loads(values(argv, "--settings")[0]) == {"disableAllHooks": True}
    assert values(argv, "--input-format") == ["stream-json"] and values(argv, "--output-format") == ["stream-json"]
    assert call["files"] == [] and Path(call["cwd"]) == engine.neutral_folder and not any(engine.neutral_folder.iterdir())
    assert call["env"] == dict.fromkeys(PROVIDER_ENV)
    assert not (tmp_path / "forks.txt").exists()
    assert session.process.poll() is not None


def test_ask_once_on_a_new_session_starts_another_new_session_on_the_role_model(engine, calls):
    session = engine.new_session("normal")
    try:
        list(session.send("hello"))
        events = list(session.ask_once("rules and context", "hard", [b"\x89PNG a"]))
        assert events[-1].text == "reply 1: rules and context [1 images]"
        child = calls()[1]
        assert child["argv"][:3] == ["-p", "--model", "opus"] and "--resume" not in child["argv"]
        assert values(child["argv"], "--tools") == [""] and "--no-session-persistence" in child["argv"]
        assert Path(child["cwd"]) == engine.neutral_folder
        assert session.process.poll() is None
        assert list(session.send("after"))[-1].text == "reply 2: after"
    finally:
        session.close()


def test_close_ends_the_process(fork):
    session = fork()
    session.close()
    assert session.process.poll() is not None


class StuckProcess:
    def __init__(self, real, killable):
        self.real = real
        self.stdin = real.stdin
        self.killable = killable
        self.calls = []
        self.pid = real.pid

    def poll(self):
        return None

    def wait(self, timeout=None):
        if self.killable and "kill" in self.calls:
            return self.real.wait(timeout)
        raise subprocess.TimeoutExpired("claude", timeout)

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")
        if not self.killable:
            raise OSError("access denied")
        self.real.kill()


@pytest.mark.parametrize("killable", [True, False])
def test_close_kills_a_process_that_ignores_terminate_and_never_raises(fork, monkeypatch, killable):
    monkeypatch.setattr(claude_code, "CLOSE_WAIT_S", 0.01)
    session = fork()
    real = session.process
    session.process = StuckProcess(real, killable)
    session.close()
    assert session.process.calls == ["terminate", "kill"]
    session.process = real


def test_last_cost_reads_the_last_record_from_the_tail_and_survives_a_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_code, "COST_TAIL_BYTES", 300)
    path = write_jsonl(tmp_path / "s.jsonl", [
        {"type": "cost-state", "totalCostUSD": 9.0}, {"type": "user", "text": "x" * 400},
        {"type": "cost-state", "totalCostUSD": 1.5}, {"type": "cost-state", "totalCostUSD": 2.0}])
    with path.open("ab") as data:
        data.write(b'{"type":"cost-state",broken\n')
    assert last_cost(path) == 2.0
    old = write_jsonl(tmp_path / "old.jsonl", [{"type": "cost-state", "totalCostUSD": 9.0},
                                               {"type": "user", "text": "x" * 400}])
    assert last_cost(old) == 0.0
    assert last_cost(tmp_path / "missing.jsonl") == 0.0
    assert last_cost(tmp_path) == 0.0
    assert last_cost(None) == 0.0


def test_list_sessions_reads_project_folder_and_first_real_user_message(tmp_path):
    projects = tmp_path / "projects"

    def user(content, **extra):
        return {"type": "user", "cwd": "C:\\work\\a", "message": {"role": "user", "content": content}, **extra}
    wrapped = write_jsonl(projects / "C--work-a" / "s-wrapped.jsonl", [
        {"type": "queue-operation", "operation": "enqueue"},
        user("<command-name>/model</command-name>\n<command-args>haiku</command-args>"),
        user("<local-command-caveat>Caveat: generated by local commands</local-command-caveat>"),
        user("Base directory for this skill", isMeta=True),
        user([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]),
        user("<system-reminder>\nLinked sessions now\n</system-reminder>"),
        user([{"type": "text", "text": "<system-reminder>\nscratch folder\n</system-reminder>"},
              {"type": "text", "text": "\ufeff<pasted_content id=\"1\">\nFix the  login\nbug</pasted_content>"}]),
        user("second message")])
    plain = write_jsonl(projects / "C--work-b" / "s-plain.jsonl", [
        {"type": "user", "cwd": "C:\\work\\b", "message": {"role": "user", "content": "Plain question"}}])
    write_jsonl(projects / "C--work-b" / "s-no-user.jsonl", [
        {"type": "assistant", "cwd": "C:\\work\\b", "message": {"content": [{"type": "text", "text": "hi"}]}}])
    write_jsonl(projects / "C--work-b" / "s-no-cwd.jsonl", [
        {"type": "user", "message": {"role": "user", "content": "no folder"}}])
    write_jsonl(projects / "C--work-b" / "s-late.jsonl", [
        {"type": "attachment", "cwd": "C:\\work\\b"}] * 400 + [user("too late")])
    write_jsonl(projects / "C--work-b" / "s-plain" / "subagents" / "agent-1.jsonl", [user("nested agent")])
    os.utime(wrapped, (1_000_000, 1_000_000))
    for path in projects.rglob("*.jsonl"):
        if path not in (wrapped, plain):
            os.utime(path, (3_000_000, 3_000_000))
    os.utime(plain, (2_000_000, 2_000_000))
    engine = ClaudeCodeEngine(projects_dir=projects, forks_file=tmp_path / "forks.txt")
    sessions = engine.list_sessions()
    assert [(s.engine, s.id, s.project_dir, s.title) for s in sessions] == [
        ("claude", "s-plain", Path("C:\\work\\b"), "Plain question"),
        ("claude", "s-wrapped", Path("C:\\work\\a"), "Fix the login bug")]
    assert sessions[0].updated == datetime.fromtimestamp(2_000_000)
    assert [s.id for s in engine.list_sessions(limit=1)] == ["s-plain"]


def test_list_sessions_prefers_app_title_and_hides_own_forks(tmp_path):
    projects = tmp_path / "projects"
    write_jsonl(projects / "C--work" / "named.jsonl", [
        {"type": "user", "cwd": "C:\\work", "message": {"role": "user", "content": "first message"}},
        {"type": "custom-title", "customTitle": "Old name", "sessionId": "named"},
        {"type": "custom-title", "customTitle": "Ревью \"PROJ-142\"", "sessionId": "named"}])
    write_jsonl(projects / "C--work" / "fork-1.jsonl", [
        {"type": "user", "cwd": "C:\\work", "message": {"role": "user", "content": "first message"}}])
    engine = ClaudeCodeEngine(projects_dir=projects, forks_file=tmp_path / "forks.txt")
    assert {s.id: s.title for s in engine.list_sessions()} == {"named": "Ревью \"PROJ-142\"",
                                                                "fork-1": "first message"}
    engine.remember_fork("fork-1")
    assert [s.id for s in engine.list_sessions()] == ["named"]


def test_list_sessions_hides_headless_sessions_unless_asked(tmp_path):
    projects = tmp_path / "projects"
    write_jsonl(projects / "C--work" / "desk.jsonl", [
        {"type": "user", "cwd": "C:\\work", "turnOrigin": "human", "message": {"role": "user", "content": "by hand"}}])
    write_jsonl(projects / "C--work" / "script.jsonl", [
        {"type": "user", "cwd": "C:\\work", "isMeta": True, "turnOrigin": "human", "message": {"content": "meta"}},
        {"type": "user", "cwd": "C:\\work", "turnOrigin": "sdk", "message": {"role": "user", "content": "from -p"}}])
    write_jsonl(projects / "C--work" / "old.jsonl", [
        {"type": "user", "cwd": "C:\\work", "message": {"role": "user", "content": "no origin field"}}])
    engine = ClaudeCodeEngine(projects_dir=projects, forks_file=tmp_path / "forks.txt")
    assert sorted(s.id for s in engine.list_sessions()) == ["desk", "old"]
    assert sorted(s.id for s in engine.list_sessions(include_headless=True)) == ["desk", "old", "script"]


@pytest.mark.parametrize("windows", [True, False])
def test_claude_is_searched_in_the_known_install_folders(tmp_path, monkeypatch, windows):
    monkeypatch.setattr(claude_code, "WINDOWS", windows)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    if windows:
        expected = [tmp_path / ".local" / "bin", tmp_path / "Roaming" / "npm"]
    else:
        expected = [tmp_path / ".local" / "bin", tmp_path / ".claude" / "local", Path("/opt/homebrew/bin"),
                    Path("/usr/local/bin"), tmp_path / ".npm-global" / "bin"]
    assert claude_code.claude_dirs() == expected


def test_find_claude_prefers_path_then_the_first_known_folder(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    monkeypatch.setattr(claude_code, "claude_dirs", lambda: [first, second])
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: None)
    assert claude_code.find_claude() is None
    second.mkdir()
    (second / claude_code.CLAUDE_NAMES[-1]).write_text("")
    assert claude_code.find_claude() == str(second / claude_code.CLAUDE_NAMES[-1])
    first.mkdir()
    (first / claude_code.CLAUDE_NAMES[0]).write_text("")
    assert claude_code.find_claude() == str(first / claude_code.CLAUDE_NAMES[0])
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: "/on/path/claude")
    assert claude_code.find_claude() == "/on/path/claude"


def test_the_child_path_keeps_the_path_and_adds_the_claude_and_system_folders(tmp_path, monkeypatch):
    tools = str(tmp_path / "tools")
    monkeypatch.setattr(claude_code, "claude_dirs", lambda: [tmp_path / "tools"])
    monkeypatch.setattr(claude_code, "SYSTEM_DIRS", ("/usr/bin", "/bin"))
    join = os.pathsep.join
    assert claude_code.child_path(join(["/usr/bin", "/custom"])) == join(["/usr/bin", "/custom", tools, "/bin"])
    assert claude_code.child_path("") == join([tools, "/usr/bin", "/bin"])
    monkeypatch.setenv("PATH", join(["/custom", tools]))
    assert claude_code.subscription_env()["PATH"] == join(["/custom", tools, "/usr/bin", "/bin"])


def test_a_missing_claude_gives_a_clear_error_and_starts_nothing(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: None)
    engine = ClaudeCodeEngine(projects_dir=tmp_path / "projects", forks_file=tmp_path / "forks.txt")
    assert engine.command == ["claude"]
    engine.command = [str(tmp_path / "missing" / "claude")]
    with pytest.raises(RuntimeError, match=r"Claude Code CLI \(claude\) was not found.*docs/install.md"):
        engine.fork(SessionInfo("claude", "base-1", repo, "work on db.py", datetime.now()), "normal")
    with pytest.raises(RuntimeError, match="was not found"):
        engine.oneshot("summarise this", "filter")
    with pytest.raises(RuntimeError, match="was not found"):
        engine.new_session("normal")
    assert not (tmp_path / "forks.txt").exists()


def test_app_started_sessions_are_not_hidden_as_headless(tmp_path):
    projects = tmp_path / "projects"
    filler = [{"type": "attachment", "cwd": "C:/work"}] * 50 + [
        {"type": "assistant", "cwd": "C:/work", "message": {"content": [{"type": "text", "text": "x" * 8000}]}}] * 60
    write_jsonl(projects / "C--work" / "linked.jsonl", [
        {"type": "custom-title", "customTitle": "Fix flaky gate", "sessionId": "linked"},
        {"type": "user", "cwd": "C:/work", "turnOrigin": "sdk", "message": {"role": "user", "content": "brief"}}] + filler)
    write_jsonl(projects / "C--work" / "script.jsonl", [
        {"type": "user", "cwd": "C:/work", "turnOrigin": "sdk", "message": {"role": "user", "content": "from -p"}}])
    engine = ClaudeCodeEngine(projects_dir=projects, forks_file=tmp_path / "forks.txt")
    assert [(s.id, s.title) for s in engine.list_sessions()] == [("linked", "Fix flaky gate")]


REMOTE_ID = "7aaecc00-1111-4222-8333-444455556666"


def remote_transcript(folder: Path, name: str = f"{REMOTE_ID}.jsonl", text: str = "fix the VM clipboard") -> Path:
    return write_jsonl(folder / name, [
        {"type": "user", "cwd": "E:\\other-pc\\repo", "sessionId": REMOTE_ID, "turnOrigin": "human",
         "message": {"role": "user", "content": text}}])


def importer(tmp_path) -> ClaudeCodeEngine:
    return ClaudeCodeEngine(projects_dir=tmp_path / "projects", forks_file=tmp_path / "forks.txt",
                            import_dir=tmp_path / "imported", import_from=[tmp_path / "downloads", tmp_path / "share"])


def imported_copy(tmp_path) -> Path:
    return tmp_path / "projects" / claude_code.project_key(tmp_path / "imported") / f"{REMOTE_ID}.jsonl"


def grow(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as transcript:
        transcript.write(json.dumps({"type": "assistant", "sessionId": REMOTE_ID, "message": {"content": text}}) + "\n")


def test_project_key_follows_the_claude_folder_naming():
    # Observed with the real CLI: a session run in C:\Users\me\AppData\Local\Temp\claude\s\5185\origin-test was
    # saved under ~/.claude/projects/C--Users-me-AppData-Local-Temp-claude-s-5185-origin-test.
    assert claude_code.project_key(Path(r"C:\Users\me\AppData\Local\Temp\claude\s\5185\origin-test")) == \
        "C--Users-me-AppData-Local-Temp-claude-s-5185-origin-test"
    assert claude_code.project_key(Path("D:\\CodexProjects\\Tools\\ContextHelper")) == \
        "D--CodexProjects-Tools-ContextHelper"


def test_a_session_copied_from_another_computer_is_picked_up_where_resume_finds_it(tmp_path):
    engine = importer(tmp_path)
    source = remote_transcript(tmp_path / "downloads")
    [info] = engine.sync_imports()
    target = imported_copy(tmp_path)
    assert target.read_bytes() == source.read_bytes() and (tmp_path / "imported").is_dir()
    assert target.stat().st_mtime_ns == source.stat().st_mtime_ns  # when the session last changed, not the copy
    assert (info.id, info.project_dir, info.title, info.imported) == (REMOTE_ID, tmp_path / "imported",
                                                                      "fix the VM clipboard", True)
    [listed] = engine.list_sessions()
    assert (listed.id, listed.project_dir, listed.imported) == (REMOTE_ID, tmp_path / "imported", True)
    assert engine.sync_imports() == []


def test_a_share_of_the_projects_folder_of_another_computer_is_read_one_level_down(tmp_path):
    engine = importer(tmp_path)
    source = remote_transcript(tmp_path / "share" / "E--other-pc-repo")
    # a subagent's transcript, one level further down, carries its parent's session id and is longer
    subagent = write_jsonl(tmp_path / "share" / "E--other-pc-repo" / REMOTE_ID / "subagents" / "agent-1.jsonl",
                           [{"type": "user", "cwd": "E:\\other-pc\\repo", "sessionId": REMOTE_ID,
                             "isSidechain": True, "message": {"content": "subagent task " * 20}}])
    assert [info.id for info in engine.sync_imports()] == [REMOTE_ID]
    grow(subagent, "the subagent goes on")
    assert engine.sync_imports() == [] and imported_copy(tmp_path).read_bytes() == source.read_bytes()


def test_a_longer_copy_replaces_the_old_one_and_a_shorter_one_does_not(tmp_path):
    engine = importer(tmp_path)
    source = remote_transcript(tmp_path / "share")
    engine.sync_imports()
    grow(source, "the answer on the other computer")
    [info] = engine.sync_imports()
    assert imported_copy(tmp_path).read_bytes() == source.read_bytes() and info.id == REMOTE_ID
    remote_transcript(tmp_path / "downloads", "session (1).jsonl")  # an older copy, renamed when it was saved
    assert engine.sync_imports() == [] and imported_copy(tmp_path).read_bytes() == source.read_bytes()


def test_only_whole_lines_are_copied_while_the_other_computer_still_writes(tmp_path):
    engine = importer(tmp_path)
    source = remote_transcript(tmp_path / "share")
    whole = source.read_bytes()
    with source.open("ab") as transcript:
        transcript.write(b'{"type":"assistant","message":{"content":"half a li')
    engine.sync_imports()
    assert imported_copy(tmp_path).read_bytes() == whole
    assert not list(imported_copy(tmp_path).parent.glob("*.part"))
    with source.open("ab") as transcript:
        transcript.write(b'ne"}}\n')
    engine.sync_imports()
    assert imported_copy(tmp_path).read_bytes() == source.read_bytes()


def test_a_session_that_changed_long_ago_is_not_picked_up_but_one_picked_up_before_still_follows(tmp_path):
    engine = importer(tmp_path)
    old = remote_transcript(tmp_path / "share")
    week_ago = (datetime.now() - timedelta(days=claude_code.NEW_IMPORT_DAYS + 1)).timestamp()
    os.utime(old, (week_ago, week_ago))
    assert engine.sync_imports() == [] and not imported_copy(tmp_path).exists()
    os.utime(old, None)
    engine.sync_imports()
    grow(old, "more")
    os.utime(old, (week_ago, week_ago))
    assert [info.id for info in engine.sync_imports()] == [REMOTE_ID]


def test_files_that_are_not_sessions_of_another_computer_are_left_alone(tmp_path):
    engine = importer(tmp_path)
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "notes.jsonl").write_text('{"note": "hello"}\n', encoding="utf-8")
    write_jsonl(tmp_path / "downloads" / f"{REMOTE_ID.replace('7', '9')}.jsonl", [
        {"type": "user", "cwd": "E:\\other-pc\\repo", "turnOrigin": "sdk", "message": {"content": "from -p"}}])
    local = remote_transcript(tmp_path / "projects" / "E--other-pc-repo")
    remote_transcript(tmp_path / "downloads", text="a copy of a session that is here")
    assert engine.sync_imports() == []
    assert [path for path in (tmp_path / "projects").glob("*/*.jsonl")] == [local]


def test_a_titled_session_started_by_the_app_on_the_other_computer_is_picked_up(tmp_path):
    engine = importer(tmp_path)
    write_jsonl(tmp_path / "share" / f"{REMOTE_ID}.jsonl", [
        {"type": "user", "cwd": "E:\\other-pc\\repo", "turnOrigin": "sdk", "message": {"content": "hello"}},
        {"type": "custom-title", "customTitle": "VM clipboard", "sessionId": REMOTE_ID}])
    [info] = engine.sync_imports()
    assert info.title == "VM clipboard" and [s.id for s in engine.list_sessions()] == [REMOTE_ID]


def test_a_folder_that_is_not_there_is_skipped(tmp_path):
    engine = ClaudeCodeEngine(projects_dir=tmp_path / "projects", import_dir=tmp_path / "imported",
                              import_from=[tmp_path / "missing", "~/" + "no-such-folder-for-contexthelper"])
    assert engine.sync_imports() == [] and not (tmp_path / "projects").exists()


def test_a_copy_that_fails_is_tried_again_next_time(tmp_path, monkeypatch):
    engine = importer(tmp_path)
    remote_transcript(tmp_path / "share")
    real = claude_code.copy_lines

    def busy(*args):
        raise PermissionError("the file is in use")
    monkeypatch.setattr(claude_code, "copy_lines", busy)
    assert engine.sync_imports() == []
    monkeypatch.setattr(claude_code, "copy_lines", real)
    assert [info.id for info in engine.sync_imports()] == [REMOTE_ID]


def test_the_fork_of_an_imported_session_takes_the_newest_copy_and_runs_in_the_import_folder(engine, calls, tmp_path):
    engine.import_folder = tmp_path / "imported"
    engine.import_from = [tmp_path / "share"]
    source = remote_transcript(tmp_path / "share")
    [info] = engine.sync_imports()
    grow(source, "said a minute before the meeting")
    session = engine.fork(info, "normal")
    try:
        list(session.send("hello"))
    finally:
        session.close()
    assert imported_copy(tmp_path).read_bytes() == source.read_bytes()
    call = calls()[0]
    assert call["argv"][:3] == ["-p", "--resume", REMOTE_ID] and Path(call["cwd"]) == tmp_path / "imported"


def test_a_session_that_starts_with_more_than_it_was_given_is_stopped_before_it_answers(fork, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "unsafe")
    session = fork()
    events = list(session.send("hello"))
    errors = [event for event in events if isinstance(event, EngineError)]
    assert len(errors) == 1 and errors[0].fatal and "extra tools: WebFetch, Write" in errors[0].message
    assert not any(isinstance(event, (TextDelta, TurnDone)) for event in events)
    assert session.dead and session.process.poll() is not None
    assert list(session.send("again"))[-1].fatal
    session.close()


@pytest.mark.parametrize("event, tools, problem", [
    ({"tools": ["Read", "Grep", "Glob", "Bash"], "mcp_servers": [], "permissionMode": "dontAsk"}, FORK_TOOLS, ""),
    ({"tools": ["Read", "Grep"], "mcp_servers": [], "permissionMode": "dontAsk"}, FORK_TOOLS, ""),
    ({"tools": [], "mcp_servers": [], "permissionMode": "default"}, (), ""),
    ({"tools": ["Read", "Bash", "Edit"], "mcp_servers": [], "permissionMode": "dontAsk"}, FORK_TOOLS,
     "extra tools: Edit"),
    ({"tools": ["Read"], "mcp_servers": [], "permissionMode": "default"}, (), "extra tools: Read"),
    ({"tools": ["Read"], "mcp_servers": [{"name": "github"}, "slack"], "permissionMode": "dontAsk"}, FORK_TOOLS,
     "MCP servers: github, slack"),
    ({"tools": ["Read"], "mcp_servers": [], "permissionMode": "bypassPermissions"}, FORK_TOOLS,
     "permission mode bypassPermissions"),
    ({"mcp_servers": [], "permissionMode": "dontAsk"}, FORK_TOOLS, "it did not list its tools"),
])
def test_the_start_of_a_session_is_checked_against_what_it_was_given(event, tools, problem):
    assert unsafe_start(event, tools) == problem


def test_a_meeting_fork_is_resumed_by_its_own_id_without_forking_again(engine, calls, repo):
    info = SessionInfo("claude", "base-1", repo, "Base", datetime(2026, 12, 5, 12, 0))
    first = engine.fork(info, "normal")
    list(first.send("hello"))
    first.close()
    again = engine.resume(info, first.id, "normal")
    list(again.send("and now"))
    argv = calls()[-1]["argv"]
    assert argv[:6] == ["-p", "--resume", first.id, "--model", "sonnet", "--input-format"]
    assert "--fork-session" not in argv and "--session-id" not in argv and "--no-session-persistence" not in argv
    assert again.id == first.id and values(argv, "--disallowedTools") == DENIED
    assert calls()[-1]["cwd"] == str(repo)
    again.close()


def test_a_session_that_answers_before_it_says_how_it_started_is_stopped(fork, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "noinit")
    session = fork()
    events = list(session.send("hello"))
    errors = [event for event in events if isinstance(event, EngineError)]
    assert len(errors) == 1 and errors[0].fatal and "it answered before it said how it started" in errors[0].message
    assert not any(isinstance(event, (TextDelta, TurnDone)) for event in events) and session.dead
    session.close()


def alive(pid: int) -> bool:
    listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in listed.split()


@pytest.fixture
def cmd_wrapped(engine, tmp_path, monkeypatch):
    """The CLI behind a claude.cmd wrapper, as an npm install has it on Windows."""
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f'@"{sys.executable}" "{FAKE}" %*\r\n', encoding="utf-8")
    engine.command = [str(wrapper)]
    pid_file = tmp_path / "cli.pid"
    monkeypatch.setenv("FAKE_CLAUDE_PID", str(pid_file))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")

    def cli_pid():
        deadline = time.monotonic() + 10
        while not pid_file.exists() or not pid_file.read_text(encoding="utf-8"):
            assert time.monotonic() < deadline, "the CLI did not start"
            time.sleep(0.05)
        return int(pid_file.read_text(encoding="utf-8"))
    return cli_pid


@pytest.mark.skipif(sys.platform != "win32", reason="claude.cmd wrappers exist only on Windows")
def test_stopping_a_session_behind_claude_cmd_ends_the_cli_too(engine, repo, cmd_wrapped):
    session = engine.fork(SessionInfo("claude", "base-1", repo, "work", datetime.now()), "normal")
    session.write("hello")
    pid = cmd_wrapped()
    assert alive(pid) and session.process.pid != pid
    session.end_process()
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive(pid) and session.process.poll() is not None
    session.close()


@pytest.mark.skipif(sys.platform != "win32", reason="claude.cmd wrappers exist only on Windows")
def test_a_one_shot_that_times_out_behind_claude_cmd_ends_the_cli_too(engine, cmd_wrapped, monkeypatch):
    monkeypatch.setattr(claude_code, "ONESHOT_TIMEOUT_S", 2)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="did not answer within 2 s"):
        engine.oneshot("summarise this", "filter")
    assert time.monotonic() - started < 20  # a CLI left running would hold the pipes open for its whole minute
    pid = cmd_wrapped()
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive(pid)


def test_closing_a_fork_stops_its_one_off_question(fork, monkeypatch):
    import threading
    session = fork()
    list(session.send("hello"))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    results = []
    asking = threading.Thread(target=lambda: results.extend(session.ask_once("hard question", "hard")))
    asking.start()
    deadline = time.monotonic() + 10
    while not session.children and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)  # the child has the question
    session.close()
    asking.join(15)
    assert not asking.is_alive() and isinstance(results[-1], EngineError)
