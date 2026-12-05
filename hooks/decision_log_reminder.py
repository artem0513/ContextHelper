import json
import re
import sys
from pathlib import Path

COMMIT_COMMAND = re.compile(r"\bgit(?:\s+-[cC]\s+\S+|\s+--?[\w-]+(?:=\S+)?)*\s+commit(?![\w-])")
DECISIONS_CLI = Path(__file__).resolve().parent.parent / "contexthelper" / "decisions.py"


def committed_sha(event: dict) -> str | None:
    response = event.get("tool_response")
    operation = response.get("gitOperation") if isinstance(response, dict) else None
    commit = operation.get("commit") if isinstance(operation, dict) else None
    if isinstance(commit, dict):
        return commit.get("sha") if commit.get("kind") in ("committed", "amended") else ""
    command = (event.get("tool_input") or {}).get("command", "")
    return None if not COMMIT_COMMAND.search(command) else "<hash>"


def reminder(sha: str) -> str:
    return (
        f"A git commit ({sha}) was just made. If its diff contains non-obvious decisions (unusual checks, "
        "workarounds, why this and not something simpler, anything a reviewer, tech lead or client asked for "
        "or agreed), record one line per decision, run from the repository you committed in:\n"
        f'python "{DECISIONS_CLI}" add --ticket <KEY> --commit {sha} '
        '--where "<file>::<method>" --why "<one sentence>" --by "<who decided>"\n'
        "The log is local and never committed. Skip if nothing is non-obvious."
    )


def main() -> int:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sha = committed_sha(event)
    if sha:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": reminder(sha)}}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
