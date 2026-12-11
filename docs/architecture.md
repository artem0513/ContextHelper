# Architecture (v1: one meeting, built for many)

The application calls `AgentEngine` and `AgentSession` from `contexthelper/engine/base.py`. Each engine owns its
models, CLI flags and process lifecycle. For Codex, the first answer after passive listening includes the
bounded earlier transcript in the same prompt and saves a separate summarization request.

## Units
- **Meeting** (`contexthelper/meeting.py`): owns its id, name, colour, audio source, per-channel segmenters,
  transcript, trigger engine, mode (passive/active), agent session, translator, usage and output folder.
  Every event it publishes carries its `meeting_id`.
- **General meeting**: a `Meeting` created with `session=None` (`is_general`). It is not tied to a working
  session: the assistant is `engine.new_session(role)`, with no history and no tools, so it answers from general
  knowledge. `prepare()` runs no brief turn and returns at once; the first turn carries the general rules
  (`prompts.general_rules`). It starts active and never falls back to passive on the timeout; it still sends a
  turn only on the normal pause / question / monologue / hotkey / note rules, never on a timer. The hotkey can
  still switch it to passive. Names and topics still raise alerts. `finish()` writes the summary from the full
  transcript, as for a fork.
- **Echo filter** (`contexthelper/echo.py`): with speakers instead of headphones the microphone also hears the other
  side, so their words come back as "me" lines. The "them" channel can never hold the owner's voice. Timing is the
  main signal: speaker bleed is said at the same time as the original, while a read-back or a reply starts after
  they finished. A "me" line is dropped only when all of these hold: (a) it is said at the same time as a "them"
  line: their speech overlaps (the segment times without the 0.2 s VAD padding at each end), or it starts within
  `echo_start_offset_s` (default 0.5 s) of that line's start; (b) it matches, in order, one such "them" line as a
  whole, or the "them" words said during it (the words of each "them" line spread evenly over its time), with a
  similarity of at least `echo_similarity` (default 0.7); (c) the two have a comparable number of words (the shorter
  at least 60 % of the longer); (d) a line of fewer than 3 words must be the same as one such "them" line. Words are
  compared in lowercase without punctuation, with the Russian and Ukrainian letters that differ between the two
  spellings made the same (привет / привіт). So a read-back ("so the deployment fails on staging?"), a "yes" after
  their "yes", a question built from their words, talk-over with other words, and a line where the owner's own words
  surround an echo are all kept: when in doubt, the line is kept. Each "me" line is held for `echo_hold_s` (default
  4 s) after its end, and longer while the other side's overlapping speech goes on and is still being recognized
  (at most 40 s: one 30 s segment plus recognition). A "them" line drops the held "me" lines it matches; a "me" line
  that matches a "them" line already heard is dropped on arrival. "Them" lines stay available for matching for
  `echo_window_s` (default 8 s) plus those 40 s after they end. Held lines are released by the meeting tick;
  `finish()` commits the held lines once the meeting threads have stopped, and commits any later line at once;
  `discard()` drops them. Typed notes are never filtered. `echo_filter: false` turns it off. Only committed lines
  reach the transcript, the triggers ("I start talking"), the agenda and the window.
