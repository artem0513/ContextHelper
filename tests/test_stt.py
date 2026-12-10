import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import numpy as np
import pytest

from contexthelper import vad
from contexthelper.audio import SAMPLE_RATE, read_wav, write_wav
from contexthelper.stt import compare, openai_api
from contexthelper.stt.base import Transcript

ROOT = Path(__file__).resolve().parent.parent


class FakeRecognizer:
    name = "fake"

    def __init__(self, fail_on=()):
        self.calls = []
        self.fail_on = fail_on

    def transcribe(self, wav_bytes, language=None, prompt=None, keywords=None):
        self.calls.append({"language": language, "prompt": prompt, "keywords": keywords})
        if len(self.calls) in self.fail_on:
            raise RuntimeError("HTTP 500")
        audio = read_wav(io.BytesIO(wav_bytes))
        return Transcript(f"text {len(self.calls)} | {len(audio) / SAMPLE_RATE:.1f}s", 0.25, self.name,
                          [language or "en"], len(audio) / SAMPLE_RATE)


def segment(source, start, end):
    audio = np.zeros(int((end - start) * SAMPLE_RATE), dtype=np.float32)
    return compare.Segment(source, vad.Chunk(start, end, audio))


def test_run_passes_language_keywords_glossary_and_previous_text_tail():
    plain, glossary, keywords = FakeRecognizer(), FakeRecognizer(), FakeRecognizer()
    variants = [compare.Variant("ru", plain, language="ru"),
                compare.Variant("glossary prompt", glossary, glossary_prompt="Artem, PROJ-142."),
                compare.Variant("glossary keywords", keywords, keywords=["PROJ-142"])]
    segments = [segment("them", 0, 2), segment("me", 2.5, 4)]
    rows = list(compare.run(segments, variants, context_chars=12))
    assert rows[0]["ru"].text == "text 1 | 2.0s"
    assert plain.calls == [{"language": "ru", "prompt": None, "keywords": None},
                           {"language": "ru", "prompt": "1 | 2.0s", "keywords": None}]
    assert glossary.calls[0]["prompt"] == "Artem, PROJ-142."
    assert glossary.calls[1]["prompt"] == "Artem, PROJ-142.\n1 | 2.0s"
    assert keywords.calls[1] == {"language": None, "prompt": "1 | 2.0s", "keywords": ["PROJ-142"]}


def test_clock_rounds_without_a_sixtieth_second():
    assert [compare.clock(s) for s in (0, 0.8, 59.96, 61.54, 3600)] == ["00:00.0", "00:00.8", "01:00.0", "01:01.5",
                                                                      "60:00.0"]


def test_tail_keeps_whole_words():
    assert compare.tail("short", 10) == "short"
    assert compare.tail("one two three four", 9) == "four"
    assert compare.tail("abcdefghij", 4) == "ghij"


def test_report_lists_every_chunk_variant_latency_and_cost():
    variants = [compare.Variant("auto", FakeRecognizer()), compare.Variant("language ru", FakeRecognizer((2,)), "ru"),
                compare.Variant("local", FakeRecognizer(), paid=False)]
    segments = [segment("them", 1.0, 31.0), segment("me", 61.5, 91.5)]
    rows = list(compare.run(segments, variants))
    report = compare.format_report("Recognition comparison: call", {"me": 120.0, "them": 120.0}, segments, variants,
                                   rows, 0.006, ["Glossary: none"])
    assert report.startswith("# Recognition comparison: call\n")
    assert "- Input: `me` 02:00.0, `them` 02:00.0 (4.00 min)" in report
    assert "- Chunks: 2, speech sent per variant: 1.00 min" in report
    assert "- Glossary: none" in report
    assert "| auto | 2 | 0 | 0.25 | 0.25 | 1.00 | 1.00 | 0.0060 |" in report
    assert "| language ru | 2 | 1 | 0.25 | 0.25 | 1.00 | 0.50 | 0.0030 |" in report
    assert "| local | 2 | 0 | 0.25 | 0.25 | 1.00 | 1.00 | 0.0000 |" in report
    assert "Estimated cost: 0.0090 USD for 2 paid variant(s) at 0.006 USD per minute (price unverified" in report
    assert "### 1. them 00:01.0-00:31.0 (30.0 s)" in report
    assert "### 2. me 01:01.5-01:31.5 (30.0 s)" in report
    assert "| auto | en | 0.25 | text 1 \\| 30.0s |" in report
    assert "| language ru | | - | ERROR: HTTP 500 |" in report
    assert "| language ru | ru | 0.25 | text 1 \\| 30.0s |" in report
    assert report.index("### 1.") < report.index("### 2.")


