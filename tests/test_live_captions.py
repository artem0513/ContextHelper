import base64
import json
import threading
import time

import numpy as np

from contexthelper.audio import SAMPLE_RATE
from contexthelper.events import EventBus
from contexthelper.listener import Listener
from contexthelper.meeting import Meeting
from contexthelper.stt import live as live_module
from contexthelper.stt.live import LiveCaptions, pcm24k, session_update
from contexthelper.vad import Segmenter
from fakes import (ME_LEVEL, THEM_LEVEL, FakeClock, FakeEngine, NullSource, Recorder as MeetingRecorder,
                   ScriptedRecognizer, energy, session_info, settings, silence, tone)

DELTA = "conversation.item.input_audio_transcription.delta"
COMPLETED = "conversation.item.input_audio_transcription.completed"
COMMITTED = "input_audio_buffer.committed"


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class FakeSocket:
    def __init__(self, fail_send=False):
        self.sent: list[dict] = []
        self.incoming: list = []
        self.ready = threading.Condition()
        self.closed = False
        self.fail_send = fail_send

    def send(self, message):
        if self.fail_send:
            raise OSError("broken pipe")
        self.sent.append(json.loads(message))

    def push(self, event):
        with self.ready:
            self.incoming.append(json.dumps(event))
            self.ready.notify_all()

    def close(self):
        with self.ready:
            self.closed = True
            self.ready.notify_all()

    def __iter__(self):
        while True:
            with self.ready:
                self.ready.wait_for(lambda: self.incoming or self.closed)
                if self.closed and not self.incoming:
                    return
                message = self.incoming.pop(0)
            yield message

    def kinds(self):
        return [event["type"] for event in self.sent]


class Recorder:
    def __init__(self):
        self.texts: list[tuple[str, str]] = []
        self.errors: list[str] = []

    def text(self, key, text):
        self.texts.append((key, text))

    def error(self, message):
        self.errors.append(message)


def captions(socket=None, error=None, gate=None, **options):
    recorder = Recorder()
    connects = []

    def connect(url, key):
        connects.append((url, key))
        if gate is not None:
            gate.wait(3)
        if error is not None:
            raise error
        return socket

    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=connect, **options)
    return live, recorder, connects


def test_the_session_asks_for_live_transcription_of_24_khz_pcm_without_server_turns():
    update = session_update(["ru", "uk", "en"], ["Artem", "PROJ-142"])
    audio = update["session"]["audio"]["input"]
    assert update["type"] == "session.update" and update["session"]["type"] == "transcription"
    assert audio["format"] == {"type": "audio/pcm", "rate": 24000} and audio["turn_detection"] is None
    assert audio["transcription"] == {"model": "gpt-live-transcribe", "delay": "minimal", "languages": ["ru", "uk", "en"],
                                      "keywords": ["Artem", "PROJ-142"]}
    assert "languages" not in session_update(None, None)["session"]["audio"]["input"]["transcription"]


def test_audio_is_resampled_to_24_khz_16_bit():
    data = pcm24k(np.full(1600, 0.5, dtype=np.float32), SAMPLE_RATE)
    samples = np.frombuffer(data, dtype="<i2")
    assert len(samples) == 2400 and samples.min() == samples.max() == 16383
    assert pcm24k(np.zeros(0, dtype=np.float32), SAMPLE_RATE) == b""


def test_a_phrase_streams_its_audio_then_commits_and_text_pieces_build_up():
    socket = FakeSocket()
    live, recorder, connects = captions(socket, languages=["en"])
    live.begin("0:10")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    assert wait_for(lambda: socket.kinds() == ["session.update", "input_audio_buffer.append"])
    assert connects == [(live_module.URL, "sk-test")]
    assert len(base64.b64decode(socket.sent[1]["audio"])) == 240 * 2
    socket.push({"type": DELTA, "item_id": "item_1", "delta": " We"})
    socket.push({"type": DELTA, "item_id": "item_1", "delta": " agreed"})
    live.commit()
    socket.push({"type": "input_audio_buffer.committed", "item_id": "item_1", "previous_item_id": None})
    socket.push({"type": COMPLETED, "item_id": "item_1", "transcript": "We agreed to ship."})
    assert wait_for(lambda: len(recorder.texts) == 3)
    assert recorder.texts == [("0:10", "We"), ("0:10", "We agreed"), ("0:10", "We agreed to ship.")]
    assert socket.kinds()[-1] == "input_audio_buffer.commit" and recorder.errors == []
    live.close()
    assert socket.closed


