# One owner for the memory index (MC-1134)

Status: step 1 only. Evidence, comparison, a pick, and a build plan. No
product code and no memory file was changed to write this. The choice between
the options is the requester's; section 5 says what is recommended and why.

Measured on 2026-12-24 with Claude Code 2.1.357 on Windows. Every number that
came from a real install is a count or a size; no project is named and no
index content is quoted.

## 1. The short version

- The Claude CLI cuts the index at **25,000 characters or 200 lines**,
  whichever comes first. It is not 25,000 bytes. Characters are UTF-16 units
  (what a JavaScript string calls its length), counted after leading and
  trailing blank space is removed, with carriage returns counted.
- Clayrune's budget (`index_byte_budget`, 24,576) is UTF-8 **bytes**, measured
  on text whose line ends were already turned into `\n`. The two limits use
  different units and neither knows about the other.
- Every writer inside the server is guarded. The index goes over budget
  through a writer the server never sees: the agent's own file and shell
  tools, used because the CLI's system prompt tells the agent to add a pointer
  line to `MEMORY.md` after it saves a note. Clayrune's prompt says the
  opposite in one line and loses.
- A Clayrune-launched Claude chat gets the index once at the start, from the
  CLI, not from Clayrune. A resumed chat gets one more full copy each time the
  file changed since the last resume.
- Other engines get the curated index from Clayrune's own prompt, with no
  size limit applied when it is read.
- Recommendation: **option B**, shipped behind a config key, with a small
  repair step (unit U1) shipped first on its own.

## 2. Evidence

### 2.1 Who writes MEMORY.md

"Budget" below means `index_byte_budget` (`mc/memory.py:4638`, default 24,576
bytes of UTF-8, measured after the file is read as text).

| # | Writer | Where | When it runs | Budget it obeys |
|---|---|---|---|---|
| 1 | Scribe completion, mid-session checkpoint, teardown | `_commit_managed_entry`, `mc/memory.py:4955`; index write at `:5096` | End of a turn, checkpoint, session end | Does not grow the index. Session entries go to `SESSION_LOG.md`. The index text is written back unchanged, and the write is skipped when nothing differs (`:4404`). |
| 2 | Structured condense, fold step | `_condense_apply`, `mc/memory.py:6925`; `guarded_append` at `:7016`; write at `:7069` | When the condense trigger fires (budget minus 2,048 bytes, or the line budget) | Yes. New lines go through the guarded append, and its own inserts are rolled back until the file fits (`:7046` to `:7063`). |
| 3 | Agent-mode condense (`condense_mode: agent`, not the default, `mc/condense_mode.py:33`) | An agent session rewrites the file with its own tools; checked after by `_condense_integrity_check`, `mc/memory.py:6655` | Same trigger as 2 | Prompt text only. |
| 4 | Condense restore | `mc/condense_restore.py:84`, `:101` | After a failed condense | Restores earlier bytes. |
| 5 | Split migration | `mc/memory.py:4469` | Once per project | Moves the session log out. Never grows the index. |
| 6 | Demoter | `demote_line`, `mc/memory.py:4794` | Only when called; not automatic | Removes one line. |
| 7 | Watermark sweep | `_gc_stale_watermarks`, `mc/memory.py:5100`; write at `:5161` | Server start | Removes markers only. |
| 8 | Conversation forget | `mc/conversation_forget.py:390` | A person forgets a chat | Removes lines only. |
| 9 | `PUT /api/project/<id>/memory` | `mc/blueprints/project_routes.py:3053`; called by the dashboard memory editor, `static/js/agent-console.js:205` | A person saves the editor | Yes. `_enforce_index_cap` refuses with 413 (`:3067`). |
| 10 | `POST /api/project/<id>/memory/append` | `mc/blueprints/project_routes.py:3078` | An agent calls the route | Yes. Guarded append with `require_fit`: stamped, cut to 200 bytes, repeats left out, 413 when it cannot fit. |
| 11 | Claude Code auto memory | Not in this repo. The CLI's system prompt has a "Memory" section that tells the agent to write a note file and then "add a one-line pointer in `MEMORY.md`". The agent does it with Write, Edit or a shell command. | Any Claude chat, started by Clayrune or not | None. |
| 12 | A person with an editor | Outside the server | Any time | None. |

The Distiller and the snapshot job do not write the index.

### 2.2 Which writer took the file over budget, and why the guard did not stop it

