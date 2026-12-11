import threading
from dataclasses import asdict, dataclass, field
from typing import Callable

from contexthelper import prompts
from contexthelper.echo import normalized, similarity
from contexthelper.engine.base import AgentEngine, AgentSession, EngineError, SessionInfo, TurnDone
from contexthelper.transcript import ME, THEM, Utterance

OPEN, CURRENT, PARTIAL, ANSWERED, SKIPPED, MISSED = "open", "current", "partial", "answered", "skipped", "missed"
DONE = (ANSWERED, SKIPPED)
UNFINISHED = (OPEN, CURRENT, PARTIAL)
MARKED = "marked by you"
ROLE = "filter"
ASKED_SHARE = 0.75
WORD_SIMILARITY = 0.75
CONTENT_WORD_CHARS = 4
TURNS_PER_SESSION = 20
CHECK_WORDS = 20  # the agenda is checked again only after this many new spoken words...
CHECK_EVERY_S = 45.0  # ...and at most this often, unless the question the owner asked has just been answered
CHECK_OVERLAP = 2  # lines before the new part that a check also reads, so it sees what an answer replies to
NO_SUGGESTIONS = "Could not generate an agenda: the assistant returned no points."


def agenda_item_key(text: str) -> str:
    return " ".join(text.split()).casefold()


class AgendaRequest:
    """Run one cancellable agenda request with the engine's normal checks for a read-only fork."""

    def __init__(self, engine: AgentEngine, session: SessionInfo | None, role: str):
        self.engine, self.session, self.role = engine, session, role
        self.lock = threading.Lock()
        self.agent: AgentSession | None = None
        self.closed = False

    def run(self, prompt: str) -> list[tuple[str, str, list[str]]]:
        if self.closed:
            return []
        agent = self.engine.fork(self.session, self.role) if self.session else self.engine.new_session(self.role)
        with self.lock:
            kept = not self.closed
            if kept:
                self.agent = agent
        if not kept:
            agent.close()
            return []
        reply = ""
        try:
            for event in agent.send(prompt):
                if self.closed:
                    return []
                if isinstance(event, EngineError):
                    raise RuntimeError(event.message)
                if isinstance(event, TurnDone):
                    reply = event.text
        finally:
            with self.lock:
                self.closed, self.agent = True, None
            agent.close()
        suggestions = prompts.parse_suggested(reply)
        if not suggestions:
            raise RuntimeError(NO_SUGGESTIONS)
        return suggestions

    def close(self) -> None:
        with self.lock:
            self.closed = True
            agent, self.agent = self.agent, None
        if agent is not None:
            agent.close()


@dataclass
class Item:
    id: int
    text: str
    ask: str = ""
    questions: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    status: str = OPEN
    answer: str = ""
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


def own_questions(item: Item, left: list[str]) -> list[str]:
    """The item's own questions that a check names as still open, in their own wording: a question the check made
    up is dropped."""
    return [own for own in item.questions if any(says(own, said) or says(said, own) for said in left)]


