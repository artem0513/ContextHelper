"""Telling voices apart, locally and without names.

A speaker-embedding model (WeSpeaker CAM++, trained on VoxCeleb, CC BY 4.0) turns a phrase into a voice vector.
Phrases of the other side with a similar vector get the same label ("Voice 1", "Voice 2", ...), which the owner can
rename. The owner's own voice is learned from the microphone, so a microphone phrase that sounds like one of the
other side's voices and not like the owner is speaker bleed, not the owner speaking.

The features follow the Kaldi filterbank the model was exported with (sherpa-onnx's defaults for this model):
80 mel bins from 20 Hz to 7600 Hz, 25 ms frames every 10 ms, Povey window, pre-emphasis 0.97, DC offset removed,
frames centred on the signal (no snipped edges), samples on the int16 scale, and the per-bin mean of the phrase
subtracted.
"""
import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from contexthelper.audio import SAMPLE_RATE

log = logging.getLogger(__name__)

MODEL_FILE = Path(__file__).resolve().parent / "models" / "wespeaker_en_voxceleb_CAM++.onnx"
WAVE_SCALE = 32768.0  # the model metadata says normalize_samples = 0: samples on the int16 scale
FRAME_LENGTH = 400  # 25 ms at 16 kHz
FRAME_SHIFT = 160  # 10 ms
FFT_SIZE = 512
MEL_BINS = 80
LOW_FREQ = 20.0
HIGH_FREQ = SAMPLE_RATE / 2 - 400.0  # Kaldi's high_freq = -400 means 400 Hz below the Nyquist frequency
PREEMPHASIS = 0.97
POVEY_POWER = 0.85
LOG_FLOOR = float(np.finfo(np.float32).eps)
MIN_SECONDS = 0.8  # shorter phrases give no usable voice vector

SAME_VOICE = 0.5  # cosine similarity from which two phrases count as one voice
NEW_VOICE_SECONDS = 1.5  # a phrase must be at least this long to start a new voice
LEARN_SECONDS = 1.5  # only phrases at least this long refine a voice
OWNER_PHRASES = 2  # owner phrases needed before the owner's voice is trusted
# Saved people. A voice of this call is a person the owner named in an earlier call when it is at least this close to
# that person's saved voice, this much closer to them than to anyone else saved, and has said enough to tell.
KNOWN_VOICE = 0.6
KNOWN_MARGIN = 0.08
KNOWN_PHRASES = 2
SAVED_MEETINGS = 10  # a person keeps their voice from this many meetings at most, the newest
PEOPLE_FORMAT = 1  # the version of people.json
VECTOR_DIGITS = 5  # decimals kept of each saved vector value: far finer than matching needs, and a small file
GROUP_PHRASES = 3  # a voice counts as a person of the call from this many long phrases: one stray label is not a group
BLEED_MARGIN = 0.1  # a bleed phrase is this much closer to another voice than to the owner
BLEED_WITHOUT_OWNER = 0.65  # before the owner's voice is known, a bleed phrase must match another voice this well
SAME_RECORDING = 0.8  # a microphone phrase this close to a phrase of the other side is the same sound from the speakers
RECENT_S = 10.0  # how far apart in time such a pair can be
RECENT_PHRASES = 20
VOICE_LABEL = "Voice {number}"


def mel(freq):
    return 1127.0 * np.log(1.0 + np.asarray(freq, dtype=np.float64) / 700.0)


