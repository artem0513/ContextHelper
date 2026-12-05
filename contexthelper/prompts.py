import json
import re

DEFAULT_DECISION_LOG = ".contexthelper/decisions.md"
CALL_LANGUAGES = {"en": "English",
                  "auto": "Russian, Ukrainian or English (it may switch between them), with English technical terms"}
BRIEF_LANGUAGES = {"en": "English", "auto": "Russian"}
REASONS = {
    "pause": "the other side paused",
    "question": "a question was asked",
    "monologue": "a long monologue is still going on",
    "hotkey": 'the owner pressed "what do I answer": give the best line for this moment, even if the question '
              "came earlier",
}
GLOSSARY_KEYS = ("names", "tickets", "terms")
SOURCES = ("log", "code")
NOTHING = {"", "-", "—", "–", "none", "n/a"}
FIELD = re.compile(r"^[\s>*_#`-]*(say|why|source)[\s*_`]*:[\s*_`]*(.*)$", re.I)
EDGE_MARKS = " \t\"'«»“”*`"


def rules(language_mode: str, decision_log: str = DEFAULT_DECISION_LOG) -> str:
    language = CALL_LANGUAGES.get(language_mode, CALL_LANGUAGES["auto"])
    return f"""Meeting rules (they apply to every message from now on):
- You are a read-only copy of the owner's working session. Use only the file search and read tools and the commands git diff, git log, git show and git blame. Never edit, create or delete files, never commit, never run any other command, and never contact anything outside (no messages, tickets or web requests).
- Run each git command on its own, from the project folder: plain `git diff ...`, `git log ...`, `git show ...` or `git blame ...`, one command per call, without -C, cd, pipes, redirection or chaining with ; && ||. Anything else is refused.
- I will send you the transcript of a live call as it builds up. Lines look like "[them 12:03:05] text": "me" is the owner, "them" is everyone else. Only the owner sees your answers.
- The call is in {language}. Answer in the language the conversation is in at that moment; keep names of code, tickets and terms exactly as in the code.
- For a question about code, look for the answer in this order:
  1. the decision log {decision_log}: search it for the file and method name and read only the matching lines;
  2. `git show <commit> -- <file>` for the commit that changed it;
  3. the current code;
  4. `git blame` and `git log` for neighbouring code the owner did not touch.
- Mark the source of every answer: "log" if it comes from the decision log or from what was decided in this session, "code" if it comes from the code or the git history, "none" otherwise.
- Reply to every transcript message in exactly this format and nothing else:
SAY: <one or two short sentences the owner can say right now>
WHY: <one short line for the owner: the reason or the fact behind it>
SOURCE: log | code | none
- If the owner does not need to say anything, reply "SAY: -" with WHY and SOURCE as usual. That is a normal answer.
- Do not invent facts. If you could not check something, say so in WHY and keep SAY careful."""


def prepare(meeting_name: str, language_mode: str, decision_log: str = DEFAULT_DECISION_LOG) -> str:
    language = BRIEF_LANGUAGES.get(language_mode, BRIEF_LANGUAGES["auto"])
    return f"""The owner is about to join a live call: "{meeting_name}". This is a read-only copy of their working session; during the call you will prompt them with what to say.

First write a cheat sheet in {language} for every ticket in progress in this session:
1. What changed: files and methods, from `git diff main...<branch>` (use the repository's base branch if it is not main).
2. Why: search the decision log {decision_log} for those files, methods and ticket keys and read only the matching lines; do not load the whole file. Add what was decided in this session.
3. Status: PR open or merged, the ticket, which tests and E2E checks were run and which were not.
4. Open questions and risks the others may ask about.
Short bullet points, names exactly as in the code. Use only the read tools and git diff, git log, git show and git blame.

End the cheat sheet with one line in exactly this form:
GLOSSARY: {{"names": [...], "tickets": [...], "terms": [...]}}
names: colleagues' names from this session; tickets: ticket keys; terms: classes, methods and other identifiers from the diffs.

{rules(language_mode, decision_log)}"""


def turn(transcript_block: str, reason: str) -> str:
    why = REASONS.get(reason, reason)
    body = transcript_block.strip() or "(no new speech)"
    return (f"New transcript since the last message ({why}):\n{body}\n\n"
            "Answer in the language of the conversation, in the SAY/WHY/SOURCE format.")


def activated(context_block: str, passive_summary: str) -> str:
    return f"""You are now following the call live: the owner's name or topic came up, the owner started talking, or the owner switched you on.

Summary of the earlier part of the call:
{passive_summary.strip() or "(nothing earlier)"}

The last minutes, verbatim:
{context_block.strip() or "(no speech yet)"}

Answer in the language of the conversation, in the SAY/WHY/SOURCE format ("SAY: -" if the owner does not need to say anything yet)."""


