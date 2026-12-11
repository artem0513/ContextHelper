"""Codex: the Codex CLI on the owner's ChatGPT subscription.

A live session keeps one local app-server and streams the final answer after verifying its recorded turn policy.
App-server must prove the requested file, network, approval and tool configuration before it receives a prompt.
One-off requests and configurations that cannot be verified use isolated `codex exec` with user config and rules
disabled. Both paths use the same permission profile and turn off connectors, plugins, browsers, computer use,
image generation, subagents, memories and web search. General meetings, translation and checks run without tools.
A recorded policy that violates the requested restrictions stops Codex for the rest of the app's run."""
import json
import logging
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import tomllib
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Iterator

from contexthelper.engine.base import AgentEvent, EngineError, SessionInfo, TextDelta, TurnDone, Usage
from contexthelper.engine.claude_code import (NEUTRAL_DIR, NO_WINDOW, SECRET_PATHS, SESSION_LIMIT, TITLE_CHARS,
                                              stop_tree)
from contexthelper.engine.codex_rpc import RpcError, RpcPipe, ServerRequest

log = logging.getLogger(__name__)

WINDOWS = sys.platform == "win32"
CODEX = "codex"
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
OWN_THREADS_FILE = Path.home() / ".contexthelper" / "codex-threads.txt"  # threads this app made: never listed
# The Codex app from the Microsoft Store keeps its CLI in its package folder, which cannot be listed; the registry
# names that folder. The folder carries the version, so the CLI is looked up again when the app was updated.
PACKAGES_KEY = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
PACKAGE_PREFIX = "OpenAI.Codex_"
PACKAGE_VERSION = re.compile(r"^OpenAI\.Codex_(\d+(?:\.\d+)*)_")
PACKAGE_CLI = Path("app") / "resources" / "codex.exe"
MAC_APP_CLI = Path("/Applications/Codex.app/Contents/Resources/codex")
SESSIONS_GLOB = "*/*/*/rollout-*.jsonl"  # ~/.codex/sessions/<year>/<month>/<day>/rollout-<time>-<id>.jsonl
THREAD_NAMES = "session_index.jsonl"
# The thread list the Codex app shows; it also has the threads whose session files Codex compressed. Its name carries
# a schema number, so the newest is read, and the session files are the fallback when its shape is not as expected.
STATE_GLOB = "state_*.sqlite"
THREADS_QUERY = ("SELECT id, cwd, COALESCE(NULLIF(name, ''), NULLIF(title, ''), first_user_message), updated_at, "
                 "source FROM threads WHERE archived = 0")
MILLISECONDS = 10 ** 12  # a time above this is in milliseconds, not seconds
USER_SOURCES = ("vscode", "cli")  # threads started in the Codex app or in codex in a terminal; "exec" ones are scripts
HEADLESS_SOURCE = "exec"
NOT_A_REQUEST = ("<", "# AGENTS.md instructions")  # context Codex puts in a user message before the request
LONG_PATH = "\\\\?\\"
SCAN_LINES = 300
EFFORTS = {"review": "medium", "normal": "low", "filter": "low", "hard": "high"}
PROFILE = "contexthelper"
APPROVAL = "never"  # nothing is asked, so whatever the profile does not allow is refused
WINDOWS_SANDBOX = "elevated"  # the only Windows sandbox mode the profile was measured to hold in
OFF_FEATURES = ("apps", "plugins", "remote_plugin", "computer_use", "browser_use", "browser_use_external",
                "in_app_browser", "image_generation", "multi_agent", "hooks", "goals", "tool_suggest", "memories")
RUN_FEATURES = ("shell_tool", "unified_exec", "code_mode_host", "view_image")  # off when there is no working session
NO_SUBAGENTS = "agents.enabled=false"
# The places with keys are the Claude fork's list (claude_code.SECRET_PATHS), in Codex's form: folders and files in
# the home folder are denied by path, and file patterns inside the project and the folder it sits in. A pattern in the
# last part of a home path names its files, since Codex takes no pattern outside a folder it scans.
HOME_FILE_PATTERNS = {"~/.m2/settings*.xml": ("~/.m2/settings.xml", "~/.m2/settings-security.xml"),
                      "~/.cargo/credentials*": ("~/.cargo/credentials", "~/.cargo/credentials.toml")}
ANYWHERE = "//**/"
GLOB_SCAN_DEPTH = 4  # folders deep the patterns reach: measured cheap for a project and the folder it sits in
# The subscription only: an API key in the environment (the OpenAI key is for speech) would bill the API instead.
API_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")
IDLE_TIMEOUT_S = 180
ONESHOT_TIMEOUT_S = 600
EXIT_WAIT_S = 2  # after its answer the CLI can linger for minutes: it gets this long to end by itself
READER_WAIT_S = 2
ARCHIVE_TIMEOUT_S = 30
STDERR_LINES = 20
ERROR_CHARS = 500
NO_IMAGES = ("[The owner attached {count} screenshot(s), but Codex cannot be shown images here: answer from the text "
             "and say in WHY that the screenshot was not seen.]\n\n")
