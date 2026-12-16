# Desk chat agent dispatch

Ron chose direct dispatch on 2026-11-03, accepting the prompt-injection risk, and
on 2026-11-19 extended it from campaign chat to the two Studio chats (storyboard
chat and article chat). The Desk bar conversation uses the same dispatch
mechanism when the turn has campaign context.

## User behavior

In campaign chat, supported Claude planners can start agents hired on that
campaign project's Floor. They get the exact active `scope:name` roster, not
the global Bench. Removed hires and missing characters are refused with a reason.
No agent is hired implicitly.

**Settings > Providers > Advanced > Desk agent dispatch** is the default-on
`desk_dispatch_enabled` switch, beside the independent `desk_research_enabled`.
It uses the existing Settings allowlist and gates. Research can be off while
dispatch is on. Disabled/unsupported turns receive no dispatch tool and their
reply gets a deterministic explanation.

The planner sees each hire’s provider and character pins, with model IDs and
effort levels grouped by provider. It can pass `model`, `effort`, or both to
`dispatch_agent`. Each omitted field follows the normal launch settings. An
explicit pick applies to that launch alone and uses the hire’s provider. If
allowance or model quota blocks the pick, the launch is refused. The two-field
`agent` + `task` request follows the existing launch path with the same loopback
body.

Each typed message allows **two launch attempts**, including failed/ambiguous
attempts: one builder plus one specialist, without unbounded fan-out. Invalid
inputs, including unavailable model IDs or effort levels, return 400 without
spending the budget. The transport never retries.

Each successful dispatch immediately saves a target/task card with the child’s
launch model and effort and an **Open child session** deep link. The card is
visible while the planner is still thinking. A blank launch setting displays as
a provider default. Older cards can have no settings line.
The original task can append one completion to the originating thread without
invoking the planner. Open the child session to see and answer questions. If the
child receives outside input before its result commits, the Desk shows a fixed
redirection notice beside its dispatch. Its later replies stay in its own chat.
Later typed messages can discuss a returned result as untrusted data.
If the planner fails after dispatch, cards remain and the error advises checking
them before retrying. Child sessions have their normal tools and human gates.

## Boundary and existing seams

- `mc/desk_dispatch.py` owns admission, capability lifetime, current roster
  checks, the attempt budget, saved cards and the campaign notification sink.
  Its single `admission()` guard is called by `mc/desk_research.py`.
- Only the campaign, storyboard, article, and campaign-backed Desk bar model
  calls enter the server-owned ContextVar (`typed_turn`).
  Admission also requires the actual POST endpoint of that owner's chat
  (`desk_dispatch_owner.ENDPOINTS`: campaign chat, campaign-backed Desk bar chat,
  `/api/desk/storyboard/chat`,
  article chat) and that the request itself names the owner the turn was opened for,
  requires a definite unattributed caller and uses the existing unattended
  signal. An unavailable attribution is logged and retried once, immediately,
  within the same request. If it is still unavailable, the launch tool stays
  closed and the Desk bar refuses the POST and asks the sender to try again. Internal
  calls, reply ingest, listening, scheduled work, storyboard generation, scene revise, ingest, article
  save and every other path have no dispatch tool. This retains the localhost-trust limitations documented in
  `mc/caller_attribution.py`; it is not proof of human identity against deliberately
  detached local processes.
- Claude requires the existing supported fail-closed hooks (CLI 2.1.295+), outside
  safe mode. `desk_research.run` remains the only model runner. It adds exactly
  one strict MCP server, `desk`, only for eligible turns; other calls retain an
  empty MCP config. The read hook admits exactly `mcp__desk__dispatch_agent` only
  when enabled by the adapter. Shell, writes, built-in subagents and unrelated
  MCP tools remain excluded from the planner.
- `mc/desk_dispatch_mcp.py` is a stdio JSON-RPC transport with one tool accepting
  required `agent` and `task` and optional `model` and `effort`. It forwards to
  `/api/desk/dispatch-tool` with a random,
  short-lived capability inherited through the environment, never argv, model
  input or a repo file. Frozen builds use the existing internal hook registry.
- The tool route rechecks the switch, campaign project, active project roster
  and character before launch. `mc/desk_dispatch_model.py` uses the same runtime
  model catalog and effort levels as the Desk picker. It validates any explicit
  picks before the route reserves an attempt. The tool posts over loopback to
  the existing route
  `POST /api/project/<pid>/agent/dispatch`, including normal routing, strict
  character resolution, dispatch trigger and durable launch bookkeeping.
  A one-use server ticket authorizes the exact loopback request. The resulting
  launch row records the authorized project and callback in a server-generated
  dispatch trigger ID. Tasks start with
  `Origin: Desk campaign <id>, agent <planner name>` (storyboard:
  `Origin: Desk storyboard studio:<id>` / `piece:<id>`; article:
  `Origin: Desk article <id>`).
