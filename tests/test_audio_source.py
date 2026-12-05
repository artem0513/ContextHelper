import sys
import threading
import time
import types

import numpy as np

from contexthelper.audio import SAMPLE_RATE, write_wav
from contexthelper.audio_source import BLOCK, FileAudioSource, SystemAudioSource
from fakes import silence, tone


class Collector:
    def __init__(self):
        self.audio = {}
        self.errors = []
        self.lock = threading.Lock()

    def __call__(self, channel, block):
        with self.lock:
            self.audio.setdefault(channel, []).append(block)

    def joined(self, channel):
        return np.concatenate(self.audio.get(channel, [np.zeros(0, dtype=np.float32)]))


def test_file_source_plays_both_channels_in_order_with_a_silent_tail(tmp_path):
    them = np.concatenate([tone(0.7), silence(0.3)])
    me_path = tmp_path / "me.wav"
    write_wav(me_path, tone(0.5, 0.2))
    source = FileAudioSource(me=me_path, them=them, speed=0, tail_s=0.5)
    collect = Collector()
    source.start("m1", collect)
    assert source.wait(5)
    assert set(collect.audio) == {"me", "them"}
    assert np.array_equal(collect.joined("them"), np.concatenate([them, silence(0.5)]))
    assert len(collect.joined("me")) == int(1.0 * SAMPLE_RATE)
    assert all(b.dtype == np.float32 and len(b) <= SAMPLE_RATE // 10 for b in collect.audio["them"])


def test_file_source_paces_by_speed_and_stops_early():
    source = FileAudioSource(them=tone(1.0), speed=10, tail_s=0)
    collect = Collector()
    started = time.monotonic()
    source.start("m1", collect)
    assert source.wait(5)
    assert time.monotonic() - started >= 0.08
    slow = FileAudioSource(them=tone(10.0), speed=1, tail_s=0)
    collect = Collector()
    slow.start("m2", collect)
    time.sleep(0.25)
    slow.stop()
    assert slow.wait(1)
    assert 0 < len(collect.joined("them")) <= SAMPLE_RATE


def test_file_source_with_one_channel_and_no_channels():
    source = FileAudioSource(me=tone(0.2), speed=0, tail_s=0)
    collect = Collector()
    source.start("m1", collect)
    assert source.wait(5) and set(collect.audio) == {"me"}
    empty = FileAudioSource()
    empty.start("m2", collect)
    assert empty.wait(0.1)


class FakeRecorder:
    def __init__(self, device):
        self.device = device

    def __enter__(self):
        if self.device.fail:
            raise RuntimeError("device busy")
        return self

    def __exit__(self, *args):
        return False

    def record(self, numframes):
        time.sleep(0.005)
        return np.full((numframes, self.device.channels), self.device.level, dtype=np.float64)


class FakeDevice:
    def __init__(self, name, level, channels=2, fail=False):
        self.name, self.id, self.level, self.channels, self.fail = name, name, level, channels, fail
        self.opened = []

    def recorder(self, samplerate, channels):
        self.opened.append((samplerate, channels))
        return FakeRecorder(self)


def fake_soundcard(fail_loopback=False):
    mic, speaker = FakeDevice("mic", 0.1, 1), FakeDevice("speakers", 0.3)
    loopback = FakeDevice("loopback", 0.3, 2, fail_loopback)
    module = types.SimpleNamespace(
        default_microphone=lambda: mic, default_speaker=lambda: speaker,
        get_speaker=lambda name: speaker, get_microphone=lambda name, include_loopback=False:
        loopback if include_loopback else mic)
    return module, mic, loopback


def test_system_source_reads_mic_and_loopback_as_mono_blocks(monkeypatch):
    module, mic, loopback = fake_soundcard()
    monkeypatch.setitem(sys.modules, "soundcard", module)
    source = SystemAudioSource()
    collect = Collector()
    source.start("m1", collect, collect.errors.append)
    time.sleep(0.1)
    source.stop()
    assert set(collect.audio) == {"me", "them"}
    assert mic.opened == [(SAMPLE_RATE, 1)] and loopback.opened == [(SAMPLE_RATE, 2)]
    block = collect.audio["them"][0]
    assert block.dtype == np.float32 and block.shape == (BLOCK,) and np.allclose(block, 0.3)
    assert np.allclose(collect.audio["me"][0], 0.1)
    count = len(collect.audio["them"])
    time.sleep(0.05)
    assert len(collect.audio["them"]) == count


def test_system_source_reports_device_errors(monkeypatch):
    module, mic, loopback = fake_soundcard(fail_loopback=True)
    monkeypatch.setitem(sys.modules, "soundcard", module)
    source = SystemAudioSource()
    collect = Collector()
    source.start("m1", collect, collect.errors.append)
    time.sleep(0.05)
    source.stop()
    assert collect.errors == ["audio (them): device busy"]
    assert "me" in collect.audio
