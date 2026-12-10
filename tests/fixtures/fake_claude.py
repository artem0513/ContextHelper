import json
import os
import sys
import time
import uuid
from pathlib import Path

TURN_COST = 0.25
PROVIDER_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "OPENAI_API_KEY")
argv = sys.argv[1:]
mode = os.environ.get("FAKE_CLAUDE_MODE", "")


def option(name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def restored_cost() -> float:
    projects, resume = os.environ.get("FAKE_CLAUDE_PROJECTS"), option("--resume")
    if not projects or not resume:
        return 0.0
    for path in Path(projects).glob(f"*/{resume}.jsonl"):
        costs = [json.loads(line)["totalCostUSD"] for line in path.read_text(encoding="utf-8").splitlines()
                 if line.startswith('{"type":"cost-state"')]
        return costs[-1] if costs else 0.0
    return 0.0


def stream(event: dict, parent: str | None = None) -> None:
    emit({"type": "stream_event", "event": event, "session_id": session_id, "parent_tool_use_id": parent})


def turn(number: int, text: str) -> None:
    reply = f"reply {number}: {text}"
    if number == 1 and mode != "noinit":
        tools = option("--tools").split(",") if option("--tools") else []
        servers = []
        if mode == "unsafe":  # a CLI that ignores the flags: more tools and a connected server
            tools, servers = tools + ["Write", "WebFetch"], [{"name": "github", "status": "connected"}]
        emit({"type": "system", "subtype": "init", "session_id": session_id, "model": "claude-fake-1",
              "tools": tools, "mcp_servers": servers, "permissionMode": "dontAsk"})
    if mode != "nopartial":
        stream({"type": "message_start", "message": {"id": f"msg_{number}", "content": []}})
        stream({"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hm"}})
        stream({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{"}})
        stream({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "sub"}}, "toolu_1")
        half = len(reply) // 2
        for piece in (reply[:half], reply[half:]):
            stream({"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": piece}})
    emit({"type": "assistant", "message": {"id": f"msg_{number}", "content": [{"type": "text", "text": reply}]},
          "session_id": session_id, "parent_tool_use_id": None})
    emit({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "resetsAt": 1796684400,
                                                          "rateLimitType": "seven_day", "utilization": 0.9}})
    denials = [{"tool_name": "Bash", "tool_use_id": "toolu_2", "tool_input": {"command": "echo x > new.txt"}}]
    result = {"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session_id,
              "total_cost_usd": restored + TURN_COST * number,
              "usage": {"input_tokens": 3, "output_tokens": 7, "cache_read_input_tokens": 100,
                        "cache_creation_input_tokens": 20},
              "modelUsage": {"claude-fake-base": {"costUSD": restored}, "claude-fake-1": {"costUSD": 0.25}},
              "permission_denials": denials if "create" in text else []}
    if mode == "error":
        result.update(subtype="error_during_execution", is_error=True, result=None, errors=["model overloaded"])
    emit(result)


if os.environ.get("FAKE_CLAUDE_PID"):  # where a test reads the pid of the CLI itself (under a .cmd wrapper)
    Path(os.environ["FAKE_CLAUDE_PID"]).write_text(str(os.getpid()), encoding="utf-8")
stdin = sys.stdin.read() if option("--output-format") == "json" else None
record = json.dumps({"argv": argv, "cwd": os.getcwd(), "files": os.listdir("."), "stdin": stdin,
                     "env": {name: os.environ.get(name) for name in PROVIDER_ENV}}) + "\n"
with open(os.environ["FAKE_CLAUDE_LOG"] + ".lock", "a") as lock:
    if os.name == "nt":
        import msvcrt
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)
    with open(os.environ["FAKE_CLAUDE_LOG"], "a", encoding="utf-8") as log:
        log.write(record)

if mode == "exit":
    sys.stderr.write("No conversation found with session ID\n")
    sys.exit(1)
if stdin is not None:
    if mode == "hang":
        time.sleep(60)
    emit({"type": "result", "subtype": "success", "is_error": mode == "error",
          "result": f"summary of {len(stdin)} chars", "total_cost_usd": 0.01})
    sys.exit(0)
# Like the real CLI: a fork gets the id it is given; a resumed session without --fork-session keeps its own id.
continued = option("--resume") if option("--resume") and "--fork-session" not in sys.argv else None
session_id = option("--session-id") or continued or str(uuid.uuid4())
restored = restored_cost()
for number, line in enumerate(sys.stdin, 1):
    content = json.loads(line)["message"]["content"]
    if os.environ.get("FAKE_CLAUDE_TURNS"):
        with open(os.environ["FAKE_CLAUDE_TURNS"], "a", encoding="utf-8") as turns:
            turns.write(json.dumps({"session": session_id, "content": content}) + "\n")
    if mode == "die":
        sys.stderr.write("boom: lost connection\n")
        sys.exit(3)
    if mode == "hang":
        time.sleep(60)
    if isinstance(content, list):
        images = sum(1 for block in content if block["type"] == "image")
        text = " ".join(block["text"] for block in content if block["type"] == "text")
        content = f"{text} [{images} images]"
    turn(number, content)
