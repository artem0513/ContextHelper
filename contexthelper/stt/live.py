"""Stream speech to OpenAI gpt-live-transcribe for previews and confirmed final text."""
import base64
import json
import logging
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

URL = "wss://api.openai.com/v1/realtime?intent=transcription"
MODEL = "gpt-live-transcribe"
RATE = 24000  # the Realtime API takes raw 16-bit little-endian mono PCM at 24 kHz
DELAY = "minimal"  # the earliest partial text
OPEN_TIMEOUT_S = 10.0
MAX_BACKLOG = 600  # events waiting to be sent: about a minute of audio in the listener's pieces
MAX_CONFIRMED = 64  # recent acknowledged items, including completed ones for duplicate detection
RETRY_DELAYS_S = (2.0, 5.0, 15.0, 30.0, 60.0)  # waits after failures in a row; after one more the captions stay off
CLOSE_TIMEOUT_S = 2.0
FULL_SCALE = 32767
DELTA = "conversation.item.input_audio_transcription.delta"
COMPLETED = "conversation.item.input_audio_transcription.completed"
FAILED = "conversation.item.input_audio_transcription.failed"
COMMITTED = "input_audio_buffer.committed"
ERROR = "error"
EMPTY_COMMIT = "input_audio_buffer_commit_empty"


def pcm24k(audio: np.ndarray, rate: int) -> bytes:
    if not len(audio):
        return b""
    count = max(1, int(round(len(audio) * RATE / rate)))
    resampled = np.interp(np.linspace(0, len(audio) - 1, count), np.arange(len(audio)), audio)
    return (np.clip(resampled, -1.0, 1.0) * FULL_SCALE).astype("<i2").tobytes()


def session_update(languages: list[str] | None, keywords: list[str] | None) -> dict:
    transcription = {"model": MODEL, "delay": DELAY}
    if languages:
        transcription["languages"] = list(languages)
    if keywords:
        transcription["keywords"] = list(keywords)
    return {"type": "session.update", "session": {"type": "transcription", "audio": {"input": {
        "format": {"type": "audio/pcm", "rate": RATE}, "transcription": transcription, "turn_detection": None}}}}


def default_connect(url: str, api_key: str):
    from websockets.sync.client import connect
    return connect(url, additional_headers={"Authorization": f"Bearer {api_key}"}, open_timeout=OPEN_TIMEOUT_S,
                   close_timeout=CLOSE_TIMEOUT_S, max_size=None)


