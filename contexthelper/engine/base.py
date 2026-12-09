from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator, Protocol


@dataclass
class SessionInfo:
    engine: str
    id: str
    project_dir: Path
    title: str
    updated: datetime


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    model: str = ""


@dataclass
class LimitInfo:
    kind: str
    utilization: float | None
    resets_at: datetime | None
    status: str


@dataclass
class TextDelta:
    text: str


@dataclass
class TurnDone:
    text: str
    usage: Usage
    denied_tools: list[str] = field(default_factory=list)


@dataclass
class LimitUpdate:
    info: LimitInfo


@dataclass
class EngineError:
    message: str
    fatal: bool = False


AgentEvent = TextDelta | TurnDone | LimitUpdate | EngineError


class AgentSession(Protocol):
    id: str
    model: str

    def send(self, text: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]: ...

    def ask_once(self, text: str, role: str, images: list[bytes] | tuple = ()) -> Iterator[AgentEvent]: ...

    def close(self) -> None: ...


class AgentEngine(Protocol):
    name: str

    def list_sessions(self, include_headless: bool = False) -> list[SessionInfo]: ...

    def fork(self, session: SessionInfo, role: str) -> AgentSession: ...

    def new_session(self, role: str) -> AgentSession: ...

    def oneshot(self, prompt: str, role: str) -> str: ...