STOPPED = "Codex was stopped for this run of the app: a session was not read-only as asked ({problem})."
SESSION_STOPPED = "The Codex session was stopped."
SERVER_CONFIG = {"notify": [], "model_provider": "openai", "allow_login_shell": False,
                 "forced_login_method": "chatgpt"}
SERVER_DISABLED = ("skill_mcp_dependency_install", "shell_snapshot")
STREAM_USER_SETTINGS = {"model", "model_reasoning_effort", "service_tier", "projects", "desktop", "computer_use",
                        "memories", "features", "marketplaces", "mcp_servers", "plugins", "notify", "windows"}
CONFIG_NAME = re.compile(r"[A-Za-z0-9_-]+")
NO_TURN_POLICY = "no policy was recorded"


class UnsafeServer(RpcError):
    pass


def home_secrets() -> list[str]:
    paths = []
    for path in SECRET_PATHS:
        if not path.startswith("~/"):
            continue
        if path in HOME_FILE_PATTERNS:
            paths += HOME_FILE_PATTERNS[path]
        else:
            paths.append(path.removesuffix("/**"))
    return list(dict.fromkeys(paths))


def secret_files() -> list[str]:
    return ["**/" + path[len(ANYWHERE):] for path in SECRET_PATHS if path.startswith(ANYWHERE)]


def package_version(name: str) -> tuple[int, ...]:
    found = PACKAGE_VERSION.match(name)
    return tuple(int(part) for part in found.group(1).split(".")) if found else ()


def find_codex() -> str | None:
    found = shutil.which(CODEX)
    if found:
        return found
    if WINDOWS:
        return store_codex()
    return str(MAC_APP_CLI) if MAC_APP_CLI.is_file() else None


def store_codex() -> str | None:
    import winreg
    found = []
    try:
        packages = winreg.OpenKey(winreg.HKEY_CURRENT_USER, PACKAGES_KEY)
    except OSError:
        return None
    with packages:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(packages, index)
            except OSError:
                break
            index += 1
            if not name.startswith(PACKAGE_PREFIX):
                continue
            try:
                with winreg.OpenKey(packages, name) as package:
                    root = Path(winreg.QueryValueEx(package, "PackageRootFolder")[0])
            except OSError:
                continue
            if (root / PACKAGE_CLI).is_file():
                found.append((package_version(name), root / PACKAGE_CLI))
    return str(max(found)[1]) if found else None


def codex_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in API_ENV:
        env.pop(name, None)
    return env


def toml_string(text: str) -> str:
    return json.dumps(text)  # a JSON string is a TOML basic string


def scan_folder(project: Path | None) -> Path | None:
    """The folder the project sits in, whose other projects get the file patterns too; not a drive or the home
    folder (scanning those took 14-24 s a turn), nor a folder above home."""
    if project is None:
        return None
    folder = Path(project).absolute().parent
    home = Path.home().absolute()
    if folder == folder.parent or folder == home or home.is_relative_to(folder):
        return None
    return folder


def permission_profile(project: Path | None) -> list[str]:
    """Read the disk, never the places with keys; write nothing; no network."""
    deny = toml_string("deny")
    entries = [f"{toml_string(path)}={deny}" for path in home_secrets()]
    folder = scan_folder(project)
    if folder is not None:
        entries += [f"{toml_string(folder.as_posix() + '/' + glob)}={deny}" for glob in secret_files()]
    files = ", ".join(f"{toml_string(glob)}={deny}" for glob in secret_files())
    filesystem = (f'{{":root"="read", {", ".join(entries)}, "glob_scan_max_depth"={GLOB_SCAN_DEPTH}, '
                  f'":workspace_roots"={{"."="read", {files}}}}}')
    return ["-c", f'default_permissions="{PROFILE}"', "-c", f"permissions.{PROFILE}.filesystem={filesystem}",
            "-c", f"permissions.{PROFILE}.network={{enabled=false}}"]


