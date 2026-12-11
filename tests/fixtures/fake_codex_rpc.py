"""A disposable app-server pipe backed by the same rollout fixtures as fake_codex."""
import json
import os
import runpy
import sys
import time
import tomllib
import uuid
from pathlib import Path

if sys.argv[1] != "app-server":
    runpy.run_path(str(Path(__file__).with_name("fake_codex.py")), run_name="__main__")
    sys.exit(0)

argv = sys.argv[2:]
home = Path(os.environ["FAKE_CODEX_HOME"])
log = Path(os.environ["FAKE_CODEX_LOG"])
mode = os.environ.get("FAKE_CODEX_RPC_MODE")
settings = tomllib.loads("\n".join(
    argv[i + 1] if arg == "-c" else f"features.{argv[i + 1]}=false"
    for i, arg in enumerate(argv) if arg in ("-c", "--disable")
))
thread_id = str(uuid.uuid4())
folder = ""
usage = 0


def emit(**message):
    print(json.dumps(message), flush=True)


def event(method, turn_id, **params):
    emit(method=method, params={"threadId": thread_id, "turnId": turn_id, **params})


for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    params = request.get("params", {})
    with log.open("a", encoding="utf-8") as calls:
        calls.write(json.dumps({"method": method, "pid": os.getpid(), "params": params}) + "\n")
    request_id = request.get("id")
    if method == "initialize":
        emit(id=request_id, result={})
    elif method == "config/read":
        if mode == "mcp":
            settings["mcp_servers"] = {"configured": {"enabled": True}}
        layers = [{"name": {"type": "sessionFlags"}}]
        if mode == "wrong_user":
            layers.append({"name": {"type": "user", "file": str(home / "other.config.toml")}})
        emit(id=request_id, result={"config": settings, "layers": layers})
    elif method in ("thread/fork", "thread/start", "thread/resume"):
        folder = params["cwd"]
        if method == "thread/resume":
            thread_id = params["threadId"]
        if mode == "cancel":
            emit(method="thread/started", params={"thread": {"id": thread_id,
                                                           "forkedFromId": params.get("threadId")}})
            continue
        emit(id=request_id, result={"thread": {"id": thread_id}, "cwd": folder, "approvalPolicy": "never",
                                    "sandbox": {"type": "readOnly", "networkAccess": mode == "unsafe"},
                                    "activePermissionProfile": {"id": "contexthelper"}, "modelProvider": "openai",
                                    "model": "gpt-quick"})
    elif method == "turn/start":
        text = params["input"][0]["text"]
        turn = str(uuid.uuid4())
        path = home / "sessions" / "2026" / "12" / "11" / f"rollout-2026-12-11T00-00-00-{thread_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        context = {"turn_id": turn, "approval_policy": "never", "sandbox_policy": {"type": "read-only"},
                   "active_permission_profile": {"id": "contexthelper"},
                   "permission_profile": {"network": "enabled" if mode == "unsafe_turn" else "restricted",
                                          "file_system": {"entries": []}}}
        with path.open("a", encoding="utf-8") as rollout:
            rollout.write(json.dumps({"type": "turn_context", "payload": context}) + "\n")
        # Some server notifications can reach the pipe before the turn/start response.
        event("item/started", turn, item={"id": "c", "type": "agentMessage", "phase": "commentary"})
        event("item/agentMessage/delta", turn, itemId="c", delta="Progress report")
        event("item/started", turn, item={"id": "a", "type": "agentMessage", "phase": "final_answer"})
        event("item/agentMessage/delta", turn, itemId="a", delta="SAY: ")
        emit(id=request_id, result={"turn": {"id": turn}})
        gate = os.environ.get("FAKE_CODEX_RPC_GATE")
        if gate:
            while not Path(gate).exists():
                time.sleep(0.01)
        event("item/agentMessage/delta", turn, itemId="a", delta=text)
        event("item/completed", turn, item={"id": "a", "phase": "final_answer", "type": "agentMessage",
                                           "text": f"SAY: {text}"})
        usage += 4
        event("thread/tokenUsage/updated", turn, tokenUsage={"total": {"outputTokens": usage}})
        event("turn/completed", turn, turn={"id": turn, "status": "completed"})
