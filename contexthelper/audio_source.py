import sys
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from contexthelper.audio import SAMPLE_RATE, read_wav

ME, THEM = "me", "them"
BLOCK = SAMPLE_RATE // 10
JOIN_S = 2.0
LOOPBACK = sys.platform != "darwin"
VIRTUAL_INPUT = "BlackHole"
INSTALL_DOC = "docs/install.md"

OnAudio = Callable[[str, np.ndarray], None]
OnError = Callable[[str], None]


class AudioSource(Protocol):
    def start(self, meeting_id: str, on_audio: OnAudio, on_error: OnError | None = None) -> None: ...

    def stop(self) -> None: ...


def find_input(devices, part: str, advice: str):
    for device in devices:
        if part.lower() in device.name.lower():
            return device
    names = ", ".join(device.name for device in devices) or "none"
    raise RuntimeError(f"no input device matches {part!r}; {advice}. Inputs: {names}. See {INSTALL_DOC}.")


class SystemAudioSource:
    def __init__(self, mic: str | None = None, them: str | None = None, loopback: bool = LOOPBACK):
        self.mic = mic
        self.them = them
        self.loopback = loopback
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []

    def devices(self):
        import soundcard

        mic = find_input(soundcard.all_microphones(), self.mic, "check mic_device in the settings") if self.mic \
            else soundcard.default_microphone()
        if self.them:
            them = find_input(soundcard.all_microphones(include_loopback=self.loopback), self.them,
                              "check them_device in the settings")
        elif self.loopback:
            them = soundcard.get_microphone(soundcard.default_speaker().id, include_loopback=True)
        else:
            them = find_input(soundcard.all_microphones(), VIRTUAL_INPUT, "install BlackHole 2ch and send the call "
                              "sound to it, or name another input in them_device in the settings")
        if them.id == mic.id:
            raise RuntimeError(f"the microphone and the other side are the same device ({mic.name}); set mic_device "
                               f"or them_device in the settings. See {INSTALL_DOC}.")
        return mic, them

    def start(self, meeting_id: str, on_audio: OnAudio, on_error: OnError | None = None) -> None:
        self.stop()
        mic, loopback = self.devices()
        self.stop_event = threading.Event()
        self.threads = [threading.Thread(target=self.capture, args=(device, channel, on_audio, on_error),
                                         name=f"audio-{channel}", daemon=True)
                        for channel, device in ((ME, mic), (THEM, loopback))]
        for thread in self.threads:
            thread.start()

    def capture(self, device, channel: str, on_audio: OnAudio, on_error: OnError | None) -> None:
        try:
            with device.recorder(samplerate=SAMPLE_RATE, channels=device.channels) as recorder:
                while not self.stop_event.is_set():
                    on_audio(channel, np.asarray(recorder.record(numframes=BLOCK)).mean(axis=1).astype(np.float32))
        except Exception as error:
            if on_error:
                on_error(f"audio ({channel}): {error}")

    def stop(self) -> None:
        self.stop_event.set()
        for thread in self.threads:
            if thread is not threading.current_thread():
                thread.join(JOIN_S)
        self.threads = []


class FileAudioSource:
    def __init__(self, me: Path | str | np.ndarray | None = None, them: Path | str | np.ndarray | None = None,
                 speed: float = 1.0, block_s: float = 0.1, tail_s: float = 2.0):
        self.tracks = {channel: source for channel, source in ((ME, me), (THEM, them)) if source is not None}
        self.speed = speed
        self.block = max(1, int(block_s * SAMPLE_RATE))
        self.tail = np.zeros(int(tail_s * SAMPLE_RATE), dtype=np.float32)
        self.stop_event = threading.Event()
        self.finished = threading.Event()
        self.threads: list[threading.Thread] = []
        self.lock = threading.Lock()
        self.remaining = 0

    def load(self, source) -> np.ndarray:
        audio = source if isinstance(source, np.ndarray) else read_wav(Path(source))
        return np.concatenate([audio.astype(np.float32), self.tail])

    def start(self, meeting_id: str, on_audio: OnAudio, on_error: OnError | None = None) -> None:
        self.stop()
        tracks = {channel: self.load(source) for channel, source in self.tracks.items()}
        self.stop_event = threading.Event()
        self.finished = threading.Event()
        self.remaining = len(tracks)
        if not tracks:
            self.finished.set()
        started = time.monotonic()
        self.threads = [threading.Thread(target=self.play, args=(channel, audio, started, on_audio, on_error),
                                         name=f"audio-{channel}", daemon=True)
                        for channel, audio in tracks.items()]
        for thread in self.threads:
            thread.start()

    def play(self, channel: str, audio: np.ndarray, started: float, on_audio: OnAudio,
             on_error: OnError | None) -> None:
        try:
            for number, offset in enumerate(range(0, len(audio), self.block), 1):
                if self.speed > 0:
                    delay = started + number * self.block / SAMPLE_RATE / self.speed - time.monotonic()
                    if delay > 0 and self.stop_event.wait(delay):
                        break
                if self.stop_event.is_set():
                    break
                on_audio(channel, audio[offset:offset + self.block])
        except Exception as error:
            if on_error:
                on_error(f"audio ({channel}): {error}")
        finally:
            with self.lock:
                self.remaining -= 1
                if self.remaining <= 0:
                    self.finished.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self.finished.wait(timeout)

    def stop(self) -> None:
        self.stop_event.set()
        for thread in self.threads:
            if thread is not threading.current_thread():
                thread.join(JOIN_S)
        self.threads = []