Raw bytes exist for the last 14 daily snapshots of the measured project. The
index was already over budget on the oldest one, so the first crossing is
older than the evidence. A separate count (MC-892 U0,
`tools/memory-eval/index_cap_rule.py`) found 771 sessions between 2026-08-01
and 2026-12-18 that started with the end of the index cut off, so this has
been a repeating state for months, not one event.

Inside the 14 days, every change to the file was matched to the tool call
that made it:

| Day | Change on disk | Made by |
|---|---|---|
| 12-11 to 12-12 | +409 bytes, +2 lines | Two agent shell commands, each inserting one pointer line seconds after a Write of a new note file |
| 12-17 | 25,400 to 23,532 bytes | A hand trim done in an attended chat |
| 12-17 to 12-18 | 23,532 to 24,819 bytes, +6 lines | One agent shell insert after a note Write, and five dated lines in the shape the condense fold writes (no tool call in any transcript accounts for them) |
| 12-22 to 12-23 | +30 bytes net (one line added, 152 carriage returns removed) | One agent shell command that wrote a note and inserted its pointer line |

The condense fold rolls its own lines back until the file fits, so it cannot
be the write that leaves the file over budget. The 12-18 file was 91 bytes
over budget even with its carriage returns taken off, so the last write that
grew it was not the fold. In each case where the file ended a day over budget,
the write that left it there was writer 11: an agent inserting a pointer line
directly.

Why the guard did not stop it:

1. The guards are functions inside the server. `_enforce_index_cap` runs only
   in the two routes. `guarded_append` runs only in the append route and the
   condense fold. A tool that writes the file never calls either.
   `mc/memory_index_guard.py:18` to `:19` already says so: the CLI's own
   memory tool "cannot be routed through a function".
2. The agent is given two instructions that disagree. The CLI says to add a
   pointer line to `MEMORY.md`. Clayrune says the file "is auto-loaded and
   maintained for you by Clayrune ... do NOT hand-edit it"
   (`mc/blueprints/agent_routes.py:5554`). In the 14 days agents inserted a line directly
   four times and used the append route for none of them.
3. None of the 20 dated lines in the index carries the `auto` stamp, so the
   guarded append (in the tree since 2026-12-17) has not placed a line that
   stayed.

A second, smaller cause: `_atomic_write_text` (`mc/core.py:83`) opens the file
in text mode, so on Windows every line end is written as two bytes. The budget
check measures the text before that. A file the server calls 24,576 bytes can
be about 150 bytes larger on disk, and the CLI counts those carriage returns.

### 2.3 What the CLI does with the file

Method. The CLI was run in a new temporary folder with a new temporary config
folder (`CLAUDE_CONFIG_DIR`), pointed at a stand-in for the API on the local
machine (`ANTHROPIC_BASE_URL` on 127.0.0.1) with a placeholder key. The
stand-in records the request the CLI would have sent and returns a fixed
reply. **No model call was made and no login was used.** The real memory
folder was never touched.

| Index written | Result |
|---|---|
| 25,000 characters, 125 lines, ends with a line end | Whole |
| 25,001 characters, ends with a line end | Whole (the last line end is not counted) |
| 25,002 characters, ends with a line end | Last line dropped |
| 25,000 characters, no final line end | Whole |
| 25,001 characters, no final line end | Last line dropped |
| 25,000 characters of a 3-byte character (72,750 bytes) | Whole |
| 25,200 characters of the same (73,332 bytes) | Last line dropped |
| 25,125 characters of a character outside the basic plane (49,125 UTF-16 units) | 63 of 125 lines kept; the CLI calls the file "48KB" |
| 124 lines with CRLF line ends, 24,924 characters | Whole |
| 125 lines with CRLF, 25,125 characters (25,000 without the carriage returns) | Last line dropped |
| 200 short lines | Whole |
| 201 short lines | Line 201 dropped |
| 200 short lines plus blank lines at the end | Whole |

So, for 2.1.357:

- **The cap is 25,000 UTF-16 units**, not bytes, after leading and trailing
  blank space is removed. Carriage returns count.
- **A second cap is 200 lines.**
- **It cuts at a line end.** Whole lines are dropped from the end of the file.
  No line is cut in half.
- **Where it puts the index.** Not in the system prompt. It is a
  `<system-reminder>` block in the first user message, headed "Auto-memory is
  shown below", with `> ` added in front of every line.