- `notify_session=desk-campaign:<id>` (storyboard `desk-piece:storyboard:<studio|piece>:<id>`,
  article `desk-piece:article:<id>`, Desk bar `desk-piece:agent:<encoded origin>`)
  uses the existing durable completion outbox/inbox. Desk
  notifications must match their committed outbox event at inbox acceptance and
  processing. The handler selects the Desk sink after the claim-fence and
  shutdown checks. Delivery appends a result without calling the planner.
- Send, queue, follow-up, interrupt, revival, and wake paths use the same
  revocation rule for all four owners. The delegation database stores the fixed
  notice and an event tombstone together before outside input is admitted. The
  same lock orders initial completion and revocation in the server. Delivery
  accepts the original completion event or the revocation notice. A committed
  original result can still arrive after someone opens the child's chat and
  continues there. A restart can rebuild a pending notice from its durable
  source, and log backfill cannot restore the revoked result. The Desk uses a
  fixed task label on a redirection if the original launch card was never saved.

### Claude peer messages (B1H)

Claude Code's `ListAgents` / `SendMessage` reach any Claude session on the
machine, from any project, without touching a Clayrune route, so the revocation
above never sees them. A Desk-launched Claude child therefore refuses them:
`mc/desk_peer_fence.py` adds `"crossSessionInbound": "refuse"` to the settings
file the child is started with. Every Claude launch passes its session to
`launch_marker.launch_cmd`, so respawns, rollovers and revivals keep it.

- A Desk child is one carrying the `desk-launch:` trigger stamp or a Desk sink.
  Other sessions get the same command as before.
- The launch requires a recorded peer-message refusal for the exact installed
  CLI version. The built-in baseline is 2.1.337, which passed the original live
  probe. Missing or failed records, unreadable or older versions, and unreadable
  or unwritable launch settings all stop dispatch.
- It stops receiving only. The child can still send, and a reply to it is
  refused like any other peer message.
- Why not detection: with the setting unset (2.1.337), a message absorbed
  mid-turn leaves only a `command_lifecycle` id in the stream-json output, with
  no text and no sender. The transcript holds it, the stream readers do not.
