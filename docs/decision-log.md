# Decision log

A short local log of non-obvious decisions, written by the working Claude Code session when it commits.
The meeting fork searches it first when someone asks "why is this check here".

## Where it lives
`<work repo>/.contexthelper/decisions.md` by default. The tool adds
`/.contexthelper/decisions.md` to that repo's `.git/info/exclude` (only that file), so the log is never committed and
the work repo's `.gitignore` is not touched. Set `CONTEXTHELPER_DECISION_LOG` to use another file (a relative path is taken from the work repo root).

## Format
One line per decision:
```
2026-12-05 | DB-7 | 06501a6 | db.py::connect | Returns 'offline' for conn=None because the nightly import passes None. | tech lead at review
```
date | ticket | commit | file::method (not a line number) | why | who decided.
Only non-obvious things: unusual checks, workarounds, "why this and not something simpler", what was agreed at review.

## Commands
```
python D:\CodexProjects\Tools\ContextHelper\contexthelper\decisions.py --repo <work repo> add --ticket DB-7 --commit 06501a6 --where "db.py::connect" --why "..." --by "tech lead"
python D:\CodexProjects\Tools\ContextHelper\contexthelper\decisions.py --repo <work repo> search db.py::connect
python D:\CodexProjects\Tools\ContextHelper\contexthelper\decisions.py --repo <work repo> path
```
`search` prints the entries that contain all the terms (case-insensitive).

## Commit hook (you configure it)
Add this to `%USERPROFILE%\.claude\settings.json` (all projects) or to a work repo's
`.claude/settings.local.json` (one project, not committed). Merge it into an existing `"hooks"` key if you have one:
```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Bash|PowerShell",
        "hooks": [
          { "type": "command", "command": "python \"D:/CodexProjects/Tools/ContextHelper/hooks/decision_log_reminder.py\"" }
        ]
      }
    ]
  }
}
```
How it works: after every Bash or PowerShell tool call, Claude Code passes the call to the script on stdin
(PostToolUse input: `tool_name`, `tool_input.command`, `tool_response`; see https://code.claude.com/docs/en/hooks;
real captured payloads are in `tests/fixtures/`). If the call made a commit, the script returns a short
`additionalContext` reminder with the exact `add` command. The session runs it from the repository it committed in,
because it already knows where it committed, so the hook does not parse `cd` or `git -C`.

How it decides that a commit happened:
- Claude Code 2.1.329 reports `tool_response.gitOperation.commit` (`sha`, `kind`). When present, the hook uses
  that hash for `kind` `committed` or `amended` and stays silent for any other kind. This field is not in the
  documented schema. A failing `git commit` (for example "nothing to commit") produced no PostToolUse call at all.
- Otherwise it falls back to the command text: `git commit`, `git -c k=v commit`, `git add . && git commit --amend`,
  and so on. In that case the reminder says `<hash>` and the session fills it in.

Any other command gives no output and costs nothing. Run `/hooks` in a session to check that the hook is loaded.
Limits: the hook only reminds; the session decides whether to write an entry.