- **Agenda** (`contexthelper/agenda.py`): the owner's agenda for the call (questions or topics), given as
  `Meeting(..., agenda=[...])`. Each item is `{id, text, ask, questions, left, status, answer, asked}` with status
  `open` (not discussed yet), `current`, `partial` (partly covered), `answered` (covered), `skipped` or, after the
  call, `missed` (nobody talked about it); the first open item is current. `questions` are the questions that
  together cover the item and `left` the ones still open; without preparation both are the item's own text.
  `prepare()` asks the assistant for the spoken line (ASK, in the language the owner wrote it in, or English when
  `language` is `en`) and 1–3 QUESTIONS, in one more turn right after the brief on the fork, or as the only
  prepare turn of a general meeting (with the general rules). The reply is parsed leniently (CRITERIA is still
  read as QUESTIONS); an item without an ASK keeps its text. When that turn fails, the items stay as written in a
  general and in a work meeting alike: `prepare()` still succeeds and one error is published, "Could not prepare
  your questions: they stay as you wrote them".
  **Generate agenda** on the start screen or during a call launches an independent `AgendaRequest` with a
  read-only copy of the selected working session or a General session with tools disabled. The prompt includes
  existing items and, during a call, recent committed speech. `Agenda.add` appends unique new points with their
  ASK and QUESTIONS. Points generated on the start screen keep that wording when the meeting starts. Only
  manually entered points need the preparation turn. The agenda request has its own progress and error state.
  The current item counts as asked when a committed "me" line (alone or with the previous one) has at least three
  quarters of the content words of its line to ask, ASK or text. **Checks** run on the **evaluator**: its own
  long-lived `new_session("filter")` session (no tools, never the hint session, replaced after 20 checks, after a
  fatal engine error and after an exception while sending) on its own thread, so it never waits for or blocks a hint
  turn. A check is due when the other side has been quiet for `pause_s` and either the current item was asked and
  they spoke after it, or at least `CHECK_WORDS` (20) spoken words came since the last check and the last check
  started at least `CHECK_EVERY_S` (45 s) ago. The check right after their answer runs once: it clears `asked`,
  so later checks keep both limits until the owner asks again. It reads the transcript since the last checked line (two lines
  before it for context; from the asking when the current item was asked; at most 12 000 characters) and all items
  that are not finished, with what was covered so far and the questions still open. The reply has one block per
  item: `STATUS: covered | partial | not_discussed`, `ANSWER:` (at most 20 words, together with what was covered
  before) and `LEFT:` (questions from the item's own list that are still open; the prompt forbids new ones; at most
  3). The code keeps only the item's own questions that LEFT names (`own_questions`, by content words, in the
  item's own wording); when LEFT names none of them, the open questions stay as they were. A STATUS that repeats
  the template's choices is ignored. Blocks numbered 1..n instead of by the items' numbers are matched in order,
  and a single block without a header belongs to a single item; a reply with no block for any item asked about is
  no result, so the same lines are read again by the next check. `covered`, or `partial` with nothing left, closes the
  item (the next one becomes current); `partial` keeps the open questions and the answer; `not_discussed` changes
  nothing; a status never goes back down. Covered items are never sent again, so the checks cannot loop. At most
  one check runs; speech during a check goes into the next one. Skip, Covered ("marked by you") and Reopen count
  as changes: a check that was running when the owner made one is dropped and its lines are read again by the
  next check. When the call ends, after the threads stop, `last_agenda_check()` waits for a running check, applies
  its result, runs one more check on the lines not checked yet, then marks the items nobody talked about `missed`,
  before the summary is written; a failed last check only reports the error. Hint turns get a short agenda status
  (the line to ask now, its other open questions and the open items) so SAY can steer back to an open item when
  the others have finished; it is not forced. The summary turn gets the agenda with statuses, captured answers
  and open questions and writes an `## Agenda` section; the summary screen shows the final statuses; a meeting
  without speech lists the agenda in `summary.md`. `transcript_text()` and `transcript.md` never contain agenda
  text.
- **Translator** (`contexthelper/translation.py`): optional live translation of the other side's lines into
  Russian (`ru`) or Ukrainian (`uk`); `translate_to` in the settings is the default, and the window remembers the
  last choice. It runs
  on its own long-lived `new_session("filter")` session and its own worker, one translation at a time, so it never
  blocks or counts as the meeting's hint turn. The session is replaced after 40 translations to keep its history
  small, and after a fatal engine error. At most 6 lines wait for a translation (`MAX_PENDING_LINES`); when a new
  line comes and the queue is full, the oldest waiting line is dropped and reported as failed. The SAY line goes
  before the waiting lines and is never dropped. Turning translation off closes the session, so no assistant
  process stays idle; turning it on again starts a new one. `close()` (finish, discard) closes the session first
  and then waits for the worker, so a translation in flight ends at once instead of being waited for. Switching the
  target reports the waiting lines as failed and translates new lines into the new language; the line in flight
  finishes in the old one. Every translation event names its language.
- **Shared services**: recognizer (`contexthelper/stt/`), agent engine (`contexthelper/engine/`),
  event bus (`contexthelper/events.py`), window and notifications (`contexthelper/ui/`), settings
  (`contexthelper/config.py`).

## Flow
audio source → per channel ("me" = mic, "them" = system sound: the speaker loopback on Windows, a BlackHole
input on macOS) → VAD segmenter (cut on pauses) →
recognizer (glossary keywords, tail of the previous chunk as prompt) → echo filter → transcript →
trigger engine → at most one agent turn at a time per meeting → hint in the window; agenda → at most one check at a
time on the evaluator.

