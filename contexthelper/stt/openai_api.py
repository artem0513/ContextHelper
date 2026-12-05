import json
import time
import urllib.error
import urllib.request
import uuid

from contexthelper.secrets import get_secret
from contexthelper.stt.base import Transcript

URL = "https://api.openai.com/v1/audio/transcriptions"
MODEL = "gpt-transcribe"
KEY_NAME = "OPENAI_API_KEY"
MODELS_URL = "https://api.openai.com/v1/models"
KEY_CHECK_TIMEOUT_S = 10
KEY_OK, KEY_REJECTED, KEY_OFFLINE = "ok", "rejected", "offline"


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

    def __init__(self, api_key: str | None = None, timeout: float = 120):
        self.api_key = api_key or get_secret(KEY_NAME)
        if not self.api_key:
            raise RuntimeError(f"{KEY_NAME} is not set (environment or ~/.contexthelper/secrets.env)")
        self.timeout = timeout

    def post(self, fields: list[tuple[str, str]], wav: bytes) -> dict:
        body, content_type = multipart(fields, wav)
        request = urllib.request.Request(URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.api_key}", "Content-Type": content_type})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = "check " + KEY_NAME if error.code == 401 else error.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(f"{MODEL}: HTTP {error.code}: {detail}") from None

    def transcribe(self, wav_bytes: bytes, language: str | None = None, prompt: str | None = None,
                   keywords: list[str] | None = None) -> Transcript:
        start = time.perf_counter()
        data = self.post(form_fields(language, prompt, keywords), wav_bytes)
        seconds = time.perf_counter() - start
        languages = [item.get("code", "") for item in data.get("languages") or []]
        usage = data.get("usage") or {}
        billed = usage.get("seconds") if usage.get("type") == "duration" else None
        return Transcript(data.get("text", "").strip(), seconds, MODEL, languages, billed)
