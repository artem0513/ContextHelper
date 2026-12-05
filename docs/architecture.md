# Architecture (v1: one meeting, built for many)

Everything except `contexthelper/engine/` is engine-agnostic: it talks to `AgentEngine` / `AgentSession`
from `contexthelper/engine/base.py` and never names Claude, Codex, models or CLI flags.

## Units
- **Meeting** (`contexthelper/meeting.py`): owns its id, name, colour, audio source, per-channel segmenters,
  transcript, trigger engine, mode (passive/active), agent session, usage and output folder.
  Every event it publishes carries its `meeting_id`.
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
  (Claude: a fork of the fork).
- `oneshot(prompt, role)` → text, with no session and no tools (passive-part summary, optional filter).
- The fork may only read: Read, Grep, Glob and `git diff|log|show|blame`. No MCP servers, no writes,
  no commits, no messages to external systems. Secrets (`~/.contexthelper`, `~/.ssh`, `~/.claude`, `.env`,
  `*.env`, `secrets.*`) and git options that write files, run an external diff or read outside the repo are denied.

## Events (`Event(meeting_id, kind, data)`)
| kind | data |
|---|---|
| `status` | `text` |
| `utterance` | `speaker` (`me`/`them`/`me (typed)`), `text`, `start`, `end` |
| `mode` | `mode` (`passive`/`active`), `reason` |
| `alert` | `level` (`attention`/`asked`), `topic` |
| `turn_started` | `chars` |
| `hint_delta` | `text` |
| `hint` | `say`, `why`, `source` (`log`/`code`/`none`), `raw` |
| `usage` | `turns`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd`, `limit_kind`, `limit_utilization`, `limit_resets_at` |
| `brief` | `path`, `text`, `glossary` |
| `summary` | `path`, `text` |
| `error` | `message` |

## Hint format
The fork answers every turn as:
```
SAY: <ready line in the language of the conversation, or ->
WHY: <one short explanation>
SOURCE: log | code | none
```
`SAY: -` means nothing to say; that is a normal answer.

## Triggers (pure logic, `contexthelper/triggers.py`, settings in `config.py`)
- Passive by default: recognise and record, send nothing.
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
  sound, hotkeys, language, audio devices). Secrets: `~/.contexthelper/secrets.env`. `~` is `%USERPROFILE%` on Windows.
- Meeting folder: `~/.contexthelper/meetings/<yyyy-mm-dd_hhmm>_<name>/` with `transcript.md`,
  `brief.md`, `glossary.json`, `summary.md`, `usage.json`, `false_alarms.jsonl`, `screenshots/`.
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
