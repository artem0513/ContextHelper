# ContextHelper

A desktop prompter for live calls (Windows 11 and macOS 14+, Python). It listens to a meeting and shows a
ready line to say. The line comes from a **read-only fork of your own Claude Code or Codex working session**,
so it can check its answer against the code.

## Status
- Step 1, fact check of the Claude Code CLI: [docs/verified-facts.md](docs/verified-facts.md)
- Step 2, decision log and commit reminder hook: [docs/decision-log.md](docs/decision-log.md)
- Step 3, recognition test: the recording and comparison tools are ready; a real call is still to be
  recorded and compared: [docs/recognition-test.md](docs/recognition-test.md)
- Step 4, MVP for one meeting: read-only fork, live pipeline and the desktop window (`contexthelper/ui/`):
  session picker, brief, one meeting card (hint, alerts, transcript, usage), global hotkeys, summary to the
  clipboard. Checked end to end with synthesized English and Russian/Ukrainian speech (real VAD,
  `gpt-transcribe` and a Haiku fork: hint 4 s after the question, in the language of the question), real
  microphone and loopback capture, and the native window. In use on real calls since 2026-12-09.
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
   the call is not heard and the window says why.
2. The assistant: Claude Code or Codex. Each uses your own subscription (Claude, or ChatGPT for Codex), not an
   API key. The window checks that the CLI is installed and signed in with the subscription, and links to the
   install guide if it is not. Codex is found on the PATH, or inside the Codex app (also the one from the
   Microsoft Store).
3. Your names, as people say them on calls (for example `Alex, Алекс, Саша`). The "you are being asked"
   alert uses them.

