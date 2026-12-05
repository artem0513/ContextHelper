import threading
import time
from queue import Queue
from typing import Callable

import numpy as np

from contexthelper.audio import SAMPLE_RATE, wav_bytes
from contexthelper.stt.base import Recognizer
from contexthelper.stt.compare import CONTEXT_CHARS, FORBIDDEN_IN_KEYWORDS, tail
from contexthelper.transcript import Utterance
from contexthelper.vad import Chunk, Segmenter

MAX_KEYWORDS = 50
JOIN_S = 2.0


def recognition_language(mode: str) -> str | None:
    return "en" if mode == "en" else None


def clean_keywords(words) -> list[str]:
    result, seen = [], set()
    for word in words:
        word = " ".join(str(word).split())
        if word and not any(c in word for c in FORBIDDEN_IN_KEYWORDS) and word.lower() not in seen:
            seen.add(word.lower())
            result.append(word)
    return result[:MAX_KEYWORDS]


def in_speech(segmenter) -> bool:
    return segmenter.speaking


class Channel:
    def __init__(self, speaker: str):
        self.speaker = speaker
        self.segmenter = None
        self.samples = 0
        self.speaking = False
        self.previous = ""
        self.queue: Queue = Queue()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None


class Listener:
    def __init__(self, recognizer: Recognizer, on_utterance: Callable[[Utterance], None],
                 on_speech: Callable[[str, bool, float], None], on_error: Callable[[str], None],
                 segmenter_factory: Callable[[], Segmenter] | None = None, clock: Callable[[], float] = time.monotonic,
                 language: str = "ru", keywords=()):
        self.recognizer = recognizer
        self.on_utterance = on_utterance
        self.on_speech = on_speech
        self.on_error = on_error
        self.segmenter_factory = segmenter_factory or Segmenter
        self.clock = clock
        self.language = language
        self.keywords = clean_keywords(keywords)
        self.channels: dict[str, Channel] = {}
        self.channels_lock = threading.Lock()
        self.idle = threading.Condition()
        self.busy = 0
        self.closed = False

    def set_language(self, mode: str) -> None:
        self.language = mode

    def set_keywords(self, words) -> None:
        self.keywords = clean_keywords(words)

    def channel(self, speaker: str) -> Channel:
        with self.channels_lock:
            channel = self.channels.get(speaker)
            if channel is None:
                channel = self.channels[speaker] = Channel(speaker)
                channel.thread = threading.Thread(target=self.work, args=(channel,), name=f"recognizer-{speaker}",
                                                  daemon=True)
                channel.thread.start()
            return channel

    def feed(self, speaker: str, audio: np.ndarray) -> None:
        if self.closed:
            return
        channel = self.channel(speaker)
        with channel.lock:
            if channel.segmenter is None:
                channel.segmenter, channel.samples, channel.speaking = self.segmenter_factory(), 0, False
            chunks = channel.segmenter.feed(audio)
            channel.samples += len(audio)
            now = self.clock()
            offset = now - channel.samples / SAMPLE_RATE
            self.submit(channel, chunks, offset)
            self.report(channel, chunks, offset, now, in_speech(channel.segmenter))

    def report(self, channel: Channel, chunks: list[Chunk], offset: float, now: float, speaking: bool) -> None:
        changes = []
        if chunks:
            if not channel.speaking:
                changes.append((True, chunks[0].start + offset))
            changes.append((False, chunks[-1].end + offset))
            if speaking:
                changes.append((True, now))
        elif speaking != channel.speaking:
            changes.append((speaking, now))
        channel.speaking = speaking
        for active, at in changes:
            self.on_speech(channel.speaker, active, at)

    def submit(self, channel: Channel, chunks: list[Chunk], offset: float) -> None:
        for chunk in chunks:
            with self.idle:
                self.busy += 1
            channel.queue.put((chunk, offset))

    def flush(self) -> None:
        with self.channels_lock:
            channels = list(self.channels.values())
        for channel in channels:
            with channel.lock:
                if channel.segmenter is None:
                    continue
                chunks = channel.segmenter.flush()
                now = self.clock()
                offset = now - channel.samples / SAMPLE_RATE
                self.submit(channel, chunks, offset)
                self.report(channel, chunks, offset, now, False)
                channel.segmenter = None

    def work(self, channel: Channel) -> None:
        while True:
            item = channel.queue.get()
            if item is None:
                return
            chunk, offset = item
            try:
                self.recognize(channel, chunk, offset)
            except Exception as error:
                self.on_error(f"recognition ({channel.speaker}): {error}")
            finally:
                with self.idle:
                    self.busy -= 1
                    self.idle.notify_all()

    def recognize(self, channel: Channel, chunk: Chunk, offset: float) -> None:
        prompt = tail(channel.previous, CONTEXT_CHARS) or None
        result = self.recognizer.transcribe(wav_bytes(chunk.audio), recognition_language(self.language), prompt,
                                            list(self.keywords) or None)
        text = " ".join(result.text.split())
        if not text:
            return
        channel.previous = tail(f"{channel.previous} {text}".strip(), CONTEXT_CHARS)
        self.on_utterance(Utterance(channel.speaker, text, chunk.start + offset, chunk.end + offset))

    def wait_idle(self, timeout: float | None = None) -> bool:
        with self.idle:
            return self.idle.wait_for(lambda: self.busy == 0, timeout)

    def close(self, timeout: float | None = None) -> bool:
        self.flush()
        drained = self.wait_idle(timeout)
        self.closed = True
        with self.channels_lock:
            channels = list(self.channels.values())
        for channel in channels:
            channel.queue.put(None)
        for channel in channels:
            if channel.thread is not threading.current_thread():
                channel.thread.join(JOIN_S if drained else 0)
        return drained
