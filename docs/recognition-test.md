# Step 3: recognition test

Goal: before building the live pipeline, record one real 3–5 minute call and see how `gpt-transcribe` handles it:
names, ticket keys, class/method names, Russian with English terms, latency and cost.

## Setup
- Python: the project venv `.venv\Scripts\python.exe` (3.13) with numpy, soundcard, onnxruntime and
  `silero-vad` (installed with `--no-deps`, no torch; only its ONNX model file is used).
- Key: `OPENAI_API_KEY` in the environment, or a line `OPENAI_API_KEY=...` in
  `%USERPROFILE%\.contexthelper\secrets.env` (no quotes, `#` comments allowed). The environment wins.
- Tests (no network): `.venv\Scripts\python.exe -m pytest -q`

## 1. Record a call
```
.venv\Scripts\python.exe tools\record_call.py
```
- Writes `me.wav` (default microphone) and `them.wav` (loopback of the default speaker, i.e. what you hear)
  to `%USERPROFILE%\.contexthelper\recordings\<yyyymmdd-hhmmss>\`, 16 kHz mono 16-bit. Outside the repo.
- Stop with Ctrl+C, or pass `--seconds 300`. `--list` shows the devices, `--mic` / `--speaker` pick one by part of
  its name, `--out` sets another folder.
- Use headphones. With speakers the microphone also hears the other side, and `me.wav` gets both voices.
- Tell the other participants that you record.
- The two files start within a fraction of a second of each other; they are not sample-aligned.

## 2. Glossary (optional)
A text file, one term per line, `#` for comments: names, ticket keys, class/method names.
```
Artem
PROJ-142
OrderService.cancelOrder
```
No `<` or `>` in a term: the API rejects a keyword that contains them.

## 3. Compare
```
.venv\Scripts\python.exe tools\compare_recognizers.py <recording folder> --glossary glossary.txt
```
Input: a recording folder (all `*.wav` in it; `record_call.py` prints its path), or one or more WAV files.
Other sample rates and stereo are converted (linear resampling, good enough for a test).

What it does:
1. Silero VAD (ONNX, local) cuts each file into chunks on pauses of at least `--min-pause` (0.6 s). A chunk that
   reaches `--max-chunk` (30 s) is cut at its last short gap in the second half, or at 30 s if there is none.
   Chunks with less than 0.25 s of speech are dropped; 0.2 s of padding is kept on both sides.
2. The chunks of both files are put in time order, and each chunk goes to every variant:

| Variant | Request fields |
|---|---|
| `auto` | `model`, `prompt` = previous text |
| `language ru` | + `languages[]=ru` (`--language` changes it) |
| `glossary prompt` | `prompt` = `term, term, term.` + newline + previous text (only with `--glossary`) |
| `glossary keywords` | `keywords[]` = each term, `prompt` = previous text (only with `--glossary`) |
| `faster-whisper <size>` | local, free; only if `faster_whisper` is importable (`--whisper-model`, default `small`) |

   "Previous text" is the last 200 characters (`--context-chars`) of what the same variant has produced so far,
   both speakers in time order.
3. The report `<name>-recognition-<timestamp>.md` (`call-recognition-<timestamp>.md` for several files) is written next
   to the input; `--output` sets another path. It has a summary per variant (calls, errors, mean and max latency,
   audio minutes, billed minutes, cost) and, per chunk, a table with each variant's text, language code and seconds.
   A failed call shows `ERROR: ...` in its cell and the run goes on.

Cost: `--price-per-minute` (default 0.0045 USD, unverified) times the billed minutes. Billed minutes are the
sum of `usage.seconds` from each response; every call is rounded up to whole seconds, so many short chunks cost
a little more than the audio length.

What to look at in the report:
- names, ticket keys and class/method names: which variant writes them right;
- Russian with English terms: does `auto` switch language mid-sentence, does `language ru` spell English words in Cyrillic;
- latency per chunk (the live prompter needs about 1 s);
- phrases cut in the middle (try `--min-pause 0.8`).

## Verified (2026-12-05)
`gpt-transcribe`, real requests from this machine, on a SAPI-voiced English clip:

| Question | Answer |
|---|---|
| Request | `POST https://api.openai.com/v1/audio/transcriptions`, multipart, `model=gpt-transcribe`, `file=audio.wav` (16 kHz mono PCM) → 200 |
| Response | `{"text": "...", "languages": [{"code": "en"}], "usage": {"type": "duration", "seconds": 5}}` |
| `usage.seconds` | whole seconds, rounded up (a 4.5 s clip → 5) |
| `language=ru` | accepted; English speech stayed English (not translated); response `languages` = `ru` |
| `languages[]=ru` | accepted, same result. The docs say `languages` replaces `language`; the code sends `languages[]` |
| `language` + `languages[]` together | 400: "The 'language' and 'languages' parameters cannot be used together." |
| `prompt` | accepted; "PROJ-142" instead of "PROJ 142" with a prompt naming the ticket |
| `keywords[]` | accepted; same fix |
| `response_format=verbose_json` | 400: only `json` or `text` for this model (no word timestamps) |
| Latency | 0.5–1.3 s per call for 2–6 s chunks (the first call of a run up to 1.7 s); server `openai-processing-ms` 440–670 |

Sources: https://developers.openai.com/api/docs/guides/speech-to-text and
https://developers.openai.com/api/docs/models/gpt-transcribe (list price 0.0045 USD per minute; `whisper-1`,
`gpt-4o-transcribe` and `gpt-4o-mini-transcribe` are deprecated there, shutdown 2027-02-26).

Smoke test: a 20.5 s SAPI clip (voice "Microsoft David") with "Artem", "PROJ-142", "OrderService.cancelOrder"
and "Maria". Silero cut it into 5 chunks (at the sentence pauses).

| Term | `auto` | `language ru` | `glossary prompt` | `glossary keywords` |
|---|---|---|---|---|
| PROJ-142 | PROJ142 | PROJ142 | PROJ-142 | PROJ-142 |
| OrderService.cancelOrder | order service.cancel order | order service.cancelOrder | OrderService.cancelOrder | OrderService.cancelOrder |
| Artem, Maria | right | right | right | right |

Cost of that run: 16 billed seconds per variant. A synthetic English voice only proves the wiring, not the
accuracy on a real call.

`record_call.py`: 3 s runs with `--seconds` and with Ctrl+C both wrote valid 16 kHz mono files of equal length;
with nothing playing, the loopback file is silence (soundcard fills the gap) instead of stopping.

## Not verified
- Accuracy on a real call, Russian speech, mixed Russian/English: that is what this test is for.
- The loopback with sound playing was not re-checked with this script (only silence was recorded).
- The `faster-whisper` variant: the package is not installed, so that code has never run.
- The price: 0.0045 USD per minute is the list price on the model page, not checked against a bill.
- The `prompt` length limit: the docs say a too long prompt rejects the request but give no number.
  The tool sends the glossary plus 200 characters, so a very long glossary may hit it.
- What `languages` in the response means: with `languages[]=ru` and no prompt it returned `ru` for English speech,
  with an English prompt it returned `en`. Treat it as a hint, not detection.
- Streaming (`stream=true`) and realtime transcription sessions: not tried.
