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

### 2. The project lead reads the ledger in its chat context

The system prompt gets a project ledger section beside CONTINUITY. Each line
attributes open work, pending results or replies to its source.

The prompt uses the existing **Default agent type** setting and matches the
resolved character's scope and name. On a lead conversation's normal context
build or rebuild, `mc/project_ledger_context.py` renders up to 4,096 UTF-8 bytes
from the same projection as the ledger API. The cap includes source references
and the omission notice. Each category gets space before the renderer adds more
items from that category. The projection excludes off-the-record sources. The
prompt omits historical continuity with no source chat and quotes report text
only from known manual chats. Task titles, agent display names, backlog titles
and mail subjects come from their owning records at read time. For new accepted
mail, the store retains the subject only, encrypted until the intent closes.
The prompt uses it while the vault is unlocked. For older mail or a locked
vault, the prompt identifies the sending chat by its task. Each state shows
its count and up to three recent items, with a count of the remaining items.

Mail closes on a recorded reply, intent expiry or an acknowledged human send
in the same Clayrune session after the mail was sent. Clayrune records only the
time of the human send. Older replies in chat may lack this evidence. Agent-log
completion timestamps and automated follow-ups do not serve as human responses.
Git checks origin/HEAD, the current branch's upstream, then the current commit.
A recorded tip, a merged live branch, reachable usage-attributed commits or a
dated merge naming the deleted branch can prove landing.

### 3. Scheduled check-in

A Clayrune scheduler job (local scheduler, not cloud) wakes the main agent
every few hours (default 3 h, waking hours only, configurable). It reads the
ledger and:

- chases anything quiet past its threshold (child idle with no review, job
  exited unread, promise older than 24 h, restart pending past an idle window);
- does reversible follow-up itself;
- messages Ron only when something needs him. Nothing new means no message.

Project Profile owns the opt-in switch, interval, waking hours, channel and
email limit. The local scheduler uses the host's local time for cadence and
the daily email cap. A scheduled turn keeps the lead chat's Clayrune
conversation and native provider, launches with unattended provenance, and
publishes a chat message only when a decision is needed. A busy chat skips
that slot. An empty overdue projection leaves the lead asleep. A dashboard
open of the lead chat and an acknowledged human send in the same chat
provide the read evidence. The profile explains temporary engine and
transport gaps.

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

## One conversation, not a reporting view (Ron, 2026-12-09 10:02)

"I don't want this feature to be yet another reporting tool. I want it to be
an all knowing agent which I can converse with on every aspect of a project
and can independently follow up with me."

- **The lead agent has ONE continuous conversation per project.** Not a new
  chat per topic or per context rollover: a rollover swaps context behind the
  scenes and the conversation carries on. Every topic, every follow-up and
  every check-in lives in that one thread. Same shape as the Desk ruling
  (2026-12-08): one agent that walks with the user, no isolated windows.
- **The ledger is the agent's memory, not a screen.** It is what lets the one
  conversation answer "what's going on with X" about any chat, agent, job or
  email in the project. There is NO "Open loops" view (dropped from the
  previous revision of this spec).
- **Other chats stay.** Dispatched agents and side chats with other agents
  are sources that feed the ledger; only the lead agent's conversation is
  single.
- **New Chat opens the existing lead chat on send.** A project stores the
  selected character's chat ID outside the project records directory. The
  server serializes lead creation and adopts an eligible existing chat when
  there is no current link. Incognito uses the separate chat path.
- **The check-in posts into that one conversation**, one message when there
  is something to say, so proactive follow-ups arrive where the user already
  talks to the agent.
- An attended send takes over the conversation immediately. A preparing
  check-in is canceled and a running one is stopped before the attended
  turn starts. The scheduler records the preempted slot and sends no nudge
  for it. Reopened history counts visible messages after hiding check-in
  prompts and their private output.

## Guardrails

- The check-in may do only what an attended Dave turn may do; irreversible
  steps still go to Ron (AGENT_RULES).
- Unattended-origin ledger lines inherit the learning-system rule: autonomous
  output never becomes autonomous instruction (CLAUDE.md rail 2). The ledger is
  facts with sources, not instructions.
- EMAIL BREVITY rule applies to every nudge.

## Build order

1. `mc/project_ledger.py` store and event writers, plus backfill. Tests.
2. The lead agent's single conversation: one thread per project, rollover continues it, and its context reads the ledger.
3. Check-in schedule and nudge routing (chat, then agent-mail escalation).
