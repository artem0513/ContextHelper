import re
from difflib import SequenceMatcher

from contexthelper.transcript import ME, THEM, Utterance
from contexthelper.vad import MAX_CHUNK_S

WORD = re.compile(r"\w+")
SPELLING = str.maketrans({"ё": "е", "є": "е", "э": "е", "и": "е", "і": "е", "ї": "е", "ы": "е", "ґ": "г",
                          "ь": None, "ъ": None})
MIN_BLOCK = 3
COVER_MIN_WORDS = 3
MAX_HOLD_S = MAX_CHUNK_S + 10.0


def normalized(text: str) -> str:
    return " ".join(WORD.findall(text.lower().translate(SPELLING)))


def similarity(first: str, second: str) -> float:
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def covered(part: str, whole: str) -> float:
    blocks = SequenceMatcher(None, part, whole, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks if block.size >= MIN_BLOCK) / len(part) if part else 0.0


def echoes(line: str, heard: list[str], threshold: float) -> bool:
    text = normalized(line)
    others = [other for other in (normalized(item) for item in heard) if other]
    if not text or not others:
        return False
    if any(similarity(text, other) >= threshold for other in others):
        return True
    return len(text.split()) >= COVER_MIN_WORDS and covered(text, " ".join(others)) >= threshold


def gap(first: Utterance, second: Utterance) -> float:
    return max(first.start, second.start) - min(first.end, second.end)


class EchoFilter:
    def __init__(self, settings):
        self.settings = settings
        self.held: list[Utterance] = []
        self.heard: list[Utterance] = []
        self.them_speaking = False
        self.them_since: float | None = None
        self.them_quiet: float | None = None
        self.drops = 0

    def on_speech(self, speaker: str, active: bool, at: float) -> None:
        if speaker != THEM:
            return
        if active and not self.them_speaking:
            self.them_since = at
        elif not active and self.them_speaking:
            self.them_quiet = at
        self.them_speaking = active

    def add(self, utterance: Utterance) -> list[Utterance]:
        if not self.settings.echo_filter or utterance.speaker not in (ME, THEM):
            return [utterance]
        if utterance.speaker == THEM:
            self.heard.append(utterance)
            self.heard.sort(key=lambda item: item.start)
            kept = [item for item in self.held if not self.is_echo(item)]
            self.drops += len(self.held) - len(kept)
            self.held = kept
            return [utterance]
        if self.is_echo(utterance):
            self.drops += 1
            return []
        self.held.append(utterance)
        return []

    def is_echo(self, utterance: Utterance) -> bool:
        near = [item.text for item in self.heard if gap(utterance, item) <= self.settings.echo_window_s]
        return echoes(utterance.text, near, self.settings.echo_similarity)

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
        ready, self.held = self.held, []
        return ready
