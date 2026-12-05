from pathlib import Path

import numpy as np
import pytest

from contexthelper import vad
from contexthelper.audio import SAMPLE_RATE

FRAME = vad.FRAME_SECONDS


def tone(seconds):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def energy(frame):
    return 1.0 if np.sqrt(np.mean(frame ** 2)) > 0.01 else 0.0


def cuts(chunks):
    return [(round(c.start, 2), round(c.end, 2)) for c in chunks]


def test_cuts_on_pauses_longer_than_min_pause_only():
    audio = np.concatenate([silence(1), tone(2), silence(1), tone(1.5), silence(0.3), tone(1), silence(1)])
    chunks = vad.split(audio, detector=energy, min_pause=0.6, pad=0.2)
    assert len(chunks) == 2
    assert chunks[0].start == pytest.approx(0.8, abs=2 * FRAME)
    assert chunks[0].end == pytest.approx(3.2, abs=2 * FRAME)
    assert chunks[1].start == pytest.approx(3.8, abs=2 * FRAME)
    assert chunks[1].end == pytest.approx(7.0, abs=2 * FRAME)
    for c in chunks:
        assert len(c.audio) == round((c.end - c.start) * SAMPLE_RATE)


def test_longer_min_pause_keeps_one_chunk():
    audio = np.concatenate([tone(2), silence(1), tone(2), silence(2)])
    assert len(vad.split(audio, detector=energy, min_pause=1.5)) == 1


def test_continuous_speech_is_cut_at_max_length():
    chunks = vad.split(tone(70), detector=energy, max_chunk=30)
    assert len(chunks) == 3
    assert all(c.end - c.start <= 30 for c in chunks)
    assert [a.end for a in chunks[:-1]] == [b.start for b in chunks[1:]]
    assert chunks[-1].end == pytest.approx(70, abs=2 * FRAME)


def test_max_length_cut_prefers_the_last_short_gap():
    audio = np.concatenate([np.concatenate([tone(7.8), silence(0.2)]) for _ in range(6)])
    chunks = vad.split(audio, detector=energy, min_pause=0.6, max_chunk=30)
    assert len(chunks) == 2
    assert chunks[0].end == pytest.approx(24.0, abs=2 * FRAME)
    assert chunks[1].start == chunks[0].end
    assert chunks[1].end == pytest.approx(48.0, abs=2 * FRAME)


def test_padding_longer_than_the_pause_stays_inside_the_audio():
    audio = np.concatenate([silence(1), tone(1), silence(0.4), tone(1), silence(0.1)])
    chunks = vad.split(audio, detector=energy, min_pause=0.3, pad=0.5)
    assert len(chunks) == 2
    assert chunks[0].end <= chunks[1].start
    assert chunks[1].end <= len(audio) / SAMPLE_RATE
    for c in chunks:
        assert len(c.audio) == round((c.end - c.start) * SAMPLE_RATE)


def test_short_clicks_and_quiet_noise_are_not_chunks():
    rng = np.random.default_rng(1)
    audio = np.concatenate([silence(1), tone(0.1), silence(1), (rng.standard_normal(SAMPLE_RATE * 2) * 0.001)])
    assert vad.split(audio.astype(np.float32), detector=energy) == []


def test_streaming_feed_matches_one_shot_split():
    audio = np.concatenate([silence(0.5), tone(3), silence(1), tone(40), silence(1)])
    segmenter = vad.Segmenter(detector=energy, max_chunk=30)
    streamed = []
    for start in range(0, len(audio), 1000):
        streamed += segmenter.feed(audio[start:start + 1000])
    streamed += segmenter.flush()
    assert cuts(streamed) == cuts(vad.split(audio, detector=energy, max_chunk=30))
    assert len(streamed) == 3


def test_silero_model_runs_and_ignores_silence_and_quiet_noise():
    model = vad.SileroVad()
    assert model(silence(vad.FRAME / SAMPLE_RATE)) < 0.1
    rng = np.random.default_rng(2)
    audio = np.concatenate([silence(2), (rng.standard_normal(SAMPLE_RATE * 2) * 0.002).astype(np.float32)])
    assert vad.split(audio) == []


def test_the_model_ships_inside_the_package_with_its_license():
    models = Path(__file__).resolve().parent.parent / "contexthelper" / "models"
    assert vad.MODEL_PATH == models / "silero_vad.onnx" and vad.MODEL_PATH.is_file()
    assert "Copyright (c) 2020-present Silero Team" in (models / "LICENSE-silero-vad.txt").read_text(encoding="utf-8")
