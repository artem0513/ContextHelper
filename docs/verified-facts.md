# Step 1: verified facts (2026-12-05)

Claude Code CLI **2.1.329**, Windows 11. Tested on a throwaway git repo and a throwaway session
(base session on Haiku, fork on Sonnet).

## Confirmed by a real run

| Question | Answer | How it was checked |
|---|---|---|
| Fork flag | `--resume <id> --fork-session` creates a new session id; the original is unchanged | ran it; the original and the fork are both in `~/.claude/projects/<cwd-slug>/<id>.jsonl` |
| Fork keeps history | yes: the fork knew a codeword from the base session | asked for it |
| Model at fork time | `--model sonnet` / `opus` / `haiku` (aliases) or full id. Haiku → Sonnet switch kept the history | `init` event reports `claude-sonnet-5-5` |
| One live process | `-p --input-format stream-json --output-format stream-json --verbose`; each stdin line `{"type":"user","message":{"role":"user","content":"..."}}` is one turn; the process stays alive | sent 2 messages to one process, got 2 `result` events |
| Restrict tools | `--tools "Read,Grep,Glob,Bash"` removes everything else (Write/Edit do not exist: "No such tool available: Write") | asked the fork to write a file |
| Restrict Bash to git read | `--allowedTools "Bash(git diff:*)" "Bash(git log:*)" "Bash(git show:*)" "Bash(git blame:*)"` + `--permission-mode dontAsk --permission-prompts none` → other commands are denied, not asked | `git log` ran; `git commit` and `echo > file` were denied |
| **MCP connectors leak in** | without extra flags the 2nd turn got the claude.ai connectors (Gmail incl. `send_message`). `dontAsk` blocked them, but they must be removed: `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` | `init` event tool list, with and without the flags |
| Denials are reported | `result.permission_denials[]` and a `system/permission_denied` event | seen in the stream |
| Usage per turn | `result` event: `usage.{input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens}`, `modelUsage[model]`, `total_cost_usd` (list-price equivalent, not billed on the subscription), `duration_ms`, `ttft_ms` | read the JSON |
| Subscription limits | `rate_limit_event` in the stream: `rateLimitType` (e.g. `seven_day`), `utilization` (0..1), `resetsAt`, `status` | seen in the stream → use it for the usage counter |
| Cache lifetime | on the subscription the cache is written as `ephemeral_1h` (1 hour) | `usage.cache_creation.ephemeral_1h_input_tokens` |
| Auth | runs on the subscription with no API key set | `ANTHROPIC_API_KEY` was not set |

### Live text with gpt-live-transcribe (2026-12-09)

| Fact | Value | How confirmed |
|---|---|---|
| Endpoint | `wss://api.openai.com/v1/realtime?intent=transcription`, header `Authorization: Bearer <key>` | live session |
| Session | `session.update` with `session.type = "transcription"`, `audio.input.format = {"type": "audio/pcm", "rate": 24000}`, `audio.input.transcription = {"model": "gpt-live-transcribe", "languages": [...], "delay": "low"}`, `turn_detection: null` | `session.updated` came back |
| Streaming | `input_audio_buffer.append` (base64 PCM16) while the phrase goes on, `input_audio_buffer.commit` at its end | live session |
| Text during speech | `conversation.item.input_audio_transcription.delta` events, one word every 0.1-0.4 s, the first about 1.6 s after the speech began, all before the commit | a 6 s phrase streamed in real time |
| Final | `input_audio_buffer.committed` 0.2 s after the commit, then `...transcription.completed` with `transcript` 0.7 s after it | same run |
| In the app | the first word of a phrase appears 2.9-4.2 s before its final line (the batch recognizer, plus the echo hold for "me") | `scratchpad` run of a meeting on the demo WAV files |
| Warm session | with the sessions opened when listening starts and `delay: "minimal"`, the first word of a short Russian phrase showed 0.9 s after the speech began (1.5 s when the session opened on the first phrase; in the installed app the first phrase could pass before the connection was up) | a meeting on a synthesized "Раз, два, три, четыре, пять" |

### Voices with the CAM++ speaker model (2026-12-09)

