# Conversations that move between Clayrune and the desktop apps

Stage 1 design: explore, prove, propose. No production code was written.
Date of all experiments and doc reads: 2027-01-01.
Versions tested: Claude Code 2.1.358, Codex CLI 0.180.0, Windows 11.

## 1. The answer in short

A chat can already travel both ways for Claude Code and Codex, because
Clayrune continues the vendor's own chat file under the vendor's own chat id.
Nothing is copied, so the work is already "back in the app" the moment
Clayrune finishes a turn. That is the good news, and it is better than what
the vendors' own importers do (they copy).

Four things break the way out today. All four are Clayrune behaviours, not
vendor limits:

1. **A turn can be lost without any error.** A Clayrune agent process that is
   already running never re-reads the chat file. If the user adds a turn in
   Claude Code and then sends from Clayrune, the Claude Code turn drops off
   the conversation. Measured, and confirmed by the vendor's own docs.
2. **Rollover strands the work.** When Clayrune rolls a chat over, the new
   work goes into a new vendor chat. Vendor chat lists leave out chats that
   were started headless, so the user going back finds the old chat without
   the new work, and cannot find the new one.
3. **Chats that start in Clayrune are invisible in the apps.** Claude Code's
   resume list, Codex CLI's resume list and the Codex app's list all leave
   them out. They open by id only.
4. **Clayrune leaves marks on the chat.** In Codex, the whole Clayrune
   context (30,000 to 113,000 characters) is stored as the user's own message,
   and the chat's saved sandbox setting is switched off. In Claude Code every
   user message gets a date prefix and the chat runs with permission prompts
   skipped.

Account-only chats (claude.ai, ChatGPT) cannot be continued from Clayrune and
nothing Clayrune does can appear back in them. There is a manual export for
each and no official interface for listing or writing them.

The recommendation is a "guest chat" mode for any chat that came from outside,
plus a visible way back. Build units are in section 9, smallest first.

## 2. How to read the evidence

Every claim carries one of these labels.

- **RAN**: an experiment run for this document, on throwaway chats in a
  throwaway folder. Scripts are in `tools/desktop-sync-probe/`.
- **READ (code)**: read in this repository, not executed.
- **READ (doc)**: a vendor or third-party page fetched on 2027-01-01. Links
  are in section 12.
- **INFERRED**: follows from the above, not tested.
- **NOT TESTED**: needs an app window or an account; listed in section 10.

No real chat was opened, written to, moved or deleted. Vendor databases were
read only from copies.

## 3. The matrix

"Shows back" means: after Clayrune adds a turn, does the user find it in the
app they came from.

| App | Where chats live | Clayrune lists | Clayrune reads | Clayrune continues | Turn shows back in the app | Live or after reopening |
| - | - | - | - | - | - | - |
| Claude Code, terminal | One JSONL file per chat under the user's Claude folder, grouped by working folder (RAN, READ doc) | Yes, shipped | Yes | Yes. Same id, same file, from any folder (RAN) | Yes. A terminal-started chat stays in the terminal's resume list, with its time refreshed (RAN) | After reopening. A process that already has the chat open never re-reads it (RAN) |
| Claude desktop app, Code tab | The same Claude Code chat file, plus one small record per chat in the app's own data folder holding the chat id, folder, title and archived flag (RAN: record inspected, read only) | Yes, through the chat file | Yes | Expected yes, same engine and same file. NOT TESTED: the only such chat on the test machine was a real one | Expected yes. The vendor says the desktop app "continues the same session rather than a copy" (READ doc). NOT TESTED | NOT TESTED |
| Claude desktop app, Cowork | One folder per task in the app's data folder with an audit log (RAN: listed, read only) | Yes, read only | Yes, read only | No interface found. The vendor's route is "Download task data", then a hand-off into Claude Code (READ doc, recorded in the project-import journal) | No | Not applicable |
| claude.ai | On the vendor's servers. Nothing local | No | Only from a manual data export the user requests by email link (READ doc) | No | No | Not applicable |
| Codex CLI | One rollout JSONL file per chat under the user's Codex folder, by date, plus a local index database (RAN) | Yes, shipped | Yes | Yes. Same id, same file, from any folder (RAN) | Yes for a chat started through the app-server interface: it stayed in Codex's resume list after a headless turn (RAN). A chat started in Codex's terminal UI: expected the same (INFERRED) | After reopening (INFERRED from the writer lock: only one side holds the chat at a time) |
| Codex app | The same rollout files and index. The app's chats carry their own source class (RAN) | Yes, shipped, with app titles and paging | Yes | Yes when the app does not hold the chat. Refused with a clear error when it does (RAN, using a stand-in for the app: see section 5) | The chat keeps its source class and name after a Clayrune turn (RAN), so it should stay in the app's list. Seeing it in the app window: NOT TESTED | NOT TESTED |
| ChatGPT | On the vendor's servers. The Codex app caches project names only (project-import journal) | Names only | Only from a manual data export (READ doc) | No | No | Not applicable |

