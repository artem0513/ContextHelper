import re
from dataclasses import dataclass
from typing import Callable

from contexthelper.prompts import GROUP_CALL
from contexthelper.transcript import ME, THEM, Utterance

PASSIVE, ACTIVE = "passive", "active"
ATTENTION, ASKED = "attention", "asked"
ASK_WINDOW_S = 15.0
ALERT_REPEAT_S = 60.0
ME_TALK_WORDS = 3
MIN_TERM_CHARS = 3
IMMEDIATE_ACTIVATION = ("hotkey", "next", "toggle")
OWNER_RECENT_S = 60.0  # in a group call a pause gets an answer only this soon after the owner spoke or was named
FAST_QUESTION_PAUSE_S = 0.5  # fast answers: how long they must be quiet after a question
# A question whose text came this long after it was said (recognition was slow) gets no answer of its own: the talk
# has moved on. It still raises "you are being asked" and goes with the next turn as context.
STALE_QUESTION_S = 15.0

CYRILLIC = "а-яёіїєґ"
CYRILLIC_VOWELS = "аяоёеэыиуюйьіїє"
NAME_ENDINGS = {
    "а": ("а", "ы", "и", "е", "у", "ой", "ою", "о"),
    "я": ("я", "и", "е", "ю", "ей", "ею"),
    "й": ("й", "я", "ю", "ем", "е", "і"),
    "ь": ("ь", "я", "ю", "ем", "е"),
}
CONSONANT_ENDINGS = ("", "а", "у", "ом", "е", "ові")

TICKET = re.compile(r"([A-Za-z][A-Za-z0-9]*)-(\d+)")
IDENTIFIER_MARKS = re.compile(r"[._:#/]|[a-z][A-Z]|[A-Z]{2,}[a-z]|\(\)")
IDENTIFIER_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
IDENTIFIER_SEGMENTS = re.compile(r"[.:#/]+|\(\)")
IDENTIFIER_GAP = r"[\s._:/#-]{0,2}"

FILLERS = r"(?:(?:so|and|but|ok|okay|well|then|а|и|но|ну|так|і|але|то)[\s,]+){0,2}"
QUESTION_WORDS = (
    r"why|what\s+if|what\s+about|how|could\s+you|can\s+you|would\s+you|do\s+you|did\s+you|have\s+you|are\s+you"
    r"|is\s+it|is\s+there|tell\s+(?:me|us)|explain|describe|walk\s+(?:me|us)\s+through"
    r"|give\s+(?:me|us)\s+an?\s+example"
    r"|почему|зачем|как(?!\s+(?:раз|бы|будто|и|всегда|обычно|правило|минимум)(?!\w))|что\s+если|а\s+если|разве"
    r"|неужели|чому|навіщо|як(?!\s+(?:і|завжди|правило)(?!\w))|що\s+якщо|а\s+якщо|чи|хіба"
    r"|расскажи(?:те)?|объясни(?:те)?|опиши(?:те)?|поясни(?:те)?|розкажи(?:ть)?|розкажіть|поясніть|опишіть")
QUESTION = re.compile(rf"\?|(?<!\w)ли(?!\w)|(?:^|[.!?,;:—–])\s*{FILLERS}(?:{QUESTION_WORDS})(?![\w-])", re.I)
NOT_QUESTION = re.compile(r"(?<!\w)так\s+как(?!\w)", re.I)
# Someone addressed by name: a capitalized word with a comma at the start of a sentence ("Surya, could you ...") or
# after a comma at the end of the line ("... how about you, Artem?").
CAPITALIZED = r"[A-ZА-ЯЁІЇЄҐ][\w'’-]*"
ADDRESS_START = re.compile(rf"(?:^|[.!?]\s+)({CAPITALIZED}),")
ADDRESS_END = re.compile(rf",\s*({CAPITALIZED})\s*[?!.]*\s*$")
# Capitalized words that often open a sentence with a comma but are not names.
NOT_NAMES = frozenset('''
okay ok so yes yeah yep no nope well now also and but or hey hi hello question sorry thanks thank right alright all
guys folks team everyone everybody anyone look listen see sure great good cool perfect actually basically anyway then
first second finally again otherwise because if when maybe please oh ah um uh hmm wait true exactly correct i you we
they he she it this that these those there here what why how which who where meaning like fine got understood
ну так да нет ні слушай слухай слушайте смотри смотрите дивись короче окей ок ладно вот ось а и і но але значит
тобто то хорошо добре понятно зрозуміло кстати ребята хлопці коллеги колеги друзья все всі вопрос питання
извини извините вибач вибачте спасибо дякую кажется наверное мабуть конечно звісно ага угу эм ой вообще загалом
сначала спочатку потом потім итак отже слушаю слухаю да-да так-так
'''.split())


