import json
import time
import urllib.error
import urllib.request
import uuid

from contexthelper.secrets import get_secret
from contexthelper.stt.base import Transcript
from contexthelper.stt.live import LiveCaptions

URL = "https://api.openai.com/v1/audio/transcriptions"
MODEL = "gpt-transcribe"
KEY_NAME = "OPENAI_API_KEY"
MODELS_URL = "https://api.openai.com/v1/models"
KEY_CHECK_TIMEOUT_S = 10
KEY_OK, KEY_REJECTED, KEY_OFFLINE = "ok", "rejected", "offline"
RETRY_STATUSES = (408, 409, 429, 500, 502, 503, 504)
RETRY_DELAYS_S = (0.5, 1.5)
# A phrase is at most 30 s of audio (about 1 MB) and its text usually comes in 1-2 s: a request still open after this
# is stuck, and its line would come too late to help in the call.
TIMEOUT_S = 20.0
MAX_RETRY_AFTER_S = 3.0
ERROR_TEXT_CHARS = 200


def error_message(body: str) -> str:
    try:
        message = json.loads(body).get("error", {}).get("message")
    except (ValueError, AttributeError):
        message = None
    return " ".join(str(message or body).split())[:ERROR_TEXT_CHARS]


def retry_after(error: urllib.error.HTTPError, delay: float) -> float:
    try:
        wanted = float((error.headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        wanted = 0
    return max(delay, min(wanted, MAX_RETRY_AFTER_S))


def check_key(api_key: str, timeout: float = KEY_CHECK_TIMEOUT_S) -> str:
    request = urllib.request.Request(MODELS_URL, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return KEY_OK
    except urllib.error.HTTPError as error:
        error.close()
        return KEY_REJECTED if error.code == 401 else f"HTTP {error.code}"
    except ValueError:
        return KEY_REJECTED
    except OSError:
        return KEY_OFFLINE


def multipart(fields: list[tuple[str, str]], wav: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
             for name, value in fields]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                 'Content-Type: audio/wav\r\n\r\n'.encode("utf-8") + wav + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def form_fields(language: str | None, prompt: str | None, keywords: list[str] | None) -> list[tuple[str, str]]:
    fields = [("model", MODEL)]
    if language:
        fields.append(("languages[]", language))
    if prompt:
        fields.append(("prompt", prompt))
    fields += [("keywords[]", k) for k in keywords or []]
    return fields


class OpenAIRecognizer:
    name = MODEL

    def __init__(self, api_key: str | None = None, timeout: float = TIMEOUT_S):
        self.api_key = api_key or get_secret(KEY_NAME)
        if not self.api_key:
            raise RuntimeError(f"{KEY_NAME} is not set (environment or ~/.contexthelper/secrets.env)")
        self.timeout = timeout
        self.sleep = time.sleep

    def live_captions(self, on_text, on_error, languages: list[str] | None = None,
                      keywords: list[str] | None = None, *, on_final=None) -> LiveCaptions:
        return LiveCaptions(self.api_key, on_text, on_error, languages, keywords, on_final=on_final)

    def post(self, fields: list[tuple[str, str]], wav: bytes) -> dict:
        body, content_type = multipart(fields, wav)
        for delay in RETRY_DELAYS_S + (None,):
            request = urllib.request.Request(URL, data=body, method="POST", headers={
                "Authorization": f"Bearer {self.api_key}", "Content-Type": content_type})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                if error.code == 401:
                    raise RuntimeError(f"{MODEL}: HTTP 401: check {KEY_NAME}") from None
                detail = error_message(error.read().decode("utf-8", "replace"))
                if error.code not in RETRY_STATUSES or delay is None:
                    raise RuntimeError(f"{MODEL}: HTTP {error.code}: {detail}") from None
                delay = retry_after(error, delay)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if delay is None:
                    reason = getattr(error, "reason", error)
                    raise RuntimeError(f"{MODEL}: no connection: {reason}") from None
            self.sleep(delay)
        raise RuntimeError(f"{MODEL}: no answer")

    def transcribe(self, wav_bytes: bytes, language: str | None = None, prompt: str | None = None,
                   keywords: list[str] | None = None) -> Transcript:
        start = time.perf_counter()
        data = self.post(form_fields(language, prompt, keywords), wav_bytes)
        seconds = time.perf_counter() - start
        languages = [item.get("code", "") for item in data.get("languages") or []]
        usage = data.get("usage") or {}
        billed = usage.get("seconds") if usage.get("type") == "duration" else None
        return Transcript(data.get("text", "").strip(), seconds, MODEL, languages, billed)