Two rows need a second line each, because the answer depends on where the
chat was born.

**Chats born in Clayrune, Claude side.** Clayrune starts Claude chats
headless. The vendor's docs say headless and SDK chats are left out of the
resume list and of "continue the most recent" (READ doc). Confirmed: a
headless chat was absent from the terminal's resume list, opened correctly by
id with full context, and was still absent from the list after an interactive
turn (RAN). How a chat is born decides list membership, not who touched it
last. The way out for these chats is by id: `claude --resume <id>`, or
`claude --desktop --resume <id>` which the vendor documents for opening a
terminal chat in the desktop app (READ doc, NOT TESTED).

**Chats born in Clayrune, Codex side.** Same rule. A chat made with the
headless command was absent from Codex CLI's resume list; a chat made through
the app-server interface was present, and stayed present after a headless
turn (RAN). The Codex app's list also leaves headless chats out (project-import
journal). Unlike Claude, Codex offers a supported way to be born visible: the
app-server interface (section 6).

## 4. What Clayrune does to a chat that would surprise someone going back

| Clayrune behaviour | Evidence | What the returning user finds | Proposed answer |
| - | - | - | - |
| Rollover to a new vendor chat when the chat passes a size limit | READ (code): on a resume, a chat over the limit is dropped and a new vendor chat is started with a written hand-off. RAN: on one long-used install, 136 of the newest 150 Claude chats in one project folder begin with that hand-off block | The chat they left stops growing. The new work is in another chat that the app's list does not show (section 3). If the imported chat is already over the limit, the very first Clayrune turn never reaches it | Guest chats do not roll over. The vendor's own in-place summarising keeps the id. See section 7 |
| Rollover in the middle of a task | READ (code, live setting on) | Same as above, and it can happen during one turn | Off for guest chats |
| Worktree working folders | READ (code): a chat continued from an app keeps its recorded folder. Worktrees are used only for chats Clayrune starts while another agent is active. RAN: on the same install, 4,200 Claude chats are filed under 1,894 worktree folder names | Imported chats: no surprise. Clayrune-born chats are filed under a folder the user has never seen | Show the real folder and id on the chat (unit 3) |
| Clayrune context stored in the chat, Codex | READ (code): Codex has no system prompt flag on this path, so the context goes inside the user message on every turn. RAN: across 1,098 Clayrune-made Codex chats on one install, the stored first user message averages 86,271 characters (29,523 to 113,067). Chats made in the Codex app average 217 | Their own short message shown as a wall of Clayrune rules, every turn, and the chat titled after it | Guest chats get the user's words and a short note, nothing else (unit 4) |
| Date prefix on every user message, Claude | RAN | `[Now <date and time>]` in front of each message | Drop it for guest chats |
| Clayrune system prompt, Claude | READ (doc): the system prompt is fixed when a chat starts and reused on every resume until the chat is summarised. INFERRED: a chat from Claude Code keeps its own prompt inside Clayrune, so Clayrune's persona and rules do not apply to it until then, and after that they may follow it back | An assistant that changes character part-way | Send no appended prompt for guest chats. Test in unit 4 |
| Permission prompts skipped, Claude | READ (code): every Claude process is started with prompts skipped | A chat they ran in ask-first mode acted without asking while it was in Clayrune | Say so before the first send, and use the chat's recorded mode when Clayrune can answer prompts |
| Saved sandbox setting changed, Codex | RAN: one resume with the bypass flag Clayrune uses changed the chat's stored sandbox setting from restricted to disabled | Possibly a chat that runs without a sandbox back in the app. Whether the app honours the stored value: NOT TESTED | Do not pass the flag for guest chats; needs unit 6 to answer approvals |
| Engine switching | READ (code): switching vendor starts a new chat with the other vendor under the same Clayrune chat | The original chat ends at the switch. The continuation is in the other vendor's store, headless-born | Offer it as "continue as a copy in <engine>", named as a one-way move |
| Off-the-record chats | RAN: of the 60 newest off-the-record chats on one install, the Claude Code chat file still existed for 30 | An "off the record" chat that is readable in the vendor's folder and openable by id | Say "off Clayrune's record", or delete the vendor file when the chat closes. A decision, section 11 |
| The vendor deletes old chats | READ (doc): Claude Code removes chat files after 30 days by default | A chat Clayrune still shows may be gone from Claude Code | Show "no longer in Claude Code" instead of failing on send |

