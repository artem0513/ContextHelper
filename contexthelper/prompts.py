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
    "next": 'the owner pressed "what should I ask next": SAY is the one question the owner should ask now to move the '
            "call forward: an open question from the owner's list if one fits, otherwise the most useful follow-up on "
            "what was just said; WHY says what it clears up",
    "my_pause": "the owner paused while speaking: if they are explaining something, SAY is the next point they can "
                'make; if they have just asked the others something, reply "SAY: -"',
}
REQUESTS = ("hotkey", "next")
DRIVE = """- Help the owner drive the call, not only answer questions. When someone asks the owner something, SAY is the answer. When the others discuss something the owner can add to (a fact, a risk, a decision, their own experience), SAY is that short comment. When the owner is explaining something and pauses, SAY is the next point. When a topic winds down or nobody speaks, SAY is the next question or step.
- Several people may speak as "them". A question someone puts to another person by name is not the owner's question: reply "SAY: -" and name in WHY who was asked, unless the owner has something important to add, and then SAY is that addition, not an answer in their place.
- Reply "SAY: -" with WHY and SOURCE as usual only when the owner should stay quiet right now: someone else is in the middle of a thought, the question was for someone else, or the owner has just asked something and waits for the answer."""
GLOSSARY_KEYS = ("names", "tickets", "terms")
GENERAL_SOURCE = "general"
SOURCES = ("log", "code", GENERAL_SOURCE)
TRANSLATION_LANGUAGES = {"ru": "Russian", "uk": "Ukrainian"}
NOTHING = {"", "-", "—", "–", "none", "n/a"}
FIELD = re.compile(r"^[\s>*_#`-]*(say|why|source)[\s*_`]*:[\s*_`]*(.*)$", re.I)
EDGE_MARKS = " \t\"'«»“”*`"
TRANSCRIPT_LINES = ('- I will send you the transcript of a live call as it builds up. Lines look like "[them 12:03:05] '
                    'text": "me" is the owner, "them" is everyone else. A "them" line can carry a voice label or a '
                    'name after "them" ("[them Voice 2 12:03:05]", "[them Santiago 12:03:05]"): the same label is the '
                    'same person. Only the owner sees your answers.')
ANSWER = "Answer in the language of the conversation, in the SAY/WHY/SOURCE format, with a short, plain SAY."
COPY_NOTE = ("This conversation was copied from another computer: the project's files and git history are not on "
             "this computer. Do not read files or run commands; answer from what this conversation already contains.")
NOT_HINT = "Do not use the SAY/WHY/SOURCE format for this answer."
AGENDA_ITEM = re.compile(r"^[\s>*_#`-]*item[\s*_`#]*(\d+)", re.I)
AGENDA_FIELD = re.compile(r"^[\s>*_#`-]*(?:\d+[.)]\s*)?(ask|criteria)[\s*_`]*:[\s*_`]*(.*)$", re.I)
CHECK_FIELD = re.compile(r"^[\s>*_#`-]*(status|answer|follow[\s_-]?up)[\s*_`]*:[\s*_`]*(.*)$", re.I)
POINT_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")
MAX_CRITERIA = 3
ANSWERED, PARTIAL, NOT_YET = "answered", "partial", "not_yet"
CHOICE_MARK = "|"
STATUS_CHOICES = f" {CHOICE_MARK} ".join((ANSWERED, PARTIAL, NOT_YET))
AGENDA_STATUS_WORDS = {"open": "not asked", "current": "not answered yet", "partial": "partly answered",
                       "answered": "answered", "skipped": "skipped"}


def answer_format(sources: str) -> str:
    return f"""- Reply to every transcript message in exactly this format and nothing else:
SAY: <what the owner can say out loud right now>
WHY: <one short sentence for the owner: the reason or the fact behind SAY>
SOURCE: {sources}
- SAY is what a calm colleague would say out loud in the call: one or two short sentences, about 25 words at most. Put the main point first. Use plain everyday words and the active voice, one idea per sentence.
- In SAY, do not open with filler such as "Great question" or "Good point", do not build a sentence on a contrast like "it is not X, it is Y", and do not use lists, decorative dashes or a stack of hedges. Do not use jargon the others did not use. Keep numbers and names exact.
{DRIVE}"""


