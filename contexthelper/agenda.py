import threading
from dataclasses import asdict, dataclass, field
from typing import Callable

from contexthelper import prompts
from contexthelper.echo import normalized, similarity
from contexthelper.engine.base import AgentEngine, AgentSession, EngineError, TurnDone
from contexthelper.transcript import ME, THEM, Utterance

OPEN, CURRENT, PARTIAL, ANSWERED, SKIPPED = "open", "current", "partial", "answered", "skipped"
DONE = (ANSWERED, SKIPPED)
MARKED = "marked by you"
ROLE = "filter"
ASKED_SHARE = 0.75
WORD_SIMILARITY = 0.75
CONTENT_WORD_CHARS = 4
TURNS_PER_SESSION = 20


@dataclass
class Item:
    id: int
    text: str
    ask: str = ""
    criteria: list[str] = field(default_factory=list)
    status: str = OPEN
    answer: str = ""
    follow_up: str = ""
    asked: bool = False


def content_words(text: str) -> list[str]:
    words = normalized(text).split()
    return [word for word in words if len(word) >= CONTENT_WORD_CHARS] or words


def says(line: str, target: str) -> bool:
    wanted, heard = content_words(target), normalized(line).split()
    if not wanted or not heard:
        return False
    found = sum(1 for word in wanted if any(similarity(word, other) >= WORD_SIMILARITY for other in heard))
    return found >= ASKED_SHARE * len(wanted)


class Agenda:
    def __init__(self, texts: list[str] | tuple = ()):
        lines = [" ".join(text.split()) for text in texts]
        self.items = [Item(number, text, text) for number, text in enumerate((t for t in lines if t), 1)]
        self.current: Item | None = None
        self.since = 0
        self.upto = 0
        self.heard = False
        self.checking = False
        self.last_me: Utterance | None = None
        self.epoch = 0
        self.advance()

    def payload(self) -> dict:
        return {"items": [asdict(item) for item in self.items], "current": self.current.id if self.current else None,
                "checking": self.checking}

    def item(self, item_id: int) -> Item | None:
        return next((item for item in self.items if item.id == item_id), None)

    def prepared(self, results: list[tuple[str, list[str]]]) -> None:
        for item, (ask, criteria) in zip(self.items, results):
            item.ask, item.criteria = ask or item.text, list(criteria)

    def advance(self) -> None:
        if self.current is not None:
            return
        following = next((item for item in self.items if item.status == OPEN), None) or next(
            (item for item in self.items if item.status == PARTIAL), None)
        if following is not None:
            self.focus(following)

    def focus(self, item: Item) -> None:
        if item.status != PARTIAL:
            item.status = CURRENT
        item.asked = False
        self.current, self.heard, self.last_me = item, False, None
        self.epoch += 1

    def leave(self, status: str | None = None) -> None:
        item, self.current = self.current, None
        self.epoch += 1
        if item is None:
            return
        item.asked = False
        if status:
            item.status = status
        elif item.status == CURRENT:
            item.status = OPEN

    def hear(self, utterance: Utterance, index: int) -> float | None:
        item = self.current
        if item is None:
            return None
        if utterance.speaker == THEM:
            self.heard = self.heard or (item.asked and index >= self.upto)
            return None
        if utterance.speaker != ME or item.asked:
            return None
        before, self.last_me = self.last_me, utterance
        targets = [target for target in (item.ask, item.text, item.follow_up) if target]
        if any(says(utterance.text, target) for target in targets):
            return utterance.start
        if before is not None and any(says(f"{before.text} {utterance.text}", target) for target in targets):
            return before.start
        return None

    def asked(self, since: int, upto: int, heard: bool = False) -> bool:
        if self.current is None:
            return False
        self.current.asked, self.since, self.upto, self.heard = True, since, upto, heard
        self.epoch += 1
        return True

    def due(self, quiet: bool, upto: int) -> Item | None:
        item = self.current
        if item is None or not item.asked or not self.heard or self.checking or not quiet:
            return None
        self.checking, self.heard, self.upto = True, False, upto
        return item

    def checked(self, item_id: int, epoch: int, status: str, answer: str, follow_up: str) -> None:
        self.checking = False
        item = self.current
        if item is None or item.id != item_id or epoch != self.epoch:
            return
        if status == prompts.ANSWERED:
            item.answer, item.follow_up = answer or item.answer, ""
            self.leave(ANSWERED)
            self.advance()
        elif status == prompts.PARTIAL:
            item.status, item.answer, item.follow_up = PARTIAL, answer or item.answer, follow_up

    def skip(self) -> bool:
        if self.current is None:
            return False
        self.leave(SKIPPED)
        self.advance()
        return True

    def mark_answered(self, item_id: int) -> bool:
        item = self.item(item_id)
        if item is None:
            return False
        item.answer, item.follow_up = item.answer or MARKED, ""
        if item is self.current:
            self.leave(ANSWERED)
            self.advance()
        else:
            item.status = ANSWERED
        return True

    def reopen(self, item_id: int) -> bool:
        item = self.item(item_id)
        if item is None or item.status not in (*DONE, PARTIAL):
            return False
        item.answer, item.follow_up = "", ""
        self.epoch += 1
        if item is self.current:
            item.status, item.asked = CURRENT, False
        else:
            item.status = OPEN
        self.advance()
        return True

    def select(self, item_id: int) -> bool:
        item = self.item(item_id)
        if item is None or item is self.current:
            return False
        self.leave()
        if item.status in DONE:
            item.answer, item.follow_up = "", ""
        self.focus(item)
        return True

    def waiting(self) -> list[Item]:
        return [item for item in self.items if item.status in (OPEN, PARTIAL) and item is not self.current]


class Evaluator:
    def __init__(self, engine: AgentEngine, on_error: Callable[[str], None], join_s: float):
        self.engine = engine
        self.on_error = on_error
        self.join_s = join_s
        self.lock = threading.Lock()
        self.session: AgentSession | None = None
        self.turns = 0
        self.thread: threading.Thread | None = None
        self.closed = False

    def check(self, prompt: str, done: Callable[[str | None], None]) -> bool:
        with self.lock:
            if self.closed or (self.thread is not None and self.thread.is_alive()):
                return False
            self.thread = threading.Thread(target=self.run, args=(prompt, done), name="agenda", daemon=True)
            self.thread.start()
            return True

    def run(self, prompt: str, done: Callable[[str | None], None]) -> None:
        reply = None
        try:
            reply = self.ask(prompt)
        except Exception as error:
            self.drop_session()
            self.report(str(error))
        with self.lock:
            if self.thread is threading.current_thread():
                self.thread = None
        done(reply)

    def report(self, message: str) -> None:
        if not self.closed:
            self.on_error(f"agenda: {message}")

    def ask(self, prompt: str) -> str | None:
        if self.session is not None and self.turns >= TURNS_PER_SESSION:
            self.drop_session()
        session = self.session or self.start_session()
        if session is None:
            return None
        reply, lost = None, False
        for event in session.send(prompt):
            if isinstance(event, TurnDone):
                reply = event.text
            elif isinstance(event, EngineError):
                self.report(event.message)
                lost = lost or event.fatal
        self.turns += 1
        if lost:
            self.drop_session()
        return reply

    def start_session(self) -> AgentSession | None:
        session = self.engine.new_session(ROLE)
        with self.lock:
            kept = not self.closed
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
            self.report(str(error))

    def close(self) -> bool:
        with self.lock:
            self.closed = True
            thread = self.thread
        self.drop_session()
        if thread is None:
            return True
        thread.join(self.join_s)
        return not thread.is_alive()
