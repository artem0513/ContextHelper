# ContextHelper

A desktop prompter for live calls (Windows 11, Python). It listens to a meeting and shows a ready line
to say. The line comes from a **read-only fork of your own Claude Code working session**, so it can
check its answer against the code.

## Status
- Step 1, fact check of the Claude Code CLI: [docs/verified-facts.md](docs/verified-facts.md)
- Step 2, decision log and commit reminder hook: [docs/decision-log.md](docs/decision-log.md)
- Step 3, recognition test: the recording and comparison tools are ready; a real call is still to be
  recorded and compared: [docs/recognition-test.md](docs/recognition-test.md)

## Setup
Python 3.13 (onnxruntime has no wheels for newer Python yet):
```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install --no-deps silero-vad==6.3
.venv\Scripts\python -m pytest
```
`silero-vad` is installed without dependencies: only its ONNX model is used, through onnxruntime, without torch.

## Keys
Keys go in environment variables, or in `%USERPROFILE%\.contexthelper\secrets.env` as `NAME=value` lines
(the environment wins). Nothing is stored in the repo.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | speech recognition (`gpt-transcribe`) |

Claude runs only through the Claude Code CLI on the personal subscription; there is no Anthropic API key.