def test_audio_sent_while_the_connection_opens_waits_and_then_goes_in_order():
    socket, gate = FakeSocket(), threading.Event()
    live, recorder, connects = captions(socket, gate=gate)
    live.begin("0:1")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    live.commit()
    assert socket.sent == []
    gate.set()
    assert wait_for(lambda: socket.kinds() == ["session.update", "input_audio_buffer.append",
                                               "input_audio_buffer.commit"])
    live.close()


def test_a_connection_that_dropped_audio_before_opening_cannot_finalize_a_phrase(monkeypatch):
    monkeypatch.setattr(live_module, "MAX_BACKLOG", 2)
    socket, gate = FakeSocket(), threading.Event()
    live, _, _ = captions(socket, gate=gate, on_final=lambda *_: None)
    try:
        live.begin("phrase")
        for _ in range(3):
            live.append(piece(), SAMPLE_RATE)
        live.commit()
        gate.set()
        assert wait_for(lambda: socket.closed)
        assert live.socket is None and socket.kinds() == ["session.update"]
    finally:
        gate.set()
        live.close()


def test_text_of_a_new_item_goes_to_the_phrase_being_streamed_even_before_the_last_commit_is_confirmed():
    socket = FakeSocket()
    live, recorder, connects = captions(socket)
    live.begin("0:1")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    live.begin("0:50")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    assert wait_for(lambda: socket.kinds().count("input_audio_buffer.append") == 2)
    socket.push({"type": DELTA, "item_id": "item_2", "delta": "second"})
    socket.push({"type": "input_audio_buffer.committed", "item_id": "item_1", "previous_item_id": None})
    socket.push({"type": COMPLETED, "item_id": "item_1", "transcript": "first"})
    assert wait_for(lambda: len(recorder.texts) == 2)
    assert recorder.texts == [("0:50", "second"), ("0:1", "first")]
    live.close()


def test_a_phrase_without_audio_is_not_committed():
    socket = FakeSocket()
    live, recorder, connects = captions(socket)
    live.begin("0:1")
    live.commit()
    assert wait_for(lambda: socket.kinds() == ["session.update"])
    time.sleep(0.05)
    assert socket.kinds() == ["session.update"]
    live.close()


def test_finals_require_a_confirmed_item_and_keep_their_phrase_when_completions_arrive_out_of_order():
    socket, finals = FakeSocket(), []
    live, _, _ = captions(socket, on_final=lambda *result: finals.append(result))
    try:
        for phrase in ("first", "second"):
            live.begin(phrase)
            live.append(piece(), SAMPLE_RATE)
            if phrase == "second":
                assert wait_for(lambda: socket.kinds().count("input_audio_buffer.append") == 2)
                # This early text is provisionally associated with the second phrase.
                live.handle({"type": DELTA, "item_id": "one", "delta": "Early"}, socket)
                live.handle({"type": COMPLETED, "item_id": "unknown", "transcript": "Unknown"}, socket)
                assert finals == []
            live.commit()
        live.handle({"type": COMMITTED, "item_id": "one", "previous_item_id": None}, socket)
        live.handle({"type": COMMITTED, "item_id": "two", "previous_item_id": "one"}, socket)
        for item, text in (("two", "Second"), ("one", "First"), ("one", "Duplicate")):
            live.handle({"type": COMPLETED, "item_id": item, "transcript": text}, socket)
        assert finals == [("second", "Second"), ("first", "First")]
    finally:
        live.close()


def test_an_empty_commit_cannot_shift_a_later_final_onto_the_wrong_phrase():
    first, second = FakeSocket(), FakeSocket()
    sockets, finals = iter((first, second)), []
    live = LiveCaptions("sk-test", lambda *_: None, lambda _: None, connect=lambda *_: next(sockets),
                        on_final=lambda *result: finals.append(result))
    try:
        for phrase in ("rejected", "next"):
            live.begin(phrase)
            live.append(piece(), SAMPLE_RATE)
            live.commit()
        assert wait_for(lambda: first.kinds().count("input_audio_buffer.commit") == 2)
        live.handle({"type": "error", "error": {"code": "input_audio_buffer_commit_empty"}}, first)
        live.handle({"type": COMMITTED, "item_id": "next_item", "previous_item_id": None}, first)
        live.handle({"type": COMPLETED, "item_id": "next_item", "transcript": "Next"}, first)
        assert finals == []
        live.begin("after reconnect")
        live.append(piece(), SAMPLE_RATE)
        live.commit()
        assert wait_for(lambda: second.kinds().count("input_audio_buffer.commit") == 1)
        live.handle({"type": COMMITTED, "item_id": "after", "previous_item_id": None}, second)
        live.handle({"type": COMPLETED, "item_id": "after", "transcript": "After"}, second)
        assert finals == [("after reconnect", "After")]
    finally:
        live.close()


