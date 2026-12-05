import datetime
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from contexthelper import decisions

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv(decisions.LOG_ENV, raising=False)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "svc.py").write_text("def cancel(o):\n    return o\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "PROJ-1 cancel"],
                   cwd=tmp_path, check=True)
    return tmp_path


def test_add_writes_one_line_entry_in_excluded_local_folder(repo):
    path = decisions.add_entry(repo, "PROJ-1", "abc123", "svc.py::cancel",
                               "null order | comes from legacy import", "tech lead at review",
                               date=datetime.date(2026, 12, 5))
    assert path == repo / ".contexthelper" / "decisions.md"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[1] == ("2026-12-05 | PROJ-1 | abc123 | svc.py::cancel | "
                        "null order / comes from legacy import | tech lead at review")
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                            cwd=repo, capture_output=True, text=True, check=True).stdout
    assert ".contexthelper" not in status


def test_exclude_pattern_is_added_once(repo):
    for _ in range(2):
        decisions.add_entry(repo, "PROJ-1", "a", "svc.py::cancel", "why", "me")
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    assert exclude.count("/.contexthelper/decisions.md") == 1


def test_search_matches_all_terms_case_insensitive(repo):
    decisions.add_entry(repo, "PROJ-1", "a1", "svc.py::cancel", "retry once", "me")
    decisions.add_entry(repo, "PROJ-2", "b2", "svc.py::create", "skip cache", "lead")
    assert len(decisions.search(repo, ["SVC.PY"])) == 2
    found = decisions.search(repo, ["svc.py::cancel", "proj-1"])
    assert len(found) == 1 and "retry once" in found[0]
    assert decisions.search(repo, ["nothing"]) == []


def git_status(repo):
    return subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                          cwd=repo, capture_output=True, text=True, check=True).stdout


def test_configured_log_inside_repo_excludes_only_that_file(repo, monkeypatch):
    (repo / "docs").mkdir()
    (repo / "docs" / "notes.md").write_text("x")
    monkeypatch.setenv(decisions.LOG_ENV, str(repo / "docs" / "decisions.md"))
    decisions.add_entry(repo, "PROJ-1", "a", "svc.py::cancel", "why", "me")
    monkeypatch.setenv(decisions.LOG_ENV, "root-log.md")
    decisions.add_entry(repo, "PROJ-1", "a", "svc.py::cancel", "why", "me")
    assert git_status(repo).splitlines() == ["?? docs/notes.md"]


def test_add_works_in_linked_worktree(repo, tmp_path_factory):
    tree = tmp_path_factory.mktemp("wt") / "tree"
    subprocess.run(["git", "worktree", "add", "-q", str(tree)], cwd=repo, check=True)
    path = decisions.add_entry(tree, "PROJ-1", "a", "svc.py::cancel", "why", "me")
    assert path.exists()
    assert git_status(tree) == ""