**Rollover is what breaks the way out.** That was the idea to test. The two
halves were each observed: rollover creates a new headless-born vendor chat
(RAN, READ code), and headless-born chats are hidden from the vendor's lists
(RAN, READ doc). The chain was not run end to end through Clayrune, because
that would have needed writes to the live server.

## 5. Both sides open at once

### Claude Code: no lock, a turn is lost silently

RAN. Process A is long-lived and holds the chat, the way Clayrune's agent
process does. Process B resumes the same chat id and adds a turn.

- Order: seed, A "APPLE", B "BANANA", A "CHERRY".
- No lock, no warning, exit code 0 everywhere, nothing on the error stream.
- The file stays valid. But BANANA and CHERRY both hang off APPLE's reply: one
  fork, two ends. A fresh resume reads seed, APPLE, CHERRY. BANANA is in the
  file and off the conversation.
- B saw APPLE because it read the file when it started. A never re-read.

The vendor documents the same thing: two resumes of one chat "both write to
one transcript" and "messages from one of them can be missing", with a copy
(`--fork-session`) as the remedy (READ doc).

**This does not need two sides typing at the same moment.** B had finished
and exited before A wrote again. Any Clayrune chat with a running agent
process loses whatever the user did in Claude Code in between. This is the
most important finding in this document.

There is a way to see it coming. While any Claude Code process has a chat
open, a small file in the user's Claude folder names that chat id, with its
folder and whether it is busy or idle. It is removed when the process exits.
Seen for a headless process and for the interactive terminal (RAN). The
desktop app: NOT TESTED.

### Codex: a real lock, the second writer is refused

RAN. Holder A is an app-server process with the chat loaded. This is the same
interface the Codex app runs as its own child process (seen in the process
list, not touched). B is the headless resume Clayrune uses.

- B exits with code 1: "thread-store conflict: thread <id> already has an
  active writer". No turn runs. Nothing is lost. A hears nothing.
- The lock is a file named after the chat id in the user's Codex folder. It
  exists exactly while a writer holds the chat (checked in both states). The
  same folder held locks for chats the Codex app had open, which says the app
  takes the same lock.
- Clayrune has no handling for this error (READ code: no match in the code,
  tests or docs), so today the user would see a generic failure.

### The safe behaviour

1. Never write from a stale view. Before every send into a vendor chat,
   compare the chat file with what Clayrune's process last saw. If it moved,
   start a fresh process on the chat so it reads the new turns.
2. Before every send, check whether the chat is open elsewhere (Claude: the
   live record. Codex: the lock file). If it is, hold the message and give
   two choices: wait, or continue as a copy. A copy is a new chat with the
   full history; both vendors support it. Never send into the shared chat.
3. Turn Codex's refusal into the same message if the check is raced.

## 6. What others do, and the official interfaces

### Two patterns in the field

| Product | Pattern | What it says | Source |
| - | - | - | - |
| Claude Desktop (third-party inference edition) | Copy in | Imports claude.ai chats and projects from a sign-in or an export file, plus local tasks and Code sessions. "Each import is a one-time copy." "Sessions are copied, not moved." Undo by removing the import. First send asks "Trust and resume" | READ (doc) |
| ChatGPT desktop app and Codex CLI | Copy in | Import from Claude Code, Cowork and Cursor: instructions, settings, skills, project folders, memories, chats from the last 30 days, optional automatic updates. "Importing doesn't change or delete your existing agent setup." | READ (doc) |
| Cursor | Copy in | A setting imports Claude Code conversations, tagged "Imported from Claude Code". Known only from user bug reports (one, dated 2026-09-21, says nothing imports on Windows). No official page found | READ (forum) |
| Nimbalyst | Copy in, re-runnable | Counts sessions as New, Updates ("Claude Code added more turns since your last import") and In Sync | READ (doc) |
| CloudCLI (claudecodeui) | In place | "Sessions you started in their CLIs are discovered automatically." Sessions "are the exact same ones Claude Code uses natively. Nothing is duplicated." | READ (readme) |
| opcode | In place | Browses the Claude Code project folders and resumes past sessions | READ (readme) |
| Orca | In place | Lists every transcript the agent CLI saved in its usual place; warns about the 30-day cleanup | READ (doc) |
| Conductor | Own sessions | A keyword search of its full docs text found no import of existing CLI chats | READ (doc). Absence in one file is not proof |