def test_missing_commit_acknowledgement_prevents_a_later_final_from_taking_its_place():
    socket, finals = FakeSocket(), []
    live, _, _ = captions(socket, on_final=lambda *result: finals.append(result))
    try:
        for phrase in ("first", "second"):
            live.begin(phrase)
            live.append(piece(), SAMPLE_RATE)
            live.commit()
        assert wait_for(lambda: socket.kinds().count("input_audio_buffer.commit") == 2)
        live.handle({"type": COMMITTED, "item_id": "two", "previous_item_id": "one"}, socket)
        live.handle({"type": COMPLETED, "item_id": "two", "transcript": "Second"}, socket)
        assert finals == []
    finally:
        live.close()


def piece():
    return np.full(160, 0.1, dtype=np.float32)


def test_a_failed_connection_pauses_the_captions_and_the_next_phrase_after_the_wait_tries_again():
    clock = FakeClock(0.0)
    socket = FakeSocket()
    results = [OSError("refused"), socket]
    connects, recorder = [], Recorder()

    def connect(url, key):
        connects.append(url)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=connect, clock=clock)
    live.begin("0:1")
    assert wait_for(lambda: not live.connecting and live.retry_at == live_module.RETRY_DELAYS_S[0])
    live.append(piece(), SAMPLE_RATE)
    clock.advance(live_module.RETRY_DELAYS_S[0] - 0.5)
    live.begin("0:2")
    live.append(piece(), SAMPLE_RATE)
    assert len(connects) == 1 and live.current is None and recorder.errors == []
    clock.advance(1.0)
    live.begin("0:3")
    live.append(piece(), SAMPLE_RATE)
    assert wait_for(lambda: socket.kinds() == ["session.update", "input_audio_buffer.append"]) and len(connects) == 2
    socket.push({"type": DELTA, "item_id": "item_1", "delta": "back"})
    assert wait_for(lambda: recorder.texts == [("0:3", "back")]) and live.failures == 0 and recorder.errors == []
    live.close()


def test_after_too_many_failures_in_a_row_the_captions_stay_off_and_say_so_once():
    clock = FakeClock(0.0)
    connects, recorder = [], Recorder()

    def connect(url, key):
        connects.append(url)
        raise OSError("refused")
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=connect, clock=clock)
    for number in range(len(live_module.RETRY_DELAYS_S) + 1):
        live.begin(f"0:{number}")
        assert wait_for(lambda: len(connects) == number + 1 and not live.connecting)
        clock.advance(max(live_module.RETRY_DELAYS_S) + 1)
    assert wait_for(lambda: recorder.errors == ["live text is off: could not connect: refused"])
    live.begin("0:99")
    live.append(piece(), SAMPLE_RATE)
    time.sleep(0.05)
    assert len(connects) == len(live_module.RETRY_DELAYS_S) + 1 and live.failed
    assert recorder.errors == ["live text is off: could not connect: refused"]


def test_a_server_error_drops_the_session_but_an_empty_commit_is_ignored():
    first, second = FakeSocket(), FakeSocket()
    sockets = [first, second]
    clock, recorder = FakeClock(0.0), Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: sockets.pop(0), clock=clock)
    live.begin("0:1")
    assert wait_for(lambda: live.socket is first)
    first.push({"type": "error", "error": {"code": "input_audio_buffer_commit_empty", "message": "too small"}})
    time.sleep(0.05)
    assert live.socket is first and live.failures == 0
    first.push({"type": "error", "error": {"code": "server_error", "message": "try again"}})
    assert wait_for(lambda: first.closed and live.socket is None and live.failures == 1)
    clock.advance(live_module.RETRY_DELAYS_S[0])
    live.begin("0:2")
    live.append(piece(), SAMPLE_RATE)
    assert wait_for(lambda: second.kinds() == ["session.update", "input_audio_buffer.append"])
    assert recorder.errors == []
    live.close()