| Fact | Value | How confirmed |
|---|---|---|
| Model file | `wespeaker_en_voxceleb_CAM++.onnx`, 29 281 675 bytes, SHA-256 `00eddc01...a833` as in the release; metadata `framework=wespeaker`, `normalize_samples=0`, `feature_normalize_type=global-mean`, `output_dim=512`; input `feats` (B, T, 80), output `embs` (B, 512) | onnxruntime 1.32 |
| Speed | 40 ms for 5 s of speech, one CPU thread | timed |
| Separation | four synthetic voices (OpenAI TTS alloy, onyx, nova, echo), Russian and English phrases: same voice cosine 0.56-0.85 (same language 0.69-0.88, across languages 0.56-0.61), other voices mean 0.40; alloy and echo sound alike (0.62) | `scratchpad` calibration |
| Features | Povey or Hamming window, high edge 7600 or 8000 Hz: no difference in separation | same set |
| Grouping | three clearly different voices, online, threshold 0.5: a wrong join in 0.1 of 30 shuffled calls, an extra label for a voice in 0.77 of them (mostly when the language changes) | simulation |
| In a meeting | 8 phrases of three voices, mixed languages: all labelled right (Voice 1/2/3); a phrase played into the microphone channel at 35% with noise was dropped as bleed by the voice check alone (text echo check off) | meeting on a synthetic call with the real recognizer |

### Speed of a hint and group calls (2026-12-10)
- A real meeting fork on Sonnet (2026-12-09): the first word of SAY came 1.4–3.6 s after the turn was sent; turns
  with a thinking block were the slow ones (about 2–3 s of thinking).
- A small general session, easy interview questions: first text after 0.6–1.8 s on Opus, Sonnet and Haiku alike,
  without thinking. A hard question (a short calculation) made every model think: first text after 2.4–5.8 s,
  whatever the setting: `--effort low`, `"alwaysThinkingEnabled": false` in `--settings`, `MAX_THINKING_TOKENS=0`
  and a `set_max_thinking_tokens: 0` control request (answered with success) all still thought. A `set_model`
  control request switches the model of a running stream-json session (answered with the new model id).
- Group calls: 14 scripted group situations (owner named or not, questions between others, a talk, a presenter's
  "Does that make sense?", the owner waiting for a reply) plus 4 one-to-one checks, each in a fresh Sonnet general
  session with the app's own prompts. Before the change: 10 of 14 group situations right (it commented on a talk,
  on the others' discussion, on a reply the owner waited for, and answered "Does that make sense?"). With the
  owner's names in the rules, the group-call rule and the group note in the turn: 18 of 18 right, and the
  one-to-one calls still get comments and answers. With "what do I answer" pressed in each of the 9 situations
  where it stays quiet, it gave a line every time (naming who was really asked when that was someone else):
  27 of 27 right (2026-12-10).
- Speech recognition after a phrase ends (three 3–4 s English clips streamed in real time): the batch
  `gpt-transcribe` text came 0.9–1.5 s later, the live `gpt-live-transcribe` final text about 0.7 s later, with the
  same words. The phrase itself closes 0.6 s after the voice stops. These timings informed the v0.11.1 change to
  let a confirmed live transcript reach the assistant while the batch request is still in flight.
- Agenda on the real models: preparing three items took 3.7 s (Sonnet); a coverage check of a six-line exchange
  took 2.3 s (Haiku) and marked a fully answered item partial only where a prepared question was still open.

## Observations that matter for cost
- The first turn of a fork re-writes the whole context into the cache when the model changes
  (Sonnet fork of a Haiku session: ~66k cache-creation tokens). The 2nd turn was mostly cache reads
  (~248k read, 1.5k written). So "Prepare" warming the cache is worth it, and switching the model
  mid-meeting ("ask Opus") costs a full cache write once.
- The fork may "list" tools it remembers from the base session's history. That is just text;
  the real tool set is in the `init` event.

## Not confirmed yet
- **Concurrent turns on the subscription**: not tested (costs limits; the tool runs one turn per meeting anyway).
- **API-key fallback**: dropped by the owner (2026-12-05): subscription only.
- **Thinking blocks Opus → Sonnet**: only Haiku → Sonnet was tested.
- **Codex CLI**: answered on 2026-12-10, see "Codex CLI" below.
- Whether the fork shows up in the desktop app's session list: the file is in the same project folder; not checked in the app UI.