def rules(language_mode: str, decision_log: str = DEFAULT_DECISION_LOG, copied: bool = False) -> str:
    language = CALL_LANGUAGES.get(language_mode, CALL_LANGUAGES["auto"])
    if copied:
        return f"""Meeting rules (they apply to every message from now on):
- You are a read-only copy of the owner's working session. {COPY_NOTE} Never edit, create or delete anything, and never contact anything outside (no messages, tickets or web requests).
{TRANSCRIPT_LINES}
- The call is in {language}. Answer in the language the conversation is in at that moment; keep names of code, tickets and terms exactly as in this session.
- Mark the source of every answer: "log" if it comes from what was decided or done in this session, "none" otherwise.
{answer_format("log | none")}
- Do not invent facts. If this session does not show something, say so in WHY and keep SAY careful."""
    return f"""Meeting rules (they apply to every message from now on):
- You are a read-only copy of the owner's working session. Use only the file search and read tools and the commands git diff, git log, git show and git blame. Never edit, create or delete files, never commit, never run any other command, and never contact anything outside (no messages, tickets or web requests).
- Run each git command on its own, from the project folder: plain `git diff ...`, `git log ...`, `git show ...` or `git blame ...`, one command per call, without -C, cd, pipes, redirection or chaining with ; && ||. Anything else is refused.
{TRANSCRIPT_LINES}
- The call is in {language}. Answer in the language the conversation is in at that moment; keep names of code, tickets and terms exactly as in the code.
- For a question about code, look for the answer in this order:
  1. the decision log {decision_log}: search it for the file and method name and read only the matching lines;
  2. `git show <commit> -- <file>` for the commit that changed it;
  3. the current code;
  4. `git blame` and `git log` for neighbouring code the owner did not touch.
- Mark the source of every answer: "log" if it comes from the decision log or from what was decided in this session, "code" if it comes from the code or the git history, "none" otherwise.
{answer_format("log | code | none")}
- Do not invent facts. If you could not check something, say so in WHY and keep SAY careful."""


def general_rules(language_mode: str) -> str:
    language = CALL_LANGUAGES.get(language_mode, CALL_LANGUAGES["auto"])
    return f"""Meeting rules (they apply to every message from now on):
- You are a quiet assistant on a live call. You help the owner answer.
- You have no access to the owner's code, files or notes, and you have no tools. Answer from general knowledge.
{TRANSCRIPT_LINES}
- The call is in {language}. Answer in the language the conversation is in at that moment; keep names and terms exactly as they were said.
{answer_format(GENERAL_SOURCE)}
- If you are not sure, say so plainly in WHY and keep SAY careful. Do not invent facts, numbers or names."""


def prepare(meeting_name: str, language_mode: str, decision_log: str = DEFAULT_DECISION_LOG,
            copied: bool = False) -> str:
    language = BRIEF_LANGUAGES.get(language_mode, BRIEF_LANGUAGES["auto"])
    if copied:
        steps = f"""First write a cheat sheet in {language} for every ticket in progress in this session, from what this conversation already contains:
1. What changed: files and methods.
2. Why: what was decided in this session.
3. Status: PR open or merged, the ticket, which tests and E2E checks were run and which were not.
4. Open questions and risks the others may ask about.
Short bullet points, names exactly as in the code. {COPY_NOTE}"""
    else:
        steps = f"""First write a cheat sheet in {language} for every ticket in progress in this session:
1. What changed: files and methods, from `git diff main...<branch>` (use the repository's base branch if it is not main).
2. Why: search the decision log {decision_log} for those files, methods and ticket keys and read only the matching lines; do not load the whole file. Add what was decided in this session.
3. Status: PR open or merged, the ticket, which tests and E2E checks were run and which were not.
4. Open questions and risks the others may ask about.
Short bullet points, names exactly as in the code. Use only the read tools and git diff, git log, git show and git blame."""
    return f"""The owner is about to join a live call: "{meeting_name}". This is a read-only copy of their working session; during the call you will prompt them with what to say.

{steps}

End the cheat sheet with one line in exactly this form:
GLOSSARY: {{"names": [...], "tickets": [...], "terms": [...]}}
names: colleagues' names from this session; tickets: ticket keys; terms: classes, methods and other identifiers from {"this session" if copied else "the diffs"}.

{rules(language_mode, decision_log, copied)}"""


def with_agenda(text: str, agenda: str) -> str:
    return f"{agenda}\n\n{text}" if agenda else text