def test_a_lost_connection_pauses_the_captions_without_an_error():
    clock, recorder = FakeClock(0.0), Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: FakeSocket(fail_send=True),
                        clock=clock)
    live.begin("0:1")
    live.append(piece(), SAMPLE_RATE)
    assert wait_for(lambda: live.failures == 1 and live.socket is None and live.current is None)
    assert recorder.errors == [] and not live.failed


class SlowSocket(FakeSocket):
    """A socket whose sends wait for a gate, like a network that does not keep up."""

    def __init__(self):
        super().__init__()
        self.gate = threading.Event()

    def send(self, message):
        if json.loads(message)["type"] != "session.update":
            self.gate.wait(5)
        super().send(message)


def test_a_slow_network_never_holds_up_the_audio_thread():
    socket, recorder = SlowSocket(), Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: socket)
    live.begin("0:1")
    assert wait_for(lambda: live.socket is socket)
    started = time.monotonic()
    for _ in range(50):
        live.append(piece(), SAMPLE_RATE)
    live.commit()
    assert time.monotonic() - started < 0.5 and socket.kinds() == ["session.update"]
    socket.gate.set()
    assert wait_for(lambda: len(socket.sent) == 52 and socket.kinds()[-1] == "input_audio_buffer.commit")
    live.close()


def test_when_the_network_falls_too_far_behind_the_captions_pause(monkeypatch):
    monkeypatch.setattr(live_module, "MAX_BACKLOG", 5)
    socket, recorder = SlowSocket(), Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: socket)
    live.begin("0:1")
    assert wait_for(lambda: live.socket is socket)
    for _ in range(10):
        live.append(piece(), SAMPLE_RATE)
    assert live.failures == 1 and live.socket is None and recorder.errors == []
    socket.gate.set()
    assert wait_for(lambda: socket.closed)
    live.close()


class FakeLive:
    def __init__(self, on_text, on_error, languages, keywords, on_final):
        self.on_text, self.languages, self.keywords = on_text, languages, keywords
        self.on_final = on_final
        self.calls: list[tuple] = []

    def open_soon(self):
        self.calls.append(("open_soon",))

    def begin(self, key):
        self.calls.append(("begin", key))

    def append(self, audio, rate):
        self.calls.append(("append", len(audio), rate))

    def commit(self):
        self.calls.append(("commit",))

    def close(self):
        self.calls.append(("close",))


def live_listener(recognizer, language="auto", voice=None):
    made, previews, ends, utterances = [], [], [], []

    def factory(on_text, on_error, languages, keywords, *, on_final=None):
        live = FakeLive(on_text, on_error, languages, keywords, on_final)
        made.append(live)
        return live

    clock = FakeClock(0.0)
    listener = Listener(recognizer, utterances.append, lambda *args: None, lambda message: None,
                        lambda: Segmenter(detector=energy), clock, language, ["Artem"], live_factory=factory,
                        on_preview=lambda *args: previews.append(args), on_preview_end=lambda *args: ends.append(args),
                        voice=voice)
    return listener, clock, made, previews, ends, utterances


def play(listener, clock, speaker, audio, block=0.1):
    size = int(block * SAMPLE_RATE)
    for start in range(0, len(audio), size):
        piece = audio[start:start + size]
        clock.advance(len(piece) / SAMPLE_RATE)
        listener.feed(speaker, piece)


def test_the_listener_streams_a_phrase_while_it_goes_on_and_the_final_text_carries_its_key():
    listener, clock, made, previews, ends, utterances = live_listener(ScriptedRecognizer(them=["We ship on Friday"]))
    play(listener, clock, "them", silence(0.5))
    play(listener, clock, "them", tone(1.5))
    [live] = made
    assert live.languages == ["ru", "uk", "en"] and live.keywords == ["Artem"]
    assert live.calls[0][0] == "begin" and ("commit",) not in live.calls
    phrase = live.calls[0][1]
    streamed = sum(call[1] for call in live.calls if call[0] == "append")
    assert streamed >= int(1.2 * SAMPLE_RATE) and all(call[2] == SAMPLE_RATE for call in live.calls
                                                      if call[0] == "append")
    live.on_text(phrase, "We ship")
    assert previews == [("them", phrase, "We ship", previews[0][3])] and 0.2 < previews[0][3] < 0.6
    play(listener, clock, "them", silence(1.0))
    assert live.calls[-1] == ("commit",)
    assert listener.wait_idle(3)
    [utterance] = utterances
    assert utterance.phrase == phrase and utterance.text == "We ship on Friday"
    assert utterance.start == previews[0][3] and ends == []
    listener.close(3)
    assert live.calls[-1] == ("close",)


