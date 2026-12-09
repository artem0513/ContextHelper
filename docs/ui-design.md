# UI and UX design

The app is used during a live call, often next to a video window. The person has one or two seconds to read a
line and say it. Everything in the design serves that moment.

## Principles
1. **Glanceable.** The line to say is the hero of the live screen. Everything else is smaller and quieter.
2. **A flow, not tabs.** Start → Live → Summary. Each screen has one primary action.
3. **Calm until it matters.** Neutral colours by default. Amber means "your topic came up". Red is used only for
   "you are being asked".
4. **Small footprint.** A mini prompter window can float on top of the call, showing only the line.
5. **Keyboard first.** The main actions have hotkeys, shown in tooltips and in the footer.
6. **Say what happens.** Status and errors are short human sentences in one place, never a wall of red text.

References: live-suggestion overlays (Cluely, Final Round AI) for the floating prompter, and post-call notepads
(Granola) for the summary screen; Windows 11 Fluent guidance for the type ramp, spacing and controls.

## Screens

### 1. Start
- Header: app icon and name on the left; **Settings** (gear) on the right.
- "What is this meeting about?" as a segmented control: **My work** (fork a working session) or
  **General** (no session: the assistant answers from general knowledge and cannot see code).
- My work: a search field and the session list grouped by project (project rows bold with a count; session
  rows with the title, a muted project chip and a friendly time; the selected row has an accent tint and an
  accent bar on the left). "Show headless sessions" stays as a small option under the list, next to a small
  ghost button "Import from another computer…" (a file dialog for a session transcript; the session is then
  selected, under the group "From another computer", and a success banner names it).
- Meeting name (placeholder from the session title, or "General meeting").
- **Agenda**: a plain text field, "Questions I want to ask, one per line (optional)", 3 lines high (2 when the
  window is small), for My work and General. The text is remembered per working session (General has its own) in
  `ui_state`; picking another session shows that session's agenda.
- Mode as a segmented control: **Defend my code** (strong model, default) / **Normal** (faster, cheaper).
- Audio as a drop-down: "System sound + microphone" or "Test with WAV files…" (the file fields appear only then).
- Bottom bar: primary **Prepare & start** (prepares the brief and the agenda, then starts listening), secondary
  **Start without context** (starts a General meeting at once: no session is forked, the name defaults to
  "General meeting", the agenda you typed is kept). For General the button is
  **Start**; with an agenda it prepares the questions in one turn. A muted line names the model and the
  subscription limit when known.
- The last choices (kind, mode, audio, session, agendas) are remembered.

### 2. Live
- The top bar shows which context the assistant uses: a chip "Context: <session>" (tooltip: the session and
  its folder) or "No context" for a General meeting.
- Top bar: a live dot (red while listening, grey when stopped) and "Listening", the meeting name, an elapsed
  timer, a **Passive / Active** pill (click to switch), a usage chip ("3 turns · 7-day limit 34%"), a
  **Mini** button, and a "⋯" menu: Brief, Start over (new fork), Open meeting folder.
- Hero card:
  - a small "SAY" label, then the line in large type (up to three lines), then "why" in one muted line and a
    source chip: "From the decision log", "From the code" or "General knowledge";
  - states: idle ("Listening… I'll suggest what to say as the call goes"), thinking (a subtle progress bar and
    "Thinking…" with the streamed text), attention (amber border), asked (red border, a short pulse and a
    banner "You are being asked — <topic>" above the card), error (an inline banner with one action).
- Action row: **What do I answer?** (tonal primary, shows the hotkey), **What to ask next?**, **Strong model**,
  **Not for me**. When the row does not fit the window, the last three show only their icons (tooltips name them).
- **Translate** toggle and a language pill right after it (in the top bar, next to the Passive/Active pill): the
  pill shows "RU" or "UA" with a chevron and opens a small menu, **Russian** / **Українська**; the choice is
  remembered. When on, each English line of the other side gets a translation right under it, and the SAY line
  keeps its English text (you say it in the language of the call) with its translation under it. A new language
  applies to new lines; lines still waiting are dropped.
  - The translation is a tinted block, not small grey text: accent-tint background, 8 px radius, a 3 px accent
    bar on the left, a small "RU" or "UA" pill at the start (the language of that block), normal-size body text in
    the normal text colour. It reads easily and is clearly not the original.
  - While a line is being translated, the block shows a short shimmer with "Translating…".
  - Translations are shown on screen only. Copy and Save always give the transcript in the original language.
- Echo hint: when the microphone keeps hearing the call (three repeated lines removed), an info banner with a
  headphones icon says "Your microphone hears the call. Duplicates are removed; headphones give cleaner results."
  It shows once per meeting; × hides it.
