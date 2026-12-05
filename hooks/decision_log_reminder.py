import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contexthelper.decisions import git, log_path, repo_root

ARGUMENT = r"""(?:"[^"]*"|'[^']*'|\S+)"""
COMMIT_COMMAND = re.compile(
    r"\bgit(?:\s+-[cC]\s+" + ARGUMENT + r"|\s+--?[\w-]+(?:=\S+)?)*\s+commit(?![\w-])")
DIRECTORY_OPTION = re.compile(r"\s-C\s+(" + ARGUMENT + ")")


def reminder(cwd: Path) -> str | None:
    try:
        repo = repo_root(cwd)
        head = git(repo, "show", "--no-patch", "--format=%h %s", "HEAD").strip()
        files = [f for f in git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() if f]
    except (subprocess.CalledProcessError, FileNotFoundError, NotADirectoryError):
        return None
    tool = Path(__file__).resolve().parent.parent / "contexthelper" / "decisions.py"
    return (
        f"Commit {head} was just made. If its diff ({', '.join(files[:20])}) contains non-obvious "
        "decisions (unusual checks, workarounds, why this and not something simpler, what was agreed "
        "at review), record one line per decision with:\n"
        f'python "{tool}" --repo "{repo}" add --ticket <KEY> --commit {head.split()[0]} '
        '--where "<file>::<method>" --why "<one sentence>" --by "<who decided>"\n'
        f"Log file: {log_path(repo)} (local, not committed). Skip if nothing is non-obvious."
    )


def main() -> int:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    command = (event.get("tool_input") or {}).get("command", "")
    match = COMMIT_COMMAND.search(command)
    if not match:
        return 0
    cwd = Path(event.get("cwd") or ".")
    for directory in DIRECTORY_OPTION.findall(match.group(0)):
        cwd = cwd / directory.strip("\"'")
    text = reminder(cwd)
    if text:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": text}}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