def test_a_phrase_with_no_final_text_ends_its_preview():
    listener, clock, made, previews, ends, utterances = live_listener(ScriptedRecognizer(them=[""]), language="en")
    play(listener, clock, "them", silence(0.5))
    play(listener, clock, "them", tone(1.5))
    play(listener, clock, "them", silence(1.0))
    assert listener.wait_idle(3)
    [live] = made
    assert live.languages == ["en"] and utterances == [] and ends == [("them", live.calls[0][1])]
    listener.close(3)


def test_a_live_final_is_published_while_batch_is_blocked_and_only_once():
    requested, release_batch = threading.Event(), threading.Event()
    vector = object()
    vectors = []

    class SlowBatch:
        def transcribe(self, *args):
            requested.set()
            assert release_batch.wait(5)
            return ScriptedRecognizer(them=["Batch result"]).transcribe(*args)

    def voice(audio):
        vectors.append(len(audio))
        return vector

    listener, clock, made, previews, ends, utterances = live_listener(SlowBatch(), voice=voice)
    try:
        play(listener, clock, "them", tone(1.5))
        [live] = made
        phrase = live.calls[0][1]
        play(listener, clock, "them", silence(1.0))
        assert requested.wait(2)
        live.on_text(phrase, "Just a preview")
        assert previews[-1][2] == "Just a preview" and utterances == []
        live.on_final(phrase, "  Ready before batch  ")
        assert listener.wait_idle(1)
        [utterance] = utterances
        assert utterance.phrase == phrase and utterance.text == "Ready before batch"
        assert utterance.vector is vector and len(vectors) == 1
        assert sum(call[1] for call in live.calls if call[0] == "append") == vectors[0]
    finally:
        release_batch.set()
        assert listener.close(3)
    assert len(utterances) == len(vectors) == 1 and ends == []


def test_a_phrase_without_live_audio_finishes_from_batch_and_ignores_late_live_text():
    listener, clock, made, _, _, utterances = live_listener(ScriptedRecognizer(them=["From batch", "Short phrase"]))
    try:
        play(listener, clock, "them", tone(1.0))
        play(listener, clock, "them", silence(1.0))
        assert listener.wait_idle(2)
        [live] = made
        live.on_final(live.calls[0][1], "Arrived late")
        audio = np.concatenate([tone(0.35), silence(0.8)])
        play(listener, clock, "them", audio, block=1.5)
        assert listener.wait_idle(2)
        assert [u.text for u in utterances] == ["From batch", "Short phrase"]
        assert live.calls.count(("commit",)) == 1
    finally:
        listener.close(3)


def test_a_later_live_final_waits_for_the_earlier_phrase_to_keep_transcript_order():
    started, release_batch = threading.Event(), threading.Event()
    calls = []

    class SlowBatch:
        def transcribe(self, *args):
            calls.append(args)
            started.set()
            assert release_batch.wait(5)
            return ScriptedRecognizer(them=["First from batch"]).transcribe(*args)

    listener, clock, made, _, _, utterances = live_listener(SlowBatch())
    try:
        for _ in range(2):
            play(listener, clock, "them", tone(1.0))
            play(listener, clock, "them", silence(1.0))
        [live] = made
        _, second = [call[1] for call in live.calls if call[0] == "begin"]
        assert started.wait(2)
        live.on_final(second, "Second from live")
        assert utterances == []
        release_batch.set()
        assert listener.wait_idle(2)
        assert [u.text for u in utterances] == ["First from batch", "Second from live"]
        assert len(calls) == 1
    finally:
        release_batch.set()
        listener.close(3)


