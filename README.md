# ContextHelper

A desktop prompter for live calls (Windows 11, Python). It listens to a meeting and shows a ready line
to say. The line comes from a **read-only fork of your own Claude Code working session**, so it can
check its answer against the code.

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

## Setup
Python 3.13 (onnxruntime has no wheels for newer Python yet):
```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install --no-deps silero-vad==6.3
.venv\Scripts\python -m pytest
```
`silero-vad` is installed without dependencies: only its ONNX model is used, through onnxruntime, without torch.

## Run
```
.venv\Scripts\python -m contexthelper
```
Options: `--settings <file>` (default `%USERPROFILE%\.contexthelper\settings.json`), `--engine claude`.

1. **Setup** tab: pick the working session to fork (only one in v1). Sessions are grouped by project
   folder, the project with the latest session first; projects with a session from the last 7 days are
   open. The search box filters by title, folder or id; a double-click picks a session and moves to the
   meeting name. The line above the buttons shows which session will be forked. Then name the meeting
   and choose the mode (Normal, or Review when you defend your code; it uses the stronger model) and the
   audio (system sound + microphone).
   There is no language to choose: recognition detects the language of each phrase, so a call can start
   in Ukrainian or Russian and switch to English when an English speaker joins. The fork answers in the
   language of the question. For calls that are only in English, `"language": "en"` in the settings pins
   recognition to English, so accented English is not heard as Russian (default `"auto"`).
2. **Prepare** forks the session read-only and shows a short brief in the **Brief** tab. It is optional.
   **Start** begins listening.
3. **Meeting** tab: the line to say ("Say: ..."), why, and where it comes from (the decision log or the
   code). Yellow card: your topic came up. Red card, sound, Windows notification and a red bar at the top:
   you are being asked. Click the bar or the card when you have seen the line.
4. **Finish** writes `summary.md` in the meeting folder and copies the summary to the clipboard. Nothing
   is written into your working session.

Hotkeys come from `hotkeys` in the settings: `ask_now` (default `ctrl+alt+q`, "What do I answer?"),
`toggle_active` (default `ctrl+alt+a`); `ask_hard` and `not_for_me` can be added. A hotkey that another
program already uses is shown in the status bar and the button still works.

Without `OPENAI_API_KEY` the window still opens and says so; Prepare works, Start is disabled.

WAV mode for testing: in Audio choose "Two WAV files (test)" and pick a `me` (microphone) and/or `them`
(other side) WAV. They play in real time as if they were the call. The same files can be run without the
window: `.venv\Scripts\python tools\demo_meeting.py --me me.wav --them them.wav` (see `--help`).

## Keys
Keys go in environment variables, or in `%USERPROFILE%\.contexthelper\secrets.env` as `NAME=value` lines
(the environment wins). Nothing is stored in the repo.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | speech recognition (`gpt-transcribe`) |

Claude runs only through the Claude Code CLI on the personal subscription; there is no Anthropic API key.