def test_glossary_file_skips_comments_and_rejects_angle_brackets(tmp_path):
    path = tmp_path / "glossary.txt"
    path.write_text("# people\nArtem\n\n PROJ-142 \nOrderService.cancelOrder\n", encoding="utf-8")
    terms = compare.read_glossary(path)
    assert terms == ["Artem", "PROJ-142", "OrderService.cancelOrder"]
    assert compare.glossary_prompt(terms) == "Artem, PROJ-142, OrderService.cancelOrder."
    path.write_text("List<Order>\n", encoding="utf-8")
    with pytest.raises(ValueError):
        compare.read_glossary(path)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_openai_request_is_multipart_with_hints_and_parses_response(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent["request"] = request
        return FakeResponse(json.dumps({"text": " Hi Artem. ", "languages": [{"code": "en"}],
                                        "usage": {"type": "duration", "seconds": 5}}).encode())

    monkeypatch.setattr(openai_api.urllib.request, "urlopen", fake_urlopen)
    result = openai_api.OpenAIRecognizer(api_key="test-key").transcribe(b"RIFFdata", "ru", "Привет", ["A", "B"])
    request = sent["request"]
    body = request.data.decode("utf-8")
    assert request.full_url == "https://api.openai.com/v1/audio/transcriptions"
    assert request.get_header("Authorization") == "Bearer test-key"
    assert request.get_header("Content-type").startswith("multipart/form-data; boundary=")
    assert 'name="model"\r\n\r\ngpt-transcribe\r\n' in body
    assert 'name="languages[]"\r\n\r\nru\r\n' in body and 'name="language"' not in body
    assert 'name="prompt"\r\n\r\nПривет\r\n' in body
    assert body.count('name="keywords[]"') == 2
    assert 'filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\nRIFFdata\r\n' in body
    assert (result.text, result.languages, result.billed_seconds, result.model) == ("Hi Artem.", ["en"], 5,
                                                                                   "gpt-transcribe")


def test_openai_unauthorized_error_does_not_echo_the_response(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {},
                                     io.BytesIO(b'{"error": "Incorrect API key provided: secret-test-key"}'))

    monkeypatch.setattr(openai_api.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as error:
        openai_api.OpenAIRecognizer(api_key="secret-test-key").transcribe(b"x")
    assert "401" in str(error.value) and "secret-test-key" not in str(error.value)


def test_openai_recognizer_needs_a_key(monkeypatch):
    monkeypatch.setattr(openai_api, "get_secret", lambda name: None)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        openai_api.OpenAIRecognizer()


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_compare_tool_writes_report_next_to_the_input(tmp_path, monkeypatch, capsys):
    tool = load_tool("compare_recognizers")
    fake = FakeRecognizer()
    monkeypatch.setattr(tool, "OpenAIRecognizer", lambda: fake)
    monkeypatch.setattr(tool, "HAS_FASTER_WHISPER", False)
    monkeypatch.setattr(tool, "split", lambda audio, **options: vad.split(
        audio, detector=lambda f: float(np.abs(f).mean() > 0.01), **options))
    t = np.arange(SAMPLE_RATE * 2) / SAMPLE_RATE
    speech = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    gap = np.zeros(SAMPLE_RATE, dtype=np.float32)
    write_wav(str(tmp_path / "me.wav"), np.concatenate([gap, speech, gap]))
    write_wav(str(tmp_path / "them.wav"), np.concatenate([gap, gap, gap, gap, speech, gap]))
    glossary = tmp_path / "glossary.txt"
    glossary.write_text("Artem\nPROJ-142\n", encoding="utf-8")
    assert tool.main([str(tmp_path), "--glossary", str(glossary), "--language", "uk"]) == 0
    report_path = Path(capsys.readouterr().out.strip())
    assert report_path.parent == tmp_path and report_path.name.startswith("call-recognition-")
    report = report_path.read_text(encoding="utf-8")
    assert "### 1. me 00:00.8-00:03.2" in report and "### 2. them 00:03.8-00:06.2" in report
    for name in ("auto", "language uk", "glossary prompt", "glossary keywords"):
        assert f"| {name} | 2 | 0 |" in report
    assert len(fake.calls) == 8
    assert fake.calls[2] == {"language": None, "prompt": "Artem, PROJ-142.", "keywords": None}
    assert fake.calls[3] == {"language": None, "prompt": None, "keywords": ["Artem", "PROJ-142"]}


def overloaded(request, code=503, headers=None):
    body = json.dumps({"error": {"message": "The server is overloaded or not ready yet.", "code": "server_is_overloaded"}})
    return urllib.error.HTTPError(request.full_url, code, "Service Unavailable", headers or {}, io.BytesIO(body.encode()))


def recognizer_with(monkeypatch, replies):
    calls = []

    def fake_urlopen(request, timeout):
        reply = replies.pop(0)
        calls.append(request)
        if callable(reply):
            raise reply(request)
        return FakeResponse(json.dumps(reply).encode())

    monkeypatch.setattr(openai_api.urllib.request, "urlopen", fake_urlopen)
    recognizer = openai_api.OpenAIRecognizer(api_key="test-key")
    slept = []
    recognizer.sleep = slept.append
    return recognizer, calls, slept


def test_a_temporary_overload_is_retried_and_the_phrase_is_kept(monkeypatch):
    recognizer, calls, slept = recognizer_with(monkeypatch, [overloaded, overloaded, {"text": "Hello"}])
    assert recognizer.transcribe(b"x").text == "Hello"
    assert len(calls) == 3 and slept == [0.5, 1.5]


def test_retry_after_is_followed_up_to_a_cap(monkeypatch):
    replies = [lambda r: overloaded(r, 429, {"Retry-After": "2"}), lambda r: overloaded(r, 429, {"Retry-After": "60"}),
               {"text": "ok"}]
    recognizer, calls, slept = recognizer_with(monkeypatch, replies)
    assert recognizer.transcribe(b"x").text == "ok" and slept == [2.0, 3.0]


def test_a_lasting_overload_gives_one_short_line_without_json(monkeypatch):
    recognizer, calls, slept = recognizer_with(monkeypatch, [overloaded, overloaded, overloaded])
    with pytest.raises(RuntimeError) as error:
        recognizer.transcribe(b"x")
    assert str(error.value) == "gpt-transcribe: HTTP 503: The server is overloaded or not ready yet."
    assert len(calls) == 3


def test_a_bad_request_is_not_retried(monkeypatch):
    recognizer, calls, slept = recognizer_with(monkeypatch, [lambda r: overloaded(r, 400)])
    with pytest.raises(RuntimeError, match="HTTP 400"):
        recognizer.transcribe(b"x")
    assert len(calls) == 1 and slept == []


def test_a_dropped_connection_is_retried_then_reported(monkeypatch):
    lost = lambda r: urllib.error.URLError("connection reset")
    recognizer, calls, slept = recognizer_with(monkeypatch, [lost, lost, lost])
    with pytest.raises(RuntimeError, match="no connection: connection reset"):
        recognizer.transcribe(b"x")
    assert len(calls) == 3 and slept == [0.5, 1.5]


def test_a_stuck_recognition_request_gives_up_after_twenty_seconds():
    assert openai_api.TIMEOUT_S == 20.0
    assert openai_api.OpenAIRecognizer(api_key="test-key").timeout == openai_api.TIMEOUT_S
