"""A stand-in for the Codex CLI: `exec` (new, fork, resume, --ephemeral) with --json events, archive, unarchive and
login status. Threads live in FAKE_CODEX_HOME/sessions as session files with the policy each turn ran under."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

API_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")
argv = sys.argv[1:]
mode = os.environ.get("FAKE_CODEX_MODE", "")
home = Path(os.environ["FAKE_CODEX_HOME"])
sessions = home / "sessions" / "2026" / "12" / "10"
archived_file = home / "archived.txt"


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def log(entry: dict) -> None:
    with Path(os.environ["FAKE_CODEX_LOG"]).open("a", encoding="utf-8") as calls:
        calls.write(json.dumps(entry) + "\n")


def configs() -> dict[str, str]:
    found = {}
    for index, arg in enumerate(argv):
        if arg == "-c" and index + 1 < len(argv):
            key, _, value = argv[index + 1].partition("=")
            found[key] = value
    return found


def rollout(thread_id: str) -> Path | None:
    return next(sessions.glob(f"rollout-*-{thread_id}.jsonl"), None)


def history(thread_id: str) -> list[str]:
    path = rollout(thread_id)
    if path is None:
        return []
    return [json.loads(line)["payload"]["text"] for line in path.read_text(encoding="utf-8").splitlines()
            if json.loads(line)["type"] == "turn"]


def archived() -> set[str]:
    return set(archived_file.read_text(encoding="utf-8").split()) if archived_file.exists() else set()


command = argv[0] if argv else ""
if command in ("archive", "unarchive"):
    if command == "archive":
        time.sleep(float(os.environ.get("FAKE_CODEX_ARCHIVE_DELAY", "0")))
    log({"argv": argv})
    ids = archived()
    ids = ids | {argv[1]} if command == "archive" else ids - {argv[1]}
    archived_file.write_text("\n".join(sorted(ids)), encoding="utf-8")
    sys.exit(0)
if command == "login":
    print(os.environ.get("FAKE_CODEX_LOGIN", "Logged in using ChatGPT"))
    sys.exit(0)

prompt = sys.stdin.read()
log({"argv": argv, "prompt": prompt, "cwd": os.getcwd(), "api_env": [name for name in API_ENV if name in os.environ]})
if mode == "crash":
    sys.stderr.write("Error: could not reach the model\n")
    sys.exit(1)
settings = configs()
ephemeral = "--ephemeral" in argv
if "fork" in argv:
    source = argv[argv.index("fork") + 1]
    thread_id, earlier = str(uuid.uuid4()), history(source)
elif "resume" in argv:
    thread_id = argv[argv.index("resume") + 1]
    if thread_id in archived():
        sys.stderr.write(f"Error: thread/resume failed: session {thread_id} is archived.\n")
        sys.exit(1)
    earlier = history(thread_id)
else:
    thread_id, earlier = str(uuid.uuid4()), []
emit({"type": "thread.started", "thread_id": thread_id})
if mode == "silent":
    time.sleep(30)
emit({"type": "turn.started"})
emit({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "I'll look at it."}})
if mode == "fail":
    emit({"type": "turn.failed", "error": {"message": "usage limit reached"}})
    sys.exit(1)
answer = f"reply {len(earlier) + 1}: {prompt.splitlines()[-1] if prompt.strip() else ''}"
if not ephemeral:
    path = rollout(thread_id) or sessions / f"rollout-2026-12-10T10-00-00-{thread_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = settings.get("default_permissions", "").strip('"')
    context = {"approval_policy": settings.get("approval_policy", "").strip('"'),
               "sandbox_policy": {"type": "read-only" if profile else "workspace-write"},
               "active_permission_profile": {"id": profile} if profile else None,
               "permission_profile": {"type": "managed", "network": "enabled" if mode == "unsafe" else "restricted",
                                      "file_system": {"entries": [{"path": {"kind": "root"}, "access": "read"}]}}}
    lines = [] if path.exists() else [{"type": "session_meta", "payload": {"id": thread_id, "source": "exec"}}]
    lines += [{"type": "turn_context", "payload": context}] + [{"type": "turn", "payload": {"text": text}}
                                                               for text in (earlier if not path.exists() else [])]
    lines.append({"type": "turn", "payload": {"text": prompt}})
    with path.open("a", encoding="utf-8") as file:
        file.write("".join(json.dumps(line) + "\n" for line in lines))
emit({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": answer}})
emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 12}})
if mode == "linger":
    time.sleep(60)