class Agenda:
    """The owner's agenda for a call. A check of the call marks each item covered, partly covered (with the
    questions still open) or not discussed yet; at the end an item nobody talked about is missed."""

    def __init__(self, texts: list[str] | tuple = (), details: dict[str, tuple[str, list[str]]] | None = None):
        lines = [" ".join(text.split()) for text in texts]
        self.items = [Item(number, text, text, [text], [text])
                      for number, text in enumerate((t for t in lines if t), 1)]
        self.current: Item | None = None
        self.since = 0
        self.upto = 0
        self.heard = False
        self.checking = False
        self.checked_upto = 0
        self.checked_at: float | None = None
        self.changes = 0
        self.last_me: Utterance | None = None
        self.ready: set[int] = set()
        if details:
            prepared = [item for item in self.items if item.text in details]
            ids = [item.id for item in prepared]
            self.prepared([details[item.text] for item in prepared], ids)
            self.ready.update(ids)
        self.advance()

    def payload(self) -> dict:
        return {"items": [asdict(item) for item in self.items], "current": self.current.id if self.current else None,
                "checking": self.checking}

    def item(self, item_id: int) -> Item | None:
        return next((item for item in self.items if item.id == item_id), None)

    def add(self, suggested: list[tuple[str, str, list[str]]]) -> int:
        """Append new topics without changing existing items, and return the number added."""
        number = max((item.id for item in self.items), default=0)
        used = {agenda_item_key(item.text) for item in self.items}
        added = 0
        for text, ask, questions in suggested:
            text = " ".join(text.split())
            key = agenda_item_key(text)
            if not key or key in used:
                continue
            used.add(key)
            number += 1
            added += 1
            questions = list(questions) or [text]
            self.items.append(Item(number, text, ask or text, questions, list(questions)))
            self.ready.add(number)
        self.advance()
        return added

    def unfinished(self) -> list[Item]:
        return [item for item in self.items if item.status in UNFINISHED]

    def prepared(self, results: list[tuple[str, list[str]]], ids: list[int] | None = None) -> None:
        items = self.items if ids is None else [item for item in self.items if item.id in ids]
        for item, (ask, questions) in zip(items, results):
            item.ask = ask or item.text
            if questions:
                item.questions = list(questions)
                if item.status in (OPEN, CURRENT):
                    item.left = list(questions)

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

    def leave(self, status: str | None = None) -> None:
        item, self.current = self.current, None
        if item is None:
            return
        item.asked = False
        if status:
            item.status = status
        elif item.status == CURRENT:
            item.status = OPEN

    def line(self, item: Item) -> str:
        """What the owner can say now for this item: the next open question once part of it is covered."""
        if item.status == PARTIAL and item.left:
            return item.left[0]
        return item.ask or item.text

    def hear(self, utterance: Utterance, index: int) -> float | None:
        """Notes the line; returns when the owner started asking the current item, if this line asks it."""
        item = self.current
        if item is None:
            return None
        if utterance.speaker == THEM:
            self.heard = self.heard or (item.asked and index >= self.upto)
            return None
        if utterance.speaker != ME or item.asked:
            return None
        before, self.last_me = self.last_me, utterance
        targets = list(dict.fromkeys(target for target in (self.line(item), item.ask, item.text) if target))
        if any(says(utterance.text, target) for target in targets):
            return utterance.start
        if before is not None and any(says(f"{before.text} {utterance.text}", target) for target in targets):
            return before.start
        return None

    def asked(self, since: int, upto: int, heard: bool = False) -> bool:
        if self.current is None:
            return False
        self.current.asked, self.since, self.upto, self.heard = True, since, upto, heard
        return True

    def due(self, quiet: bool, upto: int, words: int, now: float) -> tuple[int, int] | None:
        """The lines of the call to check now, from..to, or None. words: spoken words since the last check."""
        if self.checking or not quiet or upto <= self.checked_upto or not self.unfinished():
            return None
        answered = self.current is not None and self.current.asked and self.heard
        if not answered and (words < CHECK_WORDS or (self.checked_at is not None
                                                     and now - self.checked_at < CHECK_EVERY_S)):
            return None
        self.checking, self.heard, self.checked_at = True, False, now
        if answered:
            self.current.asked = False  # one check reads their answer; after it the normal limits apply again
        start = min(self.checked_upto, self.since) if answered else self.checked_upto
        return max(0, start - CHECK_OVERLAP), upto

    def rest(self, upto: int) -> tuple[int, int] | None:
        """The lines not checked yet, for the last check when the call ends."""
        if upto <= self.checked_upto or not self.unfinished():
            return None
        return max(0, self.checked_upto - CHECK_OVERLAP), upto

    def checked(self, changes: int, upto: int, results: dict[int, tuple[str, str, list[str]]] | None) -> None:
        self.checking = False
        if results is None or changes != self.changes:
            return  # failed, or the owner changed the agenda meanwhile: the next check reads this part again
        self.checked_upto = max(self.checked_upto, upto)
        for item in self.unfinished():
            status, answer, left = results.get(item.id, (prompts.NOT_DISCUSSED, "", []))
            if status == prompts.NOT_DISCUSSED:
                continue
            item.answer = answer or item.answer
            item.asked = False
            if status == prompts.COVERED or not left:
                self.close(item, ANSWERED)
            else:
                item.status, item.left = PARTIAL, own_questions(item, left) or item.left
        self.advance()

    def close(self, item: Item, status: str) -> None:
        item.left = []
        if item is self.current:
            self.leave(status)
        else:
            item.status, item.asked = status, False

    def skip(self) -> bool:
        if self.current is None:
            return False
        self.changes += 1
        self.leave(SKIPPED)
        self.advance()
        return True

    def mark_answered(self, item_id: int) -> bool:
        item = self.item(item_id)
        if item is None:
            return False
        self.changes += 1
        item.answer = item.answer or MARKED
        self.close(item, ANSWERED)
        self.advance()
        return True

    def reopen(self, item_id: int) -> bool:
        item = self.item(item_id)
        if item is None or item.status not in (*DONE, PARTIAL, MISSED):
            return False
        self.changes += 1
        item.answer, item.left = "", list(item.questions)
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
            self.changes += 1
            item.status, item.answer, item.left = OPEN, "", list(item.questions)
        self.focus(item)
        return True

    def end(self) -> None:
        """The call is over: an item nobody talked about is missed."""
        self.leave()
        for item in self.items:
            if item.status in (OPEN, CURRENT):
                item.status = MISSED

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

    def wait(self, timeout: float) -> None:
        with self.lock:
            thread = self.thread
        if thread is not None:
            thread.join(timeout)

    def ask_now(self, prompt: str) -> str | None:
        """One check on the calling thread, for the last check of a call."""
        with self.lock:
            if self.closed or (self.thread is not None and self.thread.is_alive()):
                return None
        try:
            return self.ask(prompt)
        except Exception as error:
            self.drop_session()
            self.report(str(error))
            return None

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