def manual(note: str, images: int, transcript_block: str, passive_summary: str = "") -> str:
    shots = f"{images} screenshot{'' if images == 1 else 's'}"
    attached = (f" and attached {shots} from the call to this message (for example a shared screen with a diff or "
                "code)" if images else "")
    earlier = (f"Summary of the earlier part of the call:\n{passive_summary.strip()}\n\n"
               if passive_summary.strip() else "")
    reading = ("""
For each screenshot: first read what is visible: the file name, the function, the highlighted or asked-about line, any error text. Then find it in the repository: Grep for the exact text of that line, then search the decision log for that file and function, then `git log` and `git blame` on that file. If a screenshot is unreadable or does not show what the note asks about, say in WHY what is missing.""" if images else "")
    return f"""The owner typed a note during the call{attached}. Answer what the note asks; the transcript is the context.

{earlier}New transcript since the last message:
{transcript_block.strip() or "(no new speech)"}

The owner's note:
{note.strip() or "(no text, see the screenshots)"}
{reading}
Answer in the language of the conversation, in the SAY/WHY/SOURCE format."""


def passive_summary(text: str) -> str:
    return f"""Summarize this part of a work call in at most 8 short bullet points, in the language of the call. Keep names, ticket keys, class and method names, numbers and decisions exactly as said. No introduction.

{text.strip()}"""


def filter_check(text: str, names: list[str] | tuple = (), topics: list[str] | tuple = ()) -> str:
    who = ", ".join(names) or "the owner"
    about = f" Their topics: {', '.join(topics)}." if topics else ""
    return f"""You screen a live work call for {who}.{about}
Answer YES if in this part of the call they are addressed, asked something, or their work is discussed, so they may need to answer. Otherwise answer NO. Reply with one word: YES or NO.

{text.strip()}"""


def filter_passed(answer: str) -> bool:
    return not answer.strip().strip(EDGE_MARKS).upper().startswith("NO")


def summary(transcript_block: str = "") -> str:
    return f"""The call is over. Do not use the SAY/WHY/SOURCE format for this answer. Write the meeting summary for the owner in Markdown, in the language of the call, with exactly these sections:
## Decisions
What was decided and who decided it.
## What to change
Ticket, file, what to change.
## What I promised
What the owner promised, to whom, and by when if it was said.
## Open questions
## Quotes on disputed points
Verbatim quotes from the transcript, with speaker and time.
Use only what was said in the call and what you checked; write "-" under an empty section. Read only; change nothing.

The full transcript of the call, verbatim:
{transcript_block.strip() or "(no speech)"}"""


def hard(transcript_block: str) -> str:
    return f"""The owner wants a more careful answer to this part of the call. Check the decision log and the code before you answer. Same rules, same SAY/WHY/SOURCE format.

{transcript_block.strip() or "(no new speech)"}"""


def clean(value: str) -> str:
    return " ".join(value.split()).strip(EDGE_MARKS)


def parse_hint(text: str) -> tuple[str, str, str]:
    found: dict[str, list[str]] = {}
    current = None
    for line in (text or "").splitlines():
        match = FIELD.match(line)
        if match:
            current = match[1].lower()
            if current in found:
                current = None
                continue
            found[current] = [match[2]]
        elif not line.strip():
            current = None
        elif current:
            found[current].append(line)
    say = clean(" ".join(found.get("say", [])))
    why = clean(" ".join(found.get("why", [])))
    source_line = (found.get("source") or [""])[0].lower()
    source = next((word for word in re.findall(r"[a-z]+", source_line) if word in SOURCES), "none")
    if not found:
        say = clean(text or "")
    if say.lower() in NOTHING:
        say = ""
    return say, why, source


def find_glossary(text: str) -> tuple[dict | None, int, int]:
    decoder = json.JSONDecoder()
    for match in reversed(list(re.finditer("GLOSSARY", text or "", re.I))):
        start = text.find("{", match.end())
        if start < 0:
            continue
        try:
            data, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data, match.start(), end
    return None, -1, -1


def parse_glossary(text: str) -> dict[str, list[str]]:
    data, _, _ = find_glossary(text)
    glossary = {key: [] for key in GLOSSARY_KEYS}
    for key in GLOSSARY_KEYS:
        values = data.get(key) if data else None
        if not isinstance(values, list):
            continue
        seen = set()
        for value in values:
            value = " ".join(value.split()) if isinstance(value, str) else ""
            if value and value.lower() not in seen:
                seen.add(value.lower())
                glossary[key].append(value)
    return glossary


def without_glossary(text: str) -> str:
    data, start, end = find_glossary(text)
    if data is None:
        return (text or "").strip()
    line_start = text.rfind("\n", 0, start) + 1
    if text[line_start:start].strip(" \t*_#`-") == "":
        start = line_start
    rest = text[:start] + text[end:]
    rest = re.sub(r"```[\w-]*\s*```", "", rest)
    return re.sub(r"\n{3,}", "\n\n", rest).strip()
