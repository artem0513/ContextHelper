import itertools
import queue
import re
import threading
from typing import Callable

from contexthelper import prompts
from contexthelper.engine.base import AgentEngine, AgentSession, EngineError, TurnDone
from contexthelper.triggers import CYRILLIC

ROLE = "filter"
MIN_WORDS = 3
LATIN_WORD_SHARE = 0.8
TURNS_PER_SESSION = 40
STOP, FIRST, IN_ORDER = -1, 0, 1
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
        self.jobs: queue.PriorityQueue = queue.PriorityQueue()
        self.order = itertools.count()
        self.lock = threading.Lock()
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
            if enabled and self.thread is None:
                self.thread = threading.Thread(target=self.work, name="translator", daemon=True)
                self.thread.start()
            return True

    def add(self, text: str, done: Callable[[str], None], first: bool = False) -> bool:
        with self.lock:
            if not self.enabled or self.closed:
                return False
            self.jobs.put((FIRST if first else IN_ORDER, next(self.order), self.generation, text, done))
            return True

    def current(self, generation: int) -> bool:
        with self.lock:
            return generation == self.generation and not self.closed

    def work(self) -> None:
        while True:
            _, _, generation, text, done = self.jobs.get()
            if done is None:
                break
            if not self.current(generation):
                continue
            try:
                result = self.translate(text)
            except Exception as error:
                self.on_error(f"translation: {error}")
                result = None
            if self.current(generation):
                done(result or "")
        self.drop_session()

    def translate(self, text: str) -> str | None:
        if self.session is not None and self.turns >= TURNS_PER_SESSION:
            self.drop_session()
        if self.session is None:
            self.session = self.engine.new_session(ROLE)
            self.turns = 0
        session = self.session
        reply = None
        lost = False
        for event in session.send(prompts.translate(text, self.target)):
            if isinstance(event, TurnDone):
                reply = event.text
            elif isinstance(event, EngineError):
                self.on_error(f"translation: {event.message}")
                lost = lost or event.fatal
        self.turns += 1
        if lost and session is self.session:
            self.drop_session()
        return " ".join(reply.split()) if reply else None

    def drop_session(self) -> None:
        session, self.session = self.session, None
        if session is None:
            return
        try:
            session.close()
        except Exception as error:
            self.on_error(f"translation: {error}")

    def close(self) -> bool:
        with self.lock:
            self.closed = True
            self.enabled = False
            self.generation += 1
            thread = self.thread
        if thread is None:
            return True
        self.jobs.put((STOP, next(self.order), self.generation, "", None))
        thread.join(self.join_s)
        if thread.is_alive():
            self.drop_session()
            thread.join(self.join_s)
        return not thread.is_alive()