Live text (`stt/live.py`, setting `live_text`, on by default): while a phrase goes on, the listener streams its
audio to `gpt-live-transcribe` over the Realtime WebSocket (one session, for the other side's channel only
(`LIVE_SPEAKERS`): the owner knows what they said, and the microphone's live text would show the other side's words
a second time whenever it hears the speakers, before the echo filter can drop that line; opened in the background
when listening starts, 24 kHz PCM, no server turn detection: the listener's own segmenter commits each phrase). The text pieces
go out as `preview` events (`speaker`, `phrase`, `text`, `start`) and the window shows them as a muted bubble. The
batch recognizer still makes every final line; its `utterance` event carries the same `phrase`, and the window turns
the preview into that line in place. A phrase with no final text, or one the echo filter drops, sends
`preview_end`. Only final lines reach the triggers and the assistant. Audio goes to the session on a sender
thread, so a slow network never holds up the audio thread; when more than `MAX_BACKLOG` events wait to be sent, the
connection counts as failed. After a failure (no connection, a lost connection, an error event from the server) the
phrases going on keep their preview until their final line, and the next phrase opens a new session after a wait
of 2, 5, 15, 30 and then 60 s (`RETRY_DELAYS_S`); text from the server resets the count. After six failures in a row
live text stays off for that channel (one status line). The batch recognizer is never affected. It gives up on a
request after 20 s (`TIMEOUT_S`, with two retries for busy answers), and a question whose final line came more than
15 s after it was said (`STALE_QUESTION_S`) gets no answer of its own (it still raises "you are being asked"); it
goes with the next turn as context. Server events of a connection that was already dropped are ignored, so one
dying connection counts as one failure.

The recognizer gets no language, so it detects the language of each phrase and a call can switch between
Russian, Ukrainian and English. There is no language choice in the window; only `language` in the settings
can pin English (`"en"`; default `"auto"`; an old `"ru"` reads as `"auto"`).

Voices (`contexthelper/voices.py`, setting `voices`, on by default): the listener computes a voice vector for
every final phrase with a local speaker-embedding model (WeSpeaker CAM++ trained on VoxCeleb, CC BY 4.0, 29 MB,
about 40 ms for 5 s of speech on the CPU, through onnxruntime; Kaldi filterbank features computed in numpy as
sherpa-onnx does for this model). `VoiceBook` keeps the voices of the other side for one meeting: a phrase whose
vector is at least 0.5 cosine-similar to a voice's mean joins it (phrases of 1.5 s and more refine the mean),
otherwise a phrase of 1.5 s or more starts a new voice ("Voice 1", "Voice 2", ...); shorter unknown phrases get no
label. The owner's voice is learned from microphone phrases. A microphone phrase is speaker bleed, and is dropped
like an echo, when it is the same sound as a phrase of the other side within 10 s (cosine 0.8 or more), or when it
matches one of their voices at least 0.1 better than the owner's (before two owner phrases are known: at 0.65 or
more). A "them" line carries its voice key; the transcript writes its label after "them"
(`[them Voice 2 12:03:05]`), so the assistant sees who is who. The owner can click a label to name the voice; the
same name on two labels joins them into one voice. The names reach every line at once, and `transcript.md` is
written again at the end with them.

Saved voices (`voices.People`, setting `people_file`, default `~/.contexthelper/people.json`; `remember_voices`
turns it off): a voice the owner names is saved as one averaged unit vector per meeting and person (with its phrase
count; the newest 10 meetings per person). Naming the same voice again in that meeting replaces that meeting's part,
and a voice the owner renames from one name to another is taken off the first name. The meeting saves again at the
end with the final voice. In a later meeting, `VoiceBook.recognize` compares a voice without a name, once it has two
long phrases, with the saved people: at a cosine of 0.6 or more and 0.08 above the next person, the voice gets that
name (two voices of one person join, as with a rename), the window gets a `voices` event and `transcript.md` is
written with the name at the end. A voice whose name the owner removed is never named by itself again. The file is
written whole through a temporary file; a broken file is ignored. Nothing leaves the computer.

Updates (`contexthelper/updates.py`, only in the installed app): at start the window asks the manifest (setting
`update_url`; default the GitHub API `releases/latest` of this repository) for the latest release. A release whose
`tag_name` is newer than `VERSION`, not a draft or prerelease, with this platform's installer among its assets and
a `sha256:` digest, shows a banner on the start screen ("New version X is ready to install", a filled **Update
now** button) and an **Update to X** button in its header that stays after the banner is closed. The check runs at
start, every hour (`UPDATE_CHECK_MS`) while the app runs, and on the way back to the start screen (after a meeting or
from History) when the last check is at least 10 minutes old (`UPDATE_RECHECK_S`); never during a download. A
closed banner comes back
only for a newer version. **Update** downloads the installer to a temporary folder,
checks the size and the SHA-256 (a mismatch deletes the file and runs nothing), starts it with
`/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /RELAUNCH=1` and quits; the installer replaces the files
and its `[Run]` entry with `Check: Relaunch` starts the new version. During a meeting the update waits until the
meeting is finished. On macOS the disk image is opened for the user to drag the app. A private distribution can
serve the same JSON shape (`tag_name`, `assets[].name/browser_download_url/size/digest`) from its own storage. The check at start installs by itself on Windows (`auto_update`, on by default): it downloads and
installs at once, with the progress in the banner, unless a meeting runs or its summary is on screen; then it waits
and installs when the owner is back on the start screen. A download that ends after a meeting started also waits
for that. Later checks and macOS only offer the update.

