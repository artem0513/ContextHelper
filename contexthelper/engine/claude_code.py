import base64
import itertools
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import uuid
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

from contexthelper.engine.base import (AgentEvent, EngineError, LimitInfo, LimitUpdate, SessionInfo, TextDelta,
                                       TurnDone, Usage)

log = logging.getLogger(__name__)
DEFAULT_MODELS = {"review": "opus", "normal": "sonnet", "filter": "haiku", "hard": "opus"}
STREAM_JSON = ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages"]
FORK_TOOLS = ("Read", "Grep", "Glob", "Bash")
FORK_PERMISSION_MODE = "dontAsk"  # anything not allowed is refused without asking
# Places with keys, tokens and passwords that the read-only fork must never read, even when someone in the call asks.
SECRET_PATHS = ("~/.contexthelper/**", "~/.ssh/**", "~/.claude/**", "~/.codex/**", "~/.aws/**", "~/.azure/**", "~/.gnupg/**",
                "~/.kube/**", "~/.docker/**", "~/.config/gh/**", "~/.config/gcloud/**",
                "~/AppData/Roaming/GitHub CLI/**", "~/AppData/Roaming/gcloud/**", "~/.git-credentials", "~/.netrc",
                "~/.npmrc", "~/.pypirc", "~/.nuget/**", "~/AppData/Roaming/NuGet/**", "~/.m2/settings*.xml",
                "~/.gradle/gradle.properties", "~/.cargo/credentials*", "~/.terraform.d/**", "//**/.env", "//**/*.env", "//**/.env.*", "//**/secrets.*", "//**/*.pem",
                "//**/*.key", "//**/*.pfx", "//**/*.p12", "//**/id_rsa*", "//**/id_ed25519*")
READ_ONLY_TOOLS = ["--tools", ",".join(FORK_TOOLS),
                   "--allowedTools", "Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)",
                   "Bash(git show:*)", "Bash(git blame:*)",
                   "--disallowedTools", "Write", "Edit", "NotebookEdit", "Bash(git *--output*)",
                   "Bash(git *--ext-diff*)", "Bash(git *--no-index*)", "Bash(git *--contents*)",
                   *(f"Read({path})" for path in SECRET_PATHS),
                   "--permission-mode", FORK_PERMISSION_MODE, "--permission-prompts", "none"]
UNSAFE = "the assistant session did not start as asked ({problem}); it was stopped"
NO_START = "it answered before it said how it started"
NO_HOOKS_NO_MCP = ["--setting-sources", "user", "--settings", '{"disableAllHooks": true}', "--strict-mcp-config",
                   "--mcp-config", '{"mcpServers":{}}']
NO_TOOLS_NOT_SAVED = ["--no-session-persistence", "--tools", ""]
SUBSCRIPTION_ONLY_UNSET = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                           "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "OPENAI_API_KEY")
IMAGE_MEDIA_TYPE = "image/png"
SESSION_LIMIT = 500
SCAN_LINES = 300
TITLE_CHARS = 200
WRAPPERS = ("<command-", "<local-command-", "<task-notification>", "<bash-", "<user-prompt-submit-hook>",
            "[Request interrupted", "Caveat:")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
