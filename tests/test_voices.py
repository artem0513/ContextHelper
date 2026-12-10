import numpy as np
import pytest

from contexthelper.audio import SAMPLE_RATE
from contexthelper.voices import (BANKS, BLEED_WITHOUT_OWNER, GROUP_PHRASES, MEL_BINS, MODEL_FILE, SAME_VOICE,
                                  VoiceBook, VoiceModel, fbank)


def unit(*values) -> np.ndarray:
    vector = np.zeros(8)
    vector[:len(values)] = values
    return vector / np.linalg.norm(vector)


A, A2, B, C = unit(1, 0.1), unit(1, 0.25), unit(0, 1), unit(0, 0, 1)


def test_the_filterbank_has_kaldi_frames_and_the_phrase_mean_removed():
    noise = np.random.default_rng(1).normal(0, 0.1, SAMPLE_RATE).astype(np.float32)
    features = fbank(noise)
    assert features.shape == ((SAMPLE_RATE + 80) // 160, MEL_BINS) and features.dtype == np.float32
    assert np.isfinite(features).all() and np.abs(features.mean(axis=0)).max() < 1e-4
    assert fbank(np.zeros(100, dtype=np.float32)).shape == (1, MEL_BINS)
    assert fbank(np.zeros(0, dtype=np.float32)).shape == (0, MEL_BINS)
    assert BANKS.shape == (MEL_BINS, 256) and (BANKS.sum(axis=1) > 0).all()
    peaks = BANKS.argmax(axis=1)
    assert (np.diff(peaks) >= 0).all() and peaks[0] > 0 and peaks[-1] < 256


def test_the_model_gives_a_unit_voice_vector_and_nothing_for_a_very_short_phrase():
    model = VoiceModel(MODEL_FILE)
    rng = np.random.default_rng(2)
    audio = (0.1 * np.sin(2 * np.pi * 180 * np.arange(2 * SAMPLE_RATE) / SAMPLE_RATE)
             + rng.normal(0, 0.02, 2 * SAMPLE_RATE)).astype(np.float32)
    vector = model.vector(audio)
    assert vector.shape == (512,) and abs(np.linalg.norm(vector) - 1) < 1e-6
    assert np.allclose(model.vector(audio), vector)
    assert model.vector(audio[:int(0.5 * SAMPLE_RATE)]) is None


def test_similar_phrases_share_a_voice_and_short_unknown_ones_get_no_label():
    book = VoiceBook()
    assert float(A @ A2) >= SAME_VOICE > float(A @ B)
    assert book.assign(A, 3.0) == "v1"
    assert book.assign(A2, 2.0) == "v1"
    assert book.assign(B, 1.0) == ""
    assert book.assign(B, 2.0) == "v2"
    assert book.assign(B, 0.9) == "v2"
    assert book.assign(None, 5.0) == ""
    assert book.labels() == {"v1": "Voice 1", "v2": "Voice 2"}


def test_a_microphone_phrase_in_another_voice_is_bleed_once_the_owner_is_known():
    book = VoiceBook()
    book.assign(A, 3.0)
    assert float(A2 @ A) >= BLEED_WITHOUT_OWNER and book.is_bleed(A2)
    assert not book.is_bleed(C) and not book.is_bleed(None)
    book.learn_owner(C, 1.0)
    book.learn_owner(C, 3.0)
    book.learn_owner(C, 3.0)
    assert book.is_bleed(A2) and not book.is_bleed(C)
    assert not VoiceBook().is_bleed(A)


def test_renaming_names_a_voice_and_the_same_name_joins_two_labels():
    book = VoiceBook()
    book.assign(A, 3.0)
    book.assign(B, 3.0)
    book.rename("v1", "  Santiago   Lopez ")
    assert book.label("v1") == "Santiago Lopez" and book.label("v2") == "Voice 2"
    book.rename("v2", "Santiago Lopez")
    assert book.label("v2") == "Santiago Lopez" and [voice.key for voice in book.voices] == ["v1"]
    assert book.labels() == {"v1": "Santiago Lopez", "v2": "Santiago Lopez"}
    assert book.assign(B, 2.0) == "v1"
    book.rename("v2", "")
    assert book.label("v1") == "Voice 1"
    assert book.label("") == ""


@pytest.mark.parametrize("missing", [True])
def test_without_the_model_file_the_model_does_not_load(tmp_path, missing):
    with pytest.raises(Exception):
        VoiceModel(tmp_path / "absent.onnx")


def test_the_same_sound_from_the_speakers_is_bleed_even_before_the_owner_is_known():
    book = VoiceBook()
    book.assign(A, 3.0, at=100.0)
    near = unit(1, 0.12)
    assert float(near @ A) >= 0.8
    assert book.is_bleed(near, at=101.0)
    book_far = VoiceBook()
    book_far.assign(A, 3.0, at=100.0)
    far = unit(1, 0.12, 1.5)
    assert float(far @ A) < BLEED_WITHOUT_OWNER and not book_far.is_bleed(far, at=101.0)
    assert book.is_bleed(near, at=130.0) == (float(near @ book.voices[0].center) >= BLEED_WITHOUT_OWNER)


def test_a_voice_counts_as_a_person_once_it_has_spoken_a_few_long_phrases():
    book = VoiceBook()
    assert book.people() == 0
    for _ in range(GROUP_PHRASES):
        book.assign(A, 3.0)
    book.assign(B, 2.0)
    assert book.people() == 1
    book.assign(B, 2.0)
    book.assign(B, 0.9)
    assert book.people() == 1
    book.assign(B, 2.0)
    assert book.people() == 2
    book.rename("v2", "Maria")
    book.rename("v1", "Maria")
    assert book.people() == 1


def test_a_new_voice_after_two_were_joined_gets_a_label_of_its_own():
    book = VoiceBook()
    third = unit(0, 0, 1, 0)
    fourth = unit(0, 0, 0, 1)
    assert [book.assign(vector, 2.0) for vector in (A, B, third)] == ["v1", "v2", "v3"]
    book.rename("v2", "Maria")
    book.rename("v1", "Maria")
    assert book.assign(fourth, 2.0) == "v4"
    book.rename("v4", "Ivan")
    assert book.label("v3") == "Voice 3" and book.label("v4") == "Ivan" and book.label("v2") == "Maria"