class LiveCaptions:
    """One Realtime transcription session for one speaker channel.

    begin(key) starts a phrase, append() streams its audio, commit() ends it. on_text(key, text) gets the text of
    the phrase so far after each piece. Items are matched to phrases in the order the phrases began, because
    pieces of text can arrive before the server confirms the commit. on_final(key, text) receives completed text
    only after the server has acknowledged that phrase's commit. Audio goes out on a sender thread, so a slow
    network never holds up the audio thread. After a failure the phrases going on lose their preview, and a new
    session opens with the next phrase after a wait (RETRY_DELAYS_S); text from the server resets the count. After
    more failures in a row than there are waits, the captions stay off and on_error is called once. The batch
    recognizer is not affected either way.
    """

    def __init__(self, api_key: str, on_text: Callable[[str, str], None], on_error: Callable[[str], None],
                 languages: list[str] | None = None, keywords: list[str] | None = None,
                 connect: Callable[[str, str], object] = default_connect, clock: Callable[[], float] = time.monotonic,
                 *, on_final: Callable[[str, str], None] | None = None):
        self.api_key = api_key
        self.on_text = on_text
        self.on_final = on_final
        self.on_error = on_error
        self.languages = languages
        self.keywords = keywords
        self.connect = connect
        self.clock = clock
        self.socket = None
        self.connecting = False
        self.backlog: list[str] = []
        self.outbox: deque[str] = deque()
        self.reader: threading.Thread | None = None
        self.lock = threading.Lock()
        self.ready = threading.Condition(self.lock)
        self.failures = 0
        self.retry_at = 0.0
        self.order: list[str] = []
        self.awaiting: list[str] = []
        self.items: dict[str, str] = {}
        self.texts: dict[str, str] = {}
        self.pending_commits: deque[str] | None = deque()
        self.confirmed: dict[str, str | None] = {}
        self.last_committed: str | None = None
        self.current: str | None = None
        self.sent = False
        self.failed = False
        self.closed = False

    def begin(self, key: str) -> None:
        with self.lock:
            if self.failed or self.closed:
                return
            if self.current is not None:
                self.commit_locked()
            if not self.open_locked():
                return
            self.current, self.sent = key, False
            self.order.append(key)
            self.texts[key] = ""

    def open_soon(self) -> None:
        """Open the connection ahead of the first phrase, in the background."""
        with self.lock:
            if not (self.failed or self.closed):
                self.open_locked()

    def append(self, audio: np.ndarray, rate: int) -> None:
        data = pcm24k(audio, rate)
        with self.lock:
            if self.current is None or self.failed or not data:
                return
            self.send_locked({"type": "input_audio_buffer.append", "audio": base64.b64encode(data).decode("ascii")})
            self.sent = True

    def commit(self) -> None:
        with self.lock:
            self.commit_locked()

    def commit_locked(self) -> None:
        if self.current is None:
            return
        if self.sent and not self.failed:
            self.awaiting.append(self.current)
            if self.on_final is not None and self.pending_commits is not None:
                self.pending_commits.append(self.current)
            self.send_locked({"type": "input_audio_buffer.commit"})
        elif self.current in self.order:
            self.order.remove(self.current)
            self.texts.pop(self.current, None)
        self.current, self.sent = None, False

    def open_locked(self) -> bool:
        """Start opening the connection in the background, so the audio thread never waits for the network; what is
        sent meanwhile waits in the backlog. False while waiting to try again after a failure."""
        if self.socket is None and not self.connecting:
            if self.clock() < self.retry_at:
                return False
            self.connecting = True
            threading.Thread(target=self.open, name="live-captions-open", daemon=True).start()
        return True

    def open(self) -> None:
        try:
            socket = self.connect(URL, self.api_key)
            socket.send(json.dumps(session_update(self.languages, self.keywords)))
        except Exception as error:
            with self.lock:
                self.connecting = False
                self.fail_locked(f"could not connect: {error}")
            return
        log.info("live text: connected")
        with self.lock:
            self.connecting = False
            if self.pending_commits is None:
                self.fail_locked("the connection is too slow")
                threading.Thread(target=self.close_socket, args=(socket,), daemon=True).start()
                return
            if self.failed or self.closed:
                threading.Thread(target=self.close_socket, args=(socket,), daemon=True).start()
                return
            self.socket = socket
            self.outbox, self.backlog = deque(self.backlog), []
            self.reader = threading.Thread(target=self.read, args=(socket,), name="live-captions", daemon=True)
            self.reader.start()
            threading.Thread(target=self.send_all, args=(socket,), name="live-captions-send", daemon=True).start()

    def send_locked(self, event: dict) -> None:
        message = json.dumps(event)
        if self.socket is None:
            if len(self.backlog) < MAX_BACKLOG:
                self.backlog.append(message)
            else:
                self.pending_commits = None  # The buffered audio or commits have a gap.
            return
        if len(self.outbox) >= MAX_BACKLOG:
            self.fail_locked("the connection is too slow")
            return
        self.outbox.append(message)
        self.ready.notify_all()

    def send_all(self, socket) -> None:
        """The sender thread of one connection: sends what waits in the outbox, in order, until the connection is
        replaced, lost or closed."""
        while True:
            with self.lock:
                while socket is self.socket and not self.outbox:
                    self.ready.wait()
                if socket is not self.socket:
                    return
                message = self.outbox.popleft()
            try:
                socket.send(message)
            except Exception as error:
                with self.lock:
                    if socket is self.socket:
                        self.fail_locked(f"connection lost: {error}")
                return

    def drop_locked(self) -> None:
        """Forget the connection and every phrase on it; the next phrase opens a new session."""
        socket, self.socket = self.socket, None
        self.current, self.sent, self.backlog, self.outbox = None, False, [], deque()
        self.order, self.awaiting, self.items, self.texts = [], [], {}, {}
        self.pending_commits, self.confirmed, self.last_committed = deque(), {}, None
        self.ready.notify_all()
        if socket is not None:
            threading.Thread(target=self.close_socket, args=(socket,), daemon=True).start()

    def fail_locked(self, reason: str) -> None:
        if self.failed or self.closed:
            return
        self.drop_locked()
        self.failures += 1
        if self.failures > len(RETRY_DELAYS_S):
            self.failed = True
            log.warning("live text is off: %s", reason)
            self.on_error(f"live text is off: {reason}")
            return
        delay = RETRY_DELAYS_S[self.failures - 1]
        self.retry_at = self.clock() + delay
        log.warning("live text paused: %s; trying again in %g s", reason, delay)

    def read(self, socket) -> None:
        try:
            for message in socket:
                self.handle(json.loads(message), socket)
        except Exception as error:
            with self.lock:
                if socket is self.socket:
                    self.fail_locked(f"connection lost: {error}")
            return
        with self.lock:
            if socket is self.socket and not self.closed:
                # The server ended the session: the phrase going on loses its preview, and the next phrase
                # opens a new session. Nothing from this one is carried over.
                self.drop_locked()

    def handle(self, event: dict, socket=None) -> None:
        """One event of the server; an event of a connection that was already dropped is ignored."""
        kind = event.get("type")
        if kind == ERROR:
            error = event.get("error") or {}
            with self.lock:
                if socket is not self.socket:
                    return
                if error.get("code") == EMPTY_COMMIT:
                    if self.pending_commits:
                        # The rejected buffer may still contain audio. Resume with a fresh buffer next phrase.
                        self.drop_locked()
                else:
                    self.fail_locked(str(error.get("message") or error.get("code") or "error"))
            return
        if kind not in (DELTA, COMPLETED, FAILED, COMMITTED):
            return
        with self.lock:
            if socket is not self.socket:
                return
            if kind in (DELTA, COMPLETED):
                self.failures = 0  # the session works again
            item_id = event.get("item_id", "")
            if kind == COMMITTED:
                self.confirm_commit(event, item_id)
                self.key_for(item_id, committed=True)
                return
            confirmed = item_id in self.confirmed
            key = self.confirmed[item_id] if confirmed else self.key_for(item_id)
            if key is None:
                return
            if kind == DELTA:
                self.texts[key] = self.texts.get(key, "") + event.get("delta", "")
                text = self.texts[key]
            else:
                if confirmed:
                    self.confirmed[item_id] = None  # Ignore duplicate terminal events for this item.
                self.forget(key, item_id)
                if kind == FAILED:
                    return
                text = event.get("transcript", "")
        text = " ".join(text.split())
        if text:
            self.on_text(key, text)
            if confirmed and kind == COMPLETED and self.on_final is not None:
                self.on_final(key, text)

    def confirm_commit(self, event: dict, item_id: str) -> None:
        if self.pending_commits is None or self.on_final is None:
            return
        if item_id and (item_id == self.last_committed or item_id in self.confirmed):
            return
        if not item_id or not self.pending_commits or event.get("previous_item_id") != self.last_committed:
            self.drop_locked()
            return
        self.confirmed[item_id] = self.pending_commits.popleft()
        self.last_committed = item_id
        if len(self.confirmed) > MAX_CONFIRMED:
            del self.confirmed[next(iter(self.confirmed))]

    def key_for(self, item_id: str, committed: bool = False) -> str | None:
        """The phrase of a server item: a commit confirmation belongs to the earliest phrase committed and not yet
        confirmed; a piece of text with a new item belongs to the phrase being streamed now, if that one has no item
        yet, otherwise to the earliest open phrase without one."""
        key = self.items.get(item_id)
        if key is None:
            taken = set(self.items.values())
            if committed:
                key = next((key for key in self.awaiting if key not in taken), None)
            elif self.current is not None and self.current not in taken:
                key = self.current
            else:
                key = next((key for key in self.order if key not in taken), None)
            if key is not None:
                self.items[item_id] = key
        if committed and key in self.awaiting:
            self.awaiting.remove(key)
        return key

    def forget(self, key: str, item_id: str) -> None:
        self.items.pop(item_id, None)
        self.texts.pop(key, None)
        for keys in (self.order, self.awaiting):
            if key in keys:
                keys.remove(key)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.current = None
            self.backlog, self.outbox = [], deque()
            socket, self.socket = self.socket, None
            self.ready.notify_all()
        if socket is not None:
            self.close_socket(socket)

    @staticmethod
    def close_socket(socket) -> None:
        try:
            socket.close()
        except Exception as error:
            log.debug("closing the live captions socket: %s", error)
