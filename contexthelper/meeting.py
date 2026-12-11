import json
import logging
import queue
import re
import shutil
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np

from contexthelper import prompts
from contexthelper.agenda import Agenda, AgendaRequest, Evaluator
from contexthelper.audio_source import AudioSource
from contexthelper.config import Settings
from contexthelper.decisions import log_path
from contexthelper.echo import EchoFilter
from contexthelper.engine.base import (AgentEngine, AgentSession, EngineError, LimitInfo, LimitUpdate, SessionInfo,
                                       TextDelta, TurnDone)
from contexthelper.events import Event, EventBus
from contexthelper.listener import Listener
from contexthelper.stt.base import Recognizer
from contexthelper.transcript import ME, THEM, TYPED, Transcript, Utterance
from contexthelper.translation import Translator, mostly_latin
from contexthelper.triggers import ActivatedContext, Alert, ModeChange, SendTurn, Triggers
from contexthelper.voices import People, VoiceBook, shared_model
from contexthelper.vad import Segmenter

TICK_S = 0.25
DRAIN_S = 60.0
JOIN_S = 60.0
NOT_FOR_ME_CONTEXT_S = 60.0
MAX_PASSIVE_CHARS = 24000
FILTERED_REASONS = ("pause", "question", "monologue", "my_pause")
HINTS_FILE = "hints.md"
SCREENSHOTS_DIR = "screenshots"
ECHO_HINT_DROPS = 3
ECHO_FOUND = "the microphone hears the call: lines it repeats are removed"
NO_SPEECH = "No speech was recorded."
AGENDA_NOT_PREPARED = "Could not prepare your questions: they stay as you wrote them"
MAX_CHECK_CHARS = 12000
BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
MAX_SAME_NAME = 999  # meetings of the same minute and name get -2, -3, ... after the name
FOLDER_DAY = "%Y-%m-%d"  # a meeting folder starts with its day, then the time: 2026-12-10_1430_<name>
FOLDER_TIME = f"{FOLDER_DAY}_%H%M"
FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{4})_(.+)$")  # the folder names FOLDER_TIME and folder_name make
RENAME_TRIES = 3  # a file just written can stay open a moment in a virus scanner or indexer on Windows
RENAME_WAIT_S = 0.3
DAY_NAME = "Meeting {number}"
STOP = object()
log = logging.getLogger(__name__)


def spoken(items: list[Utterance]) -> list[Utterance]:
    return [item for item in items if item.speaker != TYPED]


def folder_name(name: str, when: datetime) -> str:
    safe = BAD_FILENAME.sub("_", name).strip(" ._")[:60] or "meeting"
    return f"{when:{FOLDER_TIME}}_{safe}"


def name_of_folder(folder: str) -> str:
    """The meeting name part of a folder name made by folder_name."""
    return folder.split("_", 2)[-1]


def folder_parts(folder: str) -> tuple[datetime, str] | None:
    """When a meeting started and its name, from a folder name made by folder_name; None for other folders."""
    match = FOLDER.match(folder)
    if match is None:
        return None
    try:
        return datetime.strptime(match[1], FOLDER_TIME), match[2]
    except ValueError:
        return None


def timing_text(heard: float | None, first: float | None, total: float) -> str:
    """How long a turn took: from the end of the last speech to the request, to the first word, to the end."""
    parts = [f"{heard:.1f} s after speech" if heard is not None else "",
             f"first word {first:.1f} s" if first is not None else "", f"done {total:.1f} s"]
    return ", ".join(part for part in parts if part)


def day_name(root: Path, when: datetime) -> str:
    """The default name of a new meeting: meetings are numbered from 1 again every day."""
    prefix = f"{when:{FOLDER_DAY}}_"
    try:
        today = [path.name for path in Path(root).iterdir() if path.name.startswith(prefix) and path.is_dir()]
    except OSError:
        today = []
    taken = {name_of_folder(name) for name in today}
    number = len(today) + 1
    while DAY_NAME.format(number=number) in taken:
        number += 1
    return DAY_NAME.format(number=number)


def folder_choices(root: Path, name: str, when: datetime):
    base = folder_name(name, when)
    for number in range(1, MAX_SAME_NAME + 1):
        yield root / (base if number == 1 else f"{base}-{number}")


def create_folder(root: Path, name: str, when: datetime) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for folder in folder_choices(root, name, when):
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise RuntimeError(f"cannot create a meeting folder in {root}")