def test_batch_can_recognize_the_next_phrase_while_the_previous_batch_is_still_in_flight():
    first_started, release_first = threading.Event(), threading.Event()

    class SlowFirstBatch:
        def transcribe(self, audio, language, prompt, keywords):
            if not prompt:
                first_started.set()
                assert release_first.wait(5)
                return ScriptedRecognizer(them=["Unneeded batch result"]).transcribe(audio)
            assert prompt == "Ready from live"
            return ScriptedRecognizer(them=["Next from batch"]).transcribe(audio)

    listener, clock, made, _, _, utterances = live_listener(SlowFirstBatch())
    try:
        play(listener, clock, "them", tone(1.0))
        play(listener, clock, "them", silence(1.0))
        assert first_started.wait(2)
        [live] = made
        live.on_final(live.calls[0][1], "Ready from live")
        audio = np.concatenate([tone(0.35), silence(0.8)])
        play(listener, clock, "them", audio, block=1.5)
        assert listener.wait_idle(1)
        assert [u.text for u in utterances] == ["Ready from live", "Next from batch"]
    finally:
        release_first.set()
        listener.close(3)


def test_a_forced_cut_uses_batch_when_audio_from_both_phrases_already_went_to_live():
    started, release_batch = threading.Event(), threading.Event()
    batch = ScriptedRecognizer(them=["First batch line", "Second batch line"])

    class SlowBatch:
        def transcribe(self, *args):
            started.set()
            assert release_batch.wait(5)
            return batch.transcribe(*args)

    listener, clock, made, _, _, utterances = live_listener(SlowBatch())
    listener.segmenter_factory = lambda: Segmenter(detector=energy, max_chunk=1.0)
    try:
        play(listener, clock, "them", tone(0.64))
        play(listener, clock, "them", silence(0.13))
        play(listener, clock, "them", tone(0.45))
        play(listener, clock, "them", silence(1.0))
        [live] = made
        first, second = [call[1] for call in live.calls if call[0] == "begin"]
        assert started.wait(2)
        live.on_final(first, "Also contains the start of the second phrase")
        live.on_final(second, "Missing the start of the second phrase")
        release_batch.set()
        assert listener.wait_idle(2)
        assert [u.text for u in utterances] == ["First batch line", "Second batch line"]
    finally:
        release_batch.set()
        listener.close(3)


def test_full_answers_a_confirmed_live_question_before_batch_finishes(tmp_path):
    socket = FakeSocket()
    batch_started, release_batch = threading.Event(), threading.Event()

    class Speech(ScriptedRecognizer):
        def live_captions(self, on_text, on_error, languages, keywords, *, on_final):
            return LiveCaptions("fake", on_text, on_error, languages, keywords, connect=lambda *_: socket,
                                on_final=on_final)

        def transcribe(self, *args):
            batch_started.set()
            assert release_batch.wait(6)
            return super().transcribe(*args)

    bus, clock = EventBus(), FakeClock()
    events, engine = MeetingRecorder(bus), FakeEngine()
    meeting = Meeting(settings(tmp_path), bus, engine, Speech(them=["A later batch transcript"]), NullSource(),
                      session_info(tmp_path / "work"), "Standup", "review", "en", clock=clock,
                      segmenter_factory=lambda: Segmenter(detector=energy))
    question = "Artem, why did you change the retry policy?"
    try:
        meeting.start()
        play(meeting.listener, clock, "them", tone(1.5))
        play(meeting.listener, clock, "them", silence(1.0))
        assert batch_started.wait(2)
        assert wait_for(lambda: "input_audio_buffer.commit" in socket.kinds())
        socket.push({"type": DELTA, "item_id": "question", "delta": question})
        assert wait_for(lambda: events.of("preview"))
        assert events.of("utterance") == [] and engine.forks == []
        socket.push({"type": COMMITTED, "item_id": "question", "previous_item_id": None})
        socket.push({"type": COMPLETED, "item_id": "question", "transcript": question})
        assert wait_for(lambda: events.of("utterance"))
        clock.advance(meeting.settings.question_pause_s)
        assert wait_for(lambda: events.of("hint"))
        assert [line["text"] for line in events.of("utterance")] == [question]
        assert question in engine.forks[0].sent[0]
    finally:
        release_batch.set()
        meeting.finish()
    assert len(events.of("utterance")) == len(events.of("hint")) == 1


