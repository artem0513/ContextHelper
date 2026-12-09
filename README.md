# ContextHelper

A desktop prompter for live calls (Windows 11 and macOS 14+, Python). It listens to a meeting and shows a
ready line to say. The line comes from a **read-only fork of your own Claude Code working session**, so it
can check its answer against the code.

## Status
- Step 1, fact check of the Claude Code CLI: [docs/verified-facts.md](docs/verified-facts.md)
- Step 2, decision log and commit reminder hook: [docs/decision-log.md](docs/decision-log.md)
- Step 3, recognition test: the recording and comparison tools are ready; a real call is still to be
  recorded and compared: [docs/recognition-test.md](docs/recognition-test.md)
- Step 4, MVP for one meeting: read-only fork, live pipeline and the desktop window (`contexthelper/ui/`):
  session picker, brief, one meeting card (hint, alerts, transcript, usage), global hotkeys, summary to the
  clipboard. Checked end to end with synthesized English and Russian/Ukrainian speech (real VAD,
  `gpt-transcribe` and a Haiku fork: hint 4 s after the question, in the language of the question), real
  microphone and loopback capture, and the native window. Not yet used on a real call.
  Design: [docs/architecture.md](docs/architecture.md)
- Step 5, macOS and installers: a Windows installer and a macOS dmg built by GitHub Actions on `v*` tags.
  Install, BlackHole setup on macOS and uninstall: [docs/install.md](docs/install.md)

## Install
Installers for Windows and macOS: [docs/install.md](docs/install.md).

## Setup (from source)
Python 3.13 (onnxruntime has no wheels for newer Python yet). Windows:
```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest
```
macOS:
```
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest
```
The Silero VAD model is in the package (`contexthelper/models/silero_vad.onnx`, from `silero-vad` 6.3, MIT,
see `LICENSE-silero-vad.txt`); it runs through onnxruntime, without torch.

Build the installers: `packaging\build_windows.ps1` (needs Inno Setup 6) or `packaging/build_macos.sh`, after
`pip install -r packaging/requirements-build.txt`. The same scripts run in CI (`.github/workflows/ci.yml`).

## Run
```
.venv\Scripts\python -m contexthelper
```
(macOS: `.venv/bin/python -m contexthelper`.) Options: `--settings <file>` (default
`~/.contexthelper/settings.json`), `--engine claude` (default: the assistant chosen in the setup window),
`--self-test` (checks the install and exits; no network, no setup window).

On the first start a setup window opens before the main window. It asks for three things:
1. The OpenAI key. It is used only for speech recognition (`gpt-transcribe`). **Check** asks OpenAI if it
   accepts the key. The key is saved to `~/.contexthelper/secrets.env`. You can go on without a key: then
   Start stays off and the window says why.
2. The assistant: Claude Code (Codex comes later). It uses your own Claude subscription, not an API key. The
   window checks that the `claude` CLI is installed and signed in, and links to the install guide if it is
   not.
3. Your names, as people say them on calls (for example `Alex, Алекс, Саша`). The "you are being asked"
   alert uses them.