- **What the agent is told when it cuts.** One line at the end of the block:
  "WARNING: MEMORY.md is 25.3KB (limit: 24.4KB) ... Only part of it was
  loaded: 6 of 150 lines were cut off, starting at line 145 (...). Keep index
  entries to one line under ~200 chars; move detail into topic files." For the
  line cap it says "MEMORY.md is 201 lines (limit: 200)". The "KB" figures are
  characters divided by 1,024. **Nobody but the agent is told.**
- **The Memory section.** With auto memory on, the system prompt carries a
  "Memory" section of 2,149 characters that names the folder, tells the agent
  to write one file per fact with the Write tool, and to add a pointer line to
  `MEMORY.md`. It states no size limit.

Switching it off, and resumed chats:

| Case | Index copies in the request | Memory section in the system prompt |
|---|---|---|
| Default | 1 | Yes |
| `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` | 0 | No (system prompt 2,150 characters shorter) |
| `--settings` file with `autoMemoryEnabled: false` | 0 | No |
| Resume, file unchanged | 1 (the original) | Yes |
| Resume after the file changed | 2: the original, plus a new full copy headed "This replaces any earlier copy of the file" | Yes |
| Three changes, three resumes | 4 | Yes |
| One line changed, then resume | A new full copy, not a diff | Yes |
| One live process, three turns, file changed between turns | 1 (no refresh inside a live process) | Yes |
| Chat began with auto memory on, resumed with it off after a change | 1 (the original; no new copy) | Yes (the old system prompt is kept) |
| Chat began with it off, resumed with it on | 1 (a fresh copy) | No (the old system prompt is kept) |
| Resume with a different `--append-system-prompt-file` | The appended text from the first launch is sent, not the new one | |

### 2.4 What a Clayrune-launched Claude chat receives

- **From the CLI:** the index, once, at the start. Size is the index's
  characters, plus 2 per line, plus about 350 for the wrapper. For the
  measured project (24,562 characters, 153 lines) that is about 25,200
  characters, about 25,500 bytes. The index was 438 characters under the cut
  on the day of measurement.
- **From Clayrune:** not the index. Clayrune's prompt carries one pointer line
  (`agent_routes.py:5554`) and a task-scoped "RELEVANT MEMORY" block. The
  search behind that block leaves the curated index out on purpose, because
  Claude already has it (`agent_routes.py:5608` to `:5610`).
- **Twice?** Not at the start. A second full copy arrives on each resume after
  the file changed (table above). Clayrune's default mode keeps one live
  process per chat and resumes it after an idle eviction or a server restart,
  so a long chat can collect several copies.
- **A gap this exposes:** lines the CLI drops are not delivered by the CLI and
  are not searchable through Clayrune either, because the search leaves the
  whole index out. They reach no chat at all until someone trims the file.

### 2.5 What other engines receive

Engines whose runtime does not set `native_memory_autoload` (only the Claude
runtime sets it, `mc/agent_runtime.py:3663`) get the curated index inside
Clayrune's own system prompt, under the heading "PROJECT MEMORY INDEX"
(`agent_routes.py:5617` to `:5628`). The file is read whole: nothing limits it
at read time, so an index of any size is sent in full. Incognito chats on
those engines get no index. A Claude incognito chat does get it, from the CLI,
together with the CLI's instruction to write memory, while Clayrune's
incognito notice tells it not to.

### 2.6 How many projects are affected

On the measured install, of 25 registered projects (22 have an index file):

- over 24,576 bytes: **2**
- over 25,000 bytes: **1**
- being cut by the CLI on the day of measurement: **1** (it is over 200 lines)
- within 1,000 characters of the character cap: **2**

Counting every index file under the CLI's projects folder, registered or
not, gives 2, 1, 2 and 2: one more index over 200 lines that belongs to no
registered project.

## 3. The smallest fix (unit U1, may ship first)

The cap has to be held at a point the server controls, after the fact, because
writer 11 cannot be refused. The server already runs under the memory write
lock at the end of every turn (`_commit_managed_entry`) and writes the index
text back.

**U1: at that point, if the CLI would cut the index, repair it.**

1. Measure the way the CLI does: UTF-16 units of the trimmed text, plus one
   per line when the platform writes CRLF, and the line count.
2. If it fits, do nothing.
3. If it is over the character cap, shorten lines over 200 bytes, longest
   first, with the existing `memory_index_guard.shorten` (it keeps every link
   and stores the full line in the fold file), stopping as soon as the file
   fits. On the two over-budget indexes measured this alone frees 1,755 and
   3,612 bytes and puts both under budget.
