import io
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from contexthelper.audio import SAMPLE_RATE, read_wav
from contexthelper.config import Settings
from contexthelper.engine.base import EngineError, LimitUpdate, SessionInfo, TextDelta, TurnDone, Usage
from contexthelper.events import EventBus
from contexthelper.stt.base import Transcript

ME_LEVEL, THEM_LEVEL = 0.2, 0.5
HINT = "SAY: -\nWHY: nothing new\nSOURCE: none"
BRIEF = """## PROJ-142
- OrderService.cancelOrder retries twice.

GLOSSARY: {"names": ["Maria"], "tickets": ["PROJ-142"], "terms": ["OrderService.cancelOrder"]}"""
SUMMARY = "## Decisions\n- Keep the retry (Maria)."
TRANSLATE = "Translate this line"
CHECK = "You track the owner's agenda"
AGENDA = "Before the call the owner wrote down their agenda"
SUGGEST = "The owner wants an agenda for this call"
SUGGESTED = ("ITEM 1\nTEXT: PS carrier blocks QA\nASK: Felipe, can you set up the PS carrier?\n"
             "QUESTIONS: Can you set it up?; When?\n\nITEM 2\nTEXT: PR review\nASK: Santiago, could you review the PR?\n"
             "QUESTIONS: This week?")
NOT_YET = "ITEM 1\nSTATUS: not_discussed\nANSWER: -\nLEFT: -"


class FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class ScaledClock:
    def __init__(self, speed: float):
        self.speed = speed
        self.started = time.monotonic()

    def __call__(self) -> float:
        return (time.monotonic() - self.started) * self.speed


def energy(frame) -> float:
    return 1.0 if np.sqrt(np.mean(frame ** 2)) > 0.01 else 0.0


def tone(seconds: float, level: float = THEM_LEVEL) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def wait_for(predicate, timeout: float = 5.0, step: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


class FakeSession:
    def __init__(self, engine: "FakeEngine", source: SessionInfo | None, role: str, number: int):
        self.engine = engine
        self.source = source
        self.role = role
        self.id = f"{'fork' if source else 'new'}-{number}"
        self.model = role
        self.sent: list[str] = []
        self.images: list[list[bytes]] = []
        self.asked: list[tuple[str, str]] = []
        self.closed = False
        self.turns = 0

    def send(self, text, images=()):
        self.sent.append(text)
        self.images.append(list(images))
        return self.counted(self.engine.reply(text))

    def counted(self, events):
        for event in events:
            if isinstance(event, TurnDone):
                self.turns += 1
            yield event

    def ask_once(self, text, role, images=()):
        self.asked.append((text, role))
        return self.engine.reply(text)

    def close(self):
        self.closed = True


class FakeEngine:
    name = "fake"
    import_hint = "pick the session file"
    import_filter = "Session (*.jsonl)"

    def __init__(self, replies=(), oneshot_replies=(), limit=None):
        self.replies = list(replies)
        self.oneshot_replies = list(oneshot_replies)
        self.translation_replies: list = []
        self.limit = limit
        self.calls: list[tuple] = []
        self.forks: list[FakeSession] = []
        self.sessions: list[FakeSession] = []
        self.imported: list[SessionInfo] = []
        self.hold = threading.Event()
        self.hold.set()
        self.turn_started = threading.Event()
        self.translation_hold = threading.Event()
        self.translation_hold.set()
        self.translation_started = threading.Event()
        self.check_replies: list = []
        self.check_hold = threading.Event()
        self.check_hold.set()
        self.check_started = threading.Event()
        self.usage = Usage(input_tokens=100, output_tokens=10, cache_read_tokens=1000, cache_write_tokens=50,
                           cost_usd=0.01)

    def list_sessions(self, include_headless=False):
        self.calls.append(("list_sessions",))
        return [session_info()] + self.imported

    def import_session(self, file):
        self.calls.append(("import_session", Path(file)))
        if Path(file).suffix != ".jsonl":
            raise ValueError("not a session file")
        info = SessionInfo("fake", Path(file).stem, Path("imported"), "Task on the other computer",
                           datetime(2026, 12, 9, 15, 0), True)
        self.imported.append(info)
        return info

    def fork(self, session, role):
        self.calls.append(("fork", session.id, role))
        fork = FakeSession(self, session, role, len(self.forks) + 1)
        self.forks.append(fork)
        return fork

    def resume(self, session, session_id, role):
        self.calls.append(("resume", session_id, role))
        fork = FakeSession(self, session, role, len(self.forks) + 1)
        fork.id = session_id
        self.forks.append(fork)
        return fork

    def new_session(self, role):
        self.calls.append(("new_session", role))
        session = FakeSession(self, None, role, len(self.sessions) + 1)
        self.sessions.append(session)
        return session

    def oneshot(self, prompt, role):
        self.calls.append(("oneshot", role, prompt))
        if self.oneshot_replies:
            reply = self.oneshot_replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return "YES" if "YES or NO" in prompt else "- earlier: small talk"

    def default_reply(self, text):
        if "GLOSSARY:" in text and "cheat sheet" in text:
            return BRIEF
        if text.startswith(SUGGEST) or f"\n\n{SUGGEST}" in text:
            return SUGGESTED
        if AGENDA in text:
            count = sum(1 for line in text.split("The owner's agenda:")[-1].splitlines() if line[:1].isdigit())
            return "\n".join(f"ITEM {n}\nASK: Question {n} said out loud?\nQUESTIONS: point {n}a?; point {n}b?"
                             for n in range(1, count + 1))
        if text.startswith("The call is over"):
            return SUMMARY
        return HINT

    def reply(self, text):
        if text.startswith(TRANSLATE):
            yield from self.translation(text)
            return
        if text.startswith(CHECK):
            yield from self.check(text)
            return
        self.turn_started.set()
        self.hold.wait(10)
        reply = self.replies.pop(0) if self.replies else self.default_reply(text)
        if isinstance(reply, EngineError):
            yield reply
            return
        middle = len(reply) // 2
        yield TextDelta(reply[:middle])
        yield TextDelta(reply[middle:])
        if self.limit is not None:
            yield LimitUpdate(self.limit)
        yield TurnDone(reply, Usage(**vars(self.usage)))

    def translation(self, text):
        self.translation_started.set()
        self.translation_hold.wait(10)
        reply = self.translation_replies.pop(0) if self.translation_replies else "RU " + text.splitlines()[-1]
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, EngineError):
            yield reply
            return
        yield TurnDone(reply, Usage(**vars(self.usage)))

    def check(self, text):
        self.check_started.set()
        self.check_hold.wait(10)
        reply = self.check_replies.pop(0) if self.check_replies else NOT_YET
        if isinstance(reply, EngineError):
            yield reply
            return
        if isinstance(reply, Exception):
            raise reply
        yield TurnDone(reply, Usage(**vars(self.usage)))

    @property
    def fork_session(self) -> FakeSession:
        return self.forks[0]