The setup window opens again at each start until an assistant is chosen and an OpenAI key is found. To change
the key, the assistant or the names later, press **Settings…** at the top of the Setup tab. A new key works
at once; you do not need to restart. Details: [docs/install.md](docs/install.md#first-start).

1. **Setup** tab: pick the working session to fork (only one in v1). Sessions are grouped by project
   folder, the project with the latest session first; projects with a session from the last 7 days are
   open. The search box filters by title, folder or id; a double-click picks a session and moves to the
   meeting name. The line above the buttons shows which session will be forked. Then name the meeting
   and choose the mode (Review, the default: you defend your code, it uses the stronger model; or Normal, cheaper) and the
   audio (system sound + microphone; on macOS the system sound comes from BlackHole, see
   [docs/install.md](docs/install.md)).
   There is no language to choose: recognition detects the language of each phrase, so a call can start
   in Ukrainian or Russian and switch to English when an English speaker joins. The fork answers in the
   language of the question. For calls that are only in English, `"language": "en"` in the settings pins
   recognition to English, so accented English is not heard as Russian (default `"auto"`).
2. **Prepare** forks the session read-only and shows a short brief in the **Brief** tab. It is optional.
   **Start** begins listening.
3. **Meeting** tab: the line to say ("Say: ..."), why, and where it comes from (the decision log or the
   code). Yellow card: your topic came up. Red card, sound, Windows notification and a red bar at the top:
   you are being asked. Click the bar or the card when you have seen the line.
   Under the line there is a note field. Type a note or a question for the assistant and press Enter or
   **Send**, for example "Andrey asks why I added this line". To show what is on a shared screen, attach a
   screenshot: **Screenshot** hides the window for a moment and takes the other screen (with one screen: the
   main screen); Ctrl+V (Cmd+V on macOS) pastes a copied image, for example after Win+Shift+S; image files
   can be dropped on the card. The images show as thumbnails; × removes one. Send gives the note, the
   screenshots and the speech since the last answer to the assistant at once (after the running answer, if
   there is one) and switches it to active. It reads the screenshot, finds the file and the line in the
   repository and answers in the usual format. Screenshots are saved in the meeting folder
   (`screenshots/001.png`, ...) and the note goes into the transcript as a "me (typed)" line, so the summary
   sees it. On macOS the Screenshot button needs the Screen Recording permission (see
   [docs/install.md](docs/install.md)).
4. **Finish** writes `summary.md` in the meeting folder and copies the summary to the clipboard. Nothing
   is written into your working session.

The SAY line is kept short and plain in every mode: one or two sentences, about 25 words, main point first, the
way a calm colleague would say it.

New in the meeting core (the window controls come with the window redesign; API and events:
[docs/architecture.md](docs/architecture.md#meeting-api-for-the-window)):
- **Meeting without a working session** (general meeting): it listens and answers right away from general
  knowledge. The assistant has no tools and cannot read your code; the source is `general`. There is no brief.
- **Transcript**: it can be copied as plain text at any moment during or after the call
  (`hh:mm:ss Them: ...`, `hh:mm:ss Me: ...`, `hh:mm:ss Me (typed): ...`); `transcript.md` is in the meeting
  folder. Both are always in the original language.
- **Prepare again**: discards the current meeting: listening and the running answer stop, the fork is closed and
  the meeting folder is deleted. A new meeting with a new fork starts.
- **Translation** (English to Russian; `translate_to` in the settings, default `ru`): when it is on, each English
  line of the other side and each English SAY line is translated by a separate cheap assistant session. The
  translation is only shown live; it is not saved, not in the copied transcript and not in the summary.

Hotkeys come from `hotkeys` in the settings: `ask_now` (default `ctrl+alt+q`, "What do I answer?"),
`toggle_active` (default `ctrl+alt+a`); `ask_hard` and `not_for_me` can be added. A hotkey that another
program already uses is shown in the status bar and the button still works. On Windows they are global.
On macOS they work while the window is focused, and `ctrl` means Command, `alt` Option and `win` Control;
the status bar shows them as macOS writes them.

Audio devices: `mic_device` and `them_device` in the settings pick an input by part of its name (empty: the
default microphone; for the other side the speaker loopback on Windows and the first "BlackHole" input on
macOS).

Without `OPENAI_API_KEY` the window still opens and says so; Prepare works, Start is disabled until you add
the key with **Settings…**.

WAV mode for testing: in Audio choose "Two WAV files (test)" and pick a `me` (microphone) and/or `them`
(other side) WAV. They play in real time as if they were the call. The same files can be run without the
window: `.venv\Scripts\python tools\demo_meeting.py --me me.wav --them them.wav` (see `--help`).

## Keys
Keys go in environment variables, or in `~/.contexthelper/secrets.env` (Windows:
`%USERPROFILE%\.contexthelper\secrets.env`) as `NAME=value` lines (the environment wins). The setup
window writes the OpenAI key there and keeps the other lines. Nothing is stored in the repo.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | speech recognition (`gpt-transcribe`) |

Claude runs only through the Claude Code CLI on the personal subscription; there is no Anthropic API key.

## License
MIT, see [LICENSE](LICENSE). The installers also contain third-party components under their own licenses:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
