# Architecture (v1: one meeting, built for many)

Everything except `contexthelper/engine/` is engine-agnostic: it talks to `AgentEngine` / `AgentSession`
from `contexthelper/engine/base.py` and never names Claude, Codex, models or CLI flags.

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
- **Translator** (`contexthelper/translation.py`): optional live translation of the other side's lines into
  `translate_to` (settings; `ru` is the default and the only value, since the window shows only Russian). It runs
  on its own long-lived `new_session("filter")` session and its own worker, one translation at a time, so it never
  blocks or counts as the meeting's hint turn. The session is replaced after 40 translations to keep its history
  small, and after a fatal engine error. At most 6 lines wait for a translation (`MAX_PENDING_LINES`); when a new
  line comes and the queue is full, the oldest waiting line is dropped and reported as failed. The SAY line goes
  before the waiting lines and is never dropped. Turning translation off closes the session, so no assistant
  process stays idle; turning it on again starts a new one. `close()` (finish, discard) closes the session first
  and then waits for the worker, so a translation in flight ends at once instead of being waited for.
- **Shared services**: recognizer (`contexthelper/stt/`), agent engine (`contexthelper/engine/`),
  event bus (`contexthelper/events.py`), window and notifications (`contexthelper/ui/`), settings
  (`contexthelper/config.py`).

## Flow
audio source → per channel ("me" = mic, "them" = system sound: the speaker loopback on Windows, a BlackHole
input on macOS) → VAD segmenter (cut on pauses) →
recognizer (glossary keywords, tail of the previous chunk as prompt) → transcript →
trigger engine → at most one agent turn at a time per meeting → hint in the window.

The recognizer gets no language, so it detects the language of each phrase and a call can switch between
Russian, Ukrainian and English. There is no language choice in the window; only `language` in the settings
can pin English (`"en"`; default `"auto"`; an old `"ru"` reads as `"auto"`).

## Agent engine contract (`engine/base.py`)
- `list_sessions()` → `SessionInfo(engine, id, project_dir, title, updated)` for the picker.
- `fork(session, role)` → `AgentSession`: a read-only fork of the working session. Roles are engine-neutral:
  `review` (defend code; Claude: opus), `normal` (Claude: sonnet), `filter` (cheap; Claude: haiku),
  `hard` (single hard question; Claude: opus). Role → model mapping lives in settings per engine.
- `AgentSession.send(text, images=())` → stream of `TextDelta`, then `TurnDone(text, usage)`; `LimitUpdate`
  whenever the engine reports subscription limits; `EngineError` on failure. One turn at a time. `images` are
  PNG bytes; the engine puts them into the user message (Claude: image blocks first, then the text).
  `EngineError.fatal` means the session cannot go on (the process ended, or sent nothing for the engine's idle
  timeout); the meeting then closes it, and the next turn forks again and re-sends the meeting rules.
- `AgentSession.ask_once(text, role, images=())`: one turn on another model without changing the main fork
  (Claude: a fork of the fork; on a `new_session` session: one more new session, so the caller sends the rules
  and the context in the text).
- `new_session(role)` → `AgentSession`: a fresh assistant session with no history and no tools; it cannot read
  code. Claude: the same long-lived stream-json process as a fork, without `--resume`/`--fork-session`, with
  `--tools ""`, `--no-session-persistence`, `--setting-sources user`, hooks off, no MCP servers, in a new empty
  temporary folder that is removed on `close()`. Used by general meetings and by the translator.
- `oneshot(prompt, role)` → text, with no session and no tools (passive-part summary, optional filter).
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
| `translation` | `index` (of the `utterance`), `speaker`, `source` (original text), `text` (translation); on an error, an empty reply, or when the line was dropped from a full queue, `text` is `""` and `failed` is `true`, so the window stops showing "Translating…" |
| `hint_translation` | `id` (of the `hint`), `source` (original SAY line), `text` (translation); `failed: true` with an empty `text` when it could not be translated |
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
`SAY: -` means nothing to say; that is a normal answer. In every mode the rules ask for a SAY line a calm
colleague would say out loud: one or two short sentences (about 25 words at most), the main point first, plain
everyday words, active voice, one idea per sentence; no filler openers, no "it is not X, it is Y" contrasts, no
lists, no decorative dashes, no stacked hedges, no jargon the others did not use; numbers and names exact.

## Triggers (pure logic, `contexthelper/triggers.py`, settings in `config.py`)
- Passive by default: recognise and record, send nothing. A general meeting (`stay_active`) starts active and
  skips the passive timeout.
- Active when: my name is said; my topics or tickets come up; I start talking; or the hotkey.
- Back to passive after `passive_timeout_s` without my name or topics, or by hotkey.
- In active mode a turn is sent when: the other side is silent for `pause_s` and at least `min_words`
  words built up; or a question is detected (`?`, "so?", "why", "чому", "чи", "почему", "зачем") and
  silence ≥ `question_pause_s`; or `monologue_s` of speech without a pause; or the "what do I answer" hotkey.
- Each turn carries all text built up since the previous one. While a turn runs, text keeps building up.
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
  sound, hotkeys, language, translation target `translate_to`, audio devices). Secrets: `~/.contexthelper/secrets.env`. `~` is `%USERPROFILE%` on Windows.
- Meeting folder: `~/.contexthelper/meetings/<yyyy-mm-dd_hhmm>_<name>/` with `transcript.md`,
  `brief.md`, `glossary.json`, `summary.md`, `usage.json`, `false_alarms.jsonl`, `screenshots/`. A general
  meeting has no `brief.md` or `glossary.json`. Translations are not written anywhere.
- The summary is never written into the working session: it goes to the clipboard and to `summary.md`.

## Platforms and packaging
- Windows and macOS share all code. Differences: the "them" channel (speaker loopback on Windows, a virtual
  input such as BlackHole on macOS, `them_device` / `mic_device` in the settings), global hotkeys (Windows only;
  the same keys are window shortcuts everywhere), the alert sound, and where the engine looks for its CLI.
- `--self-test` checks an installation without network: settings, VAD model, HTTPS certificates, audio
  backend (lists devices, records nothing) and the window.
- `packaging/`: PyInstaller spec, Inno Setup script, build scripts and the icon. `.github/workflows/ci.yml`
  runs the tests on Windows and macOS and builds the installers on `v*` tags. Install guide:
  [install.md](install.md).