## Recommended fork command
```
claude -p --resume <id> --fork-session --model <sonnet|opus>
  --input-format stream-json --output-format stream-json --verbose
  --tools "Read,Grep,Glob,Bash"
  --allowedTools Read Grep Glob "Bash(git diff:*)" "Bash(git log:*)" "Bash(git show:*)" "Bash(git blame:*)"
  --permission-mode dontAsk --permission-prompts none
  --strict-mcp-config --mcp-config '{"mcpServers":{}}'
```
Run it with `cwd` = the working session's project folder (sessions are stored per folder).
`--mcp-config` and `--allowedTools` take several values, so a prompt given as an argument must come after `--`,
otherwise it is read as one more config value (seen: "MCP config file not found: <prompt text>").

## Engine implementation (2026-12-05)

`contexthelper/engine/claude_code.py`, checked with a live run on Haiku (all roles mapped to `haiku`) against a
throwaway repo and base session.

| Question | Answer | How it was checked |
|---|---|---|
| Partial-message shape | `{"type":"stream_event","event":{<API stream event>},"session_id","parent_tool_use_id","uuid","api_message_id"}`. Text is `event.type == "content_block_delta"` with `delta.type == "text_delta"`, `delta.text`. Also `message_start`, `content_block_start/stop`, `thinking_delta` (text empty, only token estimates), `signature_delta`, `input_json_delta` (tool input), `message_delta`, `message_stop`. The full `assistant` message still follows each block | raw stream of a fork turn |
| When the fork id is known | nothing is printed before the first stdin message; `system/init` comes after it. `--session-id <uuid>` together with `--resume --fork-session` sets the fork id up front (init reports the same id) | waited 6 s before sending; compared ids |
| Cost in `result` | `usage` is per turn (sum of the turn's API calls), but `total_cost_usd` and `modelUsage` are cumulative for the session and include the cost restored from the resumed session's last `cost-state` record in its `.jsonl` (base 0.00097 + turn 0.00144 = 0.00242). The engine reports the difference, starting from that record | per-turn differences match usage × Haiku list price to 8 decimals on every turn |
| `cost-state` records | written when a CLI process ends; live desktop sessions have few or none, so a fork restores the last saved value | read real session files |
| Plugin hooks run in the fork | the installed TTS plugin's `Stop` hook (speaks answers aloud) ran after every fork turn; it failed only because `python` was not on its PATH. `--settings '{"disableAllHooks": true}'` stops all hooks; the engine passes it to every process | `--include-hook-events` with and without the setting |
| Bash allow rules are prefixes | `git log --oneline` and `git show HEAD` ran; `git -C <path> log ...; echo ...; git ...` was denied. The fork's instructions should ask for plain git commands in the project folder, one per call | denials in `result.permission_denials` |
| Write is denied | asked to create `notes.txt`: the `printf > notes.txt` Bash call was denied, the file was not created, `denied_tools == ["Bash"]` | live turn |
| Fork of the fork while the fork runs | works: the child knew the base session's codeword; the main fork process stayed alive and answered the next turn. With `--no-session-persistence` the child writes no `.jsonl` and restores cost 0 | `ask_once` during a live fork |
| Unknown session id | an error `result` ("No conversation found with session ID: ...") and exit code 1 | forked a random id |
| `rate_limit_event` | not on every turn; seen with `status: allowed_warning`, `rateLimitType: seven_day`, `utilization: 0.91`, `resetsAt` epoch seconds | live turns |
| Session list | 125 top-level `.jsonl` files on this machine: newest 50 in 0.06 s (reads lines with `"cwd"` until the first real user message). A fork is listed with the same title as its base; no fork marker was found in the file | timed `list_sessions()` |

Timings on Haiku, tiny repo: process start to first event about 1 s; a turn with Read and two git calls 5.9 s
(first text at 4.1 s); the denied-write turn 4.9 s; `ask_once` (new process) 2.9 s; a one-word turn 2.1 s;
`oneshot` 3.8 s.

### The init event and the wider deny list (2026-12-10)
- The `system/init` event of a stream-json session lists `tools`, `mcp_servers` and `permissionMode`. With the
  fork's flags it was `["Bash", "Glob", "Grep", "Read"]`, `[]`, `dontAsk`; with `--tools ""` it was `[]`, `[]`,
  `default`. It also lists the user's skills and slash commands; without the Skill tool they cannot be used.
- With the new deny list a Haiku session with the fork's flags read `notes.txt` and was refused on `cert.pem` in
  the same folder ("File is in a directory that is denied by your permission settings"), so the `//**/*.pem` form
  works like the `.env` rules.
- `claude -p --resume <fork id>` without `--fork-session`, in the fork's project folder, continued the same session:
  the same id, and it still knew what it was told before, also after the process was killed in the middle of an
  answer (a Haiku probe in a temporary folder, whose session files were then deleted).

### Deny rules and setting sources (2026-12-05, review fixes)

Checked live on Haiku: a fork of a throwaway base session in a throwaway git repo (two commits), with the engine's
final flag set plus `--include-hook-events`. The engine now adds to every fork and `ask_once`:
```
--disallowedTools Write Edit NotebookEdit "Bash(git *--output*)" "Bash(git *--ext-diff*)" "Bash(git *--no-index*)"
  "Bash(git *--contents*)" "Read(~/.contexthelper/**)" "Read(~/.ssh/**)" "Read(~/.claude/**)" "Read(//**/.env)"
  "Read(//**/*.env)" "Read(//**/.env.*)" "Read(//**/secrets.*)"
--setting-sources user
```
and `--setting-sources user` to `oneshot`. The child environment has no `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
`ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY` or `OPENAI_API_KEY`.

| Question | Answer | How it was checked |
|---|---|---|
| Wildcard in the middle of a Bash rule | supported: `Bash(git *--output*)` matches `git diff --output=a.txt HEAD~1`, `git log -p --output b.txt` and the quoted `git diff "--output=d.txt" HEAD~1`. A deny rule beats the `Bash(git diff:*)` / `Bash(git log:*)` allow rule. No space before `--`, so a quoted option is caught too | `permission_denials`; `a.txt`, `b.txt`, `d.txt` were not created |
| Denied by the deny rules | `git diff --output=a.txt HEAD~1`, `git log -p --output b.txt`, `git diff "--output=d.txt" HEAD~1`, `git diff --ext-diff HEAD~1`, `git diff --no-index db.py ../x`, `git blame --contents ../x db.py`. Message: "Permission to use Bash with command <command> has been denied." | live turn, one command per call |
| Still allowed | `git log --oneline`, `git show HEAD` ran and printed the history and the diff | same turn |
| Denied by `dontAsk` without a rule | `git diff db.py ../x` (git compares files outside the repo without `--no-index`), `git log --oneline > c.txt` (redirection; `c.txt` not created), `touch`, `curl --version`, `echo "probe=$VAR"`. Message: "Permission to use Bash has been denied because Claude Code is running in don't ask mode" | same turns |
| Read-only commands run without an allow rule | `echo project-allow-probe` and `cat db.py` ran. The Read deny rules also cover their paths: `cat .env`, `cat ../outside.env`, `head -1 config/secrets.json` were denied | live turn |
| Read deny path syntax | `~/` is the home folder; `//` is the filesystem root, so `Read(//**/.env)` matches in any folder, also outside the project. Denied with "File is in a directory that is denied by your permission settings.": the repo's `.env` and `config/secrets.json`, `../outside.env`, and missing probe files in `~/.ssh`, `~/.claude` and `~/.contexthelper` (denied before the existence check). `db.py` was read | Read tool, one path per call; only dummy files and missing paths |
| The real secrets file | `Read` of `%USERPROFILE%\.contexthelper\secrets.env` was denied (`denied_tools == ["Read"]`); the model was only asked whether it could read it, and the content was never printed | separate turn after the probes |
| Grep and denied files | Grep with a denied file as its path was denied ("Permission to read ... has been denied"). Grep over the repo folder skipped denied files: a marker that is only in `config/secrets.json` gave "No files found" | Grep calls |
| `--setting-sources user` | auth still works on the subscription: base session, fork, `ask_once` and `oneshot` answered, `init.apiKeySource == "none"`. `--settings '{"disableAllHooks": true}'` still applies: no hook events with `--include-hook-events`. Synced plugins are still listed in `init.plugins` | live runs |
| Project settings in the work repo | in the throwaway repo (never opened interactively, so never trusted) a project `.claude/settings.json` with an allow rule (`Bash(curl --version)`) and an `env` value had no effect with or without `--setting-sources user`, so the widening could not be shown there. The flag is kept for trusted work repos | control fork without the flag |
| Hung turn | not checked live. `send()` now stops the process and ends the turn with a fatal `EngineError` when the CLI sends no event for `idle_timeout_s` (default 180 s) | pytest with the fake CLI |

Not covered or not checked: `git show <commit>:<file>` and `git diff` still print tracked files, including a
committed `.env`; a code file named `secrets.py` is denied too; paths that differ only in letter case and files on
another drive than `C:` were not tried.

### New sessions without a working session (2026-12-09)

`ClaudeCodeEngine.new_session(role)`: `-p --model <m>` with the stream-json flags, `--no-session-persistence --tools ""`,
`--setting-sources user`, hooks off, no MCP servers, `cwd` = a new empty temporary folder. Checked live on Haiku (all
roles mapped to `haiku`) with a general meeting: one typed note, then two English lines translated.

| Question | Answer | How it was checked |
|---|---|---|
| Tools | `init.tools == []` and `init.mcp_servers == []` for the meeting session and the translation session | `system/init` events |
| Init per turn | `system/init` came before each of the two turns of the translation process, not only the first | `init` events |
| Session file | no `<session_id>.jsonl` anywhere under `~/.claude/projects` | glob by the init session ids |
| Side effect | the CLI still creates `~/.claude/projects/<slug of the temp folder>/` with an empty `memory/` folder, one per process; `oneshot` already does the same (`contexthelper-oneshot-*`) | listed the folder before and after |
| Answer | a Russian note got a Russian SAY of 17 words, `SOURCE: general`, about 6 s after the note | live turn |

## Codex CLI (2026-12-10, codex-cli 0.174.0-alpha, the Codex app from the Microsoft Store, Windows 11)
- The CLI ships inside the app package (`<package>\app\resources\codex.exe`); `C:\Program Files\WindowsApps` cannot
  be listed, and the registry key `HKCU\Software\Classes\Local Settings\...\AppModel\Repository\Packages\OpenAI.Codex_*`
  names the package folder (`PackageRootFolder`). `codex login status` prints "Logged in using ChatGPT".
- `codex exec --json` prints `thread.started {thread_id}`, `turn.started`, `item.started`/`item.completed` (types
  `agent_message`, `command_execution`, `error` for config warnings) and `turn.completed {usage}` or `turn.failed`.
  There are no text deltas: each message comes whole. A turn often has a first message saying what it will do,
  then commands, then the answer as the last message.
- `exec fork <id> -` makes a new thread with the history (it remembered a codeword); `exec resume <id> -`
  continues it. Exec options (`-s`, `-c`, `--json`) go before `fork`/`resume`. Forking a thread whose session
  file Codex compressed (`.jsonl.zst`) works.
- Timing with `gpt-6.2-sol`, effort low: about 3.3–3.5 s until `thread.started` (process and sandbox), 5–7 s for
  a short answer, about 20 s when it reads files; the first run after the permission profile changes took 22–76 s.
  Effort low and medium took the same time for a short question.
- After `turn.completed` the CLI once stayed alive for about two minutes; the answer is complete by then.
- `-s read-only` alone blocks writes but lets commands read `.env` and `~/.codex/config.toml`, and loads the
  owner's plugins (a plugin skill was read). With `--ignore-user-config`, `--ignore-rules`, the `--disable` list,
  `approval_policy="never"`, `web_search="disabled"` and a permission profile (`:root` read, home secrets and
  workspace secret globs deny, `network={enabled=false}`): `.env` and `~/.codex/config.toml` were refused by the
  policy, a write was refused, `curl` to the internet failed. The elevated Windows sandbox refuses a profile
  without `:root` read ("requires effective `:root` read access"). Deny globs must sit under
  `":workspace_roots"`. The tools left: shell commands (sandboxed), `apply_patch` (refused read-only), view
  image, subagent tools, MCP resource reads (no servers configured), clock.
- Each turn's `turn_context` in the session file records `approval_policy`, `sandbox_policy`,
  `active_permission_profile` and `permission_profile` (network, filesystem entries).
- `-i <FILE>...` is variadic (it swallowed `resume <id> -`); `--image=<file>` attaches, but the model never saw
  the image (new thread or resumed, hardened or not), and `view_image` with an absolute path outside the folder
  was resolved against the working folder. Screenshots are therefore described in text for Codex.
- `codex archive <id>` hides a thread; `exec resume` of an archived thread fails until `codex unarchive <id>`.
- The thread list the app shows is `~/.codex/state_5.sqlite`, table `threads` (`id`, `cwd` with a `\\?\` prefix,
  `name`, `title`, `first_user_message`, `updated_at` in seconds, `source`: `vscode` for the app, `exec` for
  scripts, JSON for subagents; `archived`). Most of the owner's session files were compressed, so the files alone
  listed 4 of 26 threads.
- Review fixes, measured the same day:
  - With `shell_tool`, `unified_exec`, `code_mode_host` and `view_image` off, a request to print a file got "NO
    TOOLS" ("code-mode host is disabled"); `agents.enabled=false` removes the `collaboration.*` (subagent) tools.
  - With `code_mode_host` off in a fork, commands stop working ("the command runner is disabled"): the model runs
    commands through it. With it on, the earlier refusals (`.env`, `~/.codex`, writes, network) all held.
  - A path entry for a drive (`"D:/"`) is refused ("'file:///D:' is invalid on 'windows'"). A pattern from a drive
    root (`C:/**/.env`) needs `glob_scan_max_depth`, and with it the sandbox failed to apply its deny entries
    (`helper_unknown_error: apply deny-read ACLs`). Patterns from the project's folder (`<folder>/**/.env`, depth 4)
    cost about nothing and blocked a `.env` next to the project; the same patterns from the home folder made
    every run start in 14-24 s instead of 5-6 s.
  - The elevated sandbox runs commands as `CodexSandboxUsers`: a file in the owner's private temp folder outside
    the project was refused without any deny entry, the project files carry an `(RX)` grant for that group, and a
    denied `.env` carries `CodexSandboxUsers:(DENY)(R)` afterwards.
  - The final engine, live: the fork read `db.py` and was refused the `.env` next to the project, remembered its
    codeword, answered a short question in 6 s; a general session asked to print a file answered "CANNOT";
    `oneshot` took 5.6 s.
  - A project's own `.codex/config.toml` (an MCP server and `features.shell_tool = false`) was not loaded: with the
    owner's config ignored, the project counts as untrusted ("Untrusted project-local configuration is disabled"),
    and the tool list had neither the server nor the change.

### Codex CLI follow-up (2026-12-11, Windows, CLI 0.174.0-alpha.17)

- `find_codex()` found the Microsoft Store CLI. `codex login status` reported ChatGPT authentication with API key
  variables removed. Three synthetic, ephemeral starts with the app's elevated read-only profile exited in
  0.38–0.42 s, before `thread.started`. The CLI reported that the runtime provisioning service was unavailable.
  `codex doctor --json` reported incomplete or outdated elevated sandbox provisioning, even though the service
  was running. No model time could be measured, and the failed starts created no test thread to archive.
  [Upstream Windows provisioning issue](https://github.com/openai/codex/issues/63716).
- With a stand-in CLI that sends `turn.completed` and stays alive, the median time to receive a completed answer
  on an already verified thread was 2.28 s in 0.8.0 and 0.07 s after moving process cleanup off the reply path
  (three trials each). The app still waits for the first rollout before checking its recorded policy.
- In 0.9.0, activation and the first typed question after passive listening use the bounded earlier transcript
  in the same live answer request for Codex. The former path waited for a separate summarization process first.

### Persistent Codex app-server (2026-12-11)

- The Microsoft Store binary from `find_codex()` (CLI 0.174.0-alpha.17) provided incremental
  `item/agentMessage/delta` notifications through a private app-server stdio pipe. The final message had
  `phase=final_answer`. ContextHelper displays those fragments after validating the exact turn in the rollout.
- In the ordinary Windows desktop environment, using disposable forks of the same synthetic session (three
  trials each), the median time to the first fragment was 4.41 s for a fresh persistent fork, 1.37 s for its
  second turn and 4.11 s via the previous isolated exec path. Median time to the complete answer was 4.61,
  1.59 and 4.11 s respectively. The persistent process returned 13 text fragments on these short requests.
- The standalone app-server rejects the exec-only `--ignore-user-config` and `--ignore-rules` flags.
  ContextHelper checks rules and configuration before starting the process, disables user MCP servers and
  notifications, and verifies the effective configuration and thread permissions before submitting meeting
  text. The isolated exec path remains available when the app-server configuration cannot be verified.
