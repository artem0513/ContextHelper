import json

import numpy as np
import pytest

from contexthelper.audio import SAMPLE_RATE
from contexthelper.voices import (BANKS, BLEED_WITHOUT_OWNER, GROUP_PHRASES, KNOWN_VOICE, MEL_BINS, MODEL_FILE,
                                  SAME_VOICE, SAVED_MEETINGS, People, VoiceBook, VoiceModel, fbank)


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


def test_saved_people_are_matched_only_when_clearly_closest_and_survive_a_restart(tmp_path):
    path = tmp_path / "people.json"
    people = People(path)
    assert people.match(A) == "" and people.names() == []
    people.remember("Santiago", "m1", A, 4)
    people.remember("Maria", "m1", B, 3)
    again = People(path)
    assert again.names() == ["Maria", "Santiago"]
    assert again.match(A2) == "Santiago" and again.match(B) == "Maria" and again.match(C) == ""
    between = unit(1, 1)
    assert float(between @ A) >= KNOWN_VOICE - 0.2 and again.match(between) == ""
    assert again.forget("Maria") and not again.forget("Maria") and People(path).names() == ["Santiago"]


def test_one_meeting_counts_once_per_person_and_only_the_newest_meetings_are_kept(tmp_path):
    path = tmp_path / "people.json"
    people = People(path)
    people.remember("Santiago", "m1", A, 4)
    people.remember("Santiago", "m1", A2, 6)
    assert list(People(path).people["Santiago"]) == ["m1"] and People(path).people["Santiago"]["m1"]["count"] == 6
    data = json.loads(path.read_text(encoding="utf-8"))
    for number in range(SAVED_MEETINGS + 3):
        data["people"]["Santiago"][f"old{number}"] = {"vector": list(A), "count": 1, "at": f"2026-01-{number + 1:02d}"}
    path.write_text(json.dumps(data), encoding="utf-8")
    people.remember("Santiago", "m2", A, 2)
    assert len(People(path).people["Santiago"]) == SAVED_MEETINGS and "m2" in People(path).people["Santiago"]
    people.drop("Santiago", "m2")
    assert "m2" not in People(path).people["Santiago"]


def test_a_broken_people_file_is_ignored(tmp_path):
    path = tmp_path / "people.json"
    path.write_text("{not json", encoding="utf-8")
    assert People(path).names() == []
    path.write_text('{"people": {"X": {"m": {"vector": "bad", "count": 1}}, "": {}, "Y": 5}}', encoding="utf-8")
    assert People(path).names() == []
    good = {"vector": list(A), "count": 2, "at": "2026-12-01T10:00:00"}
    path.write_text(json.dumps({"people": {"Ann": {"a": {**good, "count": "5"}, "b": {**good, "count": None},
                                                    "c": {**good, "count": True}, "d": {**good, "vector": [1, "x"]},
                                                    "e": {key: value for key, value in good.items() if key != "at"},
                                                    "f": {**good, "vector": []}},
                                           "Bob": {"m": good}}}), encoding="utf-8")
    people = People(path)
    assert people.names() == ["Bob"] and people.match(A) == "Bob"
    people.remember("Bob", "n", A2, 3)
    assert sorted(People(path).people["Bob"]) == ["m", "n"]


def test_a_voice_gets_the_name_of_a_saved_person_after_it_said_enough_unless_the_owner_said_otherwise(tmp_path):
    people = People(tmp_path / "people.json")
    people.remember("Santiago", "earlier", A, 5)
    book = VoiceBook(people=people)
    key = book.assign(A2, 2.0)
    assert book.recognize(key) == "" and book.label(key) == "Voice 1"
    book.assign(A, 2.0)
    assert book.recognize(key) == "Santiago" and book.label(key) == "Santiago"
    assert book.recognize(key) == "" and book.owner_names() == []
    other = book.assign(B, 2.0)
    book.assign(B, 2.0)
    book.rename(other, "Maria")
    assert book.recognize(other) == "" and [name for name, _, _ in book.owner_names()] == ["Maria"]
    book.rename(other, "")
    assert book.recognize(other) == "" and book.label(other) == "Voice 2" and book.owner_names() == []
    assert VoiceBook().recognize(key) == ""


def test_a_saved_voice_from_another_voice_model_is_left_out_of_matching(tmp_path):
    path = tmp_path / "people.json"
    people = People(path)
    people.remember("Old model", "m1", np.ones(4) / 2, 3)
    people.remember("Santiago", "m1", A, 3)
    assert People(path).match(A2) == "Santiago"
    assert People(path).match(np.ones(4) / 2) == "Old model"


def test_two_windows_saving_voices_keep_each_others_people(tmp_path):
    path = tmp_path / "people.json"
    first, second = People(path), People(path)
    first.remember("Santiago", "m1", A, 3)
    second.remember("Maria", "m2", B, 3)
    assert People(path).names() == ["Maria", "Santiago"]
    first.forget("Maria")
    assert People(path).names() == ["Santiago"]


def test_a_voice_the_owner_unnamed_is_not_named_again_from_the_saved_people(tmp_path):
    people = People(tmp_path / "people.json")
    people.remember("Santiago", "earlier", A, 5)
    book = VoiceBook(people=people)
    key = book.assign(A2, 2.0)
    book.assign(A, 2.0)
    assert book.recognize(key) == "Santiago"
    book.rename(key, "")
    assert book.label(key) == "Voice 1"
    book.assign(A, 2.0)
    assert book.recognize(key) == "" and book.label(key) == "Voice 1"


def test_a_second_voice_like_a_saved_person_keeps_its_own_label_and_nothing_is_joined(tmp_path):
    people = People(tmp_path / "people.json")
    people.remember("Santiago", "earlier", A, 5)
    book = VoiceBook(people=people)
    first = book.assign(B, 2.0)
    book.assign(B, 2.0)
    book.rename(first, "Santiago")
    second = book.assign(A, 2.0)
    book.assign(A2, 2.0)
    assert second != first and book.recognize(second) == ""
    assert book.label(second) == "Voice 2" and book.aliases == {}
    assert [(name, count) for name, _, count in book.owner_names()] == [("Santiago", 2)]


def test_a_name_the_owner_gives_while_a_match_runs_is_kept(tmp_path):
    people = People(tmp_path / "people.json")
    people.remember("Santiago", "earlier", A, 5)
    book = VoiceBook(people=people)
    key = book.assign(A2, 2.0)
    book.assign(A, 2.0)
    match = people.match

    def slow_match(vector):
        book.rename(key, "Felipe")
        return match(vector)
    people.match = slow_match
    assert book.recognize(key) == "" and book.label(key) == "Felipe"