def test_without_a_preview_callback_nothing_is_streamed():
    made = []
    listener = Listener(ScriptedRecognizer(them=["text"]), lambda u: None, lambda *a: None, lambda m: None,
                        lambda: Segmenter(detector=energy), FakeClock(0.0),
                        live_factory=lambda *args: made.append(args))
    clock = listener.clock
    play(listener, clock, "them", tone(1.5))
    play(listener, clock, "them", silence(1.0))
    assert made == []
    listener.close(3)


def test_when_the_server_ends_the_session_the_next_phrase_opens_a_new_one_without_old_audio():
    first, second = FakeSocket(), FakeSocket()
    sockets = [first, second]
    recorder = Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: sockets.pop(0))
    live.begin("0:1")
    assert wait_for(lambda: first.kinds() == ["session.update"])
    first.close()
    assert wait_for(lambda: live.socket is None and live.current is None)
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    live.begin("0:2")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    assert wait_for(lambda: second.kinds() == ["session.update", "input_audio_buffer.append"])
    assert recorder.errors == []
    live.close()


def test_connect_opens_the_session_before_the_first_phrase():
    socket = FakeSocket()
    live, recorder, connects = captions(socket)
    live.open_soon()
    assert wait_for(lambda: socket.kinds() == ["session.update"]) and len(connects) == 1
    live.begin("0:1")
    live.append(np.full(160, 0.1, dtype=np.float32), SAMPLE_RATE)
    assert wait_for(lambda: socket.kinds() == ["session.update", "input_audio_buffer.append"]) and len(connects) == 1
    live.close()


def test_warm_up_opens_the_other_side_and_pieces_after_the_final_line_still_show():
    listener, clock, made, previews, ends, utterances = live_listener(ScriptedRecognizer(them=["We ship on Friday"]))
    listener.warm_up()
    assert [live.calls for live in made] == [[("open_soon",)]]
    play(listener, clock, "them", silence(0.5))
    play(listener, clock, "them", tone(1.5))
    play(listener, clock, "them", silence(1.0))
    assert listener.wait_idle(3) and len(utterances) == 1
    them = made[0]
    phrase = next(call[1] for call in them.calls if call[0] == "begin")
    them.on_text(phrase, "We ship on")
    assert previews[-1][:3] == ("them", phrase, "We ship on") and previews[-1][3] == utterances[0].start
    listener.close(3)


def test_queued_errors_of_one_connection_count_as_one_failure_and_late_events_of_an_old_one_are_ignored():
    first, second = FakeSocket(), FakeSocket()
    sockets = [first, second]
    clock, recorder = FakeClock(0.0), Recorder()
    live = LiveCaptions("sk-test", recorder.text, recorder.error, connect=lambda url, key: sockets.pop(0), clock=clock)
    live.begin("0:1")
    assert wait_for(lambda: live.socket is first)
    for number in range(len(live_module.RETRY_DELAYS_S) + 1):
        live.handle({"type": "error", "error": {"code": "rate_limited", "message": f"slow down {number}"}}, first)
    assert live.failures == 1 and not live.failed and recorder.errors == []
    clock.advance(live_module.RETRY_DELAYS_S[0])
    live.begin("0:2")
    live.append(piece(), SAMPLE_RATE)
    assert wait_for(lambda: second.kinds() == ["session.update", "input_audio_buffer.append"])
    live.handle({"type": DELTA, "item_id": "old_item", "delta": "old text"}, first)
    live.handle({"type": "error", "error": {"code": "server_error", "message": "old"}}, first)
    assert live.socket is second and live.failures == 1 and recorder.texts == []
    second.push({"type": DELTA, "item_id": "item_9", "delta": "new"})
    assert wait_for(lambda: recorder.texts == [("0:2", "new")]) and live.failures == 0
    live.close()


def test_my_own_speech_gets_no_live_text_so_the_microphone_never_shows_the_other_side_twice():
    listener, clock, made, previews, ends, utterances = live_listener(
        ScriptedRecognizer(me=["We ship on Friday"], them=["We ship on Friday"]))
    for speaker, level in (("me", ME_LEVEL), ("them", THEM_LEVEL)):
        play(listener, clock, speaker, silence(0.5))
        play(listener, clock, speaker, tone(2.0, level))
        play(listener, clock, speaker, silence(1.0))
    assert listener.wait_idle(3) and sorted(u.speaker for u in utterances) == ["me", "them"]
    assert len(made) == 1 and any(call[0] == "begin" for call in made[0].calls)
    assert all(preview[0] == "them" for preview in previews)
    listener.close(3)
