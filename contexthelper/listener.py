import threading
import time
from queue import Queue
from typing import Callable

import numpy as np

from contexthelper.audio import SAMPLE_RATE, wav_bytes
from contexthelper.stt.base import Recognizer
from contexthelper.stt.compare import CONTEXT_CHARS, FORBIDDEN_IN_KEYWORDS, tail
from contexthelper.transcript import Utterance
from contexthelper.vad import FRAME, FRAME_SECONDS, Chunk, Segmenter

MAX_KEYWORDS = 50
JOIN_S = 2.0
LIVE_LANGUAGES = {"en": ["en"], "auto": ["ru", "uk", "en"]}
# Only the other side gets live text. The owner knows what they say, and when the microphone also hears the speakers
# its live text would show the other side's words a second time, before the echo filter can drop that line.
LIVE_SPEAKERS = ("them",)
PREVIEW_PHRASES = 64  # phrase starts kept per channel, so pieces of text that come after the final line still match
LIVE_BATCH_WORKERS = 2  # one slow, superseded request should not hold up the next phrase's fallback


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


def start_frame(chunk: Chunk) -> int:
    return round(chunk.start / FRAME_SECONDS)


def phrase_key(generation: int, frame: int) -> str:
    return f"{generation}:{frame}"


def in_speech(segmenter) -> bool:
    return segmenter.speaking


class Recognition:
    """The first final result for a phrase, shared by the batch and live readers."""

    def __init__(self):
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.text = ""
        self.error: Exception | None = None

    def finish(self, text: str = "", error: Exception | None = None) -> None:
        with self.lock:
            if not self.ready.is_set():
                self.text, self.error = text, error
                self.ready.set()

    def wait(self) -> str:
        self.ready.wait()
        if self.error is not None:
            raise self.error
        return self.text


class Channel:
    def __init__(self, speaker: str, stream: bool):
        self.speaker = speaker
        self.segmenter = None
        self.samples = 0
        self.speaking = False
        self.previous = ""
        self.queue: Queue = Queue()
        self.batch: Queue | None = Queue() if stream else None
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.generation = 0
        self.live = None
        self.live_frame: int | None = None
        self.live_sent = 0
        self.live_full = False
        self.live_next: tuple[int, int] | None = None
        self.preview_starts: dict[str, float] = {}
        self.live_results: dict[str, Recognition] = {}
        self.live_results_lock = threading.Lock()