TAG = re.compile(r"<[^<>\n]+>")
COST_STATE = b'{"type":"cost-state"'
CUSTOM_TITLE = re.compile(rb'"type":"custom-title","customTitle":("(?:[^"\\]|\\.)*")')
HEADLESS_ORIGIN = "sdk"
TITLE_TAIL_BYTES = 262144
COST_TAIL_BYTES = 2 * 1024 * 1024
FORKS_FILE = Path.home() / ".contexthelper" / "forks.txt"
NEUTRAL_DIR = Path.home() / ".contexthelper" / "assistant"
IMPORT_DIR = Path.home() / ".contexthelper" / "imported"
# Claude Code keeps a project's transcripts in ~/.claude/projects/<key>, where <key> is the project's path with every
# character other than a Latin letter or a digit replaced by "-"; `claude --resume <id>` looks only in the folder of
# the current directory, so an imported transcript goes to the folder of IMPORT_DIR and its fork runs there.
PROJECT_KEY_CHARS = re.compile(r"[^A-Za-z0-9]")
SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Sessions from another computer are picked up from watched folders: each folder and one level down, the layout of
# ~/.claude/projects/<project folder>/<session id>.jsonl (a subagent's transcript, one more level down, is not one).
IMPORT_PATTERNS = ("*.jsonl", "*/*.jsonl")
NEW_IMPORT_DAYS = 7  # a session that changed within a week is today's work; an older one there is not picked up
PART_SUFFIX = ".part"  # a copy being written: not a *.jsonl, so nobody lists or resumes half of it
CLOSE_WAIT_S = 5
IDLE_TIMEOUT_S = 180
ONESHOT_TIMEOUT_S = 600
STDERR_LINES = 20
ERROR_CHARS = 500
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WINDOWS = sys.platform == "win32"
CLAUDE = "claude"
CLAUDE_NAMES = ("claude.exe", "claude.cmd") if WINDOWS else ("claude",)
SYSTEM_DIRS = () if WINDOWS else ("/usr/bin", "/bin")
NOT_FOUND = ("Claude Code CLI (claude) was not found. Install it, run claude once in a terminal to log in, then "
             "restart the app. See docs/install.md.")


def claude_dirs() -> list[Path]:
    home = Path.home()
    if WINDOWS:
        appdata = os.environ.get("APPDATA")
        return [home / ".local" / "bin"] + ([Path(appdata) / "npm"] if appdata else [])
    return [home / ".local" / "bin", home / ".claude" / "local", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
            home / ".npm-global" / "bin"]


def find_claude() -> str | None:
    found = shutil.which(CLAUDE)
    if found:
        return found
    for folder in claude_dirs():
        for name in CLAUDE_NAMES:
            if (folder / name).is_file():
                return str(folder / name)
    return None


def child_path(path: str) -> str:
    parts = [part for part in path.split(os.pathsep) if part]
    extra = [str(folder) for folder in claude_dirs()] + list(SYSTEM_DIRS)
    return os.pathsep.join(parts + [folder for folder in extra if folder not in parts])


def subscription_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in SUBSCRIPTION_ONLY_UNSET:
        env.pop(name, None)
    env["PATH"] = child_path(env.get("PATH", ""))
    return env


def user_title(record: dict) -> str | None:
    if record.get("type") != "user" or record.get("isMeta") or record.get("isSidechain"):
        return None
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        parts = [content]
    else:
        parts = [part.get("text", "") for part in content or []
                 if isinstance(part, dict) and part.get("type") == "text"]
    for part in parts:
        text = REMINDER.sub(" ", part).replace("﻿", "").strip()
        if text.startswith(WRAPPERS):
            continue
        title = " ".join(TAG.sub(" ", text).split())[:TITLE_CHARS]
        if title:
            return title
    return None


def session_start(path: Path) -> tuple[str, str, bool] | None:
    cwd = title = None
    headless = False
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in itertools.islice(lines, SCAN_LINES):
                if '"cwd"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                cwd = cwd or record.get("cwd")
                if not title:
                    title = user_title(record)
                    headless = bool(title) and record.get("turnOrigin") == HEADLESS_ORIGIN
                if cwd and title:
                    return cwd, title, headless
    except OSError:
        return None
    return None


def project_key(folder: Path) -> str:
    return PROJECT_KEY_CHARS.sub("-", str(folder))