The setup window opens again at each start until an assistant is chosen and an OpenAI key is found. To change
the key, the assistant or the names later, press **Settings** at the top of the start screen (or Settings… in
the "⋯" menu during a meeting). A new key works at once; you do not need to restart. Details:
[docs/install.md](docs/install.md#first-start).

The window is a flow of three screens: Start, Live and Summary. It follows the system light or dark theme.
Design: [docs/ui-design.md](docs/ui-design.md).

1. **Start**. Choose what the meeting is about:
   - **My work**: pick the working session to fork (read-only). Sessions are grouped by project folder, the
     project with the latest session first; projects with a session from the last 7 days are open. The search
     box filters by title, folder or id; a double-click picks a session and moves to the meeting name.
     **Show headless sessions** also lists sessions started without a window.
     **Sessions from another computer** (for example a virtual machine) are picked up by themselves. The app
     looks in your Downloads and Desktop folders, and in the folders you add to `import_folders` in the settings,
     when the start screen opens and then every minute while it is shown. It looks in each folder and one level
     down, so a share of that computer's `~/.claude/projects` works, and so does one project folder in it. A
     session there (`<session id>.jsonl`, or a renamed copy of it) that changed in the last 7 days appears under
     "From another computer", and a banner names it. A longer copy of it replaces the old one by itself. When a
     meeting starts on such a session, the app takes the newest copy first. The assistant knows that
     conversation (decisions, diffs and code it showed) but cannot read the code, which stays on the other
     computer. The file holds the whole conversation, so copy or share it only where you are allowed to.
   - **Claude | Codex** (only when both are installed): which assistant forks the session. The list shows that
     assistant's sessions; the choice is the same as the assistant in Settings and is kept for the next start.
     With Codex:
     - The list is the Codex app's own thread list (threads you started in the app or in `codex`).
     - The live fork can keep one local Codex process between questions and show the answer as text arrives.
       On Windows the first streamed fragment in a follow-up took 1.37 s at the median in a short benchmark.
       When the app cannot verify isolation for the persistent process, it uses isolated `codex exec`.
       [Measurements](docs/verified-facts.md#persistent-codex-app-server-2026-12-11).
     - The fork is read-only. MCP servers, plugins, connectors, browser, computer use,
       image generation, subagents and web search are off; it writes nothing and has no network. On Windows
       its commands run as Codex's own sandbox users, so they read the project and folders every user may
       read, not your home folder. The places with keys are blocked (the Claude fork's list: `~/.ssh`,
       `~/.codex`, `~/.claude` and the like), and so are `.env`, key and certificate files in the project and
       in the folder it sits in, so in the projects next to it too. Unlike the Claude fork, a `.env` further
       away in a folder every user may read (for example another project elsewhere on `D:`) is not blocked:
       Codex cannot apply such patterns to a whole drive, and scanning the home folder made each answer
       14–24 s slower.
     - A general meeting, translation and the agenda checks get no tool at all: what people say in the call
       cannot make them read a file.
     - The app checks the policy Codex recorded before it displays text. The persistent process checks each turn.
       A policy violation stops the session and prevents further Codex requests until the app restarts.
     - Codex cannot be shown screenshots here: a screenshot is mentioned in the text, and the answer says it
       was not seen.
     - The meeting's threads are archived when the meeting ends, so they stay out of your Codex thread list.
   - **General**: no working session. The assistant answers from general knowledge and cannot read your code
     (source `general`). There is no brief.

   **Agenda** (optional): what you want to go through, one item per line, questions or topics, for example
   the blockers you want to clear in an interview. The window keeps the agenda of each working session (and one
   for General). **Generate agenda** adds suggestions to what you wrote. For My work the selected session supplies
   context. For General you can enter your topics first.

   There is no name to type: a meeting is "Meeting 1", "Meeting 2" (numbered per day) while it runs, and the
   summary at the end names it by what it was about; its folder gets that name too. Choose the answers (**Full**: answers, comments and next steps; **Fast**: for
   quick questions such as an interview, see below) and the audio (system sound + microphone; on macOS the
   system sound comes from BlackHole, see [docs/install.md](docs/install.md)). The window remembers these
   choices. There is no model to choose: My work always uses the strong model, a general meeting the normal one
   (the line at the bottom names it).
   **Prepare & start** starts listening and prepares a short brief from the fork at the same time, and then
   turns each agenda item into a line you can say plus one to three questions that together cover it;
   **Start without context** starts a general meeting instead: no working session is read, which is also much
   cheaper. The top bar shows the context in use ("Context: <session>" or "No context"). For a general meeting the button
   is **Start**; with an agenda it prepares the questions first.
   There is no language to choose: recognition detects the language of each phrase, so a call can start
   in Ukrainian or Russian and switch to English when an English speaker joins. The fork answers in the
   language of the question. For calls that are only in English, `"language": "en"` in the settings pins
   recognition to English, so accented English is not heard as Russian (default `"auto"`).
2. **Live**. The big line is what to say, with why under it and where it comes from (the decision log, the
   code or general knowledge). While the assistant works, a thin bar runs and the line appears as it is
   written. Amber border: your topic came up. Red border, a sound, a notification and a "You are being asked"
   banner: you are being asked. Click the banner or the card when you have seen the line.
   - The assistant helps drive the call: it answers when you are asked, suggests a short comment when you can add
     something, gives the next point when you pause while explaining, and suggests the next question or step when
     a topic winds down. Every line it suggested is also kept in `hints.md` in the meeting folder.
   - **Group calls**: the assistant knows your names (`my_names` in the settings) and, from the voice labels, how
     many people are on the other side. With two or more it stays quiet unless you are called by name, someone
     replies to what you just said, or you ask it; it does not answer questions the others put to each other,
     comment on their discussion or a talk, or answer a presenter's "Does that make sense?". When it decides a
     line is not for you, nothing changes on screen; if it got that wrong, **What do I answer?** (or its hotkey)
     always gives a line. A pause in the
     others' talk gets a turn only within a minute after you spoke or were named, so nothing waits behind turns
     about other people's talk.
   - **Fast** (the pill in the top bar, also on the start screen): for a quick run of questions, such as an
     interview. Only questions get an answer (a request like "tell me about …" or "explain …" counts as one), it
     goes out half a second after the question instead of a second, and SAY is the direct answer in at most 12
     words. Comments, next points and long-talk turns are off until you switch it off.
   - **What do I answer?** asks now, **What to ask next?** asks for the one question to ask now (an open
     agenda question if one fits), **Strong model** asks the strong model once, **Not for me** clears the
     alert and notes a false alarm. The **Passive / Active** pill in the top bar switches the mode.
   - **Updates** (installed app): the app asks GitHub for the latest release at start, every hour while it runs,
     and when you come back to the start screen if the last check is 10 minutes old or more. On Windows a new
     version found at start installs by itself: the app downloads it, installs it and starts again, without a
     question. It never does this during a meeting: then it waits until you are back on the start screen
     (`auto_update: false` turns this off). A version found later while the app runs, and every version on macOS,
     is offered instead: the start screen shows "New version X is ready to install" with **Update
     now**, and an **Update to X** button at the top that stays when you close the banner. Either one downloads
     the installer, checks its SHA-256 against the release, installs it quietly, closes and starts again
     (settings and the key are kept; on macOS it opens the new disk image to drag the app over the old one). A
     closed banner comes back only for a newer version. **What's new** beside the button opens the release notes
     in their own window (with **Update now**); hovering over the buttons shows only a short hint. `check_updates` turns the check off; `update_url` can
     point to another manifest of the same shape as a GitHub release.
   - **Voices**: each line of the other side gets a voice label ("Voice 1", "Voice 2", ...) from a small voice
     model that runs on your computer (no extra service, no cost). Click a label to name the person; give two labels
     the same name to join them. The names go into the transcript and to the assistant, so it sees who asks whom.
     A voice you name is saved on this computer (`people.json`), and in later calls that person's lines get their
     name by themselves after they have said a couple of longer phrases; if one is wrong, click the label and
     correct it. **History → Saved voices** lists them with **Forget**; `remember_voices: false` in the settings
     turns saving and recognising off.
     When your microphone picks up the call from the speakers, those lines are recognized by their voice and not
     shown as yours.
   - **History** (start screen, top right): every meeting on this computer, newest first, with its summary,
     transcript and suggestions, **Copy** and **Open folder**.
   - **Transcript** is a chat: the others on the left, you on the right. While the other side speaks, their words
     appear right away in a muted bubble ending with "…" (live text); when the phrase ends, the exact line replaces
     it, and only that line goes to the assistant. Your own lines appear when they are final: you know what you
     said, and live text from a microphone that hears the speakers would show their words twice.
   - **Finish meeting** asks first. When nobody has spoken for 1.5 minutes (counted from the first voice), a banner
     counts the last 15 seconds down with **Keep listening**, then the meeting finishes by itself and writes the
     summary (`auto_finish_silence_s` in the settings; 0 turns it off).
   - **Agenda** (when you gave one): what to ask now in large type, with **Covered** and **Skip**, and the other
     items as a checklist (click one to ask it now; covered ones can be reopened). A separate cheap assistant
     session checks the call against the whole agenda: right after the others answer a question you asked, and
     otherwise when they paused after at least 20 new words, at most every 45 seconds. Each item becomes covered
     ✓ (with a short summary of what was said), partly covered ◐ (with the questions still open) or stays not
     discussed. The arrow on a row opens it: what was said so far and the questions still to ask. A covered item
     is not checked again, and the checks never add questions of their own. When the call ends, one last check
     reads the end of the call, and items nobody talked about get a red ✗. The summary screen shows the agenda
     with the open questions under partly covered and not discussed items, and `summary.md` gets an Agenda
     section. The hint can steer you back to an open item. **Generate agenda** adds up to six points from the
     current call and, in My work, the selected working session. Listening and answers continue during generation.
     The mini window shows the line to ask when there is no line to say.
   - **Translate** (English to Russian or Ukrainian; the "RU"/"UA" pill next to it picks the language, and
     `translate_to` in the settings is the default): each English line of the other side and the English SAY line
     get a tinted "RU" or "UA" block under them ("Translating…" while it runs). A separate cheap assistant session
     translates. When the other side talks
     faster than it translates, only the newest 6 lines wait; older ones get no translation. The translation is only shown live: it is not saved, not
     in the copied transcript and not in the summary.
   - The note field at the bottom: type a note or a question and press Enter (Shift+Enter for a new line),
     for example "Andrey asks why I added this line". To show what is on a shared screen, attach a screenshot:
     the camera button hides the window for a moment and takes the other screen (with one screen: the main
     screen); Ctrl+V (Cmd+V on macOS) pastes a copied image, for example after Win+Shift+S; the clip button
     attaches image files, and image files can be dropped on the window. The images show as thumbnails; ×
     removes one. Send gives the note, the screenshots and the speech since the last answer to the assistant
     at once (after the running answer, if there is one) and switches it to active. Screenshots are saved in
     the meeting folder (`screenshots/001.png`, ...) and the note goes into the transcript as a "me (typed)"
     line, so the summary sees it. On macOS the screenshot button needs the Screen Recording permission (see
     [docs/install.md](docs/install.md)).
   - The transcript panel can be collapsed to the last three lines. **Copy** (Ctrl+Shift+C) and **Save…**
     give it as plain text (`hh:mm:ss Them: ...`) in the original language; `transcript.md` is in the meeting
     folder.
   - **Mini** (Ctrl+Shift+M) opens a small window that stays on top of the call and shows only the line. Drag
     it anywhere (the place is remembered); a click opens the main window; × closes it, and so does Esc while the
     mini window has focus.
   - The "⋯" menu: **Brief…**, **Start over…** (after a confirmation it stops listening and the running answer,
     closes the fork, deletes the meeting folder and starts a new meeting with the same choices), **Open
     meeting folder**, **Keep window on top**, **Settings…**.
3. **Finish meeting** opens the **Summary** screen. It writes `summary.md` in the meeting folder and copies
   the summary to the clipboard. Nothing is written into your working session. The summary screen can copy
   the summary or the transcript, save the transcript, open the folder and start a **New meeting**.

The SAY line is kept short and plain in every mode: one or two sentences, about 25 words, main point first, the
way a calm colleague would say it.

Hotkeys come from `hotkeys` in the settings: `ask_now` (default `ctrl+alt+q`, "What do I answer?"),
`toggle_active` (default `ctrl+alt+a`); `ask_hard` and `not_for_me` can be added. They are shown on the
buttons, in the tooltips and at the bottom of the live screen. A hotkey that another program already uses is
reported on the start screen, and the button still works. On Windows they are global. On macOS they work while
the window is focused, and `ctrl` means Command, `alt` Option and `win` Control; the window shows them as macOS
writes them.

Audio devices: `mic_device` and `them_device` in the settings pick an input by part of its name (empty: the
default microphone; for the other side the speaker loopback on Windows and the first "BlackHole" input on
macOS).

With speakers instead of headphones the microphone also hears the other side. Their words then come back as your
lines, said at the same moment as theirs. The echo filter removes such copies and keeps what you say after them,
for example when you repeat their question back (your lines appear about 4 seconds late for this); after three
copies the live screen suggests headphones. `"echo_filter": false` in the settings turns it off; `echo_hold_s`,
`echo_window_s`, `echo_start_offset_s` and `echo_similarity` tune it.

Without `OPENAI_API_KEY` the window still opens and says so. You can still prepare a brief and type questions,
but the call is not heard until you add the key with **Settings**.

WAV mode for testing: in Audio choose "Test with WAV files…" and pick a `me` (microphone) and/or `them`
(other side) WAV. They play in real time as if they were the call. The same files can be run without the
window: `.venv\Scripts\python tools\demo_meeting.py --me me.wav --them them.wav` (see `--help`).

## Keys
Keys go in environment variables, or in `~/.contexthelper/secrets.env` (Windows:
`%USERPROFILE%\.contexthelper\secrets.env`) as `NAME=value` lines (the environment wins). The setup
window writes the OpenAI key there and keeps the other lines. Nothing is stored in the repo.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | speech recognition (`gpt-transcribe`), and live text while people speak (`gpt-live-transcribe`; `"live_text": false` in the settings turns it off) |

Claude runs only through the Claude Code CLI on the personal subscription; there is no Anthropic API key.
Codex runs only through the Codex CLI signed in with ChatGPT: the app removes `OPENAI_API_KEY` (and the other
OpenAI API variables) from what Codex sees, so the speech key is never billed for answers.

## License
MIT, see [LICENSE](LICENSE). The installers also contain third-party components under their own licenses:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