Copy-in protects the source, and strands the work done afterwards in the new
tool. In-place sends the work back for free, and inherits the two-writer
problem. None of the pages read describes a two-writer guard or a way back
out. That is a statement about eight pages, not about the market.

Clayrune is already in-place. Its opening is to be the one that is safe in
place and shows the way back.

### Official interfaces that exist now

- **Claude Code** (READ doc, flags confirmed in `claude --help`): resume by id
  from any folder; `--fork-session` for a copy; `--desktop` with `--resume`
  to open a chat in the desktop app; the desktop app's own `/resume` lists
  terminal chats (shipped the week of 2026-08-24). The chat file format "is
  internal to Claude Code and changes between versions"; the supported ways
  to read are a headless resume with JSON output, hooks, and the Agent SDK's
  list, read, rename and tag functions.
- **claude.ai to Claude Code** (READ doc): the desktop app can move a
  claude.ai chat into the Code tab, "rolling out gradually", keeping a local
  copy, with "Move back to Chat". Once moved, it is a Code chat that Clayrune
  can see.
- **Codex app-server** (READ doc, methods confirmed from the schema the CLI
  prints): the documented interface for rich clients. List chats, read a
  chat's turns without resuming it, resume, copy, name, list loaded chats,
  and status notices. Chats made through it are of the app's class (RAN).
  The page does not mention the writer lock.
- **Consumer accounts** (READ doc): both vendors offer a manual export
  delivered by email link. Searches found no official interface that lists
  or writes a consumer's chats.

## 7. The recommended experience: one user's walk in and back out

Dana uses Claude Code in a terminal and the Codex app. She installs Clayrune
to see what it is.

1. **Arriving.** Clayrune finds her folders and lists her chats under each
   one, with the titles she knows and a small mark for where each came from.
   Nothing has been copied or changed. A line says so: "These are your chats,
   in place. Clayrune has not copied or changed them."
2. **Opening one.** She opens last night's Claude Code chat. Above the message
   box: "From Claude Code. What you do here goes into the same chat. You can
   go back at any time." There is a "Continue in Claude Code" button.
3. **First send.** Once per app, Clayrune says what is different here: "In
   Clayrune this chat runs without Claude Code's permission prompts." She can
   go on, or continue as a copy.
4. **Working.** She sends three messages. The chat keeps its id, its folder
   and its own character. No Clayrune rules are written into it. When it
   grows long, the engine summarises it in place, as it would in the app.
   Clayrune does not move it to a new chat.
5. **Leaving.** She presses "Continue in Claude Code". Clayrune stops its
   process for this chat and shows the command for her terminal, with a
   button that opens a terminal on it. In Claude Code the chat is in her
   resume list where she left it, "just now", with the three turns in it.
6. **Coming back.** She adds two turns in the terminal and returns to
   Clayrune the next day. The chat shows "2 new turns from Claude Code" and
   her next message builds on them.
7. **Both open.** She forgets the terminal is still open and sends from
   Clayrune. The message is held: "This chat is open in Claude Code right
   now. Close it there, or continue here as a copy." Nothing is lost.
8. **The Codex app.** The same walk. If the app has the chat open, she gets
   the same held message, backed by Codex's own lock.
9. **A chat she starts in Clayrune.** Its header says: "Started in Clayrune.
   Claude Code's list does not show it. Open it there with this command."
   For Codex, once unit 6 is built, the chat appears in the Codex app by
   itself.
10. **Her claude.ai and ChatGPT chats.** Listed as "lives in your account,
    not on this computer", with the two honest options: move it to Claude
    Code in the desktop app first, or bring in an export as a read-only copy.

