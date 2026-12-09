import threading
import time

import numpy as np
import pytest

from contexthelper.audio import SAMPLE_RATE
from contexthelper.listener import MAX_KEYWORDS, Listener, clean_keywords, recognition_language
from contexthelper.stt.base import Transcript
from contexthelper.vad import Chunk, Segmenter
from fakes import ME_LEVEL, FakeClock, ScriptedRecognizer, energy, silence, tone

FRAME = 512 / SAMPLE_RATE


class Events:
    def __init__(self):
        self.utterances, self.speech, self.errors = [], [], []
        self.lock = threading.Lock()

    def utterance(self, u):
        with self.lock:
            self.utterances.append(u)

    def speaking(self, speaker, active, at):
        with self.lock:
            self.speech.append((speaker, active, at))

    def error(self, message):
        with self.lock:
            self.errors.append(message)


def make(recognizer, clock=None, segmenter_factory=None, **options):
    events = Events()
    listener = Listener(recognizer, events.utterance, events.speaking, events.error,
                        segmenter_factory or (lambda: Segmenter(detector=energy)), clock or FakeClock(0.0), **options)
    return listener, events


def play(listener, clock, speaker, audio, block=0.1):
    size = int(block * SAMPLE_RATE)
    for start in range(0, len(audio), size):
        piece = audio[start:start + size]
        clock.advance(len(piece) / SAMPLE_RATE)
        listener.feed(speaker, piece)


def test_language_mode_maps_to_the_recognizer_language():
    assert recognition_language("en") == "en"
    assert recognition_language("auto") is None
    assert recognition_language("ru") is None


def test_keywords_are_cleaned_deduplicated_and_capped():
    assert clean_keywords(["Artem", " PROJ-142 ", "List<Order>", "artem", "", "Order  Service"]) == [
        "Artem", "PROJ-142", "Order Service"]
    assert len(clean_keywords([f"term{n}" for n in range(MAX_KEYWORDS + 10)])) == MAX_KEYWORDS


def test_chunks_become_utterances_with_clock_times_language_keywords_and_previous_text():
    clock = FakeClock(100.0)
    recognizer = ScriptedRecognizer(them=["Hello Artem.", "PROJ-142 is done."])
    listener, events = make(recognizer, clock, keywords=["Artem", "List<Order>", "artem"])
    listener.set_keywords(["Artem", "PROJ-142"])
    audio = np.concatenate([silence(0.5), tone(2), silence(1), tone(1.5), silence(1)])
    play(listener, clock, "them", audio)
    assert listener.wait_idle(5)
    assert [u.text for u in events.utterances] == ["Hello Artem.", "PROJ-142 is done."]
    first, second = events.utterances
    assert first.speaker == "them"
    assert first.start == pytest.approx(100.3, abs=2 * FRAME) and first.end == pytest.approx(102.7, abs=2 * FRAME)
    assert second.start == pytest.approx(103.3, abs=2 * FRAME)
    assert recognizer.calls[0] == {"speaker": "them", "language": None, "prompt": None,
                                   "keywords": ["Artem", "PROJ-142"]}
    assert recognizer.calls[1]["prompt"] == "Hello Artem."
    assert [(s, a) for s, a, _ in events.speech] == [("them", True), ("them", False), ("them", True), ("them", False)]
    assert 100.5 <= events.speech[0][2] <= 100.6 + FRAME
    assert events.speech[1][2] == pytest.approx(first.end, abs=1e-6)
    assert events.errors == []


@pytest.mark.parametrize("options, expected", [({}, None), ({"language": "auto"}, None), ({"language": "en"}, "en")])
def test_only_english_pins_the_recognizer_language(options, expected):
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(them=["one", "two"])
    listener, events = make(recognizer, clock, **options)
    for _ in range(2):
        play(listener, clock, "them", np.concatenate([tone(1), silence(1)]))
        assert listener.wait_idle(5)
    assert [c["language"] for c in recognizer.calls] == [expected, expected]


