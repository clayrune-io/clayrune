# Project ledger and proactive check-in

Ron, 2026-12-09: the project's main agent should know everything going on in
its project, including the emails it sent, and follow up with him on its own
instead of waiting for him to pick a subject back up.

## What exists today

- **Continuity, per chat.** `mc/memory.py` `_extract_continuity` folds each
  chat's transcript into IN FLIGHT and YOU SAID YOU WOULD threads. Supporting
  modules: `mc/continuity_threads.py` (confirmation age),
  `mc/continuity_liveness.py` (checks named sessions and branches),
  `mc/continuity_authority.py` (authority screen). The threads belong to ONE
  chat lineage.
- **Dispatch callbacks** wake the spawner when a child ends (`notify_session`).
- **Background jobs** wake the session that started them.
- **Agent-mail:** Ron's reply comes back into the chat that sent the mail.

## The two gaps

1. **No project-wide view.** Each Dave chat sees only its own threads. Example
   from 2026-12-08: two Dave chats (8c446066bcce and 640ac9019814) each ran a
   :5199 restart watcher, and each blocked the other's restart.
2. **Nothing wakes the main agent on its own.** If Ron does not write and no
   child reports back, an open loop stays open.

## Design

### 1. The ledger is built by the server, from events

No agent is relied on to keep it. Every entry comes from an event Clayrune
already records:

| Source | Ledger entry |
|---|---|
| dispatch / child turn end | agent X started / finished unit Y, result pending review |
| background job start / exit | job running / exited with code N |
| merge and push on master | shipped, live after restart (until restart observed) |
| server restart observed | clears "live after restart" entries |
| backlog status changes | item moved to done / blocked |
| agent-mail intent sent / reply received | waiting on Ron since T / Ron answered |
| continuity YOU SAID YOU WOULD | promise by chat Z, age |

One store per project, outside `DATA_DIR` (CLAUDE.md DATA_DIR pollution rule),
in its own module (`mc/project_ledger.py`; AGENT_RULES "one unit, one file").
The continuity extractor writes promises into the ledger as well as into its
own chat's record.

**Backfill on first run:** seed from the agent log, agent-mail intents, the
git log since the last tag, and every live chat's continuity threads, so the
ledger is not empty on day one.

**What events cannot capture:** a decision Ron and Dave settle in chat with
no artifact. Those still go through positions (`/memory/positions`) and the
journal, as today.

### 2. Every chat of the project's main agent reads the same ledger

The CONTINUITY block in the system prompt gets a project section ("other
chats: …, open promises: …, waiting on Ron: …"), so two Dave chats see each
other's loops. A thread owned by another chat is shown as theirs, not adopted.

### 3. Scheduled check-in

A Clayrune scheduler job (local scheduler, not cloud) wakes the main agent
every few hours (default 3 h, waking hours only, configurable). It reads the
ledger and:

- chases anything quiet past its threshold (child idle with no review, job
  exited unread, promise older than 24 h, restart pending past an idle window);
- does reversible follow-up itself;
- messages Ron only when something needs him. Nothing new means no message.

### 4. Nudge channel (DECIDED WITHOUT RON, 2026-12-09)

Ron answered "both maybe". Pick: **chat first, email as the escalation.** The
nudge lands in the main agent's chat. If Ron has not opened it within 4 h, or
the item blocks work, it also goes out by agent-mail, so his reply still comes
back into the chat. Reversal: one setting (`checkin_channel`:
`chat` / `email` / `both`).

## Generic by construction (Ron, 2026-12-09 09:59)

"The item cannot reflect only how you and I work here. This feature has to be
generic enough to fit any running project any user might engage with."

- **The main agent is whoever the user picked** as the project's lead agent,
  not "Dave". A project with no lead agent gets the ledger and the view; the
  check-in simply has no one to wake until one is chosen.
- **No assumption of git, branches, master, restarts or agent-mail.** Each
  source is optional; a project without it just contributes no entries of
  that kind.
- **"Landed" is per source, with a generic fallback.** A child report is
  closed by the strongest signal the project has: its branch merged into the
  project's own default branch (if the project is a git repo), or Mark
  handled, or the spawner took a turn after delivery. A job exit closes once
  delivered and its session took a turn after. "Live after restart" exists
  only for projects that run the Clayrune server itself.
- **Promises are project-neutral text** from continuity, not shaped by this
  repo's conventions.

## One view, no new buttons

Every chat in a project, whoever started it, is a SOURCE; the ledger is the
one list they feed. The user sees it in the place that already exists: the
project's **Activity** tab gets an "Open loops" section at the top, grouped
as *waiting on you*, *in flight*, *finished, not landed*. Each line names the
chat that owns it and opens that chat. The activity log below stays as is.

The FLOW is the lead agent's chat: the check-in posts there, one message per
check-in that has something to say, so follow-ups arrive as one thread
instead of scattered across the chats that produced them.

## Guardrails

- The check-in may do only what an attended Dave turn may do; irreversible
  steps still go to Ron (AGENT_RULES).
- Unattended-origin ledger lines inherit the learning-system rule: autonomous
  output never becomes autonomous instruction (CLAUDE.md rail 2). The ledger is
  facts with sources, not instructions.
- EMAIL BREVITY rule applies to every nudge.

## Build order

1. `mc/project_ledger.py` store and event writers, plus backfill. Tests.
2. CONTINUITY block reads the project section.
3. Check-in schedule and nudge routing (chat, then agent-mail escalation).
