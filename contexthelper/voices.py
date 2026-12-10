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
import logging
import threading
from dataclasses import dataclass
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


class VoiceBook:
    """Voices of the other side, and the owner's voice from the microphone, for one meeting."""

    def __init__(self, same: float = SAME_VOICE):
        self.same = same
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

    def label(self, key: str) -> str:
        if not key:
            return ""
        key = self.resolve(key)
        return self.names.get(key) or VOICE_LABEL.format(number=key[1:])

    def labels(self) -> dict[str, str]:
        keys = [voice.key for voice in self.voices] + list(self.aliases)
        return {key: self.label(key) for key in keys}

    def rename(self, key: str, name: str) -> None:
        """Name a voice. Giving two voices the same name merges them: one person who got two labels becomes one
        voice again, and later phrases of either go to it."""
        name = " ".join(name.split())
        with self.lock:
            key = self.resolve(key)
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