def test_log_path_can_be_configured(repo, tmp_path_factory, monkeypatch):
    target = tmp_path_factory.mktemp("elsewhere") / "log.md"
    monkeypatch.setenv(decisions.LOG_ENV, str(target))
    decisions.add_entry(repo, "PROJ-1", "a", "svc.py::cancel", "why", "me")
    assert target.exists()
    assert not (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8").count("decisions")


def test_cli_add_and_search(repo, capsys):
    decisions.main(["--repo", str(repo), "add", "--ticket", "PROJ-9", "--commit", "c9",
                    "--where", "svc.py::cancel", "--why", "w", "--by", "me"])
    capsys.readouterr()
    decisions.main(["--repo", str(repo), "search", "PROJ-9"])
    assert "PROJ-9 | c9" in capsys.readouterr().out


def test_cli_prints_utf8_when_piped_without_utf8_mode(repo):
    script = str(ROOT / "contexthelper" / "decisions.py")
    subprocess.run([sys.executable, "-X", "utf8=0", script, "--repo", str(repo), "add", "--ticket", "PROJ-3",
                    "--commit", "c3", "--where", "svc.py::cancel", "--why", "чому null", "--by", "Артем"],
                   capture_output=True, check=True)
    out = subprocess.run([sys.executable, "-X", "utf8=0", script, "--repo", str(repo), "search", "чому"],
                         capture_output=True, check=True).stdout.decode("utf-8")
    assert "PROJ-3 | c3 | svc.py::cancel | чому null | Артем" in out


def run_hook(event):
    out = subprocess.run([sys.executable, str(ROOT / "hooks" / "decision_log_reminder.py")],
                         input=json.dumps(event), capture_output=True, text=True, check=True)
    return out.stdout


def reminder_text(event):
    out = json.loads(run_hook(event))["hookSpecificOutput"]
    assert out["hookEventName"] == "PostToolUse"
    return out["additionalContext"]


def load_fixture(name):
    return json.loads((ROOT / "tests" / "fixtures" / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("command", ['git commit -m "PROJ-1 cancel"', "git -c user.name=x commit -am m",
                                     "git -C ../other commit -m m", 'cd "a b" && git commit -m m',
                                     "git add . && git commit --amend --no-edit"])
def test_hook_reminds_after_git_commit_command(command):
    context = reminder_text({"tool_name": "PowerShell", "tool_input": {"command": command}})
    assert "--commit <hash>" in context and "--where" in context and str(ROOT / "contexthelper") in context


@pytest.mark.parametrize("command", ["git status", "git log --grep commit", "echo commit",
                                     "git show HEAD -- commit.py", "git commit-tree HEAD^{tree} -m x"])
def test_hook_is_silent_for_other_commands(command):
    assert run_hook({"tool_name": "Bash", "tool_input": {"command": command}}) == ""


@pytest.mark.parametrize("fixture,sha", [("posttooluse_powershell.json", "7da766f"), ("posttooluse_bash.json", "a996186"),
                                         ("posttooluse_bash_amend.json", "87f468b")])
def test_hook_uses_commit_sha_from_captured_payloads(fixture, sha):
    context = reminder_text(load_fixture(fixture))
    assert f"--commit {sha}" in context


def test_hook_is_silent_for_unknown_commit_kind():
    event = load_fixture("posttooluse_bash.json")
    event["tool_response"]["gitOperation"]["commit"]["kind"] = "cherry-picked"
    assert run_hook(event) == ""


def test_hook_reads_utf8_stdin_without_utf8_mode():
    raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": 'git commit -m "PROJ-2 чому так"'}},
                     ensure_ascii=False)
    out = subprocess.run([sys.executable, "-X", "utf8=0", str(ROOT / "hooks" / "decision_log_reminder.py")],
                         input=raw.encode("utf-8"), capture_output=True, check=True).stdout
    assert "--commit <hash>" in json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_docs_snippet_is_valid_settings_for_this_hook():
    text = (ROOT / "docs" / "decision-log.md").read_text(encoding="utf-8")
    snippet = text.split("```json", 1)[1].split("```", 1)[0]
    entry = json.loads(snippet)["hooks"]["PostToolUse"][0]
    assert entry["matcher"] == "Bash|PowerShell"
    command = entry["hooks"][0]["command"]
    assert command.startswith("python ") and command.endswith('hooks/decision_log_reminder.py"')


def test_live_session_reminder_led_to_a_working_add_command(repo, capsys):
    events = load_fixture("live_session_excerpt.json")["events"]
    commands = [e["tool_use"]["command"] for e in events if "tool_use" in e]
    commit_index = next(i for i, c in enumerate(commands) if "commit -am 'DB-7 offline fallback'" in c)
    assert any(e.get("subtype") == "hook_response" and "additionalContext" in (e.get("output") or "") for e in events)
    assert "--commit <hash>" in reminder_text({"tool_name": "Bash", "tool_input": {"command": commands[commit_index]}})
    add_command = next(c for c in commands[commit_index + 1:] if " add --ticket DB-7" in c)
    args = shlex.split(add_command)
    assert Path(args[1].replace("\\", "/")).name == "decisions.py"
    if "--repo" in args:
        args[args.index("--repo") + 1] = str(repo)
    else:
        args[2:2] = ["--repo", str(repo)]
    decisions.main(args[2:])
    capsys.readouterr()
    found = decisions.search(repo, ["DB-7", "db.py::connect"])
    assert len(found) == 1 and "import job passes None" in found[0]