The rule behind all ten steps: **a chat that came from outside is a guest.**
Clayrune keeps its id, keeps its folder, writes nothing of its own into it,
never writes from a stale view, and always shows the way back. Clayrune's own
features that need a new chat (rollover, engine switch) are offered on a
guest chat only as "continue as a copy", by the user's choice.

## 8. What is impossible today, and how to say it

| Limit | Why | Words for the user |
| - | - | - |
| Continue a claude.ai or ChatGPT chat, or see Clayrune's work there | Chats live on the vendor's servers. Export is manual. No interface to list or write them | "This chat lives in your account, not on this computer. Clayrune can show a copy from an export. It cannot add to the original." |
| Continue a Cowork task | No interface found | "Cowork tasks can be read here. To continue one, use the app." |
| Live update on both sides | A running vendor process does not re-read the chat | "Changes appear when the chat is reopened on the other side." |
| Both sides writing one chat | Claude drops a turn, Codex refuses | "One place at a time. Clayrune holds your message if the chat is open elsewhere." |
| A Clayrune-born Claude chat in Claude Code's list | The vendor leaves headless chats out | "Claude Code's list does not show chats started here. Open it with this command." |
| A promise that it keeps working | The Claude chat file format is internal and may change on any release | Keep the reading code behind one module and a version check; say "needs Claude Code <version> or newer" when the check fails |
| A chat older than 30 days | Claude Code deletes old chat files by default | "This chat is no longer in Claude Code. Clayrune still has its copy of what happened here." |

## 9. Build units, in order

Each unit is its own module, wired in through a registry or a route group.
None grows an existing large file beyond a call site.

| # | Unit | New module | What it does | Why this position |
| - | - | - | - | - |
| 1 | Never write from a stale view | `mc/native_chat_freshness.py` | Before a send into a vendor chat that has a running process: compare the chat file's end with what the process last wrote. If it moved, start a fresh process on the chat. No screen | Smallest. Closes the silent lost turn, which happens on an ordinary round trip today |
| 2 | Open-elsewhere check | `mc/native_chat_presence.py`, `static/js/chat-open-elsewhere.js` | Read-only check of Claude's live record and Codex's lock file. Hold the message and offer wait or copy. Map Codex's "active writer" refusal to the same message | Makes "continue one" safe on both engines |
| 3 | The way back | `mc/native_chat_return.py`, `static/js/chat-return-path.js` | On every chat: where it lives, its vendor id and folder, whether the app's list shows it, the command to open it, a button to open a terminal on it. Stops Clayrune's process first. After a rollover, names the newest vendor chat | The half that does not exist today. Display only |
| 4 | Guest chat policy | `mc/guest_chat_policy.py` | One place that decides, for a chat that came from outside: no rollover, no mid-task rollover, user's words only (no Clayrune context block, no date prefix), no appended system prompt, permission difference stated before the first send. "Continue as a copy" is the door to Clayrune's full features | Removes the marks and the stranding. Larger, touches send and rollover call sites |
| 5 | Turns made elsewhere appear in Clayrune | `mc/native_chat_catchup.py` | READ (code): Clayrune reads a vendor chat's turns once, when it first sends into it. This unit re-reads on open and shows "N new turns from <app>" | Completes the return trip. Verify the current behaviour first |
| 6 | Codex through the app-server interface | `mc/codex_app_server_client.py` | Start and continue Codex chats through the documented interface instead of the headless command: Clayrune-born chats appear in Codex's lists, approvals can be answered so the sandbox setting is left alone, and status notices arrive live | Largest. Do only after manual check 3 in section 10 confirms the chat appears in the Codex app |
| 7 | Account chats from an export | Already planned elsewhere (compose projects from chat history) | Read-only copies of claude.ai and ChatGPT chats | Waits on export files from the operator |

Tests for units 1 and 2 can reuse the probe scripts as fixtures: they
reproduce the lost turn and the lock on demand.

## 10. Manual checks that need an app window

Each is a minute or two. The throwaway chats are named in the journal and can
be deleted afterwards.

1. **Claude desktop, going out.** In the desktop app's Code tab type
   `/resume`. Is the throwaway terminal chat ("PICKONE") listed? Is the
   throwaway headless chat ("PICKTWO") listed? This decides whether
   Clayrune-born chats can be found in the desktop app without a command.
2. **Claude desktop, by id.** Run `claude --desktop --resume <id of the
   headless throwaway chat>` in a terminal. Does it open in the app with its
   turns?