- **Agenda** panel (only when the meeting has an agenda), a card between the action row and the transcript. It is
  built to stay small: the window must still fit a 720 px high screen.
  - Header: a status icon, a small "ASK" label (accent; "FOLLOW-UP" in amber when the question was partly
    answered), the state in muted caption ("Ask it when it fits", "Waiting for their answer", "Checking their
    answer…", "Partly answered"); on the right a strip of 10 px status icons for all questions, the progress
    "2 of 5 done" and a chevron that hides or shows the checklist.
  - The line to ask in subtitle type (18 semibold, up to two lines): the ASK line, or the follow-up question when
    the question was partly answered.
  - One row under it: a muted caption (the original question when the ASK line differs, "So far: …" for a partial
    answer, otherwise "Question 3 of 5") and small buttons **Asked** (tonal; disabled once asked), **Mark
    answered** (secondary) and **Skip** (ghost). When every question is done the header says "All your questions
    are done." and the buttons go away.
  - Checklist (under a divider, at most 4½ rows, scrolls; it shrinks first when the window is short): one 30 px
    row per other question with its status icon: open ○ (outline), now ▶ (accent dot with a play mark), partial ◐
    (amber half circle) with the follow-up in an amber-tint block with a "Follow-up" pill, answered ✓ (success dot)
    with the one-line answer muted on the right, skipped ⤼ (muted outline with a skip mark) and muted text. A row
    click makes that question current; done and partial rows have a Reopen icon button.
- Composer: one rounded field "Add a note or paste a screenshot (Ctrl+V)…" with Screenshot, Attach and Send
  icon buttons; thumbnails with × above it.
- Transcript: a collapsible panel (collapsed shows the last three lines); header actions **Copy** and
  **Save…**. Speaker labels: "Them" in the accent colour, "Me" muted, typed notes in italics. Lines are in time
  order: a line that arrives late (a "me" line held by the echo filter) goes in at its start time, with its
  translation; the view stays at the bottom only when it was there.
- Footer: **Finish meeting** on the right.

### 3. Summary
- Title "Summary" with the meeting name and date; the summary rendered as Markdown.
- Actions: **Copy summary** (primary), **Copy transcript**, **Save transcript…**, **Open folder**,
  **New meeting**.

### 4. Mini prompter
- Frameless, always on top, about 440 × 130, rounded, slightly translucent, draggable; remembers its position.
- Shows the state dot, the SAY line (18 px semibold, up to three lines) and the source chip. When there is no SAY
  line (none yet, or the last answer was "nothing to say") and no answer is being written, it shows the agenda's
  line to ask with an "ASK" label instead. Red border when you are asked. Click opens the main window; the × closes the mini window, and so does Esc while the mini window
  has focus.

### 5. Start over (a second Prepare)
- From the "⋯" menu, or Prepare while a meeting runs: a confirmation "Start over? This deletes the current
  transcript and starts a new assistant fork." with **Start over** (danger) and **Cancel**. Then a new
  meeting starts with the same settings.

## Tokens
| Token | Light | Dark |
|---|---|---|
| background | `#F7F7FB` | `#15141B` |
| surface | `#FFFFFF` | `#1E1D26` |
| surface-2 | `#F1F0F7` | `#272631` |
| border | `#E3E1EE` | `#363445` |
| text | `#1B1A23` | `#EDEBF5` |
| text-muted | `#6B6880` | `#A19EB3` |
| accent | `#5B4BE0` | `#8F80FF` |
| accent-tint | `#EEEBFF` | `#2C2850` |
| amber (attention, highlight) | `#F59E0B`, tint `#FFF4DB` | `#FBBF24`, tint `#3A2E12` |
| danger (asked) | `#E5484D`, tint `#FDECEC` | `#FF6B70`, tint `#3B1D20` |
| success | `#2F9E5B` | `#4CC38A` |

- Font: the system UI font (Segoe UI Variable on Windows, SF Pro on macOS).
- Type ramp: caption 12, body 14, body strong 14 semibold, subtitle 18 semibold, title 22 semibold,
  hero line 24 semibold (mini: 18).
- Spacing: 4, 8, 12, 16, 24, 32. Radius: controls 8, cards 12, pills fully rounded.
- Buttons: height 36 (primary 40), horizontal padding 16; primary filled accent, tonal (accent-tint), outline,
  ghost, danger. Focus ring: 2 px accent.
- Icons: a small set of line icons, one style, 16–20 px.
- Theme follows the system light/dark setting.

## Keyboard
| Action | Keys |
|---|---|
| What do I answer? | Ctrl+Alt+Q (global on Windows) |
| Passive / active | Ctrl+Alt+A (global on Windows) |
| Send note | Enter (Shift+Enter for a new line) |
| Paste screenshot | Ctrl+V |
| Copy transcript | Ctrl+Shift+C |
| Mini prompter | Ctrl+Shift+M |