- Channels and Remote Control are two more ways into a session that no Clayrune
  route sees. A Desk child is started without `--channels <value>` and
  `--remote-control [name]`, whatever the project or global `agent_channels` and
  `agent_remote_control` settings say. From Claude Code 2.1.339, Desk children,
  Desk chat processes and Claude one-shots also set `"disableRemoteControl": true`.
  [Claude Code settings precedence](https://code.claude.com/docs/en/settings#exceptions-to-managed-settings-precedence).
- Source of the setting: documented, values `accept`, `hold` and `refuse`, at
  <https://code.claude.com/docs/en/cross-session-messaging> (read 2026-12-07).
  The page gives no minimum version for the key itself.
- Claude Code 2.1.337 ignored an unknown settings key without a warning. A
  supported version or a successful launch alone is insufficient evidence. Run
  `python tools/desk-peer-fence-canary.py` from the Clayrune checkout to check the
  installed CLI. The runner needs Claude authentication and the local Clayrune
  process registry and Claude Code 2.1.339 or later. Each invocation starts
  two disposable headless sessions for an unfenced control. A receiver echo
  produces the expected control `FAIL` and starts a fresh fenced pair.
  A fenced `PASS` (exit 0) requires a sender delivery notice that explicitly
  refuses the canary send, correlated by message ID or by recipient and canary
  token when the notice lacks an ID. The receiver must stay silent through the
  observation window. A fenced receiver echo produces `FAIL` (exit 1).
  A control without an echo, or a fenced run with a hold or without a confirmed
  refusal, produces `INCONCLUSIVE` (exit 2). The output includes observed
  delivery notices and the sender tool evidence for inconclusive attempts.
  The runner records conclusive fenced results in
  `data/desk_peer_fence_verified.json`, beside `data/projects/`.
  `tools/cli-version-check.py` invokes the check for an unverified installed version.
- Limits: managed (policy) settings outrank the launch file, so an administrator
  who changes `crossSessionInbound` there after a pass can reopen the path.
  The canary checks local peer refusal for the installed version. It does not
  exercise Remote Control.

### The Desk's own chat process (B1I)

The chat turn itself is a `claude -p` process (`mc/desk_research.py`), and on a
typed turn it holds the dispatch tool. Measured on 2.1.337 with the chat's own
argv and settings, no dispatch tool and no Desk route:

| Setting | Sender | Result |
| --- | --- | --- |
| unset | ordinary permission mode (`dontAsk`) | delivered mid-turn, quoted in the reply |
| unset | skip-permissions | held (`mode-mismatch`), expired undelivered |
| `refuse` | ordinary permission mode | not delivered, nothing in the stream |
| `refuse` | skip-permissions | refused with a delivery notice |

- The process is listed to other sessions (`ListAgents`) with or without
  `refuse`; `refuse` stops delivery, not the listing.
- `_settings` always carries `"crossSessionInbound": "refuse"`, with or without
  dispatch.
- The planner gets the dispatch tool only when its Claude Code version has a
  recorded peer-message refusal. The reply explains why dispatch is unavailable
  and gives the canary command for an unverified version.
- Research still runs from 2.1.295. On 2.1.295 to 2.1.336 the setting is written
  but unmeasured, so a peer message may still be able to change the reply.

The campaign's `dispatch_sessions` map retains child identities beyond bounded
chat history; `dispatch_receipts` deduplicates events even after result trimming.
If launch succeeded before its card was saved, delivery reconstructs the card
from the live session or durable launch row after verifying its server-issued
dispatch trigger and callback target. The recovered card includes the recorded
launch settings when available. Existing saved cards identify their child.
A missing or moved campaign blocks delivery to a campaign-owned thread. Desk
bar results use the project and agent recorded at launch. An unavailable launch
row defers delivery and the existing inbox retries it.

`static/js/desk-v1-dispatch.js` and its CSS own cards and thread refresh. They use
the existing project/session deep link. Refresh fetches saved chat while the
planner/child is pending, skips requests otherwise, and stops when the chat
element disconnects. All task/result text is escaped. Campaign-chat hooks retain
the draft lifecycle. Monolith edits are wiring only: key/default, asset references
and sink selector; feature bodies live in separate modules.

### Claude one-shot transforms (MC-1244)

The CLI path in `ClaudeRuntime.oneshot()` passes
`--settings '{"crossSessionInbound": "refuse"}'` alongside its tool isolation
flags. Scribe, condense, Distiller, mail laundering and the browser page digest
inherit that setting. A successful offload runs in the Messages API.
The regression test checks the settings passed to the subprocess. Live peer
delivery to a one-shot remains unverified.

## Studio chats (storyboard and article)

`mc/desk_dispatch_owner.py` is the one place that knows how each owner is named,
where its record and thread live and which endpoint may open a turn. `desk_dispatch.py`
keeps admission, the attempt budget and delivery and asks the owner module.

| Owner | Sink | Record | Thread |
|---|---|---|---|
| campaign | `desk-campaign:<id>` (unchanged) | `campaigns[id]` | `chat` |
| storyboard | `desk-piece:storyboard:<studio\|piece>:<id>` | `storyboards[<studio\|piece>:<id>]` | `thread` |
| article | `desk-piece:article:<id>` | `studio_articles[id]` | `chat` |

Every record also carries its own `dispatch_sessions` and `dispatch_receipts`. A
storyboard rewrite (`put_storyboard`) carries them across, as it does the thread.

- **Project and roster.** Dispatch needs a project: the article's own project, or the
  `project_id` the storyboard page sends. With none (the no-project Studio fallback
  agent) the chat has no dispatch tool and answers as before. The roster is that
  project's active hires. Explicit model and effort picks use the hire's provider.
- **Delivery.** Same receipt dedupe and blocked/deferred semantics as campaign. A
  missing piece (deleted/trashed article, unsaved or piece-less storyboard) or a
  moved project blocks delivery and never re-dispatches. A storyboard record names
  no project, so its saved card is the project it launched under.
- **Prompt.** Studio chats are told the tool is the one thing they have beyond
  reading web pages, and to use it for work they cannot do themselves (writing
  files, building an HTML page, code). Their reply (`reply`/`change`/`proposal`) JSON
  contracts are unchanged. A child's result reaches a later turn labelled as
  untrusted child data, never as the user or the agent.
- **UI.** `desk-v1-story-chat.js` and `desk-v1-article-chat.js` render cards through
  `DeskV1Dispatch.card` and poll the saved thread with `DeskV1Dispatch.watch` while a
  child is pending. `watch`/`refresh` take either a campaign id (original form) or
  `{ url, status }`.
- **Failure after dispatch.** The chat returns 502 saying to check the conversation for
  dispatched sessions before retrying; the saved user turn and cards stay.

## Desk bar conversation API (B1)

| Method | Route | Contract |
| --- | --- | --- |
| GET | `/api/desk/projects/<project_id>/chat` | `{agent: {ref, name}, thread}` for the current Desk agent. A first conversation has an empty thread. |
| POST | `/api/desk/projects/<project_id>/chat` | Takes `{message, place, agent_ref?, scope?}` and returns `{agent, provider, model, turns}` plus `thread` after dispatch and `campaign` when suggestions were saved. |

- Both routes resolve the project's active Desk hire through `presence.desk_agent`.
  Send the last observed `agent_ref` to catch a picker change before sending.
  A missing pick, removed hire, or mismatched reference returns 409. An unknown
  project, deleted character, or out-of-project campaign or piece returns 404.
  Dashboard reads and human-typed sends use caller attribution. Refusals return
  403. An overlapping send to the same project returns 409 immediately, including
  when the selected agent has changed. The campaign panel chat takes the same
  turn (`mc/desk_turn_guard.py`), because both replace a campaign's suggestion
  lists. The storyboard and article chats do not write those lists.
  The campaign panel takes the turn for the campaign's project, and checks that
  project again as it saves the reply. A campaign moved mid-turn gets a 409 and
  neither the thread nor the suggestions are written (dispatch cards already
  saved stay).
  The user can send again once the current answer finishes. Unreadable Desk data
  returns 503.
- `place` is `{surface, campaign_id?, piece_id?}`. Surfaces are `home`, `calendar`,
  `campaign`, `composer`, `piece`, `studio`, `storyboard`, `article`,
  `connections`, and `library`. Campaign IDs apply to Calendar and the
  campaign or content surfaces. Piece IDs apply to the campaign and content
  surfaces. The server fills in a piece's stored campaign ID and checks project
  ownership. Campaign requires an ID. Optional `scope` uses the existing chat
  selection shape `{kind: "card", id, label}`.
- Each returned turn carries `place` with nullable IDs. The client can compare
  successive places to draw a divider. The latest 100 turns live in
  `data/desk.json` under `agent_threads[project_id][agent_ref]`. Campaign panel
  histories stay at `GET /api/desk/campaigns/<id>/chat`.
- A human-typed turn with a campaign belonging to the project can save
  suggestions and use bounded dispatch from Calendar, Campaign, Composer, Piece,
  Studio, Storyboard, or Article. Home, Connections, and Library answer with
  project context. A campaign from another project is refused. A dispatch
  result returns to its original agent thread and place, including after the
  picker changes. The launch notification carries that origin for recovery if
  the card write was interrupted. The suggestions `PUT` route is not a chat turn
  and does not take the turn guard.

## Validation and handoff

B1's Flask tests use an isolated Desk file and stub model and launch calls.
They cover picker round trips, place metadata, caller refusals, atomic
suggestion saves, and dispatch-result delivery after a picker change or an
interrupted card write.

Model and effort tests cover the original two-field payload, separate and combined
picks, hire-specific catalogs, refusals that leave the attempt budget intact,
the allowance and quota boundaries, saved card settings and crash recovery.
The campaign, storyboard and article browser smokes check the settings line.

Studio owners: `tests/test_desk_dispatch_studio.py` (admission per endpoint and
owner, non-typed refusal, sinks, launch origin/sink, whole typed turns for both
chats, delivery into the right thread, dedupe, blocked piece, inbox routing);
smokes `desk-v1-story-chat.mjs` and `desk-v1-article-chat.mjs` cover the cards and
polled result. A real child run from a Studio chat needs a human-typed message
(agent-attributed POSTs are refused by design) and is not verified.

The new dispatch tests cover every excluded context, typed/attributed callers,
provider/project/switch checks, unknown/removed targets, turn expiry, input/cap
failures, existing dispatch route/origin/notify, independent research switch,
model failure after launch, deterministic disabled notice, existing durable
inbox return, question callbacks, trimming/dedup and missing-card recovery,
read-hook isolation, MCP protocol and frozen entry. B1G route tests cover live
steer, queue, follow-up, interrupt, revival, job wakes, and question answers
against a reopened delivery database. The Claude stream reader recognizes
background completion notifications and native wakes from idle. The CLI does not
expose a peer message merged into a running turn, which is why B1H refuses them
instead (`tests/test_desk_peer_fence.py`). Settings tests round-trip
both switches. Existing Desk composition/research/product/routes and notify
tests run alongside them. Exact commands/results are in the integration journal.

Campaign-chat smoke uses worktree assets at 1440/390: pending card, escaped task,
deep link, later result with no model POST, column fit and reload, plus existing
composer/repaint/pop-out cases. Boot smoke covers the SPA wiring.

A disposable real Claude `claude-haiku-5-5` probe exercised the actual campaign
route, existing runner, MCP handshake/tool call and existing dispatch route;
only the final child launcher was stubbed. One launch recorded, HTTP 200, saved
card and honest planner reply saying `dispatched`, not `finished`. No real
campaign/live config changed. This does not certify real child execution or
production delivery across a server restart. Frozen entry is unit-tested;
packaged builds and POSIX CLI execution remain unverified.

Dave owns review/merge, post-merge campaign/boot smokes and restart/live
verification. This build does not merge, push, restart or alter live config.
Turning off the Settings switch removes the tool; existing children and queued
results continue normally.
