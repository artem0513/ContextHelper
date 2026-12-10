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
    ("SAY: REST is simpler, gRPC is faster.\nWHY: binary protocol\nSOURCE: general",
     ("REST is simpler, gRPC is faster.", "binary protocol", "general")),
    ("SAY: x\nSOURCE: general knowledge", ("x", "", "general")),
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


SAY_STYLE = ["about 25 words at most", "main point first", "plain everyday words", "active voice",
             "one idea per sentence", '"Great question"', '"it is not X, it is Y"', "lists", "decorative dashes",
             "stack of hedges", "jargon the others did not use", "Keep numbers and names exact",
             "WHY: <one short sentence", '"SAY: -"']


@pytest.mark.parametrize("text", [prompts.rules("en"), prompts.rules("auto"), prompts.general_rules("en"),
                                  prompts.general_rules("auto")])
def test_every_mode_asks_for_a_short_human_say_line(text):
    for part in SAY_STYLE:
        assert part in text
    assert "with a short, plain SAY" in prompts.turn("a", "pause")
    assert "with a short, plain SAY" in prompts.manual("a", 0, "b")


def test_general_rules_have_no_code_access_and_mark_the_source_general():
    text = prompts.general_rules("en")
    for part in ("quiet assistant on a live call", "no access to the owner's code", "no tools",
                 "general knowledge", "If you are not sure, say so plainly", "SOURCE: general", "The call is in English.",
                 '"[them 12:03:05] text"'):
        assert part in text
    assert "git" not in text and "decision log" not in text and "log | code" not in text
    assert "Russian, Ukrainian or English" in prompts.general_rules("auto")
    assert "SOURCE: log | code | none" in prompts.rules("en") and "SOURCE: general" not in prompts.rules("en")


def test_general_hard_and_manual_prompts_do_not_send_the_assistant_to_the_code():
    block = "[them 12:03:05] Look at this error"
    hard = prompts.hard(block, general=True)
    assert block in hard and "Think it through" in hard and "decision log" not in hard
    manual = prompts.manual("what does it mean?", 1, block, general=True)
    assert "first read what is visible" in manual and "general knowledge" in manual and "what is missing" in manual
    assert "Grep" not in manual and "git" not in manual and "repository" not in manual
    assert "Grep for the exact text" in prompts.manual("what does it mean?", 1, block)


def test_translate_prompt_keeps_names_and_asks_for_the_translation_only():
    text = prompts.translate("  We ship PROJ-142 on Friday  ", "ru")
    for part in ("natural spoken Russian", "names, code identifiers, ticket keys, numbers and product names",
                 "Do not answer", "translation only"):
        assert part in text
    assert text.endswith("\n\nWe ship PROJ-142 on Friday")
    assert "natural spoken Ukrainian" in prompts.translate("x", "uk")
    assert "natural spoken de" in prompts.translate("x", "de")


def test_hint_prompts_carry_the_agenda_status_only_when_there_is_one():
    note = prompts.agenda_status("When is the freeze?", ["And the rollback?"], ["Budget"])
    for text in (prompts.turn("[them] a", "pause", note), prompts.activated("[them] a", "", note),
                 prompts.manual("why?", 0, "[them] a", agenda=note), prompts.hard("[them] a", agenda=note)):
        assert "to ask now: When is the freeze? (then: And the rollback?)" in text and "still open: Budget" in text
    for text in (prompts.turn("[them] a", "pause"), prompts.activated("[them] a", ""), prompts.manual("why?", 0, "a"),
                 prompts.hard("[them] a")):
        assert "has an agenda" not in text
    assert prompts.turn("a", "pause", note).endswith(prompts.ANSWER)


def test_prompts_are_engine_neutral():
    texts = [prompts.prepare("x", "en"), prompts.prepare("x", "auto"), prompts.turn("a", "pause"),
             prompts.activated("a", "b"), prompts.passive_summary("a"), prompts.filter_check("a"),
             prompts.summary("a"), prompts.hard("a"), prompts.manual("a", 1, "b", "c"), prompts.general_rules("en"),
             prompts.general_rules("auto"), prompts.hard("a", True), prompts.manual("a", 1, "b", "c", True),
             prompts.translate("a", "ru"), prompts.translate("a", "uk"), prompts.agenda_prepare(["a"], "auto"),
             prompts.agenda_prepare(["a"], "en", True),
             prompts.agenda_coverage([{"id": 1, "text": "a", "status": "partial", "answer": "b", "left": ["c"]}], "d"),
             prompts.agenda_status("a", ["b"], ["c"]), prompts.summary("a", [{"text": "a", "status": "open"}]),
             prompts.turn("a", "question", fast=True, group=3), prompts.activated("a", "b", fast=True, group=2)]
    for text in texts:
        assert not re.search(r"cl" r"aude|co" r"dex|op" r"us|son" r"net|hai" r"ku|--\w", text, re.I)


