from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Transcript:
    text: str
    seconds: float
    model: str
    languages: list[str] = field(default_factory=list)
    billed_seconds: float | None = None


class Recognizer(Protocol):
    name: str

    def transcribe(self, wav_bytes: bytes, language: str | None = None, prompt: str | None = None,
                   keywords: list[str] | None = None) -> Transcript: ...