def mel_banks() -> np.ndarray:
    """Kaldi's triangular mel filters over the FFT bins below the Nyquist bin: shape (MEL_BINS, FFT_SIZE // 2)."""
    low, high = mel(LOW_FREQ), mel(HIGH_FREQ)
    delta = (high - low) / (MEL_BINS + 1)
    bins = mel(np.arange(FFT_SIZE // 2) * SAMPLE_RATE / FFT_SIZE)
    banks = np.zeros((MEL_BINS, FFT_SIZE // 2))
    for number in range(MEL_BINS):
        left, center, right = low + number * delta, low + (number + 1) * delta, low + (number + 2) * delta
        up = (bins > left) & (bins <= center)
        down = (bins > center) & (bins < right)
        banks[number, up] = (bins[up] - left) / (center - left)
        banks[number, down] = (right - bins[down]) / (right - center)
    return banks


BANKS = mel_banks()
WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FRAME_LENGTH) / (FRAME_LENGTH - 1))) ** POVEY_POWER


def fbank(audio: np.ndarray) -> np.ndarray:
    """Log mel filterbank of 16 kHz mono audio in [-1, 1], one row per 10 ms, with the phrase mean removed."""
    samples = np.asarray(audio, dtype=np.float64) * WAVE_SCALE
    count = len(samples)
    frames = (count + FRAME_SHIFT // 2) // FRAME_SHIFT
    if frames < 1:
        return np.zeros((0, MEL_BINS), dtype=np.float32)
    starts = np.arange(frames) * FRAME_SHIFT + FRAME_SHIFT // 2 - FRAME_LENGTH // 2
    index = starts[:, None] + np.arange(FRAME_LENGTH)[None, :]
    index = np.where(index < 0, -index - 1, index)
    index = np.where(index >= count, 2 * count - 1 - index, index)
    index = np.clip(index, 0, count - 1)
    pieces = samples[index]
    pieces = pieces - pieces.mean(axis=1, keepdims=True)
    emphasized = pieces.copy()
    emphasized[:, 1:] -= PREEMPHASIS * pieces[:, :-1]
    emphasized[:, 0] -= PREEMPHASIS * pieces[:, 0]
    power = np.abs(np.fft.rfft(emphasized * WINDOW, n=FFT_SIZE)) ** 2
    features = np.log(np.maximum(power[:, :FFT_SIZE // 2] @ BANKS.T, LOG_FLOOR))
    return (features - features.mean(axis=0)).astype(np.float32)


class VoiceModel:
    """The speaker-embedding model; vector() is safe to call from several threads."""

    def __init__(self, path: Path = MODEL_FILE, threads: int = 1):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.lock = threading.Lock()

    def vector(self, audio: np.ndarray) -> np.ndarray | None:
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            return None
        features = fbank(audio)[None, :, :]
        with self.lock:
            embedding = self.session.run(None, {self.input: features})[0][0].astype(np.float64)
        norm = np.linalg.norm(embedding)
        return embedding / norm if norm > 0 else None


_shared: VoiceModel | None = None
_shared_lock = threading.Lock()


def shared_model() -> VoiceModel | None:
    """One model for the app; None when it cannot be loaded (the meeting then simply has no voice labels)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            try:
                _shared = VoiceModel()
            except Exception as error:
                log.warning("voice model not loaded: %s", error)
                return None
        return _shared


@dataclass
class Voice:
    key: str
    total: np.ndarray
    count: int = 1

    @property
    def center(self) -> np.ndarray:
        return self.total / np.linalg.norm(self.total)

    def add(self, vector: np.ndarray) -> None:
        self.total = self.total + vector
        self.count += 1


def valid_part(part) -> bool:
    """One meeting's saved voice of a person: a list of numbers, a positive count and the time it was saved."""
    if not isinstance(part, dict) or not isinstance(part.get("at"), str):
        return False
    count, vector = part.get("count"), part.get("vector")
    if isinstance(count, bool) or not isinstance(count, (int, float)) or count <= 0:
        return False
    return (isinstance(vector, list) and bool(vector)
            and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in vector))


class People:
    """Voices the owner named, kept in a file on this computer, so that later calls show those people by name.

    Each person keeps one averaged voice vector per meeting (the newest SAVED_MEETINGS). Naming a voice again in the
    same meeting replaces that meeting's part instead of counting it twice. Nothing leaves the computer."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.people: dict[str, dict[str, dict]] = self.load()

    def load(self) -> dict[str, dict[str, dict]]:
        """The saved people; a part of the file that is not as written by this class is left out."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("saved voices not loaded from %s: %s", self.path, error)
            return {}
        people = {}
        saved = data.get("people") if isinstance(data, dict) else None
        for name, meetings in saved.items() if isinstance(saved, dict) else ():
            if not isinstance(name, str) or not name.strip() or not isinstance(meetings, dict):
                continue
            kept = {meeting: part for meeting, part in meetings.items() if valid_part(part)}
            if kept:
                people[name] = kept
        return people

    def names(self) -> list[str]:
        with self.lock:
            return sorted(self.people, key=str.casefold)

    def centers(self, size: int) -> list[tuple[str, np.ndarray]]:
        """Each person's voice from the parts with vectors of this size (a part from another voice model is left out)."""
        with self.lock:
            people = {name: [part for part in meetings.values() if len(part["vector"]) == size]
                      for name, meetings in self.people.items()}
        centers = []
        for name, parts in people.items():
            if not parts:
                continue
            total = sum(np.asarray(part["vector"], dtype=np.float32) * part["count"] for part in parts)
            norm = float(np.linalg.norm(total))
            if norm > 0:
                centers.append((name, total / norm))
        return centers

    def match(self, vector: np.ndarray) -> str:
        """The saved person this voice is, or "" when no one is close enough or two people are about as close."""
        scores = sorted(((float(center @ vector), name) for name, center in self.centers(len(vector))), reverse=True)
        if not scores or scores[0][0] < KNOWN_VOICE:
            return ""
        if len(scores) > 1 and scores[0][0] - scores[1][0] < KNOWN_MARGIN:
            return ""
        return scores[0][1]

    def remember(self, name: str, meeting: str, vector: np.ndarray, count: int) -> None:
        name = " ".join(name.split())
        if not name or count <= 0:
            return
        with self.lock:
            self.people = self.load()  # another window may have saved since: keep its people too
            meetings = self.people.setdefault(name, {})
            meetings[meeting] = {"vector": [round(float(value), VECTOR_DIGITS) for value in vector],
                                 "count": int(count), "at": datetime.now().isoformat(timespec="seconds")}
            newest = sorted(meetings, key=lambda key: meetings[key]["at"], reverse=True)[:SAVED_MEETINGS]
            self.people[name] = {key: meetings[key] for key in newest}
            self.save_locked()

    def drop(self, name: str, meeting: str) -> None:
        """Forget what one meeting added to a person, after the owner gave that voice another name."""
        with self.lock:
            self.people = self.load()
            meetings = self.people.get(name)
            if meetings is None or meetings.pop(meeting, None) is None:
                return
            if not meetings:
                self.people.pop(name)
            self.save_locked()

    def forget(self, name: str) -> bool:
        with self.lock:
            self.people = self.load()
            if self.people.pop(name, None) is None:
                return False
            self.save_locked()
            return True

    def save_locked(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            temporary.write_text(json.dumps({"version": PEOPLE_FORMAT, "people": self.people}, ensure_ascii=False)
                                 + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            log.warning("saved voices not written to %s: %s", self.path, error)


class VoiceBook:
    """Voices of the other side, and the owner's voice from the microphone, for one meeting."""

    def __init__(self, same: float = SAME_VOICE, people: People | None = None):
        self.same = same
        self.saved = people  # saved people to recognise, or None
        self.named_by_owner: dict[str, str] = {}  # voice key -> the name the owner gave it in this meeting
        self.declined: set[str] = set()  # voices whose name the owner removed: never named from saved people again
        self.voices: list[Voice] = []
        self.owner: Voice | None = None
        self.names: dict[str, str] = {}
        self.aliases: dict[str, str] = {}
        self.recent: list[tuple[float, np.ndarray]] = []
        self.created = 0  # voices made so far: keys are never reused, even after two voices were joined
        self.lock = threading.Lock()

    def closest(self, vector: np.ndarray) -> tuple[Voice | None, float]:
        scores = [(voice, float(voice.center @ vector)) for voice in self.voices]
        return max(scores, key=lambda pair: pair[1], default=(None, -1.0))

    def assign(self, vector: np.ndarray | None, seconds: float, at: float | None = None) -> str:
        """The voice key of a phrase of the other side, or "" when the phrase is too short to tell."""
        if vector is None:
            return ""
        with self.lock:
            if at is not None:
                self.recent = (self.recent + [(at, vector)])[-RECENT_PHRASES:]
            voice, score = self.closest(vector)
            if voice is not None and score >= self.same:
                if seconds >= LEARN_SECONDS:
                    voice.add(vector)
                return voice.key
            if seconds < NEW_VOICE_SECONDS:
                return ""
            self.created += 1
            voice = Voice(f"v{self.created}", vector.copy())
            self.voices.append(voice)
            return voice.key

    def is_bleed(self, vector: np.ndarray | None, at: float | None = None) -> bool:
        """True when a microphone phrase sounds like one of the other side's voices rather than the owner: either
        it is the same sound as a phrase of the other side at about the same time, or it matches one of their
        voices better than the owner's."""
        if vector is None:
            return False
        with self.lock:
            if at is not None and any(abs(when - at) <= RECENT_S and float(seen @ vector) >= SAME_RECORDING
                                      for when, seen in self.recent):
                return True
            voice, score = self.closest(vector)
            if voice is None:
                return False
            if self.owner is None or self.owner.count < OWNER_PHRASES:
                return score >= BLEED_WITHOUT_OWNER
            return score >= self.same and score >= float(self.owner.center @ vector) + BLEED_MARGIN

    def learn_owner(self, vector: np.ndarray | None, seconds: float) -> None:
        if vector is None or seconds < LEARN_SECONDS:
            return
        with self.lock:
            if self.owner is None:
                self.owner = Voice("me", vector.copy())
            else:
                self.owner.add(vector)

    def people(self) -> int:
        """How many people of the other side have spoken enough to tell them apart."""
        with self.lock:
            return sum(1 for voice in self.voices if voice.count >= GROUP_PHRASES)

    def resolve(self, key: str) -> str:
        while key in self.aliases:
            key = self.aliases[key]
        return key

    def name(self, key: str) -> str:
        """The name to edit, or an empty field for a voice known only by its numbered label."""
        with self.lock:
            return self.names.get(self.resolve(key), "")

    def label(self, key: str) -> str:
        if not key:
            return ""
        key = self.resolve(key)
        return self.names.get(key) or VOICE_LABEL.format(number=key[1:])

    def labels(self) -> dict[str, str]:
        keys = [voice.key for voice in self.voices] + list(self.aliases)
        return {key: self.label(key) for key in keys}

    def recognize(self, key: str) -> str:
        """Name a voice that has no name yet after a saved person, once it has said enough; the name, or ""."""
        if self.saved is None or not key:
            return ""
        with self.lock:
            key = self.resolve(key)
            voice = next((voice for voice in self.voices if voice.key == key), None)
            # An early way out; whether it may be named is checked again below, after the match.
            if voice is None or key in self.names or key in self.declined or voice.count < KNOWN_PHRASES:
                return ""
            center = voice.center
        name = self.saved.match(center)
        if not name:
            return ""
        with self.lock:
            # Checked again: the owner may have named it meanwhile. A name another voice of this call already has
            # stays with that voice: two voices are never joined by a guess.
            taken = any(other != key and given == name for other, given in self.names.items())
            if key in self.names or key in self.declined or taken:
                return ""
            self.names[key] = name
        return name

    def owner_names(self) -> list[tuple[str, np.ndarray, int]]:
        """The voices the owner named in this meeting: name, voice vector and phrase count."""
        with self.lock:
            found = {}
            for key, name in self.named_by_owner.items():
                voice = next((voice for voice in self.voices if voice.key == self.resolve(key)), None)
                if voice is not None:
                    found[name] = (name, voice.center, voice.count)
            return list(found.values())

    def rename(self, key: str, name: str, by_owner: bool = True) -> None:
        """Name a voice. Giving two voices the same name merges them: one person who got two labels becomes one
        voice again, and later phrases of either go to it."""
        name = " ".join(name.split())
        with self.lock:
            key = self.resolve(key)
            if by_owner:
                self.named_by_owner = {other: given for other, given in self.named_by_owner.items()
                                       if self.resolve(other) != key}
                if name:
                    self.named_by_owner[key] = name
                else:
                    self.declined.add(key)
            if not name:
                self.names.pop(key, None)
                return
            same = next((voice for voice in self.voices if voice.key != key and self.names.get(voice.key) == name),
                        None)
            if same is None:
                self.names[key] = name
                return
            source = next((voice for voice in self.voices if voice.key == key), None)
            if source is not None:
                same.total = same.total + source.total
                same.count += source.count
                self.voices.remove(source)
            self.names.pop(key, None)
            self.aliases[key] = same.key