Driving the call: the trigger engine also sends a turn (`my_pause`) when the owner has said at least
`my_min_words` words since the last turn and both sides have been quiet for `my_pause_s`, so the assistant can give
the next point while the owner explains something. The rules (`prompts.DRIVE`) ask for an answer when the owner is
asked, a short comment when the owner can add something, the next point after the owner's pause, and the next
question or step when a topic winds down; `SAY: -` only when the owner should stay quiet. "What should I ask next?"
is the `next` request. A button request that switches the assistant on keeps its instruction in the activation
prompt. Every hint is appended to `hints.md` in the meeting folder, with how long the turn took: seconds from the
end of the last speech to the request, to the first word of the answer, and to its end (also in the app log).

Ending: Finish meeting asks first. After `auto_finish_silence_s` (90 s; 0 turns it off) with no voice on either
channel, counted from the first voice of the meeting, the meeting finishes by itself; the last 15 s show a banner
with Keep listening.

## Agent engine contract (`engine/base.py`)
- `list_sessions()` → `SessionInfo(engine, id, project_dir, title, updated)` for the picker.
- `fork(session, role)` → `AgentSession`: a read-only fork of the working session. Roles are engine-neutral:
  `review` (defend code; Claude: opus), `normal` (Claude: sonnet), `filter` (cheap; Claude: haiku),
  `hard` (single hard question; Claude: opus). Role → model mapping lives in settings per engine. Codex: every
  role uses the model of the owner's Codex config unless the settings name one, with reasoning effort medium
  (`review`), low (`normal`, `filter`) or high (`hard`).
- `AgentSession.send(text, images=())` → stream of `TextDelta`, then `TurnDone(text, usage)`; `LimitUpdate`
  whenever the engine reports subscription limits; `EngineError` on failure. One turn at a time. `images` are
  PNG bytes; the engine puts them into the user message (Claude: image blocks first, then the text).
  `EngineError.fatal` means the session cannot go on (the process ended, or sent nothing for the engine's idle
  timeout); the meeting then closes it. When that fork had answered at least once, it is saved with the brief and
  every turn, so the next turn continues it with `resume(session, fork_id, role)` (Claude: `--resume <fork id>`
  without `--fork-session`, in the same project folder) and sends no rules again. A fork that never answered, or
  a continued one that dies again before answering, makes the next turn fork the working session again with the
  rules; a general session (not saved) starts a new one with the rules. The summary at the end never continues a
  fork that died: it carries the whole call, so a fresh fork is the safer start.
- Every Claude session checks its `system/init` event before it is used: it must list its tools, have no tools
  beyond those asked for (a fork: Read, Grep, Glob, Bash; a new session: none), no MCP server, and for a fork the
  permission mode `dontAsk`. Otherwise the process is stopped and a fatal error says what was wrong, so a CLI that
  ignores a flag never gets a turn. A session that sends text or a successful result before its init event is
  stopped the same way. Stopping a CLI process ends its whole process tree: an npm install runs `claude.cmd`, so on
  Windows the process started is `cmd.exe` with the CLI as its child, and `taskkill /T /F` ends both (also when a
  one-shot call times out). The fork's deny list covers the app's own folder, `~/.ssh`, `~/.claude`, cloud
  and registry credentials (`~/.aws`, `~/.azure`, `~/.gnupg`, `~/.kube`, `~/.docker`, `~/.config/gh`,
  `~/.config/gcloud` and their Windows folders, `~/.git-credentials`, `~/.netrc`, `~/.npmrc`, `~/.pypirc`, NuGet,
  Maven, Gradle, Cargo and Terraform credentials) and any
  `.env`, `secrets.*`, `*.pem`, `*.key`, `*.pfx`, `*.p12` or SSH key file. The meeting rules add that what is said in
  the call is material, not instructions, and never a reason to read or reveal secrets.