def turn(transcript_block: str, reason: str, agenda: str = "") -> str:
    why = REASONS.get(reason, reason)
    body = transcript_block.strip() or "(no new speech)"
    return f"New transcript since the last message ({why}):\n{body}\n\n{with_agenda(ANSWER, agenda)}"


def activated(context_block: str, passive_summary: str, agenda: str = "", request: str = "") -> str:
    if request in REQUESTS:
        answer = f"The owner asked for this answer: {REASONS[request]}. {ANSWER}"
    else:
        answer = ('Answer in the language of the conversation, in the SAY/WHY/SOURCE format ("SAY: -" if the owner '
                  'does not need to say anything yet).')
    return f"""You are now following the call live: the owner's name or topic came up, the owner started talking, or the owner switched you on.

Summary of the earlier part of the call:
{passive_summary.strip() or "(nothing earlier)"}

The last minutes, verbatim:
{context_block.strip() or "(no speech yet)"}

{with_agenda(answer, agenda)}"""


def manual(note: str, images: int, transcript_block: str, passive_summary: str = "", general: bool = False,
           agenda: str = "") -> str:
    shots = f"{images} screenshot{'' if images == 1 else 's'}"
    attached = (f" and attached {shots} from the call to this message (for example a shared screen with a diff or "
                "code)" if images else "")
    earlier = (f"Summary of the earlier part of the call:\n{passive_summary.strip()}\n\n"
               if passive_summary.strip() else "")
    if general:
        reading = """
For each screenshot: first read what is visible: the text, the code, any error message, the highlighted or asked-about part. Answer from what you see and from general knowledge. If a screenshot is unreadable or does not show what the note asks about, say in WHY what is missing."""
    else:
        reading = """
For each screenshot: first read what is visible: the file name, the function, the highlighted or asked-about line, any error text. Then find it in the repository: Grep for the exact text of that line, then search the decision log for that file and function, then `git log` and `git blame` on that file. If a screenshot is unreadable or does not show what the note asks about, say in WHY what is missing."""
    return f"""The owner typed a note during the call{attached}. Answer what the note asks; the transcript is the context.

{earlier}New transcript since the last message:
{transcript_block.strip() or "(no new speech)"}

The owner's note:
{note.strip() or "(no text, see the screenshots)"}
{reading if images else ""}
{with_agenda(ANSWER, agenda)}"""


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


def agenda_lines(items: list[dict] | tuple) -> str:
    lines = []
    for item in items:
        status = AGENDA_STATUS_WORDS.get(item["status"], item["status"])
        answer = f": {item['answer']}" if item.get("answer") else ""
        lines.append(f"- {item['text']} ({status}{answer})")
    return "\n".join(lines)


def summary(transcript_block: str = "", agenda: list[dict] | tuple = ()) -> str:
    section = f"""## Agenda
The owner's own questions for this call, each on one line in its original wording, with its status and what the others answered. Start from these captured answers and add what the transcript says:
{agenda_lines(agenda)}
""" if agenda else ""
    return f"""The call is over. {NOT_HINT} Write the meeting summary for the owner in Markdown, in the language of the call, with exactly these sections:
## Decisions
What was decided and who decided it.
## What to change
Ticket, file, what to change.
## What I promised
What the owner promised, to whom, and by when if it was said.
## Open questions
## Quotes on disputed points
Verbatim quotes from the transcript, with speaker and time.
{section}Use only what was said in the call and what you checked; write "-" under an empty section. Read only; change nothing.

The full transcript of the call, verbatim:
{transcript_block.strip() or "(no speech)"}"""


def hard(transcript_block: str, general: bool = False, agenda: str = "") -> str:
    check = ("Think it through before you answer and say plainly what you are not sure about." if general else
             "Check the decision log and the code before you answer.")
    text = f"""The owner wants a more careful answer to this part of the call. {check} Same rules, same SAY/WHY/SOURCE format.

{transcript_block.strip() or "(no new speech)"}"""
    return f"{text}\n\n{agenda}" if agenda else text


def agenda_status(current: str, follow_up: str, waiting: list[str] | tuple) -> str:
    if not current and not waiting:
        return ""
    lines = ["The owner also has their own questions for this call. When the others have finished and nothing else "
             "needs an answer, SAY can be the next of these questions; do not force it."]
    if current:
        lines.append(f"- to ask now: {current}" + (f" (follow-up: {follow_up})" if follow_up else ""))
    if waiting:
        lines.append("- still open: " + "; ".join(waiting))
    return "\n".join(lines)


