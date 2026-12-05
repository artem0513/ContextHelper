import importlib.util
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import onnxruntime

from contexthelper.audio import SAMPLE_RATE

FRAME = 512
CONTEXT = 64
FRAME_SECONDS = FRAME / SAMPLE_RATE
RELEASE_GAP = 0.15


def default_model_path() -> Path:
    package = importlib.util.find_spec("silero_vad")
    if package is None:
        raise RuntimeError("silero-vad is not installed: pip install --no-deps silero-vad")
    return Path(package.submodule_search_locations[0]) / "data" / "silero_vad.onnx"


class SileroVad:
    def __init__(self, model_path: Path | None = None):
        options = onnxruntime.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(str(model_path or default_model_path()), sess_options=options,
                                                    providers=["CPUExecutionProvider"])
        self.rate = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, CONTEXT), dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame.reshape(1, FRAME).astype(np.float32)], axis=1)
        out, self.state = self.session.run(None, {"input": x, "state": self.state, "sr": self.rate})
        self.context = x[:, -CONTEXT:]
        return float(out[0, 0])


@dataclass
class Chunk:
    start: float
    end: float
    audio: np.ndarray


class Segmenter:
    def __init__(self, detector: Callable[[np.ndarray], float] | None = None, threshold: float = 0.5,
                 min_pause: float = 0.6, max_chunk: float = 30.0, min_speech: float = 0.25, pad: float = 0.2):
        self.detector = detector or SileroVad()
        self.threshold = threshold
        self.release = threshold - RELEASE_GAP
        self.pause_frames = max(1, round(min_pause / FRAME_SECONDS))
        self.max_frames = max(2, int(max_chunk / FRAME_SECONDS))
        self.min_speech_frames = round(min_speech / FRAME_SECONDS)
        self.pad_frames = round(pad / FRAME_SECONDS)
        self.pending = np.zeros(0, dtype=np.float32)
        self.next_frame = 0
        self.before = deque(maxlen=self.pad_frames)
        self.reset_chunk()

    @property
    def speaking(self) -> bool:
        return bool(self.frames)

    def reset_chunk(self) -> None:
        self.frames, self.quiet = [], []
        self.start_frame = self.silence = 0

    def feed(self, audio: np.ndarray) -> list[Chunk]:
        self.pending = np.concatenate([self.pending, audio.astype(np.float32)])
        chunks = []
        while len(self.pending) >= FRAME:
            frame, self.pending = self.pending[:FRAME], self.pending[FRAME:]
            chunk = self.step(frame)
            if chunk:
                chunks.append(chunk)
        return chunks

    def flush(self) -> list[Chunk]:
        self.pending = np.zeros(0, dtype=np.float32)
        if not self.frames:
            return []
        chunk = self.close(len(self.frames) - self.silence + self.pad_frames)
        return [chunk] if chunk else []

    def step(self, frame: np.ndarray) -> Chunk | None:
        probability = self.detector(frame)
        index, self.next_frame = self.next_frame, self.next_frame + 1
        if not self.frames:
            if probability < self.threshold:
                self.before.append(frame)
                return None
            self.start_frame = index - len(self.before)
            self.frames, self.quiet = list(self.before) + [frame], [True] * len(self.before) + [False]
            self.before.clear()
            return None
        quiet = probability < self.release
        self.frames.append(frame)
        self.quiet.append(quiet)
        self.silence = self.silence + 1 if quiet else 0
        if self.silence >= self.pause_frames:
            return self.close(len(self.frames) - self.silence + self.pad_frames)
        if len(self.frames) >= self.max_frames:
            return self.cut()
        return None

    def make_chunk(self, count: int) -> Chunk:
        start = self.start_frame * FRAME_SECONDS
        return Chunk(start, start + count * FRAME_SECONDS, np.concatenate(self.frames[:count]))

    def close(self, keep: int) -> Chunk | None:
        keep = min(keep, len(self.frames))
        voiced = self.quiet[:keep].count(False)
        chunk = self.make_chunk(keep) if voiced >= self.min_speech_frames else None
        self.before.extend(self.frames[keep:])
        self.reset_chunk()
        return chunk

    def cut(self) -> Chunk:
        half = len(self.frames) // 2
        quiet_points = [i for i in range(half, len(self.frames)) if self.quiet[i]]
        split = quiet_points[-1] + 1 if quiet_points else len(self.frames)
        chunk = self.make_chunk(split)
        start, frames, quiet = self.start_frame + split, self.frames[split:], self.quiet[split:]
        self.reset_chunk()
        if frames:
            self.start_frame, self.frames, self.quiet = start, frames, quiet
        return chunk


def split(audio: np.ndarray, **options) -> list[Chunk]:
    segmenter = Segmenter(**options)
    return segmenter.feed(audio) + segmenter.flush()