4. If it is still over either cap, move the lines the CLI is already dropping
   (the lines past the cut) into the fold file and leave one pointer line.
   Those lines reach no chat today (2.4), so moving them loses no delivery,
   and in the fold file the search can find them.
5. Tell a person once, through the raise-once state the weekly check already
   uses.

Also in U1: `_index_overflow` treats "the CLI would cut this" as over budget
whatever `index_byte_budget` is set to, so a budget raised above the vendor
cap cannot produce a cut file.

What U1 changes that needs a yes: steps 3 and 4 rewrite lines a person wrote.
The guarded append never does that today (`memory_index_guard.py:48` to
`:51`). U1 does it only while the CLI is already dropping lines from that
file. The line cap cannot be fixed by shortening: the one index over 200 lines
has 23 blank lines and would still be at 202 without them, so step 4 is what
fixes it.

U1 is worth shipping under every option below. Under A it is the only thing
that holds the cap. Under B it protects chats started outside Clayrune.

## 4. The options

Token figures are characters measured from requests, divided by 4. No model
call was made, so no token count was read from the API.

### A. Claude Code writes, Scribe curates on top, and our prompt says so

Auto memory stays on. Clayrune's pointer line is rewritten to agree with the
CLI: the agent may add pointer lines, one line each, under 200 bytes, and
should use the append route. U1 holds the cap.

- **What a person loses:** nothing they have today.
- **What breaks or stays broken:** the index still has two writers, and one of
  them is unguarded, so the file goes over and U1 repairs it after the fact,
  again and again. The agent still reads two sets of memory instructions.
  Other engines keep a different path from Claude (2.5). Claude incognito
  chats are still told by the CLI to write memory. Resumed chats keep
  collecting full copies. Chats started outside Clayrune: unchanged.
- **Tokens per Claude chat:** as today. About 25,200 characters (6,300 tokens)
  for an index at budget, plus 2,150 characters (540 tokens) for the CLI's
  Memory section, plus one more full copy per resume after a change.
- **Files touched:** `agent_routes.py` (pointer line text), U1's files, docs.
- **To reverse:** restore the pointer line text.

### B. Clayrune-launched chats switch auto memory off, and Clayrune delivers memory itself

