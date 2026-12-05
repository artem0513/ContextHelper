import re

import pytest

from contexthelper import prompts


@pytest.mark.parametrize("text, expected", [
    ("SAY: We retry twice.\nWHY: gateway timeouts\nSOURCE: log", ("We retry twice.", "gateway timeouts", "log")),
    ("Let me check.\n\nSAY: Yes, it is merged.\nWHY: PR 12 merged\nSOURCE: code\nThanks!",
     ("Yes, it is merged.", "PR 12 merged", "code")),
    ("**SAY:** Да, тесты прошли.\n**WHY:** CI зелёный\n**SOURCE:** Code", ("Да, тесты прошли.", "CI зелёный", "code")),
    ("- SAY: \"Quoted line\"\n- WHY: x\n- SOURCE: none", ("Quoted line", "x", "none")),
    ("SAY: -\nWHY: nothing to add\nSOURCE: none", ("", "nothing to add", "none")),
    ("SAY: —", ("", "", "none")),
    ("SAY: Two lines\nof text.\nWHY: because\nSOURCE: log/code", ("Two lines of text.", "because", "log")),
    ("SAY: only the line", ("only the line", "", "none")),
    ("WHY: no say here\nSOURCE: code", ("", "no say here", "code")),
    ("say: lower case\nwhy: ok\nsource: LOG.", ("lower case", "ok", "log")),
    ("SAY: first\nSAY: second\nWHY: w\nSOURCE: code", ("first", "w", "code")),
    ("SAY: x\nSOURCE: the decision log", ("x", "", "log")),
    ("SAY: x\nSOURCE: unknown", ("x", "", "none")),
    ("Just a plain answer.", ("Just a plain answer.", "", "none")),
    ("-", ("", "", "none")),
    ("", ("", "", "none")),
])
def test_parse_hint_is_tolerant(text, expected):
    assert prompts.parse_hint(text) == expected


GLOSSARY = '{"names": ["Maria", "maria", " Ivan "], "tickets": ["PROJ-142"], "terms": ["OrderService.cancelOrder", 7]}'


@pytest.mark.parametrize("text", [
    f"Cheat sheet\nGLOSSARY: {GLOSSARY}",
    f"Cheat sheet\n**GLOSSARY:** {GLOSSARY}\nThat's all.",
    f"Cheat sheet\n```json\nGLOSSARY: {GLOSSARY}\n```",
    "Cheat sheet\nGLOSSARY:\n" + GLOSSARY.replace(", ", ",\n  "),
    f"See GLOSSARY below.\nGLOSSARY: {{broken\nGLOSSARY: {GLOSSARY}",
])
def test_parse_glossary_finds_the_block(text):
    assert prompts.parse_glossary(text) == {"names": ["Maria", "Ivan"], "tickets": ["PROJ-142"],
                                            "terms": ["OrderService.cancelOrder"]}


@pytest.mark.parametrize("text", ["", "no glossary", "GLOSSARY: {not json}", 'GLOSSARY: {"names": "Maria"}'])
def test_parse_glossary_without_a_valid_block_is_empty(text):
    assert prompts.parse_glossary(text) == {"names": [], "tickets": [], "terms": []}


def test_without_glossary_keeps_the_cheat_sheet_only():
    assert prompts.without_glossary(f"## PROJ-142\n- done\n\nGLOSSARY: {GLOSSARY}\n") == "## PROJ-142\n- done"
    assert prompts.without_glossary(f"## A\n```json\nGLOSSARY: {GLOSSARY}\n```\n") == "## A"
    assert prompts.without_glossary("## A\n- b\n") == "## A\n- b"


