import threading
from datetime import datetime

from contexthelper.transcript import Transcript, Utterance

STARTED = datetime(2026, 12, 5, 12, 0, 0)


def test_each_utterance_is_written_immediately(tmp_path):
    path = tmp_path / "meeting" / "transcript.md"
    transcript = Transcript(path, STARTED, "Sprint review")
    assert path.read_text(encoding="utf-8") == "# Sprint review\n\n"
    assert transcript.append(Utterance("them", "Artem, why two retries?", 185.2, 188.0)) == 0
    assert path.read_text(encoding="utf-8").endswith("- [them 12:03:05] Artem, why two retries?\n")
    assert transcript.append(Utterance("me", "Because of the gateway.", 189.0, 190.5)) == 1
    assert path.read_text(encoding="utf-8").splitlines()[-1] == "- [me 12:03:09] Because of the gateway."


def test_since_last_seconds_and_block(tmp_path):
    transcript = Transcript(tmp_path / "t.md", STARTED)
    for second in range(0, 300, 30):
        transcript.append(Utterance("them" if second % 60 else "me", f"at {second}", second, second + 5))
    assert len(transcript) == 10
    assert [u.text for u in transcript.since(8)] == ["at 240", "at 270"]
    assert transcript.text_since(9) == "[them 12:04:30] at 270"
    assert [u.text for u in transcript.last_seconds(65)] == ["at 210", "at 240", "at 270"]
    assert [u.text for u in transcript.last_seconds(65, upto=5)] == ["at 60", "at 90", "at 120"]
    assert transcript.recent_start(65, upto=5) == 2
    assert transcript.block(transcript.since(8)) == "[me 12:04:00] at 240\n[them 12:04:30] at 270"
    assert transcript.last_seconds(10) == [transcript.since(9)[0]]


def test_a_block_is_in_time_order_while_the_file_keeps_the_order_lines_came_in(tmp_path):
    transcript = Transcript(tmp_path / "t.md", STARTED)
    transcript.append(Utterance("them", "Friday at six.", 14.0, 16.0))
    transcript.append(Utterance("me", "When do we freeze?", 10.0, 12.0))
    assert transcript.block(transcript.utterances()) == ("[me 12:00:10] When do we freeze?\n"
                                                         "[them 12:00:14] Friday at six.")
    assert (tmp_path / "t.md").read_text(encoding="utf-8").splitlines() == ["- [them 12:00:14] Friday at six.",
                                                                             "- [me 12:00:10] When do we freeze?"]


def test_empty_transcript(tmp_path):
    transcript = Transcript(tmp_path / "t.md")
    assert transcript.last_seconds(100) == [] and transcript.since(0) == [] and transcript.block([]) == ""
    assert not (tmp_path / "t.md").exists()


def test_concurrent_appends_keep_every_line(tmp_path):
    transcript = Transcript(tmp_path / "t.md", STARTED)

    def add(speaker):
        for n in range(200):
            transcript.append(Utterance(speaker, f"{speaker} {n}", n, n + 1))

    threads = [threading.Thread(target=add, args=(s,)) for s in ("me", "them")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = (tmp_path / "t.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 400 and len(transcript) == 400
    assert [line.split("] ")[1] for line in lines if "] me " in line] == [f"me {n}" for n in range(200)]


def test_plain_text_is_one_line_per_utterance_in_time_order_with_labels(tmp_path):
    path = tmp_path / "t.md"
    transcript = Transcript(path, STARTED, "Call")
    transcript.append(Utterance("them", "Why two  retries?\nAnd why now?", 185.2, 188.0))
    transcript.append(Utterance("me", "Because of the gateway.", 180.0, 184.0))
    transcript.append(Utterance("me (typed)", "check db.py [screenshots/001.png]", 190.0, 190.0))
    transcript.append(Utterance("them", "Same second, later", 190.0, 191.0))
    assert transcript.plain_text() == ("12:03:00 Me: Because of the gateway.\n"
                                       "12:03:05 Them: Why two retries? And why now?\n"
                                       "12:03:10 Me (typed): check db.py [screenshots/001.png]\n"
                                       "12:03:10 Them: Same second, later")
    assert Transcript(tmp_path / "empty.md").plain_text() == ""


def test_a_line_carries_its_voice_label_when_known(tmp_path):
    names = {"v2": "Santiago"}
    transcript = Transcript(tmp_path / "t.md", datetime(2026, 12, 9, 12, 0), "Call", lambda key: names.get(key, key))
    transcript.append(Utterance("them", "hello", 1.0, 2.0, voice="v2"))
    transcript.append(Utterance("them", "hi", 3.0, 4.0))
    assert transcript.block(transcript.utterances()) == "[them Santiago 12:00:01] hello\n[them 12:00:03] hi"
    assert transcript.plain_text() == "12:00:01 Santiago: hello\n12:00:03 Them: hi"
    names["v2"] = "Santi"
    transcript.rewrite()
    assert (tmp_path / "t.md").read_text(encoding="utf-8") == "# Call\n\n- [them Santi 12:00:01] hello\n- [them 12:00:03] hi\n"
