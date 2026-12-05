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
- **Codex CLI**: not installed on this machine; all Codex questions are open (resume/fork, `codex exec` streaming, sandbox read-only, usage).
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