@dataclass
class ModeChange:
    mode: str
    reason: str


@dataclass
class Alert:
    level: str
    topic: str


@dataclass
class SendTurn:
    text: str
    reason: str


@dataclass
class ActivatedContext:
    reason: str


Action = ModeChange | Alert | SendTurn | ActivatedContext


def is_question(text: str) -> bool:
    return bool(QUESTION.search(NOT_QUESTION.sub(" ", text)))


def word_count(text: str) -> int:
    return len(text.split())


def bounded(pattern: str) -> re.Pattern:
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.I)


def has_cyrillic(text: str) -> bool:
    return bool(re.search(f"[{CYRILLIC}]", text, re.I))


def name_pattern(name: str) -> str:
    if not has_cyrillic(name):
        return re.escape(name)
    last = name[-1].lower()
    if last in NAME_ENDINGS:
        return re.escape(name[:-1]) + "(?:" + "|".join(NAME_ENDINGS[last]) + ")"
    if last in CYRILLIC_VOWELS:
        return re.escape(name)
    return re.escape(name) + "(?:" + "|".join(CONSONANT_ENDINGS) + ")"


def identifier_pattern(term: str) -> str:
    return IDENTIFIER_GAP.join(re.escape(part.lower()) for part in IDENTIFIER_PART.findall(term))


def word_pattern(word: str) -> str:
    word = word.lower()
    if re.fullmatch(f"[{CYRILLIC}]{{4,}}", word):
        stem = word[:-1] if word[-1] in CYRILLIC_VOWELS else word
        return re.escape(stem) + f"[{CYRILLIC}]{{0,3}}"
    if re.fullmatch("[a-z]{3,}", word):
        return re.escape(word) + "(?:e?s)?"
    return re.escape(word)


def term_patterns(term: str) -> list[str]:
    term = term.strip()
    if len(term) < MIN_TERM_CHARS:
        return []
    ticket = TICKET.fullmatch(term)
    if ticket:
        return [rf"{re.escape(ticket[1])}[\s_-]?{ticket[2]}"]
    if IDENTIFIER_MARKS.search(term):
        patterns = [identifier_pattern(term)]
        patterns += [identifier_pattern(s) for s in IDENTIFIER_SEGMENTS.split(term)
                     if s != term and len(IDENTIFIER_PART.findall(s)) >= 2]
        return [p for p in dict.fromkeys(patterns) if p]
    return [r"\s+".join(word_pattern(w) for w in term.split())]


def compile_names(names: list[str]) -> list[tuple[str, re.Pattern]]:
    return [(n.strip(), bounded(name_pattern(n.strip()))) for n in names if n.strip()]


def compile_topics(topics: list[str]) -> list[tuple[str, re.Pattern]]:
    compiled = []
    for topic in dict.fromkeys(t.strip() for t in topics):
        patterns = term_patterns(topic)
        if patterns:
            compiled.append((topic, bounded("|".join(patterns))))
    return compiled


def find(compiled: list[tuple[str, re.Pattern]], text: str) -> str | None:
    return next((label for label, pattern in compiled if pattern.search(text)), None)


def plain_block(utterances: list[Utterance]) -> str:
    return "\n".join(f"[{u.speaker}] {u.text}" for u in utterances)


