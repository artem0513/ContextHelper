import argparse
import datetime
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contexthelper.audio import SAMPLE_RATE, read_wav
from contexthelper.stt.compare import (CONTEXT_CHARS, Segment, Variant, format_report, glossary_prompt,
                                       read_glossary, run)
from contexthelper.stt.openai_api import OpenAIRecognizer
from contexthelper.vad import split

DEFAULT_PRICE = 0.0045
HAS_FASTER_WHISPER = importlib.util.find_spec("faster_whisper") is not None


def input_files(paths: list[str]) -> list[Path]:
    files = []
    for path in map(Path, paths):
        files += sorted(path.glob("*.wav")) if path.is_dir() else [path]
    return files


def build_variants(args: argparse.Namespace) -> tuple[list[Variant], list[str]]:
    api = OpenAIRecognizer()
    variants = [Variant("auto", api), Variant(f"language {args.language}", api, language=args.language)]
    notes = []
    if args.glossary:
        terms = read_glossary(args.glossary)
        variants += [Variant("glossary prompt", api, glossary_prompt=glossary_prompt(terms)),
                     Variant("glossary keywords", api, keywords=terms)]
        notes.append(f"Glossary: `{args.glossary.name}` ({len(terms)} terms): {', '.join(terms)}")
    if HAS_FASTER_WHISPER:
        from contexthelper.stt.faster_whisper_local import FasterWhisperRecognizer
        local = FasterWhisperRecognizer(args.whisper_model)
        variants.append(Variant(local.name, local, paid=False))
    return variants, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compare_recognizers",
                                     description="Cut WAV files on pauses and compare recognizer variants.")
    parser.add_argument("inputs", nargs="+", help="WAV file(s), e.g. me.wav them.wav, or a recording folder")
    parser.add_argument("--glossary", type=Path, help="text file, one term per line")
    parser.add_argument("--language", default="ru", help="language of the forced-language variant (default ru)")
    parser.add_argument("--min-pause", type=float, default=0.6, help="seconds of silence that end a chunk")
    parser.add_argument("--max-chunk", type=float, default=30.0, help="longest chunk in seconds")
    parser.add_argument("--context-chars", type=int, default=CONTEXT_CHARS,
                        help="tail of the previous text passed as prompt")
    parser.add_argument("--price-per-minute", type=float, default=DEFAULT_PRICE, help="USD, unverified")
    parser.add_argument("--whisper-model", default="small", help="faster-whisper model if it is installed")
    parser.add_argument("--output", type=Path, help="report path (default: next to the first input)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    files = input_files(args.inputs)
    if not files:
        parser.error("no WAV files found")
    variants, notes = build_variants(args)
    durations, segments = {}, []
    for path in files:
        audio = read_wav(path)
        durations[path.stem] = len(audio) / SAMPLE_RATE
        segments += [Segment(path.stem, c) for c in split(audio, min_pause=args.min_pause, max_chunk=args.max_chunk)]
    segments.sort(key=lambda s: s.chunk.start)

    rows = []
    for number, row in enumerate(run(segments, variants, args.context_chars), 1):
        rows.append(row)
        print(f"chunk {number}/{len(segments)} done", file=sys.stderr)

    now = datetime.datetime.now()
    notes.append(f"Settings: min pause {args.min_pause} s, max chunk {args.max_chunk} s, "
                 f"previous text tail {args.context_chars} chars, run {now:%Y-%m-%d %H:%M}")
    report = format_report(f"Recognition comparison: {', '.join(p.name for p in files)}", durations, segments,
                           variants, rows, args.price_per_minute, notes)
    stem = files[0].stem if len(files) == 1 else "call"
    output = args.output or files[0].parent / f"{stem}-recognition-{now:%Y%m%d-%H%M%S}.md"
    output.write_text(report, encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
