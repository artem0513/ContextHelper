# ContextHelper

A desktop prompter for live calls (Windows 11, Python). It listens to a meeting and shows a ready line
to say. The line comes from a **read-only fork of your own Claude Code working session**, so it can
check its answer against the code.

Status: step 1 of the plan (fact check) is done. See [docs/verified-facts.md](docs/verified-facts.md).

## Keys
Keys go in environment variables only. Nothing is stored in the repo.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | speech recognition (`gpt-transcribe`) |
| `ANTHROPIC_API_KEY` | optional fallback: run the fork on the API instead of the subscription |