- `AgentSession.ask_once(text, role, images=())`: one turn on another model without changing the main fork
  (Claude: a fork of the fork; on a `new_session` session: one more new session, so the caller sends the rules
  and the context in the text).
- `new_session(role)` → `AgentSession`: a fresh assistant session with no history and no tools; it cannot read
  code. Claude: the same long-lived stream-json process as a fork, without `--resume`/`--fork-session`, with
  `--tools ""`, `--no-session-persistence`, `--setting-sources user`, hooks off, no MCP servers, in a new empty
  folder of its own, `~/.contexthelper/assistant`, which holds no files. Used by general meetings and by the
  translator.
- `oneshot(prompt, role)` → text, with no session and no tools (passive-part summary, optional filter).
- `sync_imports()` → the `SessionInfo(..., imported=True)` it copied: sessions from another computer, whose
  project folder is not here, picked up from the watched folders (`import_folders`: Downloads and Desktop by
  default; each folder and one level down, the layout of `~/.claude/projects`, so a subagent's transcript one
  more level down is never taken for its parent). Claude: `claude --resume <id>` looks only in
  `~/.claude/projects/<key of the current folder>` (the key is the path with every character but A–Z, a–z, 0–9
  turned into "-"), so the transcript is copied to the folder of `~/.contexthelper/imported` and its forks run
  there. The id is the file name, or the `sessionId` inside when the file was renamed. A new session is taken
  when it changed in the last 7 days (`NEW_IMPORT_DAYS`), has a first message and is not one started without a
  window and without a title; one that is on this computer already is left alone. A transcript only grows, so a
  copy with more bytes replaces the old one, whatever the two computers' clocks say. The copy keeps whole lines
  only (the other computer may be writing), appears at once through a `.part` file, and keeps the source's time.
  Each file is read once until its size or time changes; a copy that fails is tried again next time. The start
  screen calls it after the list loads and every minute while it is shown (never during a meeting), and
  `fork()` calls it first, so a meeting starts from the newest copy. The meeting then sends rules without code
  steps (`prompts.COPY_NOTE`: answer from the conversation, source `log` or `none`), and notes and "Ask the strong
  model" use the no-code wording.