Claude launches get `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in the child
environment (one place: `launch_env`, `mc/launch_marker.py:66`, which every
Claude spawn site already calls). Claude then takes the path the other engines
already take: the curated index in Clayrune's own prompt. Clayrune's prompt
carries its own short memory instructions: search with the memory skill, save
a note with `POST /memory/note` (the gated route in
`mc/blueprints/memory_note_routes.py`, in the tree and not yet called by
anything), add an index line with `POST /memory/append`, and never write the
index with a file or shell tool.

- **What a person loses:** in Clayrune-launched Claude chats, whatever the
  vendor adds to auto memory later is not inherited. Nothing changes for chats
  started outside Clayrune: they still read and write the same folder in the
  same format.
- **What breaks:**
  - *Chats that began before the switch* keep the CLI's Memory section and
    their old index copy for as long as they are resumed (measured). They get
    no fresh copy. They age out as chats end. U1 covers what they write.
  - *Resumed chats* see the index as it was when the chat started, because a
    resume re-sends the first launch's appended prompt (measured). Today they
    get a fresh copy after a change. Clayrune's per-turn memory refresh
    (`memory_turn_refresh_enabled`) is the path for anything newer.
  - *Agent-written notes:* the CLI's instruction to save notes is gone, so
    Clayrune's own instruction has to keep that habit alive. On the measured
    install agents made 9 to 19 note-file writes a month with file tools. This is
    the main thing to watch after the switch.
  - *Other engines:* nothing breaks. They and Claude share one path.
  - *Incognito:* gets better. The CLI no longer tells an incognito chat to
    write memory. Whether an incognito chat should read the index is the same
    one rule for every engine.
  - *Memory instructions agents already get:* the pointer line at
    `agent_routes.py:5554` is replaced, not added to.
- **Tokens per Claude chat:** about 24,700 characters for the same index (no
  `> ` in front of each line, a 90-character heading) plus an instruction
  block of about 700 characters, and no Memory section from the CLI. About
  2,100 characters (520 tokens) less at chat start, and no extra copy on
  resume (6,300 tokens saved for each resume after a change). Clayrune can
  also choose to deliver fewer lines, which the CLI path never allowed.
- **Files touched:** `mc/launch_marker.py`, `mc/agent_runtime.py` (the
  capability flag), `mc/blueprints/agent_routes.py` (two call sites, the
  inline index code carved out), two new modules, the settings allowlist,
  docs.
- **To reverse:** set the config key back. New chats return to the CLI's
  behaviour at once. A chat that began under B and is resumed after the
  reversal gets an index copy from the CLI but no Memory section (measured).

### C. Keep the CLI's load, block direct writes with a hook

Auto memory stays on for delivery. A `PreToolUse` hook on Claude launches
refuses Write and Edit on the index and points the agent at the append route.

- **What a person loses:** nothing.
- **What breaks:** the CLI's prompt still tells the agent to write the file,
  and the hook then refuses it, on every note. All four direct writes
  measured were shell commands, which a hook cannot judge without reading
  arbitrary scripts. Two delivery paths remain, and so do the repeat copies.
- **Tokens:** as A.
- **Files touched:** a new hook file, the launch code that installs hooks,
  docs.
- **To reverse:** remove the hook.

C is not better than B. It keeps the contradiction and adds friction.

### Side by side

| | A | B | C |
|---|---|---|---|
| Writers of the index the server cannot see (Clayrune-launched chats) | Yes, by instruction | Only if an agent ignores its instructions | Shell only |
| Instruction sets the agent reads | 2, made to agree | 1 | 2, in conflict |
| Delivery paths across engines | 2 | 1 | 2 |
| Silent cut possible in a Clayrune-launched chat | Yes, until U1 runs | No | Yes, until U1 runs |
| Full extra copy per resume after a change | Yes | No | Yes |
| Start-of-chat cost against today | Same | About 520 tokens less | Same |
| Depends on a vendor switch | No | Yes (env var, measured on 2.1.357; a settings key does the same) | Yes (hooks) |
| Chats started outside Clayrune | Unchanged | Unchanged | Unchanged |

## 5. Recommendation

**B, behind a config key that starts off, with U1 shipped first.**

- The measured cause is a second writer acting on a second instruction. B
  removes the instruction. A keeps it and cleans up after it.
- Clayrune already delivers the index to every other engine. B makes Claude
  use that path, so there is one path to test and one size rule.
- A cut becomes impossible to miss: Clayrune decides what is delivered and
  says so in the prompt, where today only the agent sees a warning.
- The cost is real and has a number to watch: agents must keep saving notes
  without the CLI telling them to.

Decisions the requester needs to make:

1. A, B or C.
2. May U1 rewrite hand-written lines while the CLI is cutting the file
   (shorten first, then move the cut tail)? The alternative is report only,
   which does not hold the cap.
   As built: report only by default. The repair runs only where a person
   sets `index_cli_fit` to `repair`, because the standing decision of
   2026-12-18 (MC-892) is an alarm and no machine removal for now.
3. Under B, do agents save notes through the gated note route (recommended:
   the server stamps origin and checks the note) or by writing files into the
   folder as now?
4. When to turn B on by default. Recommended: after the soak in U5.

The learning safety rails are untouched by every option. No option lets the
learning system write an instruction. The instruction block in B is fixed text
in code. Notes saved through the route are stamped with their origin by the
server, so the rule that keeps unattended output away from unattended readers
works as it does now. The fence that blocks unattended writes under `.claude`
is not changed.

## 6. Build plan for B

Each unit fits one builder. Memory work runs on the model the project's
standing rules name for it. Run the suites listed for a unit after it merges
and before the next one does.

### U1. Fit check and repair (ships alone)

- **New:** `mc/memory_index_fit.py`. `cli_view(text, crlf)` returns
  characters, lines and the first line the CLI would drop. Constants
  `CLI_CUT_CHARS = 25_000`, `CLI_CUT_LINES = 200`, with the CLI version they
  were measured on. `repair(curated, fold_path, ...)` does section 3 steps 3
  and 4. It never raises, refuses on a NUL byte, and writes the fold file
  before the caller writes the index.
- **Edit:** `mc/memory.py`: one call in `_commit_managed_entry` before
  `_write_curated_only`, and the CLI check added to `_index_overflow`.
  `tools/memory-eval/index_cap_rule.py`: take the constants from the new
  module in place of its measured range. Settings allowlist for a key
  `index_cli_fit` (`off`, `report`, `repair`).
- **Tests:** `tests/test_memory_index_fit.py`. Every row of the table in 2.3
  as a case. Shorten runs before any line moves. Every original line is in the
  index or the fold file afterwards. A second run changes nothing. An index
  that fits is not written. `report` mode changes no file. Existing:
  `tests/test_memory_*.py`, `tests/test_condense_*.py`,
  `tests/test_project_routes.py`.
- **Fails before, passes after:** an index of 26,000 characters with no line
  over 200 bytes stays cut today; after U1 it fits and the moved lines are in
  the fold file.

### U2. One delivery function for every engine

- **New:** `mc/memory_index_delivery.py`. `index_block(project, incognito,
  budget)` returns the block that `agent_routes.py:5617` to `:5628` builds
  inline today. It fits the text to the budget by whole lines and, when lines
  are held back, says how many and that memory search finds them.
- **Edit:** `mc/blueprints/agent_routes.py`: replace the inline block with the
  call. No behaviour change for an index within budget.
- **Tests:** `tests/test_memory_index_delivery.py`: the block for an index
  within budget is byte-identical to today's; an index over budget is cut at a
  line end with the count stated; incognito returns nothing; a read failure
  returns nothing and logs.

### U3. Clayrune's memory instructions

- **New:** `mc/memory_instructions.py`: the fixed text described under B, in
  two forms (normal, incognito with no write steps).
- **Edit:** `mc/blueprints/agent_routes.py:5554`: the pointer line comes from
  the new module. `data/agent_reference/CLAYRUNE_API.md`: the note and append
  routes, with the 413 and 409 answers.
- **Tests:** the text names both routes and the 200-byte line limit; the
  incognito form has no write step; the text grants nothing (the authority
  guard's patterns in `tests/test_distiller_safety.py` find no match in it).

### U4. The switch

- **New key:** `claude_auto_memory`: `vendor` (default) or `clayrune`.
- **Edit:** `mc/launch_marker.py`: `launch_env` sets
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` when the key is `clayrune`.
  `mc/agent_runtime.py`: the Claude runtime reports
  `native_memory_autoload=False` under the same key, so U2's block is
  delivered. Settings allowlist and the Settings screen entry.