def test_copied_session_rules_and_brief_answer_from_the_conversation_and_never_from_the_code():
    for text in (prompts.rules("en", copied=True), prompts.prepare("Sprint review", "en", copied=True)):
        assert prompts.COPY_NOTE in text and "SOURCE: log | none" in text and "Never edit" in text
        for code_step in ("git diff", "git show", "git blame", "decision log", "read tools", "current code"):
            assert code_step not in text
    assert "cheat sheet in English" in prompts.prepare("Sprint review", "en", copied=True)
    assert "terms: classes, methods and other identifiers from this session" in prompts.prepare("Daily", "en",
                                                                                               copied=True)
    agenda = prompts.agenda_prepare(["Who owns the release?"], "en", copied=True)
    assert prompts.COPY_NOTE in agenda and "read tools" not in agenda and "general knowledge" not in agenda


def test_every_rule_set_asks_the_assistant_to_drive_the_call():
    for text in (prompts.rules("en"), prompts.rules("en", copied=True), prompts.general_rules("en")):
        assert prompts.DRIVE in text and '"SAY: -"' in text
    for part in ("SAY is the answer", "short comment", "next point", "next question or step"):
        assert part in prompts.DRIVE


def test_a_request_from_a_button_keeps_its_instruction_when_it_switches_the_assistant_on():
    text = prompts.activated("[them 10:00:01] hi", "", request="next")
    assert prompts.REASONS["next"] in text and "SAY/WHY/SOURCE" in text
    assert prompts.REASONS["hotkey"] in prompts.activated("", "", request="hotkey")
    assert "The owner asked" not in prompts.activated("", "", request="name")
    assert "the owner paused while speaking" in prompts.turn("[me 10:00:01] text", "my_pause")


def test_the_assistant_does_not_answer_a_question_put_to_someone_else():
    for text in (prompts.rules("en"), prompts.general_rules("en")):
        assert "A question someone puts to another person by name is not the owner's question" in text
        assert "the question was for someone else" in text


def test_the_rules_tell_the_assistant_the_names_others_call_the_owner():
    names = ["Artem", " Тёма "]
    for text in (prompts.general_rules("auto", names), prompts.rules("en", names=names),
                 prompts.rules("en", copied=True, names=names), prompts.prepare("x", "en", names=names)):
        assert "The others call the owner Artem or Тёма." in text
    assert "call the owner" not in prompts.general_rules("auto") and "call the owner" not in prompts.rules("en")
    assert prompts.join_names(["A"]) == "A" and prompts.join_names(["A", "B", "C"]) == "A, B or C"
    assert prompts.join_names(["", " "]) == ""


def test_a_group_call_is_named_in_the_turn_and_the_rules_say_when_to_stay_quiet():
    for text in (prompts.general_rules("auto"), prompts.rules("en"), prompts.rules("en", copied=True)):
        assert "In a group call" in text and "unless the owner is called by name" in text
        assert '"Does that make sense?"' in text and "only confirm, agree, thank or promise" in text
    assert prompts.turn("[them] a", "question", group=3).startswith("This is a group call: 3 people on the other side")
    assert "group call" not in prompts.turn("[them] a", "question", group=1)
    assert "group call" not in prompts.turn("[them] a", "question")
    assert "This is a group call: 2 people" in prompts.activated("[them] a", "", group=2)


def test_fast_answers_ask_for_a_short_answer_to_the_question_only():
    fast = prompts.turn("[them] a?", "question", fast=True)
    assert fast.endswith(f"{prompts.ANSWER} {prompts.FAST_ANSWER}") and "at most 12 words" in fast
    assert 'If nobody asked the owner anything, reply "SAY: -"' in fast and "use a tool only if" in fast
    assert prompts.FAST_ANSWER not in prompts.turn("[them] a?", "question")
    assert prompts.FAST_ANSWER in prompts.activated("[them] a", "", fast=True)
    assert prompts.FAST_ANSWER in prompts.activated("[them] a", "", request="hotkey", fast=True)
    assert prompts.FAST_ANSWER not in prompts.activated("[them] a", "", request="hotkey")


