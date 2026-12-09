import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ME, THEM = "me", "them"
TYPED = "me (typed)"
SPEAKER_LABELS = {THEM: "Them", ME: "Me", TYPED: "Me (typed)"}


@dataclass
class Utterance:
    speaker: str
    text: str
    start: float
    end: float
    phrase: str = ""  # the listener's key of the phrase, shared with its live preview


def in_order(utterances: list[Utterance]) -> list[Utterance]:
    return sorted(utterances, key=lambda utterance: utterance.start)


class Transcript:
    def __init__(self, path: Path, started_at: datetime | None = None, title: str = ""):
        self.path = Path(path)
        self.started_at = started_at or datetime.now()
        self.lock = threading.Lock()
        self.items: list[Utterance] = []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if title and not self.path.exists():
            self.path.write_text(f"# {title}\n\n", encoding="utf-8")

    def clock(self, seconds: float) -> str:
        return (self.started_at + timedelta(seconds=seconds)).strftime("%H:%M:%S")

    def line(self, utterance: Utterance) -> str:
        return f"[{utterance.speaker} {self.clock(utterance.start)}] {utterance.text}"

    def block(self, utterances: list[Utterance]) -> str:
        return "\n".join(self.line(u) for u in in_order(utterances))

    def plain_text(self) -> str:
        return "\n".join(f"{self.clock(u.start)} {SPEAKER_LABELS.get(u.speaker, u.speaker)}: {' '.join(u.text.split())}"
                         for u in in_order(self.utterances()))

    def append(self, utterance: Utterance) -> int:
        with self.lock:
            self.items.append(utterance)
            with self.path.open("a", encoding="utf-8") as out:
                out.write(f"- {self.line(utterance)}\n")
            return len(self.items) - 1

    def __len__(self) -> int:
        with self.lock:
            return len(self.items)

    def utterances(self, start: int = 0, end: int | None = None) -> list[Utterance]:
        with self.lock:
            return self.items[start:end]

    def since(self, index: int) -> list[Utterance]:
        return self.utterances(index)

    def text_since(self, index: int) -> str:
        return self.block(self.since(index))

    def recent_start(self, seconds: float, upto: int | None = None) -> int:
        items = self.utterances(0, upto)
        if not items:
            return 0
        cutoff = max(u.end for u in items) - seconds
        return next(i for i, u in enumerate(items) if u.end >= cutoff)

    def last_seconds(self, seconds: float, upto: int | None = None) -> list[Utterance]:
        return self.utterances(self.recent_start(seconds, upto), upto)