def recorded_id(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in itertools.islice(lines, SCAN_LINES):
                found = re.search(r'"sessionId":"([0-9a-f-]{36})"', line)
                if found and SESSION_ID.match(found.group(1)):
                    return found.group(1)
    except OSError:
        return None
    return None


def custom_title(path: Path) -> str | None:
    try:
        with path.open("rb") as data:
            size = path.stat().st_size
            head = data.read(TITLE_TAIL_BYTES)
            data.seek(max(len(head), size - TITLE_TAIL_BYTES))
            found = CUSTOM_TITLE.findall(head) + CUSTOM_TITLE.findall(data.read())
    except OSError:
        return None
    if not found:
        return None
    try:
        return json.loads(found[-1]).strip() or None
    except ValueError:
        return None


def last_cost(path: Path | None) -> float:
    if not path:
        return 0.0
    try:
        with path.open("rb") as data:
            data.seek(max(0, path.stat().st_size - COST_TAIL_BYTES))
            lines = data.read().splitlines()
    except OSError:
        return 0.0
    for line in reversed(lines):
        if line.startswith(COST_STATE):
            try:
                return float(json.loads(line).get("totalCostUSD") or 0)
            except ValueError:
                continue
    return 0.0


def parse_limit(info: dict) -> LimitInfo:
    resets = info.get("resetsAt")
    return LimitInfo(info.get("rateLimitType", ""), info.get("utilization"),
                     datetime.fromtimestamp(resets) if resets else None, info.get("status", ""))


def user_content(text: str, images: list[bytes] | tuple = ()) -> str | list[dict]:
    if not images:
        return text
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": IMAGE_MEDIA_TYPE,
                                           "data": base64.b64encode(image).decode("ascii")}} for image in images]
    return blocks + [{"type": "text", "text": text}]


def error_text(result: dict) -> str:
    errors = "; ".join(str(error) for error in result.get("errors") or [])
    return str(result.get("result") or errors or result.get("subtype") or "claude reported an error")


def copy_lines(source: Path, target: Path, mtime_ns: int) -> bool:
    """Copy a transcript that the other computer may still be writing: whole lines only, and the copy appears at
    once, so a reader here never sees half of it. It keeps the source's time: when the session last changed."""
    data = source.read_bytes()
    data = data[:data.rfind(b"\n") + 1]
    if not data:
        return False
    part = target.with_name(f"{target.name}.{os.getpid()}{PART_SUFFIX}")
    try:
        part.write_bytes(data)
        os.utime(part, ns=(mtime_ns, mtime_ns))
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return True