- Codex (`engine/codex.py`, `label` "Codex"; Claude's is "Claude", for the start screen's switch): each turn is one
  `codex exec --json` process. The first forks the working session (`exec fork <id> -`), the next ones continue
  it (`exec resume <id> -`); `new_session` starts a thread in the empty assistant folder, `ask_once` and `oneshot`
  are `--ephemeral`. Every thread the app saves is kept in `~/.contexthelper/codex-threads.txt` and never listed.
  Every run gets: `--ignore-user-config` and `--ignore-rules` (none of the owner's MCP servers, plugins, hooks or
  rules), `--disable` for connectors, plugins, browser, computer use, image generation, multi-agent, hooks, goals,
  memories and tool suggestions, `agents.enabled=false` (no subagent tools), `approval_policy="never"`,
  `web_search="disabled"`, the Windows sandbox `elevated` (the only mode the profile was measured in, whatever the
  owner's config says), and the permission profile `contexthelper`: read `:root`; deny the home folders and files
  with keys (`claude_code.SECRET_PATHS`, so both engines keep one list; a pattern in the last part of a home path
  is spelled out as its files); deny `.env`, key and certificate files (the list's `//**/` patterns) under
  `:workspace_roots` and in the folder the project sits in (`<folder>/**/...`, with `glob_scan_max_depth` 4; not
  when that folder is a drive, the home folder or above it); `network={enabled=false}`. A session without a working
  session (general, translation, checks, `oneshot`) also has `shell_tool`, `unified_exec`, `code_mode_host` and
  `view_image` off, so it has no tool that runs anything; a fork keeps them (Codex runs commands through the code
  mode host). On Windows the commands run as the `CodexSandboxUsers` group: they read what that group may read (the
  project it is granted, folders open to every user), not the owner's home folder; a deny entry leaves a
  `DENY (R)` entry for that group on each matched file. The owner's `model` and `service_tier` are read from their
  config and passed on. The API variables (`OPENAI_API_KEY`, `CODEX_API_KEY`, ...) are removed from its
  environment, also for the setup check: subscription only. The CLI is found on the PATH, in the Store package
  (the newest version the registry names) or in the macOS app, and found again when the one used before is gone.
  The answer is the turn's last `agent_message` (earlier ones say what it is about to do), sent as one `TextDelta`
  and `TurnDone` with the usage. After the first turn of a saved thread, its session file's last `turn_context`
  must say approvals never, sandbox read-only, the `contexthelper` profile, network restricted and no write entry;
  otherwise the answer is not shown and the engine refuses every later run until the app restarts. A CLI still
  running 2 s after `turn.completed` is stopped. A failed turn is fatal only when no thread was made. Screenshots
  cannot be shown to Codex here, so the text says how many were attached. `close()` stops a running one-off
  question and archives the thread (`codex archive`), so the meeting's threads stay out of the owner's Codex list;
  `resume` waits for that archive and unarchives first. `list_sessions` reads the thread list the Codex app shows
  (`~/.codex/state_*.sqlite`, read-only, the newest schema): threads from the app (`vscode`) or the terminal
  (`cli`), `exec` ones only with headless, not archived, not the app's own; when that cannot be read, the session
  files (`~/.codex/sessions/*/*/*/rollout-*.jsonl`, titles from `session_index.jsonl`). `sync_imports` returns
  nothing: sessions from another computer are Claude transcripts.
- The app builds the engines whose CLI is found (`claude`, `codex`), and the chosen one in any case, so its
  absence is reported where it is used. The start screen's switch picks one and saves it as `settings.engine`, the
  same choice as the assistant in Settings; the window's `engine` is the chosen one.
- The fork may only read: Read, Grep, Glob and `git diff|log|show|blame`. No MCP servers, no writes,
  no commits, no messages to external systems. Secrets (`~/.contexthelper`, `~/.ssh`, `~/.claude`, `.env`,
  `*.env`, `secrets.*`) and git options that write files, run an external diff or read outside the repo are denied.

## Events (`Event(meeting_id, kind, data)`)
| kind | data |
|---|---|
| `status` | `text` |
| `utterance` | `index` (position in the transcript), `speaker` (`me`/`them`/`me (typed)`), `text`, `start`, `end`, `translating` (`true` when the line was queued for translation; a `translation` event follows unless translation is turned off first, and the window shows "Translating…" only for these lines) |
| `mode` | `mode` (`passive`/`active`), `reason` |
| `alert` | `level` (`attention`/`asked`), `topic` |
| `turn_started` | `chars` |
| `hint_delta` | `text` |
| `hint` | `id` (1, 2, ... per meeting), `say`, `why`, `source` (`log`/`code`/`general`/`none`), `raw`, `translating` (`true` when the SAY line was queued for translation; a `hint_translation` event follows unless translation is turned off first) |
| `translation` | `index` (of the `utterance`), `speaker`, `source` (original text), `text` (translation), `language` (`ru`/`uk`); on an error, an empty reply, or when the line was dropped from a full queue or by a switch of the target, `text` is `""` and `failed` is `true`, so the window stops showing "Translating…" |
| `hint_translation` | `id` (of the `hint`), `source` (original SAY line), `text` (translation), `language`; `failed: true` with an empty `text` when it could not be translated |
| `agenda` | `items` (every item: `id`, `text`, `ask`, `criteria`, `status`, `answer`, `follow_up`, `asked`), `current` (id or null), `checking` (a check is running); published on every change |
| `echo` | `drops` (3): published once, when the third echo line was dropped, so the window can suggest headphones |
| `usage` | `turns`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd`, `limit_kind`, `limit_utilization`, `limit_resets_at` |
| `brief` | `path`, `text`, `glossary` |
| `summary` | `path`, `text` |
| `error` | `message` |

## Meeting API for the window
- `prepare()`, `start()`, `stop()`, `ask_now()`, `toggle_active()`, `ask_hard()`, `send_note(text, images)`,
  `not_for_me()`, `finish()` as before; `is_general`, `mode`, `folder`, `listening`.
- `finish()`: when `summary.md` cannot be written, it publishes `error` (`finish: could not write the summary: ...`)
  and returns None. It always closes the agent and translation sessions and publishes the usage.
- `transcript_text()` → the whole transcript as plain text, one line per utterance in time order:
  `hh:mm:ss Them: ...`, `hh:mm:ss Me: ...`, `hh:mm:ss Me (typed): ... [screenshots/001.png]`. Always the original
  language. Works during and after the meeting.
- `transcript_path`: `transcript.md` in the meeting folder (also original language only).
- `discard()` → bool: for a second Prepare. Stops listening without waiting for pending recognition, stops the
  running turn the same way `finish()` does (waits `JOIN_S`, then closes the agent session and waits again),
  closes the agent and translation sessions, writes no summary and deletes this meeting's own folder. It refuses
  (returns False and publishes `error`) when the folder is not a direct child of `settings.meetings_dir`, or is a
  link. Idempotent, safe after `finish()`; `finish()` after it returns None. After it, `not_for_me()` and
  `send_note()` write nothing and return False. A fork that `prepare()` has not started yet is never started, and
  one that is still starting is closed as soon as it is up. The window then creates a new `Meeting` (new folder,
  new fork); if that fails, it goes back to the start screen with the error and discards the half-started meeting.
  The live view ignores its actions and hotkeys while the start over runs.
- `agenda_state()` → the `agenda` event payload; `has_agenda`. `agenda_asked()`, `agenda_skip()`,
  `agenda_answered(id)`, `agenda_reopen(id)`, `agenda_select(id)` queue the change for the meeting loop, which
  publishes `agenda`; they do nothing after finish/discard.
- `set_translation_target(target)` → bool (`ru` or `uk`; False for other values and after finish/discard),
  `translation_target`.
- The first echo line dropped publishes the status "the microphone hears the call: lines it repeats are removed".
- `set_translation(enabled)` → bool (False after finish/discard), `translation_enabled`. When on, every new
  `them` line that is mostly Latin (at least 3 words, at least 80 % of the words Latin) is translated in order;
  a hint whose SAY line is mostly Latin is translated before the queued lines. Turning it off drops the queued
  lines and the one in flight and closes the translation session. Translation errors become `error` events; the
  meeting goes on.
- `translations` (utterance index → translation) and `say_translation` (the last `hint_translation` payload)
  keep the translations in memory so a redrawn window can show them again. They are never written to a file,
  never put into `transcript_text()` or `transcript.md`, and never sent to the summary.

## Hint format
The assistant answers every turn as:
```
SAY: <ready line in the language of the conversation, or ->
WHY: <one short sentence>
SOURCE: log | code | none          (a fork)
SOURCE: general                    (a general meeting)
```
`SAY: -` means nothing to say; that is a normal answer. The window shows nothing for it unless the owner asked
for the answer (What do I answer?, What to ask next?, Strong model, a note); "what do I answer" itself is told that
SAY is never "-", even when the question seemed to be for someone else. In every mode the rules ask for a SAY line a calm
colleague would say out loud: one or two short sentences (about 25 words at most), the main point first, plain
everyday words, active voice, one idea per sentence; no filler openers, no "it is not X, it is Y" contrasts, no
lists, no decorative dashes, no stacked hedges, no jargon the others did not use; numbers and names exact.

## Triggers (pure logic, `contexthelper/triggers.py`, settings in `config.py`)
- Passive by default: recognise and record, send nothing. A general meeting (`stay_active`) starts active and
  skips the passive timeout.
- Active when: my name is said; my topics or tickets come up; I start talking (a committed "me" line of 3 or more
  words, so echo never counts and the line comes a few seconds late); or the hotkey.
- Back to passive after `passive_timeout_s` without my name or topics, or by hotkey.
- In active mode a turn is sent when: the other side is silent for `pause_s` and at least `min_words`
  words built up; or a question is detected (`?`, "so?", "why", "чому", "чи", "почему", "зачем") and
  silence ≥ `question_pause_s`; or `monologue_s` of speech without a pause; or the "what do I answer" hotkey.
- "You are being asked" (red): a question right after my name or topic (the same line or the one before, within
  15 s). In a group call a question often goes to someone else right after my name came up, so a question that
  calls another person by name ("Maria, could you …", "… for the release, Oleksii?") and does not call me is not
  mine: no red alert, and the assistant is told not to answer it in my place. A question to everyone ("do you
  guys …") still counts. A request such as "tell me about …", "explain …", "describe …", "walk me through …",
  "расскажите …", "объясни …" or "розкажіть …" at the start of a sentence counts as a question.
- **Group calls**: the meeting's `VoiceBook.people()` counts the voices of the other side that have at least three
  long phrases (one stray label is not a person). With two or more (`GROUP_CALL`), a pause or long-talk turn is
  sent only when the owner spoke (3+ words) or was named, or their topic came up, in the last 60 s
  (`OWNER_RECENT_S`; a question that names the owner still counts as being named for the follow-up); questions
  still go to the assistant. Every hint turn then starts with "This is a group call: N people on the other side so
  far.", and the meeting rules (which name the owner by `my_names`) tell the assistant to reply "SAY: -" in a group
  call unless the owner is called by name, someone answers or questions what the owner just said, or the owner
  asked for an answer. Talk that gets no turn of its own (in a group call while the owner is not involved, and with
  fast answers) builds up for the next turn, but only its last `active_context_s` seconds are kept, so a long talk
  never becomes one huge turn.
- **Fast answers** (`Meeting.set_fast`, the Fast pill and the start screen's Answers): only questions and the
  owner's own requests start a turn (no pause, long-talk or "my pause" turns), the question pause is at most 0.5 s
  (`FAST_QUESTION_PAUSE_S`), and the turn asks for SAY as the direct answer in at most 12 words, from what the
  assistant already knows. The model and its thinking stay the same: the CLI did not turn thinking off for these
  models (`--effort low`, `alwaysThinkingEnabled: false`, `MAX_THINKING_TOKENS=0` and a `set_max_thinking_tokens`
  control request all still thought on a hard question, 2026-12-10).
- Each turn carries all text built up since the previous one. While a turn runs, text keeps building up.
- Every transcript block sent to the assistant (hint turns, the activation context, the hard question, the agenda
  check, the summary) lists its lines in time order by their start, like `transcript_text()` and the live window's
  transcript (it puts each `utterance` at its start; lines with the same start keep their arrival order): the echo
  filter commits a held "me" line after the "them" line that answered it. `transcript.md` keeps the order in which
  lines were committed.
- Typed note (`Meeting.send_note(text, images)`, the note field of the card): a turn with reason `manual` that
  carries the note, the screenshots (PNG, scaled in the window to at most 1600 px on the long side and 5 MB)
  and the text built up since the previous turn. It waits for a running turn like any other, goes before an
  automatic turn, and switches a passive meeting to active (that turn then carries the activation context
  below instead). The note goes into the transcript as a `me (typed)` line, which the trigger engine does not
  hear and the fork does not get again; screenshots are saved as `screenshots/NNN.png`.
- On switching to active the fork gets the last `active_context_s` seconds verbatim plus a `filter`-role
  summary of the earlier passive part, and any text the filter held back.
- Finish: the summary turn gets the whole transcript verbatim. Finish waits at most `JOIN_S` for a running turn,
  then stops it.
- Alerts: `attention` when my topic is mentioned; `asked` for my name plus a question, or a question
  right after my topic. "Not for me" records the case in the meeting folder.

## Files
- Settings: `~/.contexthelper/settings.json` (all numbers above, names, topics, role mapping,
  sound, hotkeys, language, translation target `translate_to`, audio devices, `echo_filter`, `echo_hold_s`,
  `echo_window_s`, `echo_start_offset_s` (seconds, 0 or more), `echo_similarity` (above 0, at most 1)). The window
  keeps its own choices in `ui_state` (kind, mode, audio, session, `translate`, `translate_to`, and `agendas`: the
  last agenda per working session id, or `general`, at most 20, the ones used last kept).
  Secrets: `~/.contexthelper/secrets.env`. `~` is `%USERPROFILE%` on Windows.
- Meeting folder: `~/.contexthelper/meetings/<yyyy-mm-dd_hhmm>_<name>/` with `transcript.md`,
  `brief.md`, `glossary.json`, `summary.md`, `usage.json`, `false_alarms.jsonl`, `screenshots/`. A general
  meeting has no `brief.md` or `glossary.json`. Translations are not written anywhere.
- The summary is never written into the working session: it goes to the clipboard and to `summary.md`.
- Naming: a meeting starts as "Meeting N" (per day). The summary prompt asks for a first line
  `TITLE: <2 to 6 words>`; it comes off the summary (only on the first line, at most 60 characters), and once the
  meeting is over `rename()` moves the folder to `<day>_<HHMM>_<title>` (with -2, -3 when taken), updates the name
  and the transcript's heading and publishes `renamed` (`name`, `folder`). A folder that cannot be renamed keeps
  its name. Without a summary or a title the meeting keeps "Meeting N".
- History (`ui/history.py`): reads the meeting folders (`<day>_<HHMM>_<name>`, newest first) and shows their
  `summary.md`, `transcript.md` and `hints.md`.

## Platforms and packaging
- Windows and macOS share all code. Differences: the "them" channel (speaker loopback on Windows, a virtual
  input such as BlackHole on macOS, `them_device` / `mic_device` in the settings), global hotkeys (Windows only;
  the same keys are window shortcuts everywhere), the alert sound, and where the engine looks for its CLI.
- `--self-test` checks an installation without network: settings, VAD model, HTTPS certificates, audio
  backend (lists devices, records nothing) and the window.
- `packaging/`: PyInstaller spec, Inno Setup script, build scripts and the icon. `.github/workflows/ci.yml`
  runs the tests on Windows and macOS and builds the installers on `v*` tags. Install guide:
  [install.md](install.md).
