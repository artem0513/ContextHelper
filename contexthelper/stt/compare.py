from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from contexthelper.audio import wav_bytes
from contexthelper.stt.base import Recognizer, Transcript
from contexthelper.vad import Chunk

CONTEXT_CHARS = 200
FORBIDDEN_IN_KEYWORDS = "<>"


@dataclass
class Variant:
    name: str
    recognizer: Recognizer
    language: str | None = None
    glossary_prompt: str | None = None
    keywords: list[str] | None = None
    paid: bool = True


@dataclass
class Segment:
    source: str
    chunk: Chunk


def read_glossary(path: Path) -> list[str]:
    terms = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    terms = [t for t in terms if t and not t.startswith("#")]
    bad = [t for t in terms if any(c in t for c in FORBIDDEN_IN_KEYWORDS)]
    if bad:
        raise ValueError(f"glossary terms must not contain < or >: {bad}")
    return terms


def glossary_prompt(terms: list[str]) -> str:
    return ", ".join(terms) + "."


def tail(text: str, chars: int) -> str:
    if len(text) <= chars:
        return text
    cut = text[-chars:]
    return cut.split(" ", 1)[1] if " " in cut else cut


def run(segments: list[Segment], variants: list[Variant],
        context_chars: int = CONTEXT_CHARS) -> Iterator[dict[str, Transcript | str]]:
    previous = {v.name: "" for v in variants}
    for segment in segments:
        wav = wav_bytes(segment.chunk.audio)
        row = {}
        for v in variants:
            prompt = "\n".join(p for p in (v.glossary_prompt, previous[v.name]) if p) or None
            try:
                result = v.recognizer.transcribe(wav, v.language, prompt, v.keywords)
            except Exception as error:
                row[v.name] = f"ERROR: {error}"
                continue
            previous[v.name] = tail(f"{previous[v.name]} {result.text}".strip(), context_chars)
            row[v.name] = result
        yield row


def clock(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600:02d}:{tenths % 600 / 10:04.1f}"


def cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def variant_summary(v: Variant, segments: list[Segment], rows: list[dict[str, Transcript | str]],
                    price_per_minute: float) -> tuple[str, float]:
    results = [row[v.name] for row in rows if isinstance(row[v.name], Transcript)]
    latencies = [r.seconds for r in results]
    errors = len(rows) - len(results)
    audio_minutes = sum(s.chunk.end - s.chunk.start for s in segments) / 60
    billed = [r.billed_seconds for r in results if r.billed_seconds is not None]
    billed_minutes = sum(billed) / 60 if billed else None
    cost = (billed_minutes if billed_minutes is not None else audio_minutes) * price_per_minute if v.paid else 0.0
    mean = sum(latencies) / len(latencies) if latencies else 0.0
    line = (f"| {v.name} | {len(rows)} | {errors} | {mean:.2f} | {max(latencies, default=0.0):.2f} | "
            f"{audio_minutes:.2f} | {'-' if billed_minutes is None else f'{billed_minutes:.2f}'} | "
            f"{cost:.4f} |")
    return line, cost


def result_line(name: str, result: Transcript | str) -> str:
    if isinstance(result, str):
        return f"| {name} | | - | {cell(result)} |"
    return f"| {name} | {','.join(result.languages)} | {result.seconds:.2f} | {cell(result.text)} |"


def format_report(title: str, durations: dict[str, float], segments: list[Segment], variants: list[Variant],
                  rows: list[dict[str, Transcript | str]], price_per_minute: float, notes: list[str]) -> str:
    inputs = ", ".join(f"`{name}` {clock(seconds)}" for name, seconds in durations.items())
    speech = sum(s.chunk.end - s.chunk.start for s in segments)
    lines = [f"# {title}", "", f"- Input: {inputs} ({sum(durations.values()) / 60:.2f} min)",
             f"- Chunks: {len(segments)}, speech sent per variant: {speech / 60:.2f} min"]
    lines += [f"- {note}" for note in notes]
    lines += ["", "## Summary", "",
              "| Variant | calls | errors | mean s | max s | audio min | billed min | cost USD |",
              "|---|---|---|---|---|---|---|---|"]
    total = 0.0
    for v in variants:
        line, cost = variant_summary(v, segments, rows, price_per_minute)
        lines.append(line)
        total += cost
    paid = sum(1 for v in variants if v.paid)
    lines += ["", f"Estimated cost: {total:.4f} USD for {paid} paid variant(s) at {price_per_minute} USD per minute "
              "(price unverified; billed min is the sum of `usage.seconds` returned per call, "
              "audio min is used when the API returns no usage).", "", "## Chunks"]
    for number, (segment, row) in enumerate(zip(segments, rows), 1):
        chunk = segment.chunk
        lines += ["", f"### {number}. {segment.source} {clock(chunk.start)}-{clock(chunk.end)} "
                      f"({chunk.end - chunk.start:.1f} s)", "",
                  "| Variant | lang | s | Text |", "|---|---|---|---|"]
        lines += [result_line(v.name, row[v.name]) for v in variants]
    return "\n".join(lines) + "\n"
