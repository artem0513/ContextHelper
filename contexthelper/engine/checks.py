import json
import subprocess
from dataclasses import dataclass
from typing import Callable

from contexthelper.engine.claude_code import NO_WINDOW, find_claude, subscription_env
from contexthelper.engine.codex import codex_env, find_codex

CHECK_TIMEOUT_S = 20
ERROR_CHARS = 300
CLAUDE_INSTALL_URL = "https://code.claude.com/docs/en/setup"
CLAUDE_SUBSCRIPTION_METHODS = ("claude.ai", "oauth_token")
CLAUDE_MISSING = ("Claude Code CLI (claude) was not found. Install it, then run claude once in a terminal and sign "
                  "in with your Claude subscription.")
CLAUDE_SIGN_IN = "Sign in with claude in a terminal if you have not yet."
CLAUDE_SIGNED_OUT = "Not signed in. Run claude in a terminal and sign in with your Claude subscription."
CODEX_INSTALL_URL = "https://developers.openai.com/codex"
CODEX_MISSING = ("Codex was not found. Install the Codex app (or the codex CLI) and sign in with your ChatGPT "
                 "account.")
CODEX_SIGNED_IN = "Signed in to Codex with your ChatGPT account."
CODEX_API_KEY = ("Codex is signed in with an API key, not with ChatGPT. ContextHelper uses only the subscription: "
                 "sign in to Codex with your ChatGPT account.")
CODEX_SIGNED_OUT = "Not signed in. Open Codex and sign in with your ChatGPT account."


@dataclass
class Availability:
    ready: bool
    text: str
    help_url: str = ""


@dataclass
class EngineChoice:
    name: str
    label: str
    subscription: str
    check: Callable[[], Availability] | None = None


def run_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=subscription_env(), creationflags=NO_WINDOW, timeout=CHECK_TIMEOUT_S)


def claude_sign_in(path: str, run: Callable[[list[str]], subprocess.CompletedProcess]) -> tuple[bool, str]:
    try:
        status = json.loads(run([path, "auth", "status", "--json"]).stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return True, CLAUDE_SIGN_IN
    if not isinstance(status, dict) or "loggedIn" not in status:
        return True, CLAUDE_SIGN_IN
    if not status["loggedIn"]:
        return False, CLAUDE_SIGNED_OUT
    method = status.get("authMethod")
    if method not in CLAUDE_SUBSCRIPTION_METHODS:
        return False, (f"Signed in with {method}, not with a Claude subscription. ContextHelper uses only the "
                       "subscription: run claude auth login in a terminal.")
    plan = status.get("subscriptionType")
    return True, "Signed in with your Claude subscription" + (f" ({plan})." if plan else ".")


def check_claude(find: Callable[[], str | None] = find_claude,
                 run: Callable[[list[str]], subprocess.CompletedProcess] = run_cli) -> Availability:
    path = find()
    if not path:
        return Availability(False, CLAUDE_MISSING, CLAUDE_INSTALL_URL)
    try:
        version = run([path, "--version"])
    except (OSError, subprocess.TimeoutExpired) as error:
        return Availability(False, f"Found {path}, but it does not start: {error}", CLAUDE_INSTALL_URL)
    if version.returncode != 0:
        detail = (version.stderr or version.stdout).strip()[-ERROR_CHARS:]
        return Availability(False, f"Found {path}, but claude --version failed: {detail}", CLAUDE_INSTALL_URL)
    signed_in, account = claude_sign_in(path, run)
    return Availability(signed_in, f"Claude Code CLI: {path}\nVersion: {version.stdout.strip()}\n{account}")


def run_codex_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=codex_env(), creationflags=NO_WINDOW, timeout=CHECK_TIMEOUT_S)


def check_codex(find: Callable[[], str | None] = find_codex,
                run: Callable[[list[str]], subprocess.CompletedProcess] = run_codex_cli) -> Availability:
    path = find()
    if not path:
        return Availability(False, CODEX_MISSING, CODEX_INSTALL_URL)
    try:
        result = run([path, "login", "status"])
    except (OSError, subprocess.TimeoutExpired) as error:
        return Availability(False, f"Found {path}, but it does not start: {error}", CODEX_INSTALL_URL)
    status = f"{result.stdout or ''} {result.stderr or ''}"
    if "ChatGPT" in status:
        return Availability(True, CODEX_SIGNED_IN)
    if "API key" in status:
        return Availability(False, CODEX_API_KEY)
    return Availability(False, CODEX_SIGNED_OUT)