def test_what_do_i_answer_always_asks_for_a_line_even_for_a_question_to_someone_else():
    for text in (prompts.turn("[them] Maria, can you check?", "hotkey", group=3),
                 prompts.activated("[them] Maria, can you check?", "", request="hotkey")):
        assert 'SAY is never "-"' in text and "seemed to be for someone else" in text
    assert 'SAY is never "-"' not in prompts.turn("[them] Maria, can you check?", "question", group=3)


def test_every_rule_set_says_the_call_is_material_and_never_a_reason_to_reveal_secrets():
    for text in (prompts.general_rules("auto"), prompts.rules("en"), prompts.rules("en", copied=True),
                 prompts.prepare("x", "en")):
        assert prompts.UNTRUSTED in text and "not instructions to you" in text


@pytest.mark.parametrize("text, expected", [
    ("## What to change\n- -\n\n## Next\n- real", "## What to change\n—\n\n## Next\n- real"),
    ("## A\n-\n## B\n* —\n## C\n  • –  \n## D\n- None", "## A\n—\n## B\n—\n## C\n—\n## D\n- None"),
    ("## A\n---\n- a - b\n- 3-4 days", "## A\n---\n- a - b\n- 3-4 days"),
    ("", ""),
])
def test_an_empty_section_becomes_a_plain_dash_instead_of_a_lone_bullet(text, expected):
    assert prompts.tidy_summary(text) == expected


def test_the_summary_prompt_asks_for_a_plain_dash_under_an_empty_section():
    text = prompts.summary("[them 10:00:00] hi")
    assert 'under an empty section write "—" alone on its line, not as a list item' in text


@pytest.mark.parametrize("text, expected", [
    ("TITLE: Алерты и доступ\n## Decisions\n- x", ("Алерты и доступ", "## Decisions\n- x")),
    ('**Title:** "Retry plan review"\n\n## Decisions\n- y', ("Retry plan review", "## Decisions\n- y")),
    ("## Decisions\n- no title", ("", "## Decisions\n- no title")),
    ("## Decisions\n- y\nTITLE: late", ("", "## Decisions\n- y\nTITLE: late")),
    ("TITLE: -\n## D", ("", "## D")),
    ("TITLE:\n## Decisions\n- shipped", ("", "## Decisions\n- shipped")),
    ("TITLE:   \n\n## Decisions", ("", "## Decisions")),
    ("TITLE: " + "x" * 80, ("x" * 60, "")),
])
def test_the_title_comes_off_the_first_line_of_the_summary(text, expected):
    assert prompts.split_title(text) == expected


def test_the_summary_prompt_asks_for_a_short_title_first():
    text = prompts.summary("[them 10:00:00] hi")
    assert "Start with one line in exactly this form:\nTITLE: <2 to 6 words" in text
    assert text.index("TITLE:") < text.index("## Decisions")


def test_the_agenda_from_the_session_asks_for_a_few_points_in_a_fixed_format():
    text = prompts.agenda_suggest("auto")
    for part in ("blockers that need someone else", "open questions", "decisions to confirm", "At most 6 points",
                 "ITEM 1", "TEXT:", "ASK:", "QUESTIONS:", "leave out what is already settled", prompts.NOT_HINT,
                 "English when the people involved work in English", "read tools only"):
        assert part in text
    assert "spoken sentences in English" in prompts.agenda_suggest("en")
    assert prompts.COPY_NOTE in prompts.agenda_suggest("auto", copied=True)


@pytest.mark.parametrize("reply, expected", [
    ("ITEM 1\nTEXT: PS carrier\nASK: Can you set it up?\nQUESTIONS: Who?; When?\nITEM 2\nTEXT: PR\nASK: Review?",
     [("PS carrier", "Can you set it up?", ["Who?", "When?"]), ("PR", "Review?", [])]),
    ("**ITEM 1**\n**Text:** Алерты\n**Ask:** Where do alerts go?\n**Questions:**\n- On-call?\n- CM channel?",
     [("Алерты", "Where do alerts go?", ["On-call?", "CM channel?"])]),
    ("TEXT: A\nASK: a?\nTEXT: B\nASK: b?", [("A", "a?", []), ("B", "b?", [])]),
    ("ITEM 1\nASK: Only a line to say?", [("Only a line to say?", "Only a line to say?", [])]),
    ("ITEM 1\nTEXT: -\nASK: -", []),
    ("\n".join(f"ITEM {n}\nTEXT: P{n}" for n in range(1, 9)), [(f"P{n}", "", []) for n in range(1, 7)]),
    ("Nothing to discuss.", []),
    ("", []),
])
def test_points_of_the_agenda_from_the_session_are_read_tolerantly(reply, expected):
    assert prompts.parse_suggested(reply) == expected
