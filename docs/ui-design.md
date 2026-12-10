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
- Header: app icon and name on the left; **Settings** (gear) on the right. While an update waits, a filled
  **Update to X** button (download icon) sits before Settings.
- Update banner: accent tint with a 1 px accent border, a sparkles icon, "New version X is ready to install." in
  strong type, a small **What's new** link and a filled **Update now** button; × closes it until a newer version
  comes. The link (only when the release has notes) opens "What's new in X": the notes as Markdown, **Close** and
  **Update now**. Tooltips stay short ("Download and install version X"); the notes are never a tooltip.
- "What is this meeting about?" as a segmented control: **My work** (fork a working session) or
  **General** (no session: the assistant answers from general knowledge and cannot see code). Before it, only
  when more than one assistant is installed, a second segmented control names them (**Claude | Codex**); the
  list and the meeting use the chosen one, and the choice is saved as the assistant in Settings.
- My work: a search field and the session list grouped by project (project rows bold with a count; session
  rows with the title, a muted project chip and a friendly time; the selected row has an accent tint and an
  accent bar on the left). "Show headless sessions" stays as a small option under the list. Sessions from another
  computer have no button: they appear by themselves under the group "From another computer" (its tooltip names
  the folders watched), a success banner names a new one, and what the owner selected stays selected.
- No meeting name field: a meeting is "Meeting N" while it runs (the meetings of the day are numbered from 1, and
  the next day starts again from 1; a number already taken today is skipped), and its summary names it at the end.
- Header: **History** (ghost, clock icon) before Settings opens the History screen.
- **Agenda**: a plain text field, "What to go through: questions or topics, one per line (optional)", 3 lines high (2 when the
  window is small), for My work and General. The text is remembered per working session (General has its own) in
  `ui_state`; picking another session shows that session's agenda.
- Answers as a segmented control: **Full** (default) / **Fast** (lightning icon; for quick questions such as an
  interview). There is no model choice: My work uses the strong model, General the normal one.
- Audio as a drop-down: "System sound + microphone" or "Test with WAV files…" (the file fields appear only then).
- Bottom bar: primary **Prepare & start** (prepares the brief and the agenda, then starts listening), secondary
  **Start without context** (starts a General meeting at once: no session is forked, the same day-numbered
  name, the agenda you typed is kept). For General the button is
  **Start**; with an agenda it prepares the questions in one turn. A muted line names the model and the
  subscription limit when known.
- The last choices (kind, fast, audio, session, agendas) are remembered.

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
    banner "You are being asked — <topic>" above the card), error (an inline banner with one action);
  - an answer "nothing to say" (SAY "-") to a turn the owner did not ask for changes nothing on screen: the last
    line stays, and the alert stays until acknowledged. Only when the owner asked (What do I answer?, What to ask
    next?, Strong model, a note) does it show "Nothing to say right now." with the reason.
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
- **Fast** pill in the top bar (lightning icon, before Translate): checked means fast answers; switching it
  changes the running meeting and the start screen's choice.
- In a meeting on a working session with no agenda, a slim card in its place: "No agenda yet. The assistant can make
  one from your working session: blockers, open questions and decisions to confirm." (caption, muted) and the
  button **Agenda from the session** (notebook icon). While it works the card's button is off and the hero says
  "Making the agenda from the session…"; the agenda panel replaces the card.
- **Agenda** panel (only when the meeting has an agenda), a card between the action row and the transcript. It is
  built to stay small: the window must still fit a 720 px high screen.
  - Header: a status icon, a small "ASK" label (accent; "FOLLOW-UP" in amber when the item is partly covered),
    the state in muted caption ("Bring it up when it fits", "Waiting for their answer", "Checking what was
    covered…", "Partly covered"); on the right a strip of 10 px status icons for all items, the progress
    "2 of 5 done" and a chevron that hides or shows the checklist.
  - The line to ask in subtitle type (18 semibold, up to two lines): the ASK line, or the first open question
    when the item is partly covered. Under it, in amber caption, "Then: …" lists its other open questions.
  - One row under it: a muted caption (the original item when the line differs, "So far: …" for a partly covered
    item, otherwise "Item 3 of 5") and small buttons **Covered** (secondary) and **Skip** (ghost). When every
    item is done the header says "Your whole agenda is covered." and the buttons go away.
  - Checklist (under a divider, at most 4½ rows, 9 when a row is open; scrolls): one 30 px row per other item
    with its status icon: not discussed yet ○ (outline), now ▶ (accent dot with a play mark), partly covered ◐
    (amber half circle), covered ✓ (success dot) with the short answer muted on the right, skipped ⤼ (muted
    outline with a skip mark) and muted text. A chevron opens a row: "So far: …" and the open questions as
    bullets (amber for a partly covered item), or the prepared questions of an item not discussed yet. A row
    click makes that item current; covered, skipped and partly covered rows have a Reopen icon button.
- Composer: one rounded field "Add a note or paste a screenshot (Ctrl+V)…" with Screenshot, Attach and Send
  icon buttons; thumbnails with × above it.
- Transcript: a collapsible panel (collapsed shows the last three lines); header actions **Copy** and
  **Save…**. Speaker labels: "Them" in the accent colour, "Me" muted, typed notes in italics. Lines are in time
  order: a line that arrives late (a "me" line held by the echo filter) goes in at its start time, with its
  translation; the view stays at the bottom only when it was there.
- Footer: **Finish meeting** on the right.

### 3. Summary
- Title "Summary" with the meeting name and date; the summary rendered as Markdown.
- When the meeting had an agenda, a card "Agenda" above the summary with the status strip, "1 of 4 covered" and
  one row per item: covered ✓, partly covered ◐, skipped, and not discussed ✗ (red dot with a white cross).
  Partly covered and not discussed rows are open and list the questions still to ask; rows are not clickable.
- **Open folder** (secondary, small) at the top right, beside the title.
- Actions at the bottom: **Copy summary** (primary), **Copy transcript**, **Save transcript…** on the left and
  **Back to start screen** (arrow-left icon) on the right.
- An empty section shows "—" on its own line: the summary prompt asks for it, and a list item that holds only a
  dash ("- -", which Markdown would show as a lone bullet and nest the next list under) is turned into it before
  the summary is saved, copied and shown.

### History
- Title "History", "Meetings saved on this computer", and **Saved voices** (secondary, small) at the top right.
- Left, a 300 px card: one 44 px row per meeting folder, newest first, the name on the left and "10 Dec, 10:40"
  muted on the right; the selected row has the accent tint.
- Right, a card: a segmented control **Summary / Transcript / Suggestions**, the page rendered as Markdown (a
  muted sentence when the file is missing), **Copy** and **Open folder** under it.
- With no meetings, one muted sentence instead of the two cards. Footer: **Back to start screen** on the right.
- **Saved voices** opens a small window: the saved people, each with **Forget** (asks first), "Kept only on this
  computer, to show these people by name in later calls."

### 4. Mini prompter
- Frameless, always on top, about 440 × 130, rounded, slightly translucent, draggable; remembers its position.
- Shows the state dot, the SAY line (18 px semibold, up to three lines) and the source chip. When there is no SAY
  line (none yet, or the owner asked and the answer was "nothing to say") and no answer is being written, it shows the agenda's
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