def test_each_channel_keeps_its_own_previous_text():
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(me=["mine one", "mine two"], them=["theirs one", "theirs two"])
    listener, events = make(recognizer, clock)
    for _ in range(2):
        play(listener, clock, "them", np.concatenate([tone(1), silence(1)]))
        assert listener.wait_idle(5)
        play(listener, clock, "me", np.concatenate([tone(1, ME_LEVEL), silence(1)]))
        assert listener.wait_idle(5)
    prompts = [(c["speaker"], c["prompt"]) for c in recognizer.calls]
    assert prompts == [("them", None), ("me", None), ("them", "theirs one"), ("me", "mine one")]


class FakeSegmenter:
    def __init__(self, script):
        self.script = list(script)
        self.speaking = False

    def feed(self, audio):
        return self.script.pop(0) if self.script else []

    def flush(self):
        return []


class SlowFirstRecognizer:
    name = "slow"

    def __init__(self):
        self.count = 0

    def transcribe(self, wav_bytes, language=None, prompt=None, keywords=None):
        self.count += 1
        number = self.count
        if number == 1:
            time.sleep(0.3)
        return Transcript(f"chunk {number}", 0.1, self.name)


def test_chunk_order_is_kept_per_channel_when_recognition_is_slow():
    clock = FakeClock(0.0)
    chunks = [[Chunk(0.0, 1.0, tone(1))], [Chunk(1.5, 2.0, tone(0.5))], [Chunk(2.5, 3.0, tone(0.5))]]
    listener, events = make(SlowFirstRecognizer(), clock, segmenter_factory=lambda: FakeSegmenter(chunks))
    for _ in chunks:
        clock.advance(1.0)
        listener.feed("them", silence(0.1))
    assert listener.wait_idle(5)
    assert [u.text for u in events.utterances] == ["chunk 1", "chunk 2", "chunk 3"]


def test_recognition_errors_are_reported_and_listening_goes_on():
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(them=["second"], fail={1})
    listener, events = make(recognizer, clock)
    play(listener, clock, "them", np.concatenate([tone(1), silence(1), tone(1), silence(1)]))
    assert listener.wait_idle(5)
    assert events.errors == ["recognition (them): HTTP 500. That phrase was skipped."]
    assert [u.text for u in events.utterances] == ["second"]


def test_empty_text_gives_no_utterance():
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(them=["", "real text"])
    listener, events = make(recognizer, clock)
    play(listener, clock, "them", np.concatenate([tone(1), silence(1), tone(1), silence(1)]))
    assert listener.wait_idle(5)
    assert [u.text for u in events.utterances] == ["real text"]
    assert recognizer.calls[1]["prompt"] is None


def test_flush_closes_the_open_chunk_and_reports_silence():
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(them=["cut off"])
    listener, events = make(recognizer, clock)
    play(listener, clock, "them", tone(1.0))
    assert events.speech == [("them", True, pytest.approx(0.1))]
    listener.flush()
    assert listener.wait_idle(5)
    assert [u.text for u in events.utterances] == ["cut off"]
    assert [(s, a) for s, a, _ in events.speech] == [("them", True), ("them", False)]
    play(listener, clock, "them", np.concatenate([tone(0.5), silence(1)]))
    assert listener.wait_idle(5)
    assert len(recognizer.calls) == 2


def test_close_drains_and_ignores_later_audio():
    clock = FakeClock(0.0)
    recognizer = ScriptedRecognizer(them=["last words", "too late"])
    listener, events = make(recognizer, clock)
    play(listener, clock, "them", tone(1.0))
    assert listener.close(5)
    assert [u.text for u in events.utterances] == ["last words"]
    play(listener, clock, "them", np.concatenate([tone(1.0), silence(1)]))
    time.sleep(0.1)
    assert len(recognizer.calls) == 1
    assert all(not c.thread.is_alive() for c in listener.channels.values())
