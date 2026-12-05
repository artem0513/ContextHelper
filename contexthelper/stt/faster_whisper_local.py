import io
import time

from contexthelper.stt.base import Transcript


class FasterWhisperRecognizer:
    def __init__(self, model_size: str = "small"):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(model_size, device="cpu", compute_type="int8")
        self.name = f"faster-whisper {model_size}"

    def transcribe(self, wav_bytes: bytes, language: str | None = None, prompt: str | None = None,
                   keywords: list[str] | None = None) -> Transcript:
        start = time.perf_counter()
        segments, info = self.model.transcribe(io.BytesIO(wav_bytes), language=language, initial_prompt=prompt)
        text = " ".join(s.text.strip() for s in segments)
        return Transcript(text, time.perf_counter() - start, self.name, [info.language])
