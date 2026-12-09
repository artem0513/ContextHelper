import re
import threading
from collections import deque
from typing import Callable

from contexthelper import prompts
from contexthelper.engine.base import AgentEngine, AgentSession, EngineError, TurnDone
from contexthelper.triggers import CYRILLIC

ROLE = "filter"
MIN_WORDS = 3
LATIN_WORD_SHARE = 0.8
TURNS_PER_SESSION = 40
MAX_PENDING_LINES = 6
LATIN_LETTER = re.compile("[a-z]", re.I)
CYRILLIC_LETTER = re.compile(f"[{CYRILLIC}]", re.I)


def mostly_latin(text: str, min_words: int = MIN_WORDS) -> bool:
    latin = cyrillic = 0
    for word in text.split():
        if CYRILLIC_LETTER.search(word):
            cyrillic += 1
        elif LATIN_LETTER.search(word):
            latin += 1
    return latin >= min_words and latin >= LATIN_WORD_SHARE * (latin + cyrillic)


class Translator:
    def __init__(self, engine: AgentEngine, target: str, on_error: Callable[[str], None], join_s: float):
        self.engine = engine
        self.target = target
        self.on_error = on_error
        self.join_s = join_s
        self.lock = threading.Lock()
        self.wake = threading.Condition(self.lock)
        self.first: deque = deque()
        self.lines: deque = deque()
        self.enabled = False
        self.closed = False
        self.generation = 0
        self.session: AgentSession | None = None
        self.turns = 0
        self.thread: threading.Thread | None = None

    def set_enabled(self, enabled: bool) -> bool:
        with self.lock:
            if self.closed:
                return False
            if enabled != self.enabled:
                self.enabled = enabled
                self.generation += 1
                self.first.clear()
                self.lines.clear()
                self.wake.notify()
            if enabled and self.thread is None:
                self.thread = threading.Thread(target=self.work, name="translator", daemon=True)
                self.thread.start()
            return True

    def set_target(self, target: str) -> bool:
        with self.lock:
            if self.closed:
                return False
            if target == self.target:
                return True
            dropped = [(old, self.target) for old in (*self.first, *self.lines)]
            self.target = target
            self.first.clear()
            self.lines.clear()
        for (_, callback), language in dropped:
            callback("", language)
        return True

    def add(self, text: str, done: Callable[[str, str], None], first: bool = False) -> bool:
        with self.lock:
            if not self.enabled or self.closed:
                return False
            (self.first if first else self.lines).append((text, done))
            dropped = [self.lines.popleft() for _ in range(len(self.lines) - MAX_PENDING_LINES)]
            target = self.target
            self.wake.notify()
        for _, callback in dropped:
            callback("", target)
        return True

    def current(self, generation: int) -> bool:
        with self.lock:
            return generation == self.generation and not self.closed

    def work(self) -> None:
        while True:
            with self.lock:
                while not (self.closed or self.first or self.lines or (self.session is not None and not self.enabled)):
                    self.wake.wait()
                if self.closed:
                    break
                job = (self.generation, self.target, *(self.first or self.lines).popleft()) if self.enabled else None
            if job is None:
                self.drop_session()
                continue
            generation, target, text, done = job
            try:
                result = self.translate(text, target, generation)
            except Exception as error:
                self.drop_session()
                if self.current(generation):
                    self.on_error(f"translation: {error}")
                result = None
            if self.current(generation):
                done(result or "", target)
        self.drop_session()

    def translate(self, text: str, target: str, generation: int) -> str | None:
        if self.session is not None and self.turns >= TURNS_PER_SESSION:
            self.drop_session()
        session = self.session
        if session is None:
            session = self.start_session(generation)
            if session is None:
                return None
        reply = None
        lost = False
        for event in session.send(prompts.translate(text, target)):
            if isinstance(event, TurnDone):
                reply = event.text
            elif isinstance(event, EngineError):
                if self.current(generation):
                    self.on_error(f"translation: {event.message}")
                lost = lost or event.fatal
        self.turns += 1
        if lost and session is self.session:
            self.drop_session()
        return " ".join(reply.split()) if reply else None

    def start_session(self, generation: int) -> AgentSession | None:
        session = self.engine.new_session(ROLE)
        with self.lock:
            kept = generation == self.generation and not self.closed
            if kept:
                self.session, self.turns = session, 0
        if not kept:
            self.close_session(session)
        return session if kept else None

    def drop_session(self) -> None:
        with self.lock:
            session, self.session = self.session, None
        if session is not None:
            self.close_session(session)

    def close_session(self, session: AgentSession) -> None:
        try:
            session.close()
        except Exception as error:
            self.on_error(f"translation: {error}")

    def close(self) -> bool:
        with self.lock:
            self.closed = True
            self.enabled = False
            self.generation += 1
            self.first.clear()
            self.lines.clear()
            self.wake.notify()
            thread = self.thread
        self.drop_session()
        if thread is None:
            return True
        thread.join(self.join_s)
        return not thread.is_alive()