class ScriptedRecognizer:
    name = "scripted"

    def __init__(self, me=(), them=(), fail=()):
        self.texts = {"me": list(me), "them": list(them)}
        self.fail = set(fail)
        self.calls: list[dict] = []
        self.lock = threading.Lock()

    def transcribe(self, wav_bytes, language=None, prompt=None, keywords=None):
        audio = read_wav(io.BytesIO(wav_bytes))
        speaker = "them" if np.max(np.abs(audio)) > (ME_LEVEL + THEM_LEVEL) / 2 else "me"
        with self.lock:
            self.calls.append({"speaker": speaker, "language": language, "prompt": prompt, "keywords": keywords})
            number = len(self.calls)
            if number in self.fail:
                raise RuntimeError("HTTP 500")
            text = self.texts[speaker].pop(0) if self.texts[speaker] else ""
        return Transcript(text, 0.1, self.name)


class NullSource:
    def __init__(self):
        self.started: list[str] = []
        self.stopped = 0

    def start(self, meeting_id, on_audio, on_error=None):
        self.started.append(meeting_id)

    def stop(self):
        self.stopped += 1


class Recorder:
    def __init__(self, bus: EventBus):
        self.events = []
        self.lock = threading.Lock()
        bus.subscribe(self.add)

    def add(self, event):
        with self.lock:
            self.events.append(event)

    def of(self, kind):
        with self.lock:
            return [e.data for e in self.events if e.kind == kind]

    def kinds(self):
        with self.lock:
            return [e.kind for e in self.events]


def session_info(project_dir: Path | None = None) -> SessionInfo:
    return SessionInfo("fake", "work-session", project_dir or Path("work"), "Working session",
                       datetime(2026, 12, 5, 10, 0))


def settings(tmp_path: Path, **overrides) -> Settings:
    values = {"my_names": ["Artem", "Артем", "Артём", "Тёма"], "topics": [], "meetings_dir": tmp_path / "meetings",
              "echo_filter": False, "voices": False, "people_file": tmp_path / "people.json"}
    values.update(overrides)
    return Settings(path=tmp_path / "settings.json", **values)
