import argparse
import importlib
import inspect
import io
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contexthelper.audio import SAMPLE_RATE, read_wav
from contexthelper.audio_source import FileAudioSource
from contexthelper.config import Settings
from contexthelper.engine.base import SessionInfo, TextDelta, TurnDone, Usage
from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.stt.base import Transcript

DEMO_BRIEF = """## Demo
- This brief comes from the demo engine; no agent was asked.

GLOSSARY: {"names": [], "tickets": ["PROJ-142"], "terms": ["OrderService.cancelOrder"]}"""
DEMO_SUMMARY = "## Decisions\n- (demo engine: no real summary)"


class DemoSession:
    def __init__(self, role: str):
        self.id = "demo-fork"
        self.model = role

    def send(self, text):
        return self.reply(text)

    def ask_once(self, text, role):
        return self.reply(text)

    def close(self):
        pass

    def reply(self, text):
        if "GLOSSARY:" in text and "cheat sheet" in text:
            answer = DEMO_BRIEF
        elif text.startswith("The call is over"):
            answer = DEMO_SUMMARY
        else:
            heard = [line for line in text.splitlines() if line.startswith(("[me ", "[them "))]
            answer = (f"SAY: (demo) reply to: {heard[-1] if heard else '-'}\n"
                      "WHY: demo engine, no agent was asked\nSOURCE: none")
        time.sleep(0.5)
        third = max(1, len(answer) // 3)
        for start in range(0, len(answer), third):
            yield TextDelta(answer[start:start + third])
        yield TurnDone(answer, Usage(input_tokens=len(text) // 4, output_tokens=len(answer) // 4))


class DemoEngine:
    name = "demo"

    def list_sessions(self, include_headless=False):
        return [SessionInfo("demo", "demo-session", Path.cwd(), "Demo session", datetime.now())]

    def fork(self, session, role):
        return DemoSession(role)

    def oneshot(self, prompt, role):
        return "YES" if "YES or NO" in prompt else "- (demo summary of the earlier part)"


class ScriptRecognizer:
    name = "script"

    def __init__(self, lines: list[str]):
        self.lines = list(lines)
        self.count = 0
        self.lock = threading.Lock()

    def transcribe(self, wav_bytes, language=None, prompt=None, keywords=None):
        seconds = len(read_wav(io.BytesIO(wav_bytes))) / SAMPLE_RATE
        with self.lock:
            self.count += 1
            text = self.lines.pop(0) if self.lines else f"(chunk {self.count}, {seconds:.1f} s)"
        return Transcript(text, 0.0, self.name)


def read_script(path: Path) -> list[str]:
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    return [line for line in lines if line and not line.startswith("#")]


def load_engine(spec: str, settings: Settings):
    module_name, _, attribute = spec.partition(":")
    factory = getattr(importlib.import_module(module_name), attribute)
    return factory(settings) if inspect.signature(factory).parameters else factory()


def pick_session(engine, wanted: str | None) -> SessionInfo:
    sessions = engine.list_sessions(include_headless=bool(wanted))
    if wanted:
        sessions = [s for s in sessions if wanted.lower() in f"{s.id} {s.title}".lower()]
    if not sessions:
        raise SystemExit(f"no session found{' for ' + repr(wanted) if wanted else ''}")
    return sessions[0]


class Printer:
    def __init__(self):
        self.streaming = False

    def __call__(self, event: Event) -> None:
        if event.kind == "hint_delta":
            if not self.streaming:
                print(f"{event.at:%H:%M:%S} streaming    ", end="")
                self.streaming = True
            print(event.data["text"].replace("\n", " | "), end="", flush=True)
            return
        if self.streaming:
            print()
            self.streaming = False
        data = dict(event.data)
        if event.kind == "brief":
            data["text"] = data["text"][:300]
        print(f"{event.at:%H:%M:%S} {event.kind:12} {json.dumps(data, ensure_ascii=False, default=str)}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="demo_meeting", description="Run a meeting from WAV files and print every "
                                     "event. By default the agent is a demo engine and speech goes to the real "
                                     "recognizer (OPENAI_API_KEY).")
    parser.add_argument("--me", type=Path, help="WAV of the owner's microphone")
    parser.add_argument("--them", type=Path, help="WAV of the other side")
    parser.add_argument("--speed", type=float, default=1.0, help="playback speed; the meeting clock runs at the same "
                        "speed so pauses keep their meaning (default 1)")
    parser.add_argument("--name", default="Demo meeting")
    parser.add_argument("--language", choices=("auto", "en"), default=None, help="default: from settings")
    parser.add_argument("--role", choices=("review", "normal"), default="normal")
    parser.add_argument("--settings", type=Path, help="settings.json (default: %%USERPROFILE%%\\.contexthelper)")
    parser.add_argument("--out", type=Path, help="meetings folder (default: from settings)")
    parser.add_argument("--names", help="comma-separated names to react to (default: from settings)")
    parser.add_argument("--topics", help="comma-separated topics (default: from settings)")
    parser.add_argument("--script", type=Path, help="text file: one recognized line per speech chunk, in order, "
                        "instead of the real recognizer")
    parser.add_argument("--fake-stt", action="store_true", help="placeholder text instead of the real recognizer")
    parser.add_argument("--engine", help="module:callable returning an agent engine (called with the Settings if "
                        "it takes an argument); default: the demo engine")
    parser.add_argument("--session", help="part of the session id or title to fork (default: the first listed)")
    parser.add_argument("--no-prepare", action="store_true", help="skip the brief turn")
    parser.add_argument("--active", action="store_true", help="switch to active mode right after start")
    parser.add_argument("--linger", type=float, default=5.0, help="real seconds to wait after playback (default 5)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if not args.me and not args.them:
        parser.error("give --me and/or --them")
    if args.speed <= 0:
        parser.error("--speed must be above 0")

    settings = Settings.load(args.settings)
    if args.out:
        settings.meetings_dir = args.out
    if args.names:
        settings.my_names = [n.strip() for n in args.names.split(",") if n.strip()]
    if args.topics:
        settings.topics = [t.strip() for t in args.topics.split(",") if t.strip()]
    engine = load_engine(args.engine, settings) if args.engine else DemoEngine()
    session = pick_session(engine, args.session)
    if args.script or args.fake_stt:
        recognizer = ScriptRecognizer(read_script(args.script) if args.script else [])
    else:
        from contexthelper.stt.openai_api import OpenAIRecognizer
        recognizer = OpenAIRecognizer()

    source = FileAudioSource(me=args.me, them=args.them, speed=args.speed)
    bus = EventBus()
    bus.subscribe(Printer())
    started = time.monotonic()
    meeting = Meeting(settings, bus, engine, recognizer, source, session, args.name, args.role,
                      args.language or settings.language, clock=lambda: (time.monotonic() - started) * args.speed)
    print(f"Meeting {meeting.id} -> {meeting.folder}\nSession: {session.engine} {session.id} {session.title}",
          flush=True)
    try:
        if not args.no_prepare:
            meeting.prepare()
        meeting.start()
        if args.active:
            meeting.toggle_active()
        while not source.wait(0.2):
            pass
        time.sleep(args.linger)
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
    meeting.finish()
    print(f"Done: {meeting.folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