class Triggers:
    def __init__(self, settings, clock: Callable[[], float], topics: list[str] | None = None,
                 format_block: Callable[[list[Utterance]], str] | None = None, stay_active: bool = False,
                 people: Callable[[], int] = lambda: 0):
        self.settings = settings
        self.clock = clock
        self.people = people
        self.fast = False
        self.last_me: float | None = None
        self.last_named: float | None = None
        self.format_block = format_block or plain_block
        self.names = compile_names(settings.my_names)
        self.topics: list[tuple[str, re.Pattern]] = []
        self.set_topics(settings.topics if topics is None else topics)
        self.stay_active = stay_active
        self.mode = ACTIVE if stay_active else PASSIVE
        self.pending: list[Utterance] = []
        self.in_flight = False
        self.question = False
        self.ask: str | None = None
        self.note = False
        self.activation: str | None = None
        self.last_relevant = clock()
        self.last_sent: float | None = None
        self.speaking = {ME: False, THEM: False}
        self.silent_since: dict[str, float | None] = {ME: None, THEM: None}
        self.vad = {ME: False, THEM: False}
        self.run_start: float | None = None
        self.heard = 0
        self.name_seen: tuple[str, float, int] | None = None
        self.topic_seen: tuple[str, float, int] | None = None
        self.alerted: dict[str, float] = {}

    def set_topics(self, topics: list[str]) -> None:
        self.topics = compile_topics(topics)

    def on_utterance(self, utterance: Utterance) -> list[Action]:
        now = self.clock()
        speaker = utterance.speaker
        if not self.vad.get(speaker) and not self.speaking.get(speaker):
            self.silent_since[speaker] = now
        question = is_question(utterance.text)
        fresh = now - utterance.end <= STALE_QUESTION_S
        if speaker == ME:
            actions = self.hear_me(utterance, now)
        else:
            actions = self.hear_them(utterance, question, now)
        if self.mode == ACTIVE:
            self.pending.append(utterance)
            self.question = self.question or (speaker != ME and question and fresh)
            if self.fast or (self.people() >= GROUP_CALL and not self.involved(now)):
                # Talk that gets no turn of its own builds up; only the recent part goes with the next turn.
                since = now - self.settings.active_context_s
                self.pending = [line for line in self.pending if line.end >= since]
        return actions + self.evaluate(now)

    def on_speech(self, speaker: str, active: bool, now: float | None = None) -> list[Action]:
        now = self.clock() if now is None else now
        self.vad[speaker] = True
        if active and not self.speaking.get(speaker):
            since = self.silent_since.get(speaker)
            if speaker == THEM and (self.run_start is None or since is None or now - since >= self.settings.pause_s):
                self.run_start = now
        elif not active and self.speaking.get(speaker):
            self.silent_since[speaker] = now
        self.speaking[speaker] = active
        return self.evaluate(now)

    def on_tick(self, now: float | None = None) -> list[Action]:
        now = self.clock() if now is None else now
        actions = []
        if (self.mode == ACTIVE and not self.stay_active
                and now - self.last_relevant >= self.settings.passive_timeout_s):
            actions += self.deactivate("timeout")
        return actions + self.evaluate(now)

    def on_hotkey_ask(self, request: str = "hotkey") -> list[Action]:
        """request: "hotkey" (what do I answer) or "next" (what should I ask next)."""
        now = self.clock()
        self.last_relevant = now
        actions = self.activate(request) if self.mode == PASSIVE else []
        self.ask = request
        return actions + self.evaluate(now)

    def on_note(self) -> list[Action]:
        now = self.clock()
        self.last_relevant = now
        actions = self.activate("manual") if self.mode == PASSIVE else []
        self.note = True
        return actions + self.evaluate(now)

    def on_toggle_active(self) -> list[Action]:
        now = self.clock()
        if self.mode == ACTIVE:
            return self.deactivate("toggle")
        self.last_relevant = now
        return self.activate("toggle") + self.evaluate(now)

    def turn_finished(self) -> list[Action]:
        self.in_flight = False
        return self.evaluate(self.clock())

    def hear_me(self, utterance: Utterance, now: float) -> list[Action]:
        if word_count(utterance.text) < ME_TALK_WORDS:
            return []
        self.last_relevant = self.last_me = now
        return self.activate("me") if self.mode == PASSIVE else []

    def addressees(self, text: str) -> tuple[list[str], list[str]]:
        """The people a line calls by name, split into the owner's names and other names."""
        called = ADDRESS_START.findall(text) + ADDRESS_END.findall(text)
        called = [word for word in called if word.lower() not in NOT_NAMES]
        mine = [word for word in called if find(self.names, word)]
        return mine, [word for word in called if word not in mine]

    def hear_them(self, utterance: Utterance, question: bool, now: float) -> list[Action]:
        self.heard += 1
        name, topic = find(self.names, utterance.text), find(self.topics, utterance.text)
        mine, others = self.addressees(utterance.text) if question else ([], [])
        if others and not mine:
            question = False  # a question put to someone else by name is not the owner's question
        actions = []
        if name:
            self.name_seen = (name, now, self.heard)
        if topic:
            self.topic_seen = (topic, now, self.heard)
        if name or topic:
            self.last_relevant = self.last_named = now
            if self.mode == PASSIVE:
                actions += self.activate("name" if name else "topic")
        if question:
            about = self.recent(self.topic_seen, now) or self.recent(self.name_seen, now)
            if about:
                self.name_seen = self.topic_seen = None
                self.alerted[about.lower()] = now
                return actions + [Alert(ASKED, about)]
        about = topic or name
        if about and self.alert_due(about, now):
            actions.append(Alert(ATTENTION, about))
        return actions

    def recent(self, seen: tuple[str, float, int] | None, now: float) -> str | None:
        if seen is None:
            return None
        what, at, heard = seen
        return what if self.heard - heard <= 1 and now - at <= ASK_WINDOW_S else None

    def alert_due(self, about: str, now: float) -> bool:
        last = self.alerted.get(about.lower())
        if last is not None and now - last < ALERT_REPEAT_S:
            return False
        self.alerted[about.lower()] = now
        return True

    def activate(self, reason: str) -> list[Action]:
        self.mode = ACTIVE
        self.pending, self.question = [], False
        self.activation = reason
        return [ModeChange(ACTIVE, reason)]

    def deactivate(self, reason: str) -> list[Action]:
        self.mode = PASSIVE
        self.pending, self.question, self.ask, self.activation = [], False, None, None
        return [ModeChange(PASSIVE, reason)]

    def them_quiet(self, now: float, seconds: float) -> bool:
        return self.quiet(THEM, now, seconds)

    def quiet(self, speaker: str, now: float, seconds: float) -> bool:
        since = self.silent_since.get(speaker)
        return not self.speaking.get(speaker) and (since is None or now - since >= seconds)

    def monologue(self, now: float) -> bool:
        if self.run_start is None:
            return False
        since = self.silent_since.get(THEM)
        in_run = self.speaking.get(THEM) or (since is not None and now - since < self.settings.pause_s)
        start = self.run_start if self.last_sent is None else max(self.run_start, self.last_sent)
        return bool(in_run) and now - start >= self.settings.monologue_s

    def question_pause(self) -> float:
        pause = self.settings.question_pause_s
        return min(pause, FAST_QUESTION_PAUSE_S) if self.fast else pause

    def involved(self, now: float) -> bool:
        """In a group call: the owner spoke, or was named or their topic came up, not long ago."""
        return any(at is not None and now - at <= OWNER_RECENT_S for at in (self.last_me, self.last_named))

    def turn_reason(self, now: float) -> str | None:
        if self.note:
            return "manual"
        if self.ask:
            return self.ask
        words = sum(word_count(u.text) for u in self.pending if u.speaker != ME)
        if words:
            if self.question and self.them_quiet(now, self.question_pause()):
                return "question"
            if self.fast or (self.people() >= GROUP_CALL and not self.involved(now)):
                return None  # fast answers go to questions only; in a group a pause is for those who spoke
            if words >= self.settings.min_words and self.them_quiet(now, self.settings.pause_s):
                return "pause"
            if self.monologue(now):
                return "monologue"
        if self.fast:
            return None
        mine = sum(word_count(u.text) for u in self.pending if u.speaker == ME)
        if (mine >= self.settings.my_min_words and self.quiet(ME, now, self.settings.my_pause_s)
                and self.them_quiet(now, self.settings.my_pause_s)):
            return "my_pause"
        return None

    def evaluate(self, now: float) -> list[Action]:
        if self.mode != ACTIVE or self.in_flight:
            return []
        if self.activation is not None:
            if (self.ask or self.note or self.activation in IMMEDIATE_ACTIVATION
                    or self.them_quiet(now, self.question_pause()) or self.monologue(now)):
                return [self.dispatch(ActivatedContext(self.activation), now)]
            return []
        reason = self.turn_reason(now)
        return [self.dispatch(SendTurn(self.format_block(self.pending), reason), now)] if reason else []

    def dispatch(self, action: Action, now: float) -> Action:
        self.pending, self.question, self.ask, self.note, self.activation = [], False, None, False, None
        self.in_flight, self.last_sent = True, now
        return action