class Meeting:
    def __init__(self, settings: Settings, bus: EventBus, engine: AgentEngine, recognizer: Recognizer,
                 source: AudioSource, session: SessionInfo | None, name: str, role: str = "normal",
                 language: str = "auto", color: str | None = None, clock: Callable[[], float] = time.monotonic,
                 segmenter_factory: Callable[[], Segmenter] | None = None, agenda: list[str] | tuple = (),
                 agenda_details: dict[str, tuple[str, list[str]]] | None = None):
        self.settings = settings
        self.bus = bus
        self.engine = engine
        self.recognizer = recognizer
        self.source = source
        self.session_info = session
        self.name = name
        self.role = role
        self.language = "en" if language == "en" else "auto"
        self.color = color
        self.clock = clock
        self.t0 = clock()
        self.id = uuid.uuid4().hex[:12]
        started = datetime.now()
        self.started = started
        self.title = ""  # what the summary says the call was about: the meeting's name once it is over
        self.folder_path = create_folder(Path(settings.meetings_dir), name, started)
        self.people = People(settings.people_file) if settings.remember_voices else None
        self.voices = VoiceBook(people=self.people)
        self.voices_renamed = False
        voice_model = shared_model() if settings.voices else None
        self.transcript = Transcript(self.folder_path / "transcript.md", started,
                                     f"{name} ({started:%Y-%m-%d %H:%M})", self.voices.label)
        self.triggers = Triggers(settings, self.now, format_block=self.transcript.block, stay_active=self.is_general,
                                 people=self.voices.people)
        live = settings.live_text and hasattr(recognizer, "live_captions")
        self.listener = Listener(recognizer, self.on_utterance, self.on_speech, self.on_error, segmenter_factory,
                                 self.now, self.language, settings.address_names(),
                                 live_factory=recognizer.live_captions if live else None,
                                 on_preview=self.on_preview if live else None, on_preview_end=self.on_preview_end,
                                 on_live_error=self.status,
                                 voice=voice_model.vector if voice_model is not None else None)
        self.translator = Translator(engine, settings.translate_to, self.on_error, JOIN_S)
        self.echo = EchoFilter(settings)
        self.echo_lock = threading.Lock()
        self.agenda = Agenda(agenda, agenda_details)
        self.agenda_lock = threading.Lock()
        self.agenda_request: AgendaRequest | None = None
        self.evaluator = Evaluator(engine, self.on_error, JOIN_S)
        self.translations: dict[int, str] = {}
        self.say_translation: dict | None = None
        self.hints = 0
        self.usage_write_failed = False
        self.inbox: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.turn_lock = threading.Lock()
        self.append_lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.threads_lock = threading.Lock()
        self.end_lock = threading.Lock()
        self.agent: AgentSession | None = None
        self.rules_sent = False
        self.rules_names: list[str] = []
        self.resume_id: str | None = None  # the meeting's own fork, to continue after its process ended
        self.timing = ""  # how long the last turn took, for hints.md
        self.glossary: dict[str, list[str]] = {key: [] for key in prompts.GLOSSARY_KEYS}
        self.mode = self.triggers.mode
        self.processed = 0
        self.seen = 0
        self.carry = ""
        self.notes: list[tuple[str, list[bytes]]] = []
        self.screenshots = 0
        self.last_turn_text = ""
        self.last_alert: tuple[Alert, float] | None = None
        self.last_voice: float | None = None
        self.totals = {"turns": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                       "cache_write_tokens": 0, "cost_usd": 0.0}
        self.limit: LimitInfo | None = None
        self.listening = False
        self.finished = False
        self.discarded = False
        self.loop_thread: threading.Thread | None = None
        self.worker_thread: threading.Thread | None = None

    @property
    def folder(self) -> Path:
        return self.folder_path

    @property
    def is_general(self) -> bool:
        return self.session_info is None

    @property
    def is_copy(self) -> bool:
        return self.session_info is not None and self.session_info.imported

    @property
    def reads_code(self) -> bool:
        return not self.is_general and not self.is_copy

    @property
    def transcript_path(self) -> Path:
        return self.transcript.path

    @property
    def translation_enabled(self) -> bool:
        return self.translator.enabled

    @property
    def translation_target(self) -> str:
        return self.translator.target

    @property
    def has_agenda(self) -> bool:
        return bool(self.agenda.items)

    def agenda_state(self) -> dict:
        with self.agenda_lock:
            return self.agenda.payload()

    def transcript_text(self) -> str:
        return self.transcript.plain_text()

    def now(self) -> float:
        return self.clock() - self.t0

    def publish(self, kind: str, **data) -> None:
        try:
            self.bus.publish(Event(self.id, kind, data))
        except Exception:
            log.exception("event handler failed for %s", kind)

    def status(self, text: str) -> None:
        self.publish("status", text=text)

    def prepare(self) -> bool:
        if self.finished:
            return False
        self.ensure_threads()
        if self.is_general:
            self.status("general meeting: no working session, no brief")
            self.prepare_agenda()
            return not self.discarded
        self.status("preparing the brief")
        names = self.settings.address_names()
        reply = self.converse(prompts.prepare(self.name, self.language, self.decision_log(), self.is_copy,
                                              names), "prepare",
                              stream=False, rules=False)
        if reply is None:
            return False
        self.rules_sent = True
        self.rules_names = names
        self.glossary = prompts.parse_glossary(reply)
        brief = prompts.without_glossary(reply)
        with self.file_lock:
            if self.discarded:
                return False
            brief_path = self.folder / "brief.md"
            brief_path.write_text(brief + "\n", encoding="utf-8")
            (self.folder / "glossary.json").write_text(json.dumps(self.glossary, ensure_ascii=False, indent=2) + "\n",
                                                       encoding="utf-8")
        self.inbox.put(("topics", self.topics()))
        self.listener.set_keywords(self.keywords())
        self.publish("brief", path=str(brief_path), text=brief, glossary=self.glossary)
        self.prepare_agenda()
        return True

    def prepare_agenda(self) -> None:
        with self.agenda_lock:
            pending = [item for item in self.agenda.items if item.id not in self.agenda.ready]
        if not pending:
            return
        questions = [item.text for item in pending]
        self.status("preparing your questions")
        reply = self.converse(prompts.agenda_prepare(questions, self.language, self.is_general, self.is_copy), "agenda",
                              stream=False, rules=self.is_general)
        with self.agenda_lock:
            if reply is not None:
                self.agenda.prepared(prompts.parse_agenda(reply, len(questions)), [item.id for item in pending])
        if reply is None and not self.discarded:
            self.publish("error", message=AGENDA_NOT_PREPARED)
        self.publish_agenda()

    def start(self) -> None:
        if self.finished or self.listening:
            return
        self.ensure_threads()
        try:
            self.source.start(self.id, self.on_audio, self.on_error)
        except Exception as error:
            self.publish("error", message=f"audio: {error}")
            return
        self.listening = True
        self.listener.warm_up()
        self.status("listening")

    def refresh_names(self) -> None:
        if not self.finished:
            self.listener.set_keywords(self.keywords())
            self.post(("names", self.settings.address_names()))

    def stop(self) -> None:
        if not self.listening:
            return
        self.listening = False
        try:
            self.source.stop()
        except Exception as error:
            self.publish("error", message=f"audio: {error}")
        self.listener.flush()
        self.status("stopped")

    def ask_now(self) -> None:
        self.post(("ask",))

    def ask_next(self) -> None:
        self.post(("ask", "next"))

    def quiet_seconds(self) -> float | None:
        """Seconds since anyone was last heard, or None before the first voice of the meeting."""
        last = self.last_voice
        return None if last is None else max(0.0, self.now() - last)

    def keep_listening(self) -> None:
        if self.last_voice is not None:
            self.last_voice = self.now()

    def toggle_active(self) -> None:
        self.post(("toggle",))

    def send_note(self, text: str, images: list[bytes] | tuple = ()) -> bool:
        text = text.strip()
        if self.finished or not (text or images):
            return False
        names = self.save_screenshots(images)
        line = " ".join(part for part in (text, f"[{', '.join(names)}]" if names else "") if part)
        with self.append_lock:
            if self.discarded:
                return False
            at = self.now()
            index = self.transcript.append(Utterance(TYPED, line, at, at))
            self.post(("note", index, (text, list(images))))
        self.publish("utterance", index=index, speaker=TYPED, text=line, start=at, end=at, translating=False)
        return True

    def agenda_skip(self) -> None:
        self.post(("agenda", "skip", None))

    def agenda_answered(self, item_id: int) -> None:
        self.post(("agenda", "answered", item_id))

    def agenda_reopen(self, item_id: int) -> None:
        self.post(("agenda", "reopen", item_id))

    def agenda_select(self, item_id: int) -> None:
        self.post(("agenda", "select", item_id))

    def set_translation(self, enabled: bool) -> bool:
        if self.finished or not self.translator.set_enabled(enabled):
            return False
        self.status("translation on" if enabled else "translation off")
        return True

    def set_translation_target(self, target: str) -> bool:
        if self.finished or target not in prompts.TRANSLATION_LANGUAGES:
            return False
        return self.translator.set_target(target)

    def save_screenshots(self, images: list[bytes] | tuple) -> list[str]:
        names = []
        with self.file_lock:
            if self.discarded:
                return names
            for image in images:
                self.screenshots += 1
                name = f"{SCREENSHOTS_DIR}/{self.screenshots:03d}.png"
                (self.folder / SCREENSHOTS_DIR).mkdir(exist_ok=True)
                (self.folder / name).write_bytes(image)
                names.append(name)
        return names

    def not_for_me(self) -> bool:
        if self.last_alert is None:
            return False
        alert, at = self.last_alert
        record = {"at": datetime.now().isoformat(timespec="seconds"), "meeting": self.name, "level": alert.level,
                  "topic": alert.topic, "alert_at_s": round(at, 1), "mode": self.mode,
                  "context": self.transcript.block(self.transcript.last_seconds(NOT_FOR_ME_CONTEXT_S))}
        with self.file_lock:
            if self.discarded:
                return False
            with (self.folder / "false_alarms.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.status("recorded as not for me")
        return True

    def suggest_agenda(self) -> bool:
        """Start a manual agenda request without waiting for the assistant's hint queue."""
        with self.agenda_lock:
            if self.finished or self.agenda_request is not None:
                return False
            request = AgendaRequest(self.engine, self.session_info, self.role)
            self.agenda_request = request
            current = tuple(item.text for item in self.agenda.items)
        threading.Thread(target=self.suggest_job, args=(request, current), name=f"agenda-draft-{self.id}",
                         daemon=True).start()
        return True

    def suggest_job(self, request: AgendaRequest, current: tuple[str, ...]) -> None:
        try:
            heard = self.transcript.block(spoken(self.transcript.last_seconds(self.settings.active_context_s)))
            prompt = prompts.agenda_suggest(self.language, self.is_copy, general=self.is_general,
                                            meeting=self.name, existing=current, context=heard[-MAX_CHECK_CHARS:])
            found = request.run(prompt)
            error = ""
        except Exception as failure:
            found, error = [], str(failure)
        with self.agenda_lock:
            if self.finished or self.agenda_request is not request:
                return
            self.agenda_request = None
            added = self.agenda.add(found)
        if added:
            self.publish_agenda()
        self.publish("agenda_suggested", error=error or ("" if added else "No new agenda items."))

    def cancel_agenda(self) -> None:
        with self.agenda_lock:
            request, self.agenda_request = self.agenda_request, None
        if request is not None:
            try:
                request.close()
            except Exception:
                log.exception("could not close the agenda request")

    def ask_hard(self) -> None:
        if self.finished:
            return
        self.ensure_threads()
        self.jobs.put(("hard", self.hard_job))

    def finish(self) -> str | None:
        with self.end_lock:
            if self.finished:
                return None
            self.finished = True
            self.stop()
            self.cancel_agenda()
            if not self.listener.close(DRAIN_S):
                self.publish("error", message="recognition did not finish in time; the summary may miss the last words")
            text = None
            try:
                stopped = self.stop_threads()
                self.flush_echo()
                self.save_voices()
                if self.voices_renamed:
                    self.transcript.rewrite()
                if stopped:
                    self.resume_id = None  # the summary carries the whole call: a fresh fork is the safer start
                    self.last_agenda_check()
                    text = self.write_summary()
                else:
                    self.publish("error", message="agent: the running turn did not stop; no summary was written")
            except OSError as error:
                self.publish("error", message=f"finish: could not write the summary: {error}")
            finally:
                self.drop_agent(self.agent)
                self.translator.close()
                self.evaluator.close()
                self.publish_usage()
            if self.title:
                self.rename(self.title)
            self.status("finished")
            return text

    def rename(self, name: str) -> bool:
        """Give the finished meeting its name: the folder, the transcript's heading and the name change together."""
        name = " ".join(name.split())
        if not name or name == self.name:
            return False
        with self.file_lock:
            root = self.folder_path.parent
            target = next((folder for folder in folder_choices(root, name, self.started)
                           if folder == self.folder_path or not folder.exists()), None)
            if target is None or target == self.folder_path:
                return False
            with self.transcript.lock:  # a line that comes late waits, then goes to the new folder
                if not self.move_folder(target):
                    return False
                self.folder_path = target
                self.name = name
                self.transcript.path = target / "transcript.md"
                self.transcript.title = f"{name} ({self.started:%Y-%m-%d %H:%M})"
            try:
                self.transcript.rewrite()
            except OSError as error:
                log.warning("transcript heading not updated: %s", error)
        self.publish("renamed", name=name, folder=str(target))
        return True

    def move_folder(self, target: Path) -> bool:
        for attempt in range(RENAME_TRIES):
            try:
                self.folder_path.rename(target)
                return True
            except OSError as error:
                if attempt + 1 == RENAME_TRIES:
                    log.warning("meeting folder not renamed to %s: %s", target.name, error)
                    return False
                time.sleep(RENAME_WAIT_S)
        return False

    def forget_voices(self) -> None:
        """Take back the voices this meeting saved: it is being thrown away."""
        if self.people is None:
            return
        for name, _, _ in self.voices.owner_names():
            self.people.drop(name, self.id)

    def discard(self) -> bool:
        with self.end_lock:
            if not self.discarded:
                with self.append_lock:
                    self.discarded = True
                self.finished = True
                self.stop()
                self.cancel_agenda()
                self.listener.close(0)
                self.flush_echo()
                self.stop_threads()
                self.drop_agent(self.agent)
                self.translator.close()
                self.evaluator.close()
                self.forget_voices()
                self.status("discarded")
            return self.remove_folder()

    def remove_folder(self) -> bool:
        root = Path(self.settings.meetings_dir).resolve()
        folder = self.folder
        if folder.parent.resolve() != root or folder.is_symlink() or folder.is_junction():
            self.publish("error", message=f"not deleted: {folder} is not a meeting folder in {root}")
            return False
        with self.file_lock:
            if not folder.exists():
                return True
            try:
                shutil.rmtree(folder)
            except OSError as error:
                self.publish("error", message=f"could not delete {folder}: {error}")
                return False
        return True

    def on_audio(self, channel: str, audio: np.ndarray) -> None:
        self.listener.feed(channel, audio)

    def on_preview(self, speaker: str, phrase: str, text: str, start: float) -> None:
        if not (self.finished or self.discarded):
            self.publish("preview", speaker=speaker, phrase=phrase, text=text, start=start)

    def on_preview_end(self, speaker: str, phrase: str) -> None:
        self.publish("preview_end", speaker=speaker, phrase=phrase)

    def on_utterance(self, utterance: Utterance) -> None:
        with self.echo_lock:
            drops = self.echo.drops
            ready = self.echo.add(utterance)
            found = self.echo.drops
            dropped, self.echo.dropped = self.echo.dropped, []
        for item in dropped:
            if item.phrase:
                self.on_preview_end(item.speaker, item.phrase)
        for item in ready:
            self.commit(item)
        if drops == 0 < found:
            self.status(ECHO_FOUND)
        if drops < ECHO_HINT_DROPS <= found:
            self.publish("echo", drops=found)

    def drop_bleed(self, utterance: Utterance) -> None:
        """A microphone line in one of the other side's voices: the microphone heard the speakers."""
        with self.echo_lock:
            drops = self.echo.drops
            self.echo.drops += 1
            found = self.echo.drops
        if utterance.phrase:
            self.on_preview_end(utterance.speaker, utterance.phrase)
        if drops == 0 < found:
            self.status(ECHO_FOUND)
        if drops < ECHO_HINT_DROPS <= found:
            self.publish("echo", drops=found)

    def rename_voice(self, key: str, name: str) -> None:
        earlier = self.voices.named_by_owner.get(self.voices.resolve(key), "")
        self.voices.rename(key, name)
        self.voices_renamed = True
        if self.people is not None:
            if earlier and earlier != " ".join(name.split()):
                self.people.drop(earlier, self.id)
            self.save_voices()
        self.publish("voices", labels=self.voices.labels())

    def save_voices(self) -> None:
        """Keep the voices the owner named in this meeting, so later calls know those people."""
        if self.people is None:
            return
        for name, vector, count in self.voices.owner_names():
            self.people.remember(name, self.id, vector, count)

    def release_echo(self) -> None:
        with self.echo_lock:
            ready = self.echo.release(self.now())
        for item in ready:
            self.commit(item)

    def flush_echo(self) -> None:
        with self.echo_lock:
            ready = self.echo.flush()
        for item in ready:
            self.commit(item)

    def commit(self, utterance: Utterance) -> None:
        seconds = utterance.end - utterance.start
        if utterance.speaker == ME and self.voices.is_bleed(utterance.vector, utterance.start):
            self.drop_bleed(utterance)
            return
        if utterance.speaker == THEM:
            utterance.voice = self.voices.assign(utterance.vector, seconds, utterance.start)
            if self.voices.recognize(utterance.voice):
                self.voices_renamed = True
                self.publish("voices", labels=self.voices.labels())
        elif utterance.speaker == ME:
            self.voices.learn_owner(utterance.vector, seconds)
        with self.append_lock:
            if self.discarded:
                return
            index = self.transcript.append(utterance)
            self.inbox.put(("utterance", index, utterance))
        translating = utterance.speaker == THEM and self.translation_enabled and mostly_latin(utterance.text)
        self.publish("utterance", index=index, speaker=utterance.speaker, text=utterance.text, start=utterance.start,
                     end=utterance.end, translating=translating, phrase=utterance.phrase, voice=utterance.voice,
                     who=self.voices.label(utterance.voice))
        if translating and not self.translator.add(
                utterance.text, lambda text, language, i=index, u=utterance: self.line_translated(i, u, text,
                                                                                                  language)):
            self.line_translated(index, utterance, "", self.translation_target)

    def line_translated(self, index: int, utterance: Utterance, text: str, language: str) -> None:
        if text:
            self.translations[index] = text
        failed = {} if text else {"failed": True}
        self.publish("translation", index=index, speaker=utterance.speaker, source=utterance.text, text=text,
                     language=language, **failed)

    def say_translated(self, hint: int, say: str, text: str, language: str) -> None:
        if text:
            self.say_translation = {"id": hint, "source": say, "text": text, "language": language}
        failed = {} if text else {"failed": True}
        self.publish("hint_translation", id=hint, source=say, text=text, language=language, **failed)

    def on_speech(self, speaker: str, active: bool, at: float) -> None:
        self.inbox.put(("speech", speaker, active, at))

    def on_error(self, message: str) -> None:
        self.publish("error", message=message)

    def post(self, item: tuple) -> None:
        if self.finished:
            return
        self.ensure_threads()
        self.inbox.put(item)

    def ensure_threads(self) -> None:
        with self.threads_lock:
            if self.loop_thread is None:
                self.loop_thread = threading.Thread(target=self.loop, name=f"meeting-{self.id}", daemon=True)
                self.loop_thread.start()
            if self.worker_thread is None:
                self.worker_thread = threading.Thread(target=self.work, name=f"agent-{self.id}", daemon=True)
                self.worker_thread.start()

    def stop_threads(self) -> bool:
        with self.threads_lock:
            loop_thread, worker_thread = self.loop_thread, self.worker_thread
        if loop_thread is not None:
            self.inbox.put(STOP)
            loop_thread.join(JOIN_S)
        if worker_thread is None:
            return True
        while True:
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                break
        self.jobs.put(None)
        worker_thread.join(JOIN_S)
        if worker_thread.is_alive():
            self.publish("error", message="agent: the running turn did not finish in time; stopping it")
            self.drop_agent(self.agent)
            worker_thread.join(JOIN_S)
        return not worker_thread.is_alive()

    def loop(self) -> None:
        while True:
            try:
                item = self.inbox.get(timeout=TICK_S)
            except queue.Empty:
                item = None
            if item is STOP:
                return
            try:
                if item is not None:
                    self.handle(item)
                self.release_echo()
                self.apply(self.triggers.on_tick(self.now()))
                self.check_agenda()
            except Exception as error:
                log.exception("meeting loop")
                self.publish("error", message=f"meeting: {error}")

    def handle(self, item: tuple) -> None:
        kind = item[0]
        if kind in ("utterance", "speech"):
            self.last_voice = self.now()
        if kind == "utterance":
            self.processed = max(self.processed, item[1] + 1)
            self.apply(self.triggers.on_utterance(item[2]))
            self.agenda_heard(item[1], item[2])
        elif kind == "speech":
            with self.echo_lock:
                self.echo.on_speech(item[1], item[2], item[3])
            self.apply(self.triggers.on_speech(item[1], item[2], item[3]))
        elif kind == "ask":
            self.apply(self.triggers.on_hotkey_ask(*item[1:]))
        elif kind == "note":
            self.processed = max(self.processed, item[1] + 1)
            self.notes.append(item[2])
            self.apply(self.triggers.on_note())
        elif kind == "toggle":
            self.apply(self.triggers.on_toggle_active())
        elif kind == "turn_done":
            self.apply(self.triggers.turn_finished())
        elif kind == "topics":
            self.triggers.set_topics(item[1])
        elif kind == "names":
            self.triggers.set_names(item[1])
        elif kind == "agenda":
            self.agenda_action(item[1], item[2])
        elif kind == "checked":
            self.agenda_checked(*item[1:])

    def agenda_heard(self, index: int, utterance: Utterance) -> None:
        if not self.has_agenda:
            return
        with self.agenda_lock:
            start = self.agenda.hear(utterance, index)
            if start is None:
                return
            items = self.transcript.utterances()
            since = next((number for number, line in enumerate(items) if line.start >= start), index)
            heard = any(line.speaker == THEM and line.start >= start for line in items[since:])
            self.agenda.asked(since, len(items), heard)
        self.publish_agenda()

    def agenda_action(self, action: str, item_id: int | None) -> None:
        with self.agenda_lock:
            if action == "skip":
                changed = self.agenda.skip()
            else:
                changed = {"answered": self.agenda.mark_answered, "reopen": self.agenda.reopen,
                           "select": self.agenda.select}[action](item_id)
        if changed:
            self.publish_agenda()

    def check_agenda(self) -> None:
        if not self.has_agenda:
            return
        now = self.now()
        with self.agenda_lock:
            upto = len(self.transcript)
            new = spoken(self.transcript.utterances(self.agenda.checked_upto, upto))
            span = self.agenda.due(self.triggers.them_quiet(now, self.settings.pause_s), upto,
                                   sum(len(line.text.split()) for line in new), now)
            if span is None:
                return
            prompt, ids = self.coverage_prompt(*span)
            changes = self.agenda.changes
            if not self.evaluator.check(prompt, lambda reply: self.inbox.put(("checked", changes, upto, ids, reply))):
                self.agenda.checking = False
                return
        self.publish_agenda()

    def coverage_prompt(self, start: int, upto: int) -> tuple[str, list[int]]:
        items = [asdict(item) for item in self.agenda.unfinished()]
        block = self.transcript.block(spoken(self.transcript.utterances(start, upto)))[-MAX_CHECK_CHARS:]
        return prompts.agenda_coverage(items, block), [item["id"] for item in items]

    def agenda_checked(self, changes: int, upto: int, ids: list[int], reply: str | None) -> None:
        results = None if reply is None else prompts.parse_coverage(reply, ids)
        if reply is not None and results is None:
            log.warning("agenda check: no result in the reply, the same part is read again next time")
        with self.agenda_lock:
            self.agenda.checked(changes, upto, results)
        self.publish_agenda()

    def last_agenda_check(self) -> None:
        """When the call ends: check the talk since the last check, then mark what nobody talked about."""
        if not self.has_agenda:
            return
        self.evaluator.wait(JOIN_S)
        kept = []
        while True:
            try:
                item = self.inbox.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, tuple) and item[0] == "checked":
                self.agenda_checked(*item[1:])
            else:
                kept.append(item)
        for item in kept:
            self.inbox.put(item)
        with self.agenda_lock:
            self.agenda.checking = False
            upto = len(self.transcript)
            span = self.agenda.rest(upto)
            prompt, ids = self.coverage_prompt(*span) if span else ("", [])
            changes = self.agenda.changes
        if prompt:
            self.status("checking your agenda")
            reply = self.evaluator.ask_now(prompt)
            if reply is not None:
                self.agenda_checked(changes, upto, ids, reply)
        with self.agenda_lock:
            self.agenda.end()
        self.publish_agenda()

    def publish_agenda(self) -> None:
        self.publish("agenda", **self.agenda_state())

    def agenda_note(self) -> str:
        if not self.has_agenda:
            return ""
        with self.agenda_lock:
            current = self.agenda.current
            waiting = [item.text for item in self.agenda.waiting()]
            line = self.agenda.line(current) if current else ""
            then = [question for question in current.left if question != line] if current else []
        return prompts.agenda_status(line, then, waiting)

    def apply(self, actions: list) -> None:
        for action in actions:
            if isinstance(action, ModeChange):
                self.mode = action.mode
                self.publish("mode", mode=action.mode, reason=action.reason)
            elif isinstance(action, Alert):
                self.last_alert = (action, self.now())
                self.publish("alert", level=action.level, topic=action.topic)
            elif isinstance(action, SendTurn):
                self.seen = self.processed
                notes, self.notes = self.notes, []
                if notes:
                    self.jobs.put(("turn", lambda a=action, n=notes: self.note_job(a.text, "", n)))
                else:
                    self.jobs.put(("turn", lambda a=action: self.turn_job(a.text, a.reason)))
            elif isinstance(action, ActivatedContext):
                block, passive = self.activation_parts()
                notes, self.notes = self.notes, []
                if notes:
                    self.jobs.put(("turn", lambda b=block, p=passive, n=notes: self.note_job(b, p, n)))
                else:
                    self.jobs.put(("turn", lambda b=block, p=passive, r=action.reason: self.activation_job(b, p, r)))

    def activation_parts(self) -> tuple[str, str]:
        items = self.transcript.utterances(0, self.processed)
        start = max(self.seen, self.transcript.recent_start(self.settings.active_context_s, self.processed))
        passive = self.transcript.block(spoken(items[self.seen:start]))[-MAX_PASSIVE_CHARS:]
        window = self.transcript.block(spoken(items[start:]))
        self.seen = self.processed
        return window, passive

    def work(self) -> None:
        while True:
            item = self.jobs.get()
            if item is None:
                return
            kind, job = item
            try:
                job()
            except Exception as error:
                log.exception("agent job")
                self.publish("error", message=f"agent: {error}")
            finally:
                if kind == "turn":
                    self.inbox.put(("turn_done",))

    def turn_job(self, text: str, reason: str) -> None:
        text = "\n".join(part for part in (self.carry, text) if part)
        self.carry = ""
        if self.settings.filter_enabled and reason in FILTERED_REASONS and not self.relevant(text):
            self.carry = text
            self.status(f"skipped by the filter ({reason})")
            return
        self.last_turn_text = text
        reply = self.converse(prompts.turn(text, reason, self.agenda_note(), group=self.voices.people()), reason)
        if reply is not None:
            self.publish_hint(reply, reason)

    def activation_job(self, block: str, passive: str, request: str = "") -> None:
        block = "\n".join(part for part in (self.carry, block) if part)
        self.carry = ""
        inline = self.engine.name == "codex"
        earlier = passive if inline else self.summarize(passive)
        self.last_turn_text = block
        reason = request if request in prompts.REQUESTS else "activated"
        reply = self.converse(prompts.activated(block, earlier, self.agenda_note(), request, group=self.voices.people(),
                                                earlier_is_transcript=inline), reason)
        if reply is not None:
            self.publish_hint(reply, reason)

    def note_job(self, block: str, passive: str, notes: list[tuple[str, list[bytes]]]) -> None:
        block = "\n".join(part for part in (self.carry, block) if part)
        self.carry = ""
        inline = self.engine.name == "codex"
        earlier = passive if inline else self.summarize(passive)
        note = "\n".join(text for text, _ in notes if text)
        images = [image for _, shots in notes for image in shots]
        self.last_turn_text = "\n".join(part for part in (block, note) if part)
        reply = self.converse(prompts.manual(note, len(images), block, earlier, not self.reads_code, self.agenda_note(),
                                             earlier_is_transcript=inline),
                              "manual", images=images)
        if reply is not None:
            self.publish_hint(reply, "manual")

    def summarize(self, passive: str) -> str:
        if not passive.strip():
            return ""
        try:
            return self.engine.oneshot(prompts.passive_summary(passive), "filter").strip()
        except Exception as error:
            self.publish("error", message=f"summary of the passive part: {error}")
            return ""

    def hard_job(self) -> None:
        recent = self.transcript.block(self.transcript.last_seconds(self.settings.active_context_s))
        text = recent if self.is_general else self.last_turn_text or recent
        if not text:
            self.status("nothing to ask yet")
            return
        reply = self.converse(prompts.hard(text, not self.reads_code, self.agenda_note()), "hard", role="hard")
        if reply is not None:
            self.publish_hint(reply, "hard")

    def relevant(self, text: str) -> bool:
        try:
            answer = self.engine.oneshot(prompts.filter_check(text, self.settings.address_names(), self.topics()),
                                         "filter")
        except Exception as error:
            self.publish("error", message=f"filter: {error}")
            return True
        return prompts.filter_passed(answer)

    def converse(self, text: str, reason: str, stream: bool = True, role: str | None = None,
                 rules: bool = True, images: list[bytes] | tuple = ()) -> str | None:
        with self.turn_lock:
            try:
                agent = self.ensure_agent()
            except Exception as error:
                self.publish("error", message=f"agent: {error}")
                return None
            if agent is None:
                return None
            names = self.settings.address_names()
            with_rules = rules and (not self.rules_sent or names != self.rules_names
                                    or (role is not None and self.is_general))
            if with_rules:
                text = self.meeting_rules(names) + "\n\n" + text
            self.publish("turn_started", chars=len(text), reason=reason)
            reply = None
            lost = False
            heard = self.since_speech()
            started, first = time.monotonic(), None
            try:
                for event in agent.ask_once(text, role) if role else agent.send(text, images):
                    if isinstance(event, TextDelta):
                        if first is None:
                            first = time.monotonic() - started
                        if stream:
                            self.publish("hint_delta", text=event.text, reason=reason)
                    elif isinstance(event, TurnDone):
                        reply = event.text
                        self.add_usage(event)
                    elif isinstance(event, LimitUpdate):
                        self.limit = event.info
                        self.publish_usage()
                    elif isinstance(event, EngineError):
                        self.publish("error", message=f"agent: {event.message}")
                        lost = lost or event.fatal
            except Exception as error:
                self.publish("error", message=f"agent: {error}")
            self.timing = timing_text(heard, first, time.monotonic() - started)
            log.info("turn %s: %s", reason, self.timing)
            if lost and not role:
                # A fork that has answered before is saved with the brief and every turn: the next turn continues
                # it. One that never answered, or a general session (not saved), starts over.
                resume = agent.id if not self.is_general and agent.turns else None
                self.drop_agent(agent)
                self.resume_id = resume
                self.status("the agent session ended; the next turn " +
                            ("continues it" if resume else "starts a new one" if self.is_general else
                             "forks it again"))
            if reply is not None and with_rules and not role and agent is self.agent:
                self.rules_sent = True
                self.rules_names = names
            return reply

    def ensure_agent(self) -> AgentSession | None:
        if self.agent is not None:
            return self.agent
        with self.append_lock:
            if self.discarded:
                return None
        resume, self.resume_id = self.resume_id, None
        if self.is_general:
            self.status("starting the assistant")
            agent = self.engine.new_session(self.role)
        elif resume:
            self.status("continuing the assistant session")
            agent = self.engine.resume(self.session_info, resume, self.role)
        else:
            self.status("forking the session")
            agent = self.engine.fork(self.session_info, self.role)
        with self.append_lock:
            kept = not self.discarded
            if kept:
                self.agent = agent
                self.rules_sent = self.rules_sent or bool(resume)  # the continued session already has the rules
        if not kept:
            self.drop_agent(agent)
        return agent if kept else None

    def meeting_rules(self, names: list[str] | None = None) -> str:
        if names is None:
            names = self.settings.address_names()
        if self.is_general:
            return prompts.general_rules(self.language, names)
        return prompts.rules(self.language, self.decision_log(), self.is_copy, names)

    def drop_agent(self, agent: AgentSession | None) -> None:
        if agent is None:
            return
        if agent is self.agent:
            self.agent = None
            self.rules_sent = False
        try:
            agent.close()
        except Exception as error:
            self.publish("error", message=f"agent: {error}")

    def add_usage(self, done: TurnDone) -> None:
        usage = done.usage
        self.totals["turns"] += 1
        self.totals["input_tokens"] += usage.input_tokens
        self.totals["output_tokens"] += usage.output_tokens
        self.totals["cache_read_tokens"] += usage.cache_read_tokens
        self.totals["cache_write_tokens"] += usage.cache_write_tokens
        self.totals["cost_usd"] = round(self.totals["cost_usd"] + usage.cost_usd, 6)
        if done.denied_tools:
            self.status("denied: " + ", ".join(done.denied_tools))
        self.publish_usage()

    def usage(self) -> dict:
        limit = self.limit
        return {**self.totals,
                "limit_kind": limit.kind if limit else None,
                "limit_utilization": limit.utilization if limit else None,
                "limit_resets_at": limit.resets_at.isoformat() if limit and limit.resets_at else None,
                "limit_status": limit.status if limit else None}

    def publish_usage(self) -> None:
        payload = self.usage()
        failure = None
        with self.file_lock:
            if not self.discarded:
                try:
                    (self.folder / "usage.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
                    self.usage_write_failed = False
                except OSError as error:
                    failure = None if self.usage_write_failed else error
                    self.usage_write_failed = True
        if failure is not None:
            self.on_error(f"usage: could not write usage.json: {failure}")
        self.publish("usage", **payload)

    def publish_hint(self, reply: str, reason: str) -> None:
        say, why, source = prompts.parse_hint(reply)
        self.hints += 1
        hint = self.hints
        translating = bool(say) and self.translation_enabled and mostly_latin(say, 1)
        self.log_hint(say, why, source, reason)  # in hints.md before the window shows it
        self.publish("hint", id=hint, say=say, why=why, source=source, raw=reply, reason=reason,
                     translating=translating)
        if translating and not self.translator.add(
                say, lambda text, language, n=hint, s=say: self.say_translated(n, s, text, language), first=True):
            self.say_translated(hint, say, "", self.translation_target)

    def since_speech(self) -> float | None:
        """Seconds since the last spoken line ended, or None before anyone spoke."""
        ends = [line.end for line in spoken(self.transcript.utterances())]
        return max(0.0, self.now() - max(ends)) if ends else None

    def log_hint(self, say: str, why: str, source: str, reason: str) -> None:
        when = f"; {self.timing}" if self.timing else ""
        line = f"- [{datetime.now():%H:%M:%S}] ({reason}{when}) SAY: {say or '-'} | WHY: {why} | SOURCE: {source}\n"
        try:
            with (self.folder / HINTS_FILE).open("a", encoding="utf-8") as hints:
                hints.write(line)
        except OSError as error:
            log.warning("could not write %s: %s", HINTS_FILE, error)

    def write_summary(self) -> str | None:
        items = self.transcript.utterances()
        agenda = self.agenda_state()["items"]
        if items:
            text = self.converse(prompts.summary(self.transcript.block(items), agenda), "summary", stream=False,
                                 rules=False)
            if text is None:
                return None
            self.title, text = prompts.split_title(text)
            text = prompts.tidy_summary(text)
        else:
            text = NO_SPEECH + (f"\n\n## Agenda\n{prompts.agenda_lines(agenda)}" if agenda else "")
        path = self.folder / "summary.md"
        path.write_text(text.strip() + "\n", encoding="utf-8")
        self.publish("summary", path=str(path), text=text.strip())
        return text.strip()

    def decision_log(self) -> str:
        return str(log_path(Path(self.session_info.project_dir)))

    def topics(self) -> list[str]:
        return list(dict.fromkeys(self.settings.topics + self.glossary["tickets"] + self.glossary["terms"]))

    def keywords(self) -> list[str]:
        return (self.settings.address_names() + self.glossary["names"] + self.glossary["tickets"]
                + self.glossary["terms"])
