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