- **Tests:** the env var is present under `clayrune` and absent under
  `vendor`, for attended and unattended launches; the Claude context holds the
  index block exactly once under `clayrune` and not at all under `vendor`;
  one-shot transforms are unchanged (`mc/transform_sandbox.py` already sets
  the variable).
- **Check by hand:** start a chat under each value and read the first request
  with the probe from U6.

### U5. Soak, then the default

- Two weeks with the key on for the maintainers' install. Flip the default
  when all hold: no index cut reported; notes saved per week are not below the
  count from the four weeks before; no index write from a Clayrune-launched
  chat outside the two routes (a transcript count, numbers only); the saving
  in 4B is confirmed on real requests.
- **Edit:** the default, `docs/MEMORY_SYSTEM.md`, the changelog, and the
  claims in the repo that the index is never truncated.

### U6. Keep the probe

- **New:** `tools/memory-eval/cli_index_probe.py`: the stand-in endpoint probe
  used for 2.3. No model call, no login, its own temporary folders. Prints the
  cap it measured and exits non-zero when that differs from the constants in
  U1.
- **Why:** the cap is a constant inside a vendor binary and can change with an
  update. Run it after a CLI update.
- **Tests:** a unit test of its parsing against a saved request. The probe
  itself is not part of CI: it needs the CLI installed.

## 7. Not measured

- The first write that ever took an index over budget. Raw bytes are kept for
  14 days and the file was already over on the oldest day.
- How often real chats collect repeat index copies. The mechanism is measured
  (2.3); transcripts do not record the injected block in a form that can be
  counted reliably.
- Token counts. Characters were measured; tokens are characters divided by 4.
- Whether subagents started inside a Claude chat receive the index, with the
  switch on or off.
- The CLI on macOS and Linux. Everything in 2.3 was run on Windows.
- `--system-prompt-snapshot off`, which may let a resumed chat take a fresh
  appended prompt. It would remove the "resumed chats see the old index" cost
  of B.
- What the engines that start one process per turn re-send on each turn.
- The vendor's documentation was not read again for this work. The figures
  here are measurements. The earlier reading of the docs is in
  `docs/research/CLAUDE_CODE_FEATURES_2026-10-31.md` ("the first 200 lines or
  25KB", code.claude.com/docs/en/memory, read 2026-10-31).