class ClaudeCodeEngine:
    name = "claude"
    label = "Claude"

    def __init__(self, models: dict[str, str] | None = None, executable: str | None = None,
                 projects_dir: Path | None = None, forks_file: Path | None = None,
                 idle_timeout_s: float = IDLE_TIMEOUT_S, neutral_dir: Path | None = None,
                 import_dir: Path | None = None, import_from: list | tuple = ()):
        self.models = {**DEFAULT_MODELS, **(models or {})}
        self.command = [executable or find_claude() or CLAUDE]
        self.projects_dir = Path(projects_dir) if projects_dir else Path.home() / ".claude" / "projects"
        self.forks_file = Path(forks_file) if forks_file else FORKS_FILE
        self.idle_timeout_s = idle_timeout_s
        self.neutral_folder = Path(neutral_dir) if neutral_dir else NEUTRAL_DIR
        self.import_folder = Path(import_dir) if import_dir else IMPORT_DIR
        self.import_from = [Path(folder).expanduser() for folder in import_from]
        self.import_lock = threading.Lock()
        self.import_seen: dict[Path, tuple[int, int]] = {}  # size and time of each file looked at: read once

    def args(self, *options: str) -> list[str]:
        if not shutil.which(self.command[0]):
            raise RuntimeError(NOT_FOUND)
        return self.command + list(options)

    def own_forks(self) -> set[str]:
        try:
            return set(self.forks_file.read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def remember_fork(self, session_id: str) -> None:
        self.forks_file.parent.mkdir(parents=True, exist_ok=True)
        with self.forks_file.open("a", encoding="utf-8") as forks:
            forks.write(session_id + "\n")

    def session_file(self, session_id: str) -> Path | None:
        return next(self.projects_dir.glob(f"*/{session_id}.jsonl"), None)

    def list_sessions(self, include_headless: bool = False, limit: int = SESSION_LIMIT) -> list[SessionInfo]:
        stamped = []
        for path in self.projects_dir.glob("*/*.jsonl"):
            try:
                stamped.append((path.stat().st_mtime, path))
            except OSError:
                continue
        sessions = []
        forks = self.own_forks()
        imports = self.imports_folder()
        for mtime, path in sorted(stamped, reverse=True):
            if path.stem in forks:
                continue
            found = session_start(path)
            if not found:
                continue
            app_title = custom_title(path)
            imported = path.parent == imports
            if include_headless or app_title or not found[2] or imported:
                sessions.append(SessionInfo(self.name, path.stem, self.import_folder if imported else Path(found[0]),
                                            app_title or found[1], datetime.fromtimestamp(mtime), imported))
                if len(sessions) >= limit:
                    break
        return sessions

    def imports_folder(self) -> Path:
        return self.projects_dir / project_key(self.import_folder)

    def sync_imports(self) -> list[SessionInfo]:
        """Pick up sessions from another computer in the watched folders: a new one that changed in the last week,
        and a longer copy of one picked up before. A transcript only grows, so the copy with more bytes is the
        newer one, whatever the clocks of the two computers say. A session that is on this computer already, or
        that was started without a window and has no title, is left alone. Returns the sessions copied."""
        with self.import_lock:
            changed = []
            for folder in self.import_from:
                for pattern in IMPORT_PATTERNS:
                    try:
                        paths = list(folder.glob(pattern))
                    except OSError:  # a share that is not there now
                        continue
                    for path in paths:
                        try:
                            stat = path.stat()
                        except OSError:
                            continue
                        if self.import_seen.get(path) != (stat.st_size, stat.st_mtime_ns):
                            changed.append((path, stat))
            copied = []
            oldest = (datetime.now() - timedelta(days=NEW_IMPORT_DAYS)).timestamp()
            for path, stat in sorted(changed, key=lambda item: item[1].st_size, reverse=True):
                try:
                    info = self.pick_up(path, stat, oldest)
                except OSError as error:
                    log.info("could not copy %s: %s", path, error)
                    continue  # not marked as seen: tried again next time
                self.import_seen[path] = (stat.st_size, stat.st_mtime_ns)
                if info is not None:
                    copied.append(info)
            return copied

    def pick_up(self, path: Path, stat: os.stat_result, oldest: float) -> SessionInfo | None:
        session_id = path.stem if SESSION_ID.match(path.stem) else recorded_id(path)
        if not session_id:
            return None
        imports = self.imports_folder()
        target = imports / f"{session_id}.jsonl"
        try:
            known = target.stat().st_size
        except OSError:
            known = None
        if known is None:
            if stat.st_mtime < oldest or self.session_file(session_id) is not None:
                return None
            found = session_start(path)
            if not found or (found[2] and not custom_title(path)):
                return None
        elif stat.st_size <= known:
            return None
        imports.mkdir(parents=True, exist_ok=True)
        self.import_folder.mkdir(parents=True, exist_ok=True)
        if not copy_lines(path, target, stat.st_mtime_ns):
            return None
        found = session_start(target)
        return SessionInfo(self.name, session_id, self.import_folder,
                           custom_title(target) or (found[1] if found else session_id),
                           datetime.fromtimestamp(target.stat().st_mtime), True)

    def fork(self, session: SessionInfo, role: str) -> "ClaudeCodeSession":
        if session.imported:
            self.import_folder.mkdir(parents=True, exist_ok=True)
            self.sync_imports()  # the newest copy: the fork knows the last minutes on the other computer too
        return ClaudeCodeSession(self, session.id, Path(session.project_dir), role)

    def resume(self, session: SessionInfo, session_id: str, role: str) -> "ClaudeCodeSession":
        """The meeting's own fork again after its process ended: it keeps the brief and every turn so far."""
        return ClaudeCodeSession(self, session_id, Path(session.project_dir), role, fork=False)

    def neutral_dir(self) -> Path:
        self.neutral_folder.mkdir(parents=True, exist_ok=True)
        return self.neutral_folder

    def new_session(self, role: str) -> "ClaudeCodeSession":
        return ClaudeCodeSession(self, None, None, role)

    def oneshot(self, prompt: str, role: str) -> str:
        args = self.args("-p", "--model", self.models[role], *NO_TOOLS_NOT_SAVED, *NO_HOOKS_NO_MCP,
                         "--output-format", "json")
        process = subprocess.Popen(args, cwd=self.neutral_dir(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                                   env=subscription_env())
        try:
            stdout, stderr = process.communicate(prompt, timeout=ONESHOT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            stop_tree(process)
            process.communicate()
            raise RuntimeError(f"claude did not answer within {ONESHOT_TIMEOUT_S} s") from None
        lines = stdout.strip().splitlines()
        try:
            result = json.loads(lines[-1])
        except (IndexError, ValueError):
            detail = stderr.strip()[-ERROR_CHARS:]
            raise RuntimeError(f"claude exited (code {process.returncode}): {detail}") from None
        if result.get("is_error") or result.get("subtype") != "success":
            raise RuntimeError(error_text(result))
        return result.get("result") or ""


def stop_tree(process: subprocess.Popen) -> None:
    """Stop a CLI process and everything it started. An npm install runs claude.cmd, so on Windows the process we
    started is cmd.exe and the CLI is its child, which TerminateProcess would leave running: taskkill /T ends the
    whole tree. Elsewhere the CLI is the process itself."""
    if WINDOWS and process.poll() is None:
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                           creationflags=NO_WINDOW, timeout=CLOSE_WAIT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            log.warning("taskkill failed: %s", error)
    for stop in (process.terminate, process.kill):
        try:
            stop()
            process.wait(CLOSE_WAIT_S)
            return
        except (OSError, subprocess.TimeoutExpired):
            continue


def unsafe_start(event: dict, tools: tuple[str, ...]) -> str:
    """What is wrong with a session as its init event describes it: tools beyond those asked for, an MCP server, or
    tools without the permission mode that refuses the rest. Empty when the session is as asked."""
    if not isinstance(event.get("tools"), list):
        return "it did not list its tools"
    extra = sorted(set(map(str, event["tools"])) - set(tools))
    if extra:
        return "extra tools: " + ", ".join(extra)
    servers = [str(server.get("name", "?")) if isinstance(server, dict) else str(server)
               for server in event.get("mcp_servers") or []]
    if servers:
        return "MCP servers: " + ", ".join(servers)
    if tools and event.get("permissionMode") != FORK_PERMISSION_MODE:
        return f"permission mode {event.get('permissionMode')}"
    return ""


class ClaudeCodeSession:
    def __init__(self, engine: ClaudeCodeEngine, source_id: str | None, project_dir: Path | None, role: str,
                 persist: bool = True, fork: bool = True):
        self.engine = engine
        self.source_id = source_id
        self.project_dir = project_dir
        self.id = str(uuid.uuid4())
        self.model = engine.models[role]
        self.cost = last_cost(engine.session_file(source_id)) if source_id else 0.0
        self.turns = 0
        self.partial = False
        self.busy = False
        self.dead = False
        self.stale = 0
        self.lock = threading.Lock()
        self.events = queue.Queue()
        self.stderr = deque(maxlen=STDERR_LINES)
        self.neutral = None
        self.tools = FORK_TOOLS if source_id else ()
        self.started = False  # its init event was seen and checked
        self.children: list[ClaudeCodeSession] = []  # one-off questions still running: they end with this session
        if source_id:
            if not fork:
                self.id = source_id
            as_fork = ("--fork-session", "--session-id", self.id) if fork else ()
            args = engine.args("-p", "--resume", source_id, *as_fork, "--model", self.model, *STREAM_JSON,
                               *READ_ONLY_TOOLS, *NO_HOOKS_NO_MCP)
            if not persist:
                args.append("--no-session-persistence")
            elif fork:
                engine.remember_fork(self.id)
        else:
            args = engine.args("-p", "--model", self.model, *STREAM_JSON, *NO_TOOLS_NOT_SAVED, *NO_HOOKS_NO_MCP)
            self.neutral = engine.neutral_dir()
        try:
            self.process = subprocess.Popen(args, cwd=self.neutral or project_dir, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                                            errors="replace", creationflags=NO_WINDOW, env=subscription_env())
        except OSError:
            self.remove_neutral()
            raise
        threading.Thread(target=self.read_stdout, daemon=True).start()
        self.stderr_reader = threading.Thread(target=self.read_stderr, daemon=True)
        self.stderr_reader.start()

    def read_stdout(self) -> None:
        for line in self.process.stdout:
            if line.startswith("{"):
                try:
                    self.events.put(json.loads(line))
                except ValueError:
                    continue
        self.events.put(None)

    def read_stderr(self) -> None:
        for line in self.process.stderr:
            if line.strip():
                self.stderr.append(line.strip())

    def write(self, text: str, images: list[bytes] | tuple = ()) -> None:
        line = json.dumps({"type": "user", "message": {"role": "user", "content": user_content(text, images)}}) + "\n"
        try:
            self.process.stdin.write(line)
            self.process.stdin.flush()
        except (OSError, ValueError):
            return

    def send(self, text: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]:
        with self.lock:
            if self.busy:
                raise RuntimeError("a turn is already running in this session")
            self.busy = True
        done = False
        try:
            if self.dead:
                done = True
                yield self.exit_error()
                return
            self.write(text, images)
            while not done:
                try:
                    event = self.events.get(timeout=self.engine.idle_timeout_s)
                except queue.Empty:
                    done = self.dead = True
                    self.end_process()
                    yield EngineError(f"claude sent nothing for {self.engine.idle_timeout_s:g} s; the session was "
                                      "stopped", fatal=True)
                    break
                if event is None:
                    done = self.dead = True
                    yield self.exit_error()
                elif self.stale:
                    if event.get("type") == "result":
                        self.stale -= 1
                else:
                    for item in self.parse(event):
                        done = done or isinstance(item, (TurnDone, EngineError))
                        yield item
        finally:
            if not done:
                self.stale += 1
            self.busy = False

    def parse(self, event: dict) -> Iterator[AgentEvent]:
        kind = event.get("type")
        if event.get("parent_tool_use_id"):
            return
        if kind == "system" and event.get("subtype") == "init":
            self.id = event.get("session_id") or self.id
            self.model = event.get("model") or self.model
            problem = unsafe_start(event, self.tools)
            self.started = not problem
            if problem:
                self.dead = True
                self.end_process()
                yield EngineError(UNSAFE.format(problem=problem), fatal=True)
        elif not self.started and (kind in ("stream_event", "assistant") or (
                kind == "result" and not event.get("is_error"))):
            self.dead = True
            self.end_process()
            yield EngineError(UNSAFE.format(problem=NO_START), fatal=True)
        elif kind == "stream_event":
            self.partial = True
            data = event.get("event") or {}
            delta = data.get("delta") or {}
            if data.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                yield TextDelta(delta["text"])
        elif kind == "assistant" and not self.partial:
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and block.get("text"):
                    yield TextDelta(block["text"])
        elif kind == "rate_limit_event":
            yield LimitUpdate(parse_limit(event.get("rate_limit_info") or {}))
        elif kind == "result":
            yield self.finish(event)

    def finish(self, result: dict) -> AgentEvent:
        total = float(result.get("total_cost_usd") or 0)
        cost, self.cost = max(total - self.cost, 0.0), max(total, self.cost)
        if result.get("is_error") or result.get("subtype") != "success":
            return EngineError(error_text(result))
        self.turns += 1
        usage = result.get("usage") or {}
        return TurnDone(result.get("result") or "",
                        Usage(usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                              usage.get("cache_read_input_tokens", 0), usage.get("cache_creation_input_tokens", 0),
                              cost, self.model),
                        [denial.get("tool_name", "") for denial in result.get("permission_denials") or []])

    def exit_error(self) -> EngineError:
        try:
            code = self.process.wait(CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            code = None
        self.stderr_reader.join(CLOSE_WAIT_S)
        detail = " | ".join(self.stderr)[-ERROR_CHARS:]
        return EngineError(f"claude exited (code {code})" + (f": {detail}" if detail else ""), fatal=True)

    def ask_once(self, text: str, role: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]:
        if self.source_id is None:
            child = ClaudeCodeSession(self.engine, None, None, role)
        else:
            source = self.id if self.turns else self.source_id
            child = ClaudeCodeSession(self.engine, source, self.project_dir, role, persist=False)
        self.children.append(child)
        try:
            yield from child.send(text, images)
        finally:
            self.children.remove(child)
            child.close()

    def end_process(self) -> None:
        stop_tree(self.process)

    def close(self) -> None:
        for child in list(self.children):
            child.end_process()
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.process.wait(CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            self.end_process()
        self.remove_neutral()

    def remove_neutral(self) -> None:
        self.neutral = None