class Listener:
    def __init__(self, recognizer: Recognizer, on_utterance: Callable[[Utterance], None],
                 on_speech: Callable[[str, bool, float], None], on_error: Callable[[str], None],
                 segmenter_factory: Callable[[], Segmenter] | None = None, clock: Callable[[], float] = time.monotonic,
                 language: str = "auto", keywords=(), live_factory=None,
                 on_preview: Callable[[str, str, str, float], None] | None = None,
                 on_preview_end: Callable[[str, str], None] | None = None,
                 on_live_error: Callable[[str], None] | None = None,
                 voice: Callable[[np.ndarray], object] | None = None):
        """Live captions preview speech as it happens. Confirmed live and batch results compete to finalize it."""
        self.recognizer = recognizer
        self.on_utterance = on_utterance
        self.on_speech = on_speech
        self.on_error = on_error
        self.segmenter_factory = segmenter_factory or Segmenter
        self.clock = clock
        self.language = language
        self.keywords = clean_keywords(keywords)
        self.live_factory = live_factory if on_preview is not None else None
        self.on_preview = on_preview
        self.on_preview_end = on_preview_end or (lambda speaker, phrase: None)
        self.on_live_error = on_live_error or on_error
        self.voice = voice
        self.channels: dict[str, Channel] = {}
        self.channels_lock = threading.Lock()
        self.idle = threading.Condition()
        self.busy = 0
        self.closed = False

    def set_keywords(self, words) -> None:
        self.keywords = clean_keywords(words)

    def channel(self, speaker: str) -> Channel:
        with self.channels_lock:
            channel = self.channels.get(speaker)
            if channel is None:
                channel = self.channels[speaker] = Channel(
                    speaker, self.live_factory is not None and speaker in LIVE_SPEAKERS)
                if channel.batch is not None:
                    for worker in range(LIVE_BATCH_WORKERS):
                        threading.Thread(target=self.work_batch, args=(channel.batch,), name=f"batch-{speaker}-{worker}",
                                         daemon=True).start()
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
            self.stream(channel, chunks, offset)
            self.report(channel, chunks, offset, now, in_speech(channel.segmenter))
            self.submit(channel, chunks, offset)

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
            phrase = phrase_key(channel.generation, start_frame(chunk))
            with channel.live_results_lock:
                result = channel.live_results.get(phrase)
            channel.queue.put((chunk, offset, phrase, result))

    def stream(self, channel: Channel, chunks: list[Chunk], offset: float) -> None:
        """Send the audio of the phrase that is going on to the live captions; commit it when it closes. A phrase that
        starts and ends within one piece of audio gets no preview: its batch text comes about as fast."""
        if self.live_factory is None or channel.speaker not in LIVE_SPEAKERS:
            return
        for chunk in chunks:
            first = start_frame(chunk)
            if channel.live_frame != first:
                continue
            total = len(chunk.audio) // FRAME
            if total > channel.live_sent:
                channel.live.append(chunk.audio[channel.live_sent * FRAME:], SAMPLE_RATE)
            if channel.live_full and channel.live_sent <= total:
                with channel.live_results_lock:
                    channel.live_results[phrase_key(channel.generation, first)] = Recognition()
            channel.live.commit()
            channel.live_next = (first + total, max(0, channel.live_sent - total))
            channel.live_frame, channel.live_sent = None, 0
        segmenter = channel.segmenter
        if segmenter is None or not segmenter.speaking:
            return
        if channel.live_frame != segmenter.start_frame:
            if channel.live is None:
                channel.live = self.make_live(channel)
            carried = channel.live_next[1] if channel.live_next and channel.live_next[0] == segmenter.start_frame \
                else 0
            channel.live_frame, channel.live_sent, channel.live_next = segmenter.start_frame, carried, None
            channel.live_full = carried == 0
            phrase = phrase_key(channel.generation, segmenter.start_frame)
            channel.preview_starts[phrase] = segmenter.start_frame * FRAME_SECONDS + offset
            while len(channel.preview_starts) > PREVIEW_PHRASES:
                channel.preview_starts.pop(next(iter(channel.preview_starts)))
            channel.live.begin(phrase)
        frames = segmenter.frames
        # A pause can close a phrase and trim its tail. Hold that extra silence back from the live version.
        end = len(frames) - max(0, segmenter.silence - segmenter.pad_frames)
        if end > channel.live_sent:
            channel.live.append(np.concatenate(frames[channel.live_sent:end]), SAMPLE_RATE)
            channel.live_sent = end

    def make_live(self, channel: Channel):
        return self.live_factory(lambda phrase, text, c=channel: self.preview(c, phrase, text), self.on_live_error,
                                 LIVE_LANGUAGES.get(self.language, LIVE_LANGUAGES["auto"]), list(self.keywords) or None,
                                 on_final=lambda phrase, text: self.live_final(channel, phrase, text))

    def live_final(self, channel: Channel, phrase: str, text: str) -> None:
        text = " ".join(text.split())
        if text:
            with channel.live_results_lock:
                result = channel.live_results.get(phrase)
            if result is not None:
                result.finish(text)

    def warm_up(self, speakers=LIVE_SPEAKERS) -> None:
        """Open the live text sessions when listening starts, so the first phrase does not wait for the
        connection."""
        if self.live_factory is None or self.closed:
            return
        for speaker in speakers:
            channel = self.channel(speaker)
            with channel.lock:
                if channel.live is None:
                    channel.live = self.make_live(channel)
                channel.live.open_soon()

    def preview(self, channel: Channel, phrase: str, text: str) -> None:
        start = channel.preview_starts.get(phrase)
        if start is not None and self.on_preview is not None:
            self.on_preview(channel.speaker, phrase, text, start)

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
                self.stream(channel, chunks, offset)
                self.report(channel, chunks, offset, now, False)
                self.submit(channel, chunks, offset)
                channel.segmenter = None
                channel.generation += 1
                channel.live_frame, channel.live_sent, channel.live_next = None, 0, None
                if channel.live is not None:
                    channel.live.commit()

    def work(self, channel: Channel) -> None:
        while True:
            item = channel.queue.get()
            if item is None:
                if channel.batch is not None:
                    for _ in range(LIVE_BATCH_WORKERS):
                        channel.batch.put(None)
                return
            chunk, offset, phrase, result = item
            try:
                if not self.recognize(channel, chunk, offset, phrase, result):
                    self.end_preview(channel, phrase)
            except Exception as error:
                self.end_preview(channel, phrase)
                self.on_error(f"recognition ({channel.speaker}): {error}. That phrase was skipped.")
            finally:
                if result is not None:
                    with channel.live_results_lock:
                        channel.live_results.pop(phrase, None)
                with self.idle:
                    self.busy -= 1
                    self.idle.notify_all()

    def work_batch(self, batch: Queue) -> None:
        # Keep HTTP off the ordered publication thread so a live final can finish while HTTP is in flight.
        while (item := batch.get()) is not None:
            audio, prompt, result = item
            if not result.ready.is_set():
                try:
                    result.finish(self.transcribe(audio, prompt))
                except Exception as error:
                    result.finish(error=error)

    def transcribe(self, audio: np.ndarray, prompt: str | None) -> str:
        result = self.recognizer.transcribe(wav_bytes(audio), recognition_language(self.language), prompt,
                                            list(self.keywords) or None)
        return " ".join(result.text.split())

    def recognize(self, channel: Channel, chunk: Chunk, offset: float, phrase: str,
                  result: Recognition | None) -> bool:
        prompt = channel.previous or None
        if channel.batch is None:
            text = self.transcribe(chunk.audio, prompt)
        else:
            result = result or Recognition()
            if not result.ready.is_set():
                channel.batch.put((chunk.audio, prompt, result))
            text = result.wait()
        start = channel.preview_starts.get(phrase, chunk.start + offset)
        if not text:
            return False
        channel.previous = tail(f"{channel.previous} {text}".strip(), CONTEXT_CHARS)
        vector = self.voice(chunk.audio) if self.voice is not None else None
        self.on_utterance(Utterance(channel.speaker, text, start, chunk.end + offset, phrase, vector=vector))
        return True

    def end_preview(self, channel: Channel, phrase: str) -> None:
        channel.preview_starts.pop(phrase, None)
        if self.live_factory is not None:
            self.on_preview_end(channel.speaker, phrase)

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
            if channel.live is not None:
                channel.live.close()
        for channel in channels:
            if channel.thread is not threading.current_thread():
                channel.thread.join(JOIN_S if drained else 0)
        return drained