def test_prepare_states_the_brief_glossary_and_meeting_rules():
    text = prompts.prepare("Sprint review", "en", "D:/work/.contexthelper/decisions.md")
    for part in ['"Sprint review"', "git diff main...<branch>", "D:/work/.contexthelper/decisions.md",
                 "do not load the whole file", "PR open or merged", "E2E", "Open questions",
                 'GLOSSARY: {"names": [...], "tickets": [...], "terms": [...]}', "git show <commit> -- <file>",
                 "git blame", "current code", '"log"', '"code"', "SAY:", "WHY:", "SOURCE: log | code | none",
                 '"SAY: -"', "Never edit", "never contact anything outside", "without -C, cd, pipes",
                 "one command per call", "cheat sheet in English"]:
        assert part in text
    order = [text.index(p) for p in ("1. the decision log", "2. `git show", "3. the current code", "4. `git blame`")]
    assert order == sorted(order)
    assert "cheat sheet in Russian" in prompts.prepare("Daily", "auto")
    assert prompts.DEFAULT_DECISION_LOG in prompts.prepare("Daily", "auto")
    assert "The call is in English." in prompts.rules("en")
    assert "Russian, Ukrainian or English (it may switch between them)" in prompts.rules("auto")


def test_turn_activated_and_hard_carry_the_transcript():
    block = "[them 12:03:05] Why two retries?\n[me 12:03:09] Because of the gateway"
    turn = prompts.turn(block, "question")
    assert block in turn and "a question was asked" in turn and "language of the conversation" in turn
    assert "(no new speech)" in prompts.turn("", "hotkey")
    assert "what do I answer" in prompts.turn("", "hotkey")
    activated = prompts.activated(block, "- they discussed the release")
    assert block in activated and "- they discussed the release" in activated and "SAY: -" in activated
    assert "(nothing earlier)" in prompts.activated(block, "")
    assert block in prompts.hard(block) and "SAY/WHY/SOURCE" in prompts.hard(block)


def test_manual_prompt_carries_the_note_and_reads_the_screenshot_first():
    block = "[them 12:03:05] Look at line 12"
    text = prompts.manual("Андрей спрашивает: почему?", 1, block, "- they discussed the release")
    assert text.startswith("The owner typed a note during the call and attached 1 screenshot from the call to this "
                           "message")
    for part in (block, "Андрей спрашивает: почему?", "- they discussed the release", "file name", "function",
                 "highlighted or asked-about line", "error text", "what is missing", "SAY/WHY/SOURCE",
                 "language of the conversation"):
        assert part in text
    order = [text.index(p) for p in ("first read what is visible", "Grep for the exact text", "decision log",
                                     "`git log` and `git blame`")]
    assert order == sorted(order)
    plain = prompts.manual("why?", 0, "")
    assert "screenshot" not in plain and "(no new speech)" in plain and "Summary of the earlier" not in plain
    assert "attached 2 screenshots" in prompts.manual("", 2, block)
    assert "(no text, see the screenshots)" in prompts.manual("", 2, block)


def test_filter_and_passive_summary_prompts():
    check = prompts.filter_check("[them] hi", ["Artem"], ["PROJ-142"])
    assert "YES or NO" in check and "Artem" in check and "PROJ-142" in check and "[them] hi" in check
    assert "[them] long talk" in prompts.passive_summary("[them] long talk")
    assert prompts.filter_passed("YES") and prompts.filter_passed("Yes.") and prompts.filter_passed("maybe")
    assert not prompts.filter_passed("NO") and not prompts.filter_passed(" no.") and not prompts.filter_passed("**NO**")


def test_summary_prompt_has_the_sections_and_the_full_transcript():
    text = prompts.summary("[them 12:00:00] We agreed to ship on Friday")
    for section in ("## Decisions", "## What to change", "## What I promised", "## Open questions",
                    "## Quotes on disputed points", "who decided", "Ticket, file", "Verbatim"):
        assert section in text
    assert text.endswith("The full transcript of the call, verbatim:\n[them 12:00:00] We agreed to ship on Friday")
    assert prompts.summary("").endswith("verbatim:\n(no speech)")


def test_prompts_are_engine_neutral():
    texts = [prompts.prepare("x", "en"), prompts.prepare("x", "auto"), prompts.turn("a", "pause"),
             prompts.activated("a", "b"), prompts.passive_summary("a"), prompts.filter_check("a"),
             prompts.summary("a"), prompts.hard("a"), prompts.manual("a", 1, "b", "c")]
    for text in texts:
        assert not re.search(r"cl" r"aude|co" r"dex|op" r"us|son" r"net|hai" r"ku|--\w", text, re.I)
