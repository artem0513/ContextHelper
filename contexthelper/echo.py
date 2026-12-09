import re
from difflib import SequenceMatcher

from contexthelper.transcript import ME, THEM, Utterance
from contexthelper.vad import MAX_CHUNK_S, PAD_S

WORD = re.compile(r"\w+")
SPELLING = str.maketrans({"ё": "е", "є": "е", "э": "е", "и": "е", "і": "е", "ї": "е", "ы": "е", "ґ": "г",
                          "ь": None, "ъ": None})
SHORT_WORDS = 3
MIN_LENGTH_RATIO = 0.6
MAX_HOLD_S = MAX_CHUNK_S + 10.0


def normalized(text: str) -> str:
    return " ".join(WORD.findall(text.lower().translate(SPELLING)))


def similarity(first: str, second: str) -> float:
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def speech_overlap(first: Utterance, second: Utterance) -> float:
    return min(first.end, second.end) - max(first.start, second.start) - 2 * PAD_S


def at_once(line: Utterance, other: Utterance, offset: float) -> bool:
    return speech_overlap(line, other) > 0 or abs(line.start - other.start) <= offset


def said_during(other: Utterance, start: float, end: float) -> list[str]:
    words = normalized(other.text).split()
    span = other.end - other.start
    if span <= 0:
        return words
    first, last = (round(len(words) * min(max(at - other.start, 0.0), span) / span) for at in (start, end))
    return words[first:last]


def comparable(first: int, second: int) -> bool:
    return min(first, second) >= MIN_LENGTH_RATIO * max(first, second)


def echoes(line: Utterance, heard: list[Utterance], offset: float, threshold: float) -> bool:
    text = normalized(line.text)
    words = text.split()
    near = [item for item in heard if at_once(line, item, offset)]
    if not words or not near:
        return False
    whole = [normalized(item.text) for item in near]
    if len(words) < SHORT_WORDS:
        return text in whole
    during = " ".join(word for item in near for word in said_during(item, line.start, line.end))
    return any(similarity(text, other) >= threshold and comparable(len(words), len(other.split()))
               for other in whole + [during])


class EchoFilter:
    def __init__(self, settings):
        self.settings = settings
        self.held: list[Utterance] = []
        self.heard: list[Utterance] = []
        self.them_speaking = False
        self.them_since: float | None = None
        self.them_quiet: float | None = None
        self.drops = 0
        self.dropped: list[Utterance] = []
        self.flushed = False

    def on_speech(self, speaker: str, active: bool, at: float) -> None:
        if speaker != THEM:
            return
        if active and not self.them_speaking:
            self.them_since = at
        elif not active and self.them_speaking:
            self.them_quiet = at
        self.them_speaking = active

    def add(self, utterance: Utterance) -> list[Utterance]:
        if self.flushed or not self.settings.echo_filter or utterance.speaker not in (ME, THEM):
            return [utterance]
        if utterance.speaker == THEM:
            self.heard.append(utterance)
            self.heard.sort(key=lambda item: item.start)
            kept = [item for item in self.held if not self.is_echo(item)]
            self.dropped += [item for item in self.held if not any(item is keep for keep in kept)]
            self.drops += len(self.held) - len(kept)
            self.held = kept
            return [utterance]
        if self.is_echo(utterance):
            self.drops += 1
            self.dropped.append(utterance)
            return []
        self.held.append(utterance)
        return []

    def is_echo(self, utterance: Utterance) -> bool:
        return echoes(utterance, self.heard, self.settings.echo_start_offset_s, self.settings.echo_similarity)

    def due(self, utterance: Utterance, now: float) -> bool:
        if now >= utterance.end + MAX_HOLD_S:
            return True
        if self.them_speaking and self.them_since is not None and self.them_since <= utterance.end:
            return False
        quiet = self.them_quiet if self.them_quiet is not None and self.them_quiet >= utterance.start else 0.0
        return now >= max(utterance.end, quiet) + self.settings.echo_hold_s

    def release(self, now: float) -> list[Utterance]:
        ready = [item for item in self.held if self.due(item, now)]
        self.held = [item for item in self.held if not any(item is done for done in ready)]
        oldest = now - self.settings.echo_window_s - MAX_HOLD_S
        self.heard = [item for item in self.heard if item.end >= oldest]
        return ready

    def flush(self) -> list[Utterance]:
        ready, self.held, self.flushed = self.held, [], True
        return ready