def owner_config(home: Path) -> dict:
    try:
        with (home / "config.toml").open("rb") as config:
            return tomllib.load(config)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def path_is_absent(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def streamable_config(home: Path, folder: Path) -> dict | None:
    """App-server cannot skip user config and rules. Use it only with settings we can override and verify."""
    try:
        if not path_is_absent(home / "environments.toml"):
            return None
        rules = home / "rules"
        if not path_is_absent(rules) and any(path.suffix.lower() == ".rules" for path in rules.iterdir()):
            return None
        folder = folder.resolve(strict=True)
        config_home = home.resolve()
        if any(not path_is_absent(parent / ".codex" / filename)
               for parent in (folder, *folder.parents) if parent / ".codex" != config_home
               for filename in ("config.toml", "rules")):
            return None
        if not path_is_absent(folder / "config.toml"):
            return None
        path = home / "config.toml"
        if path.is_symlink():
            return None
        config = {} if path_is_absent(path) else tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if set(config) - STREAM_USER_SETTINGS:
        return None
    features = config.get("features", {})
    servers = config.get("mcp_servers", {})
    if not isinstance(features, dict) or not isinstance(servers, dict):
        return None
    if any(value is not False and name not in OFF_FEATURES + RUN_FEATURES + SERVER_DISABLED
           for name, value in features.items()):
        return None
    if not all(CONFIG_NAME.fullmatch(name) and isinstance(value, dict) for name, value in servers.items()):
        return None
    if not isinstance(config.get("windows", {}), dict) or set(config.get("windows", {})) - {"sandbox"}:
        return None
    return config


def without_nulls(settings: dict) -> dict:
    return {key: without_nulls(value) if isinstance(value, dict) else value
            for key, value in settings.items() if value is not None}


def rollout_start(path: Path) -> tuple[str, str, str, str] | None:
    """A Codex session file's id, folder, source and first request."""
    meta = None
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for number, line in enumerate(lines):
                if number >= SCAN_LINES:
                    break
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                payload = record.get("payload") if isinstance(record, dict) else None
                if not isinstance(payload, dict):
                    continue
                if record.get("type") == "session_meta" and meta is None:
                    meta = payload
                elif meta is not None and record.get("type") == "response_item" and payload.get("role") == "user":
                    text = request_text(payload)
                    if text:
                        return (str(meta.get("id") or ""), clean_folder(str(meta.get("cwd") or "")),
                                meta.get("source") if isinstance(meta.get("source"), str) else "", text)
    except OSError:
        return None
    return None


def request_text(message: dict) -> str:
    for part in message.get("content") or []:
        text = part.get("text") if isinstance(part, dict) else None
        if isinstance(text, str) and text.strip() and not text.lstrip().startswith(NOT_A_REQUEST):
            return " ".join(text.split())[:TITLE_CHARS]
    return ""


def clean_folder(folder: str) -> str:
    return folder[len(LONG_PATH):] if folder.startswith(LONG_PATH) else folder


def unsafe_policy(context: dict) -> str:
    """What is wrong with a thread as its session file records it: approvals asked, writes, network or another
    profile. Empty when it is as asked."""
    if context.get("approval_policy") != APPROVAL:
        return f"approval policy {context.get('approval_policy')}"
    if (context.get("sandbox_policy") or {}).get("type") != "read-only":
        return f"sandbox {(context.get('sandbox_policy') or {}).get('type')}"
    if (context.get("active_permission_profile") or {}).get("id") != PROFILE:
        return "another permission profile"
    profile = context.get("permission_profile") or {}
    if profile.get("network") != "restricted":
        return f"network {profile.get('network')}"
    entries = (profile.get("file_system") or {}).get("entries") or []
    if any(isinstance(entry, dict) and entry.get("access") == "write" for entry in entries):
        return "it may write files"
    return ""


class CodexEngine:
    name = "codex"
    label = "Codex"

    def __init__(self, models: dict[str, str] | None = None, executable: str | None = None,
                 codex_home: Path | None = None, own_threads: Path | None = None, neutral_dir: Path | None = None,
                 idle_timeout_s: float = IDLE_TIMEOUT_S):
        self.home = Path(codex_home) if codex_home else CODEX_HOME
        config = owner_config(self.home)
        model = config.get("model") if isinstance(config.get("model"), str) else ""
        self.models = {role: model for role in EFFORTS} | {role: name for role, name in (models or {}).items() if name}
        tier = config.get("service_tier")
        self.tier = tier if isinstance(tier, str) else ""
        self.command: list[str] | None = [executable] if executable else None  # found when first needed
        self.sessions_dir = self.home / "sessions"
        self.own_threads_file = Path(own_threads) if own_threads else OWN_THREADS_FILE
        self.neutral_folder = Path(neutral_dir) if neutral_dir else NEUTRAL_DIR
        self.idle_timeout_s = idle_timeout_s
        self.stopped = ""  # why Codex may not run again in this run of the app
        self.archiving: dict[str, threading.Thread] = {}
        self.lock = threading.Lock()

    def cli(self) -> list[str]:
        """The CLI, found again when the one used before is gone (the Store app was updated)."""
        command = self.command
        if command and (len(command) > 1 or Path(command[0]).is_file() or shutil.which(command[0])):
            return command
        found = find_codex()
        if found:
            self.command = [found]
        return self.command or [CODEX]

    def exec_args(self, folder: Path, model: str, effort: str, project: Path | None) -> list[str]:
        args = [*self.cli(), "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
                "-C", str(folder), *self.policy_args(model, effort, project)]
        return args

    def policy_args(self, model: str, effort: str, project: Path | None) -> list[str]:
        args = ["-c", f"approval_policy={toml_string(APPROVAL)}", "-c", 'web_search="disabled"',
                "-c", f"model_reasoning_effort={toml_string(effort)}", "-c", NO_SUBAGENTS,
                *permission_profile(project)]
        if WINDOWS:
            args += ["-c", f"windows.sandbox={toml_string(WINDOWS_SANDBOX)}"]
        if self.tier:
            args += ["-c", f"service_tier={toml_string(self.tier)}"]
        if model:
            args += ["-m", model]
        for feature in OFF_FEATURES + (() if project else RUN_FEATURES):
            args += ["--disable", feature]
        return args

    def server_args(self, folder: Path, effort: str, project: Path | None) -> list[str] | None:
        config = streamable_config(self.home, folder)
        if config is None:
            return None
        args = [*self.cli(), "app-server", "--stdio", *self.policy_args("", effort, project)]
        for key, value in SERVER_CONFIG.items():
            args += ["-c", f"{key}={json.dumps(value)}"]
        for name in config.get("mcp_servers", {}):
            args += ["-c", f"mcp_servers.{name}.enabled=false"]
        for feature in SERVER_DISABLED:
            args += ["--disable", feature]
        return args

    def own_threads(self) -> set[str]:
        try:
            return set(self.own_threads_file.read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def remember_thread(self, thread_id: str) -> None:
        self.own_threads_file.parent.mkdir(parents=True, exist_ok=True)
        with self.own_threads_file.open("a", encoding="utf-8") as threads:
            threads.write(thread_id + "\n")

    def thread_names(self) -> dict[str, str]:
        names = {}
        try:
            with (self.home / THREAD_NAMES).open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(record, dict) and isinstance(record.get("thread_name"), str):
                        names[str(record.get("id"))] = " ".join(record["thread_name"].split())[:TITLE_CHARS]
        except OSError:
            pass
        return names

    def session_file(self, thread_id: str) -> Path | None:
        return next(self.sessions_dir.glob(f"*/*/*/rollout-*-{thread_id}.jsonl"), None)

    def list_sessions(self, include_headless: bool = False, limit: int = SESSION_LIMIT) -> list[SessionInfo]:
        sources = USER_SOURCES + ((HEADLESS_SOURCE,) if include_headless else ())
        try:
            return self.listed_threads(sources, limit)
        except (sqlite3.Error, OSError, ValueError, TypeError) as error:
            log.info("the Codex thread list could not be read (%s): reading the session files", error)
            return self.listed_files(sources, limit)

    def state_db(self) -> Path:
        found = sorted(self.home.glob(STATE_GLOB), key=lambda path: (len(path.stem), path.stem))
        if not found:
            raise OSError("no thread list")
        return found[-1]

    def listed_threads(self, sources: tuple[str, ...], limit: int) -> list[SessionInfo]:
        own = self.own_threads()
        sessions = []
        connection = sqlite3.connect(f"{self.state_db().as_uri()}?mode=ro", uri=True)
        try:
            rows = connection.execute(THREADS_QUERY).fetchall()
        finally:
            connection.close()
        for thread_id, folder, title, updated, source in rows:
            if source not in sources or not thread_id or thread_id in own or not folder or not title:
                continue
            stamp = float(updated) / (1000 if float(updated) > MILLISECONDS else 1)
            sessions.append(SessionInfo(self.name, str(thread_id), Path(clean_folder(str(folder))),
                                        " ".join(str(title).split())[:TITLE_CHARS], datetime.fromtimestamp(stamp)))
        sessions.sort(key=lambda session: session.updated, reverse=True)
        return sessions[:limit]

    def listed_files(self, sources: tuple[str, ...], limit: int) -> list[SessionInfo]:
        stamped = []
        for path in self.sessions_dir.glob(SESSIONS_GLOB):
            try:
                stamped.append((path.stat().st_mtime, path))
            except OSError:
                continue
        names = self.thread_names()
        own = self.own_threads()
        sessions = []
        for mtime, path in sorted(stamped, reverse=True):
            found = rollout_start(path)
            if not found or not found[0] or found[0] in own or not found[1]:
                continue
            thread_id, folder, source, request = found
            if source not in sources:
                continue
            sessions.append(SessionInfo(self.name, thread_id, Path(folder), names.get(thread_id) or request,
                                        datetime.fromtimestamp(mtime)))
            if len(sessions) >= limit:
                break
        return sessions

    def sync_imports(self) -> list[SessionInfo]:
        return []  # sessions from another computer are Claude Code transcripts

    def unsafe_thread(self, thread_id: str, turn_id: str | None = None) -> str:
        """Check a thread's last recorded policy; empty when it is read-only as asked."""
        path = self.session_file(thread_id)
        if path is None:
            return "its session file was not found"
        context = None
        try:
            with path.open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if '"turn_context"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("type") == "turn_context" and isinstance(record.get("payload"), dict):
                        payload = record["payload"]
                        if turn_id is None or turn_id == payload.get("turn_id"):
                            context = payload
        except OSError as error:
            return f"its session file could not be read: {error}"
        return unsafe_policy(context) if context is not None else NO_TURN_POLICY

    def stop_all(self, problem: str) -> None:
        self.stopped = problem

    def archive(self, thread_id: str) -> threading.Thread:
        """Out of the owner's Codex thread list: a meeting's thread is the app's, not theirs."""
        def run():
            try:
                subprocess.run([*self.cli(), "archive", thread_id], capture_output=True, stdin=subprocess.DEVNULL,
                               creationflags=NO_WINDOW, env=codex_env(), timeout=ARCHIVE_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired) as error:
                log.info("could not archive %s: %s", thread_id, error)
        thread = threading.Thread(target=run, daemon=True)
        with self.lock:
            self.archiving[thread_id] = thread
        thread.start()
        return thread

    def unarchive(self, thread_id: str) -> None:
        """Back in use: an archive still running for it ends first, so it cannot land after this."""
        with self.lock:
            pending = self.archiving.pop(thread_id, None)
        if pending is not None:
            pending.join(ARCHIVE_TIMEOUT_S)
        try:
            subprocess.run([*self.cli(), "unarchive", thread_id], capture_output=True, stdin=subprocess.DEVNULL,
                           creationflags=NO_WINDOW, env=codex_env(), timeout=ARCHIVE_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            log.info("could not unarchive %s: %s", thread_id, error)

    def fork(self, session: SessionInfo, role: str) -> "CodexSession":
        return StreamingCodexSession(self, session.id, Path(session.project_dir), role)

    def resume(self, session: SessionInfo, session_id: str, role: str) -> "CodexSession":
        """The meeting's own fork again: it keeps the brief and every turn so far."""
        return StreamingCodexSession(self, session_id, Path(session.project_dir), role, fork=False)

    def neutral_dir(self) -> Path:
        self.neutral_folder.mkdir(parents=True, exist_ok=True)
        return self.neutral_folder

    def new_session(self, role: str) -> "CodexSession":
        session_class = CodexSession if role == "filter" else StreamingCodexSession
        return session_class(self, None, None, role)

    def oneshot(self, prompt: str, role: str) -> str:
        session = CodexSession(self, None, None, role, persist=False, timeout_s=ONESHOT_TIMEOUT_S)
        text = None
        for event in session.send(prompt):
            if isinstance(event, EngineError):
                raise RuntimeError(event.message)
            if isinstance(event, TurnDone):
                text = event.text
        if text is None:
            raise RuntimeError("codex gave no answer")
        return text


class CodexSession:
    def __init__(self, engine: CodexEngine, source_id: str | None, project_dir: Path | None, role: str,
                 persist: bool = True, fork: bool = True, timeout_s: float | None = None):
        self.engine = engine
        self.role = role
        self.model = engine.models.get(role, "")
        self.effort = EFFORTS.get(role, EFFORTS["normal"])
        self.source_id = source_id
        self.project_dir = Path(project_dir) if project_dir else None  # none: no working session, so no tools
        self.forking = fork and source_id is not None
        self.thread = None if fork or source_id is None else source_id
        self.id = self.thread or ""
        self.persist = persist
        self.resumed = not fork and source_id is not None  # may have been archived when its meeting ended
        self.unarchiving = False
        self.timeout_s = timeout_s or engine.idle_timeout_s
        self.turns = 0
        self.dead = False
        self.closed = False
        self.lifecycle = threading.Lock()
        self.checked = not persist  # a thread that is not saved leaves no file to check
        self.process: subprocess.Popen | None = None
        self.cleanup: threading.Thread | None = None
        self.archiving: threading.Thread | None = None
        self.children: list[CodexSession] = []

    def command(self) -> list[str]:
        folder = self.project_dir or self.engine.neutral_dir()
        args = self.engine.exec_args(folder, self.model, self.effort, self.project_dir)
        if not self.persist:
            args.append("--ephemeral")
        if self.thread:
            return args + ["resume", self.thread, "-"]
        if self.forking:
            return args + ["fork", self.source_id, "-"]
        return args + ["-"]

    def ready(self) -> None:
        if self.cleanup is not None:
            self.cleanup.join()
            self.cleanup = None
        with self.lifecycle:
            if self.closed or not self.resumed:
                return
            self.resumed = False
            self.unarchiving = True
        try:
            self.engine.unarchive(self.thread)
        finally:
            with self.lifecycle:
                self.unarchiving = False
            if self.closed:
                self.close()

    def send(self, text: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]:
        if self.engine.stopped:
            yield EngineError(STOPPED.format(problem=self.engine.stopped), fatal=True)
            return
        if self.dead or self.closed:
            yield EngineError(SESSION_STOPPED, fatal=True)
            return
        if images:
            text = NO_IMAGES.format(count=len(images)) + text
        self.ready()
        try:
            command = self.command()
            with self.lifecycle:
                process = None if self.closed else subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=codex_env())
                self.process = process
        except OSError as error:
            yield EngineError(f"codex could not start: {error}", fatal=True)
            return
        if process is None:
            yield EngineError(SESSION_STOPPED, fatal=True)
            return
        events: queue.Queue = queue.Queue()
        stderr: deque[str] = deque(maxlen=STDERR_LINES)
        threading.Thread(target=self.read_stdout, args=(process, events), daemon=True).start()
        stderr_reader = threading.Thread(target=self.read_stderr, args=(process, stderr), daemon=True)
        stderr_reader.start()
        try:
            process.stdin.write(text)
            process.stdin.close()
        except OSError:
            pass
        answer, usage, failure = "", None, ""
        while True:
            try:
                event = events.get(timeout=self.timeout_s)
            except queue.Empty:
                failure = f"codex sent nothing for {self.timeout_s:.0f} s"
                break
            if event is None:
                break
            kind = event.get("type")
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if kind == "thread.started" and self.thread is None:
                self.thread = self.id = str(event.get("thread_id") or "")
                if self.persist:
                    self.engine.remember_thread(self.thread)
            elif kind == "item.completed" and item.get("type") == "agent_message":
                answer = str(item.get("text") or "")  # the last message is the answer; earlier ones say what it does
            elif kind == "turn.completed":
                usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
                break
            elif kind == "turn.failed":
                failure = str((event.get("error") or {}).get("message") or "the turn failed")
                break
            elif kind == "error":
                failure = str(event.get("message") or "error")
        if self.closed:
            self.finish(process)
            self.close()
            yield EngineError(SESSION_STOPPED, fatal=True)
            return
        if usage is None:
            self.finish(process)
            stderr_reader.join(READER_WAIT_S)
            detail = failure or " | ".join(stderr)[-ERROR_CHARS:] or f"exit code {process.returncode}"
            yield EngineError(f"codex: {detail}", fatal=not self.thread)
            return
        problem = ""
        if not self.checked:
            # A fresh fork's rollout can still contain only the source history until Codex flushes this turn.
            self.finish(process)
            problem = self.engine.unsafe_thread(self.thread)
        with self.lifecycle:
            cancelled = self.closed
            if not cancelled and problem:
                self.dead = True
                self.engine.stop_all(problem)
            elif not cancelled:
                if self.checked:
                    # The answer is complete. Reap the CLI off the response path before reusing its thread.
                    self.cleanup = threading.Thread(target=self.finish, args=(process,), daemon=False)
                    self.cleanup.start()
                self.checked = True
        if cancelled:
            yield EngineError(SESSION_STOPPED, fatal=True)
            return
        if problem:
            yield EngineError(STOPPED.format(problem=problem), fatal=True)
            return
        self.turns += 1
        if answer:
            yield TextDelta(answer)
        cached = int(usage.get("cached_input_tokens") or 0)
        yield TurnDone(answer, Usage(input_tokens=max(0, int(usage.get("input_tokens") or 0) - cached),
                                     output_tokens=int(usage.get("output_tokens") or 0), cache_read_tokens=cached,
                                     model=self.model))

    def read_stdout(self, process: subprocess.Popen, events: queue.Queue) -> None:
        for line in process.stdout:
            if line.startswith("{"):
                try:
                    events.put(json.loads(line))
                except ValueError:
                    continue
        events.put(None)

    def read_stderr(self, process: subprocess.Popen, stderr: deque) -> None:
        for line in process.stderr:
            if line.strip() and "Reading additional input from stdin" not in line:
                stderr.append(line.strip())

    def finish(self, process: subprocess.Popen) -> None:
        try:
            process.wait(EXIT_WAIT_S)
        except subprocess.TimeoutExpired:
            stop_tree(process)
        self.process = None

    def ask_once(self, text: str, role: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]:
        if not self.closed:
            self.ready()
        with self.lifecycle:
            child = None
            if not self.closed:
                source = self.thread or self.source_id
                child = CodexSession(self.engine, source, self.project_dir, role, persist=False)
                self.children.append(child)
        if child is None:
            yield EngineError(SESSION_STOPPED, fatal=True)
            return
        try:
            yield from child.send(text, images)
        finally:
            with self.lifecycle:
                self.children.remove(child)

    def close(self) -> None:
        with self.lifecycle:
            self.closed = True
            process, cleanup = self.process, self.cleanup
            children = list(self.children)
        for child in children:
            child.close()
        if cleanup is not None:
            cleanup.join()
        elif process is not None:
            stop_tree(process)
        with self.lifecycle:
            if self.thread and self.persist and self.archiving is None and not self.unarchiving:
                self.archiving = self.engine.archive(self.thread)


class StreamingCodexSession(CodexSession):
    """Keep one private app-server per live session. Use isolated exec if the server cannot be verified."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rpc: RpcPipe | None = None
        self.shutdown_lock = threading.Lock()
        self.use_exec = False
        self.stream_config: dict | None = None
        self.tokens = {}

    def send(self, text: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]:
        if self.use_exec or self.engine.stopped or self.closed or self.dead:
            yield from super().send(text, images)
            return
        folder = self.project_dir or self.engine.neutral_dir()
        try:
            if self.rpc is None:
                self.ready()
                self.open_server(folder)
            if streamable_config(self.engine.home, folder) != self.stream_config:
                raise RpcError("Codex configuration changed")
        except (OSError, RpcError) as error:
            self.stop_server()
            if self.closed:
                super().close()  # a thread/started notification can have arrived during cancellation
                yield EngineError(SESSION_STOPPED, fatal=True)
                return
            if isinstance(error, (UnsafeServer, ServerRequest)):
                self.engine.stop_all(str(error))
                yield EngineError(STOPPED.format(problem=error), fatal=True)
                return
            self.use_exec = True
            log.info("using isolated codex exec (%s)", error)
            yield from super().send(text, images)
            return
        if images:
            text = NO_IMAGES.format(count=len(images)) + text
        try:
            yield from self.stream_turn(text)
        except (OSError, RpcError) as error:
            self.stop_server()
            if isinstance(error, (UnsafeServer, ServerRequest)) and not self.closed:
                self.engine.stop_all(str(error))
                yield EngineError(STOPPED.format(problem=error), fatal=True)
            else:
                detail = SESSION_STOPPED if self.closed else f"codex: {error}"
                yield EngineError(detail, fatal=True)

    def open_server(self, folder: Path) -> None:
        self.stream_config = streamable_config(self.engine.home, folder)
        command = self.engine.server_args(folder, self.effort, self.project_dir)
        if self.stream_config is None or command is None:
            raise RpcError("user or project configuration requires isolation")
        env = {name: value for name, value in codex_env().items()
               if not name.startswith(("CODEX_EXEC_SERVER_", "OPENAI_FEDERATION_", "OPENAI_IDENTITY_",
                                       "OPENAI_WORKLOAD_"))}
        env["CODEX_INTERNAL_APP_SERVER_REMOTE_CONTROL_DISABLED"] = "1"
        env["CODEX_HOME"] = str(self.engine.home)
        with self.lifecycle:
            if self.closed:
                raise RpcError(SESSION_STOPPED)
            self.process = subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                                            creationflags=NO_WINDOW, env=env)
            rpc = self.rpc = RpcPipe(self.process, self.timeout_s)
        rpc.request("initialize", {"clientInfo": {"name": "contexthelper", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
        rpc.write({"method": "initialized"})
        exported = rpc.request("config/read", {"cwd": str(folder), "includeLayers": True})
        self.verify_config(exported)
        if streamable_config(self.engine.home, folder) != self.stream_config:
            raise RpcError("Codex configuration changed during startup")
        params = {"cwd": str(folder), "permissions": PROFILE, "approvalPolicy": APPROVAL}
        if self.model:
            params["model"] = self.model
        if self.thread:
            method = "thread/resume"
            params.update(threadId=self.thread, excludeTurns=True)
        elif self.forking:
            method = "thread/fork"
            params.update(threadId=self.source_id, excludeTurns=True)
        else:
            method = "thread/start"
        if method != "thread/resume":
            params["ephemeral"] = not self.persist
        result = rpc.request(method, params, self.track_started)
        thread = (result.get("thread") or {}).get("id")
        if not isinstance(thread, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", thread):
            raise RpcError("app-server did not return a thread ID")
        if (self.thread and thread != self.thread) or (self.forking and thread == self.source_id):
            raise UnsafeServer("app-server returned a different thread than requested")
        self.record_thread(thread)
        if self.closed:
            self.close()
            raise RpcError(SESSION_STOPPED)
        policy = result.get("sandbox") or {}
        if (result.get("approvalPolicy") != APPROVAL or policy.get("type") != "readOnly"
                or policy.get("networkAccess") is not False
                or (result.get("activePermissionProfile") or {}).get("id") != PROFILE
                or result.get("modelProvider") != "openai"):
            raise UnsafeServer("app-server did not confirm the requested read-only profile")
        self.model = result.get("model") or self.model

    def track_started(self, event: dict) -> None:
        if self.thread is not None or event.get("method") != "thread/started":
            return
        thread = (event.get("params") or {}).get("thread") or {}
        thread_id = thread.get("id")
        # A newly started private server has no other threads. Still verify the parent on a fork.
        if (isinstance(thread_id, str) and re.fullmatch(r"[a-fA-F0-9-]{36}", thread_id)
                and thread_id != self.source_id and thread.get("forkedFromId") == self.source_id):
            self.record_thread(thread_id)

    def record_thread(self, thread_id: str) -> None:
        if self.thread is None:
            self.thread = self.id = thread_id
            if self.persist:
                self.engine.remember_thread(thread_id)

    def verify_config(self, exported: dict) -> None:
        config = exported.get("config") or {}
        expected = SERVER_CONFIG | {"approval_policy": APPROVAL, "web_search": "disabled",
                                    "default_permissions": PROFILE}
        layers = exported.get("layers")
        if not isinstance(layers, list):
            raise RpcError("app-server did not identify its configuration layers")
        sources = [layer.get("name") or {} for layer in layers]
        if any(source.get("type") not in {"sessionFlags", "user", "system"} for source in sources):
            raise RpcError("app-server has an unexpected configuration layer")
        if sum(source.get("type") == "sessionFlags" for source in sources) != 1:
            raise RpcError("app-server did not identify its startup overrides")
        user_sources = [source for source in sources if source.get("type") == "user"]
        user_file = self.engine.home / "config.toml"
        if (len(user_sources) > 1 or any(
                not isinstance(source.get("file"), str) or source.get("profile") is not None
                or Path(clean_folder(source["file"])).resolve() != user_file.resolve()
                for source in user_sources)
                or (not user_sources and not path_is_absent(user_file))):
            raise RpcError("app-server uses a different user configuration")
        if any(config.get(name) != value for name, value in expected.items()):
            raise RpcError("app-server did not apply the requested configuration")
        entries = permission_profile(self.project_dir)[1::2]
        permissions = tomllib.loads("\n".join(entries))["permissions"][PROFILE]
        effective = (config.get("permissions") or {}).get(PROFILE)
        if not isinstance(effective, dict) or without_nulls(effective) != permissions:
            raise RpcError("app-server did not apply the requested file and network restrictions")
        features = config.get("features") or {}
        disabled = OFF_FEATURES + SERVER_DISABLED + (() if self.project_dir else RUN_FEATURES)
        if (any(features.get(name) is not False for name in disabled)
                or (config.get("agents") or {}).get("enabled") is not False
                or any(server.get("enabled") is not False for server in (config.get("mcp_servers") or {}).values())
                or (WINDOWS and (config.get("windows") or {}).get("sandbox") != WINDOWS_SANDBOX)):
            raise RpcError("app-server did not disable all configured tools and integrations")

    def stream_turn(self, text: str) -> Iterator[AgentEvent]:
        rpc = self.rpc
        if rpc is None or self.closed:
            raise RpcError(SESSION_STOPPED)
        result = rpc.request("turn/start", {"threadId": self.thread, "approvalPolicy": APPROVAL,
                                           "permissions": PROFILE, "effort": self.effort,
                                           "input": [{"type": "text", "text": text}]})
        turn_id = (result.get("turn") or {}).get("id")
        if not turn_id:
            raise RpcError("app-server did not return a turn ID")
        answer, streamed = "", ""
        answer_id = None
        pending = []
        before, total = self.tokens, self.tokens
        checked = not self.persist
        while not self.closed:
            event = rpc.notification()
            method, data = event.get("method"), event.get("params") or {}
            if data.get("threadId") != self.thread:
                continue
            turn = data.get("turn") or {}
            if (data.get("turnId") or turn.get("id")) != turn_id:
                continue
            item = data.get("item") or {}
            if method == "item/started" and item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
                answer_id = item.get("id")
            elif method == "item/agentMessage/delta" and answer_id and data.get("itemId") == answer_id:
                if data.get("delta"):
                    pending.append(data["delta"])
            elif method == "item/completed" and item.get("type") == "agentMessage" and item.get("phase") in (
                    None, "final_answer"):
                answer = item.get("text") or ""
            elif method == "thread/tokenUsage/updated":
                total = (data.get("tokenUsage") or {}).get("total") or total
            done = method == "turn/completed"
            if done and turn.get("status") != "completed":
                self.tokens = total
                yield EngineError(f"codex: {(turn.get('error') or {}).get('message') or turn.get('status')}")
                return
            if (pending or done) and not checked:
                problem = self.engine.unsafe_thread(self.thread, turn_id)
                if problem and (done or problem not in (NO_TURN_POLICY, "its session file was not found")):
                    if self.closed:
                        break
                    raise UnsafeServer(problem)
                checked = not problem
            if pending and checked:
                for delta in pending:
                    streamed += delta
                    yield TextDelta(delta)
                pending.clear()
            if done:
                self.tokens = total
                self.turns += 1
                if answer.startswith(streamed) and answer[len(streamed):]:
                    yield TextDelta(answer[len(streamed):])
                used = {key: max(0, int(total.get(key, 0) - before.get(key, 0)))
                        for key in ("inputTokens", "cachedInputTokens", "outputTokens")}
                yield TurnDone(answer or streamed, Usage(
                    input_tokens=max(0, used["inputTokens"] - used["cachedInputTokens"]),
                    output_tokens=used["outputTokens"], cache_read_tokens=used["cachedInputTokens"],
                    model=self.model))
                return
        yield EngineError(SESSION_STOPPED, fatal=True)

    def stop_server(self) -> None:
        with self.shutdown_lock:
            with self.lifecycle:
                rpc, self.rpc = self.rpc, None
            if rpc is not None:
                try:
                    rpc.process.stdin.close()
                except (OSError, ValueError):
                    pass
                self.finish(rpc.process)

    def close(self) -> None:
        with self.lifecycle:
            self.closed = True
        self.stop_server()
        super().close()