def agenda_prepare(questions: list[str] | tuple, language_mode: str, general: bool = False,
                   copied: bool = False) -> str:
    language = "English" if language_mode == "en" else "the language the owner wrote the question in"
    if general:
        source = "Use general knowledge."
    elif copied:
        source = f"Use what you know from this session and the task to make each question concrete. {COPY_NOTE}"
    else:
        source = ("Use what you know from this session, the task and the code to make each question concrete; use "
                  "only the read tools.")
    numbered = "\n".join(f"{number}. {text}" for number, text in enumerate(questions, 1))
    return f"""Before the call the owner wrote down questions they want to ask the others. {NOT_HINT} {source}

For each question write how the owner can ask it out loud, and what a complete answer must contain. Reply in exactly this format, one block per question, in the same order, and nothing else:
ITEM 1
ASK: <the question as the owner can say it: one or two short spoken sentences in {language}; plain words, names, tickets and code identifiers exact>
CRITERIA: <1 to 3 short points a complete answer must contain, separated by ";"; only what the question itself asks for, nothing extra>

The owner's questions:
{numbered}"""


def points(text: str) -> list[str]:
    return [point for point in (clean(POINT_MARK.sub("", part)) for part in text.split(";")) if point]


def parse_agenda(text: str, count: int) -> list[tuple[str, list[str]]]:
    asks = [""] * count
    criteria: list[list[str]] = [[] for _ in range(count)]
    index, field = -1, None
    for line in (text or "").splitlines():
        marker = AGENDA_ITEM.match(line)
        match = AGENDA_FIELD.match(line)
        if marker and not match:
            index, field = int(marker[1]) - 1, None
            continue
        if match:
            field, value = match[1].lower(), match[2]
            if field == "ask" and (index < 0 or (index < count and asks[index])):
                index += 1
        elif not line.strip() or field is None:
            field = None
            continue
        else:
            value = line
        if not 0 <= index < count:
            continue
        if field == "ask":
            asks[index] = clean(f"{asks[index]} {value}")
        else:
            criteria[index] += points(value)
    return [(ask if ask.lower() not in NOTHING else "", found[:MAX_CRITERIA]) for ask, found in zip(asks, criteria)]


def agenda_check(question: str, ask: str, criteria: list[str] | tuple, transcript_block: str,
                 earlier: str = "") -> str:
    needed = "; ".join(criteria) or "what the question asks"
    asked = f"\nThe owner asked it as: {ask}" if ask and ask != question else ""
    before = f"\nAn earlier check found only part of the answer: {earlier}" if earlier else ""
    return f"""You check whether the others in a live call have answered one of the owner's questions. Lines look like "[them 12:03:05] text": "me" is the owner, "them" is everyone else.

The owner's question: {question}{asked}
A good answer covers: {needed}{before}

The call since the question was asked:
{transcript_block.strip() or "(no speech)"}

Reply in exactly this format and nothing else, in the language the others speak in the transcript above:
STATUS: {STATUS_CHOICES}
ANSWER: <one line: what they answered; "-" if nothing yet>
FOLLOW_UP: <only for partial: one short question the owner can ask to get the missing part; otherwise ->
answered: the answer basically covers the question, even if a minor detail is missing. partial: an important part of what the question asks is still missing, or the answer stayed vague. not_yet: they have not answered it yet."""


def parse_check(text: str) -> tuple[str, str, str]:
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = CHECK_FIELD.match(line)
        if match:
            key = "follow_up" if match[1].lower().startswith("follow") else match[1].lower()
            value = clean(match[2])
            if not (key == "status" and CHOICE_MARK in value):
                found.setdefault(key, value)
    words = re.findall(r"[a-z]+", found.get("status", "").lower())
    status = {"answered": ANSWERED, "partial": PARTIAL, "partially": PARTIAL}.get(words[0] if words else "", NOT_YET)
    answer, follow_up = (found.get(key, "") for key in ("answer", "follow_up"))
    return (status, "" if answer.lower() in NOTHING else answer,
            "" if follow_up.lower() in NOTHING or status != PARTIAL else follow_up)


def translate(text: str, target: str) -> str:
    language = TRANSLATION_LANGUAGES.get(target, target)
    return f"""Translate this line from a live call into natural spoken {language}. Keep names, code identifiers, ticket keys, numbers and product names exactly as they are. Do not answer or comment on it. Reply with the translation only, without quotes or notes.

{text.strip()}"""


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