3. **Codex app, born visible.** Is a chat named "cr-sync-probe (safe to
   delete)" in the Codex app's list? It was made through the app-server
   interface. If yes, unit 6 is worth building.
4. **Codex app, sandbox.** Open that chat in the Codex app. Does it show as
   running without a sandbox? It was resumed once with the bypass flag.
5. **Live or reopen.** With a throwaway chat open in each app, add a turn
   from a terminal. Does the app show it without reopening? (For Codex the
   turn should be refused while the app holds the chat.)
6. **Desktop live record.** With a chat open in the Claude desktop app, does
   a record naming it appear in the live-session folder? This decides whether
   unit 2 can see the desktop app or only terminals.

## 11. Open decisions

1. **Guest chats and rollover.** (a) Guest chats never roll over; the
   engine's own summarising applies. Cost: Clayrune's rollover savings are
   given up for these chats, and long guest chats use more of the user's
   allowance per turn. (b) Roll over as now and show the new id in the way
   back. Cost: the user's chat is split and the new half is hidden from the
   app's list. (c) Ask at the limit. Recommended: (a), with "continue as a
   copy" offered at the limit.
2. **Permissions on guest chats.** (a) Keep skipping prompts and say so
   before the first send. Cost: a stated surprise. (b) Honour the chat's own
   mode and answer prompts in Clayrune. Cost: Claude needs prompt handling in
   the chat view; Codex needs unit 6. Recommended: (a) now, (b) with unit 6.
3. **Off-the-record chats.** (a) Reword to "off Clayrune's record". Cost:
   none. (b) Delete the vendor's file when the chat closes. Cost: a delete in
   the vendor's folder, which this design otherwise never does. Recommended:
   (a), and raise (b) as its own question.
4. **How Clayrune-born Claude chats are started.** No supported way to be
   born visible was found. The way back by command (unit 3) is the answer
   until manual checks 1 and 2 say more.
5. **Direction.** Whether Clayrune's pitch to a newcomer becomes "your chats,
   in place, and you can leave whenever you like" is a product call, not an
   engineering one.

## 12. Sources

All fetched 2027-01-01.

- Anthropic, Manage sessions: https://code.claude.com/docs/en/sessions
- Anthropic, Desktop application: https://code.claude.com/docs/en/desktop
- Anthropic, What's new, week 35 (2026-08-24 to 28): https://code.claude.com/docs/en/whats-new/2026-w35
- Anthropic, Agent SDK, Work with sessions: https://code.claude.com/docs/en/agent-sdk/sessions
- Anthropic, Claude Desktop on third-party inference, Import: https://claude.com/docs/third-party/claude-desktop/import
- Anthropic, Export your Claude data: https://support.claude.com/en/articles/9450526-export-your-claude-data
- OpenAI, Codex App Server: https://learn.chatgpt.com/docs/app-server
- OpenAI, Import from another agent: https://learn.chatgpt.com/docs/import
- OpenAI, Exporting your ChatGPT history and data: https://help.openai.com/en/articles/7260999
- Cursor forum, import on Windows (2026-09-21): https://forum.cursor.com/t/import-claude-code-conversations-never-shows-any-sessions-on-windows-drive-letter-colon-not-stripped/172474
- Nimbalyst, Import Claude Code Sessions: https://nimbalyst.com/docs/session-management/import-claude-code-sessions
- CloudCLI readme: https://github.com/siteboon/claudecodeui
- opcode readme: https://github.com/winfunc/opcode
- Orca, Migrate from Conductor: https://onorca.dev/docs/migrate-from-conductor
- Conductor docs text: https://www.conductor.build/llms-full.txt

Vendor pages were read in their Markdown form (the same address with `.md`
added). The two GitHub readmes were read from the default branch.

## 13. Probe scripts

In `tools/desktop-sync-probe/`. Each takes a throwaway folder as its first
argument and starts only its own processes.

| Script | What it shows |
| - | - |
| `claude_turn.py` | One headless Claude Code turn: new chat, resume, copy |
| `claude_tree.py` | The shape of a Claude chat file: forks and ends |
| `claude_two_writers.py` | The lost turn in section 5 |
| `claude_picker_probe.py` | The terminal's resume list, driven in a pseudo-terminal (Windows) |
| `codex_turn.py` | One headless Codex turn: new chat, resume |
| `codex_two_writers.py` | The writer lock in section 5 |
