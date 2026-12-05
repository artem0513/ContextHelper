import io
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
PCM_TYPES = {1: np.uint8, 2: np.int16, 4: np.int32}


def to_pcm16(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def write_wav(target, audio: np.ndarray) -> None:
    with wave.open(str(target) if isinstance(target, Path) else target, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(to_pcm16(audio))


def wav_bytes(audio: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    write_wav(buffer, audio)
    return buffer.getvalue()


def read_wav(path) -> np.ndarray:
    with wave.open(str(path) if isinstance(path, Path) else path, "rb") as source:
        width, channels, rate = source.getsampwidth(), source.getnchannels(), source.getframerate()
        raw = source.readframes(source.getnframes())
    if width not in PCM_TYPES:
        raise ValueError(f"{path}: {width * 8}-bit WAV is not supported, use 16-bit PCM")
    samples = np.frombuffer(raw, dtype=PCM_TYPES[width]).astype(np.float32)
    samples = (samples - 128) / 128 if width == 1 else samples / float(2 ** (width * 8 - 1))
    audio = samples.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        positions = np.arange(0, len(audio), rate / SAMPLE_RATE)
        audio = np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)
    return audio
