import argparse
import datetime
import sys
import threading
import time
import wave
from pathlib import Path

import soundcard as sc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contexthelper.audio import SAMPLE_RATE, to_pcm16

DEFAULT_ROOT = Path.home() / ".contexthelper" / "recordings"
BLOCK = SAMPLE_RATE // 10


def record(device, path: Path, stop: threading.Event, errors: list[str]) -> None:
    try:
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SAMPLE_RATE)
            with device.recorder(samplerate=SAMPLE_RATE, channels=device.channels) as recorder:
                while not stop.is_set():
                    out.writeframes(to_pcm16(recorder.record(numframes=BLOCK).mean(axis=1)))
    except Exception as error:
        errors.append(f"{path.name}: {error}")
        stop.set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="record_call", description="Record the microphone to me.wav and the "
                                     "system sound to them.wav (16 kHz mono) until Ctrl+C or --seconds.")
    parser.add_argument("--seconds", type=float, help="stop after N seconds")
    parser.add_argument("--out", type=Path, help=f"output folder (default: {DEFAULT_ROOT}\\<timestamp>)")
    parser.add_argument("--mic", help="part of the microphone name (default: system default)")
    parser.add_argument("--speaker", help="part of the speaker name to capture (default: system default)")
    parser.add_argument("--list", action="store_true", help="list devices and exit")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if args.list:
        print("Microphones:", *[f"  {m.name}" for m in sc.all_microphones()], sep="\n")
        print("Speakers:", *[f"  {s.name}" for s in sc.all_speakers()], sep="\n")
        return 0
    mic = sc.get_microphone(args.mic) if args.mic else sc.default_microphone()
    speaker = sc.get_speaker(args.speaker) if args.speaker else sc.default_speaker()
    loopback = sc.get_microphone(speaker.id, include_loopback=True)
    folder = args.out or DEFAULT_ROOT / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)

    stop, errors = threading.Event(), []
    threads = [threading.Thread(target=record, args=(device, folder / name, stop, errors))
               for device, name in ((mic, "me.wav"), (loopback, "them.wav"))]
    for thread in threads:
        thread.start()
    print(f"Recording me: {mic.name} | them: {speaker.name}\n-> {folder}\nCtrl+C to stop.", flush=True)
    started = time.monotonic()
    try:
        while not stop.is_set() and (args.seconds is None or time.monotonic() - started < args.seconds):
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    stop.set()
    for thread in threads:
        thread.join()
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Stopped after {time.monotonic() - started:.1f} s: {folder}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
