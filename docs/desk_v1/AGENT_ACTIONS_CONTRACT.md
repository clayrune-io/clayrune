# Desk agent actions: contract (phase 1)

Status: DRAFT for Dave's decisions, 2026-12-10. Design only; no code changed.
Ask (Ron): the Desk agent does everything short of Ron's passcode and submit/publish, so a campaign can be run by chat from a phone.

## 0. Diagnosis check (Dave's findings, verified against the code)

- **Empty piece list: confirmed.** `desk_agent_chat._answer` (`mc/desk_agent_chat.py:162-171`)
  sends a campaign-less payload (Home, Connections, Library, Calendar, loose posts) of
  `project`, up to 40 campaigns as `{id,title,state}`, `pieces` = the focused piece or
  `[]`, `conversation`, `message`. No accounts, `now`, timezone or dates.
- **Two more blind spots.** In a campaign, `reply._piece_rows` (`mc/desk_chat_reply.py:150`)
  lists at most 40 pieces and drops `plannedAt` (`desk_pieces.py:289`). Loose posts
  (`campaign_id` null) are never listed unless focused.
- **"Cannot" is in the prompts too** (`_INSTR_CHAT`: "you cannot edit a piece";
  `_INSTR_DESK`). Fixing context alone leaves the agent refusing.
- **Existing agent write paths, all narrow:** `suggest`; `edit` (FILLS an unsaved
  composer field, the person saves); `change` (storyboard, page-applied, one Undo);
  `proposal` (article); `revise` (a button); dispatch (typed turn only). `PlaceTurn.operations`
  + `allow()` (`mc/desk_place_turn.py`) is the seam this contract extends.
- The model reads only its payload (no Desk-store read), so the fix is a payload change.

## 1. Inventory

Agent today: Y = reachable from chat, n = not. Class: **OK** agent may (v1) · **OK2**
agent may, later phase · **GATE** human only, no exceptions · **HOLD** human-only for
now (no undo the agent can run, or policy open).

| # | Action | Route today | Agent today | Class |
|---|---|---|---|---|
| 1 | Create campaign (draft/proposed) | `POST /api/desk/campaigns?shape=v1` (logic lives in the route file, `desk_routes.py:493`) | n | OK2 |
| 2 | Edit campaign brief/title/colour/goal text | `PATCH /api/desk/campaigns/<id>?shape=v1` | n | OK2 |
| 3 | Edit limits: cadence, end, accounts, caps, approval, budget | same PATCH; budget raise/remove is person-only (`forbid_budget_widen`, `desk_campaign_budget.py`) | n | HOLD (draft only, Q4); budget GATE |
| 4 | Suggest what/when/where | `PUT .../suggestions`, chat `suggest` | Y | OK (exists) |
| 5 | Accept a suggestion into a piece | `POST .../materialize` (`desk_suggestion_pieces.materialize`, idempotent) | n | OK |
| 6 | Dismiss a suggestion | `POST .../suggestions/<id>/dismiss` | n | HOLD (no inverse) |
| 7 | Create piece (post/article/video), loose or in a campaign | `POST /api/desk/pieces` | n | OK |
| 8 | Edit piece title | `PATCH /api/desk/pieces/<id>` | n | OK |
| 9 | Edit piece text / a version's text | `PATCH` piece / `PATCH .../versions/<vid>` | proposal only, person saves | OK |
| 10 | Attach an account (add a version) | `POST .../versions` | n | OK (campaign's own accounts only) |
| 11 | Change a version's account | `PATCH .../versions/<vid>` `account_id` | n | OK (same rule) |
| 12 | Set/move date and time (`scheduled_at`, `planned_at`) | `PATCH` version / piece | time-of-day proposal only | OK (never on approved, Q3) |
| 13 | Attach/detach media from the library | `POST/DELETE .../assets` (`add_asset` accepts only files already under data/uploads) | n | OK |
| 14 | Picture/video prompt, scene edits | storyboard `PUT` | Y (page-applied `change`) | OK (exists) |
| 15 | Duplicate a post | `POST .../duplicate` (undo exists: `DELETE .../duplicate`) | n | OK |
| 16 | Save as draft / set state `drafting` or `planned` | `PATCH .../versions/<vid>` `state` in `WRITABLE_STATES` | n | OK for `drafting`,`planned` only; `skipped`,`archived` = row 18 HOLD; `needs_review` = row 17 GATE |
| 17 | **Submit for review** (`needs_review` + `draft_status: in_review`) | same PATCH; the composer button | n | **GATE** (Ron's words; see 4.4) |
| 18 | Archive a post | `POST .../archive`; unarchive is human-only (DK1) | n | HOLD |
| 19 | Trash a post / delete a campaign | `.../trash`, `DELETE /api/desk/campaigns/<id>`; restore is human-only | n | HOLD |
| 20 | Pause / resume project or campaign | presence `PATCH`, campaign `PATCH`; resume is person-only | n | HOLD |
| 21 | Estimate a render (free) | `POST /api/desk/engines/estimate`, `.../render/estimate` | n | OK2 (read) |
| 22-23 | Submit a render job (spends); per-job spend limit | `POST .../engines/jobs`, `.../renders`, `PUT .../engines/<id>/limit`: human + passcode | n | **GATE** |
| 24 | Autopilot preview (free read) | `POST .../autopilot/preview` | n | OK2 (read) |
| 25-26 | Autopilot Activate / Confirm / Off | `.../autopilot/activate`, `.../off`: `@human_only` (+ passcode to activate) | n | **GATE** |
| 27 | Start / Approve / Renew campaign | `.../start|approve|renew`: human + passcode | n | **GATE** |
| 28 | Approve a version / publish / schedule send | `.../versions/<vid>/approve`: human + passcode + digest | n | **GATE** |
| 29 | "I posted it", delete a published post | `.../posted`, `.../delete-post` | n | **GATE** |
| 30 | Send an engagement reply | `POST .../engagement/<id>/reply`: human + passcode | n | **GATE** |
| 31 | Accounts: add, remove, capability, how it is read | `POST/PATCH/DELETE /api/desk/accounts` | n | **GATE** |
| 32 | Connect / disconnect / test a service, vault keys | `.../connect/*`, secrets vault | n | **GATE** |
| 33-34 | Pick the Desk agent, product docs, read settings; confirm/reject learned findings | presence `PATCH`, account read settings, `.../findings/*` | n | **GATE** (a human stays on one side of the learning loop) |

Row 17 is not enforced server-side: `WRITABLE_STATES` includes `needs_review`
(`desk_pieces.py:61`) because the revise flow saves its result in that state. The
gate is held by what the action layer offers, not by a 403.

## 2. Mechanism

**Structured actions in the reply, applied by the server after the model returns,
inside the same request.** The reply object gains one key beside `reply`/`suggest`/`edit`:

`{"reply": "...", "act": [{"verb": "set_text", "piece_id": "p1", "version_id": "v1", "value": "..."}, {"verb": "set_time", "piece_id": "p1", "version_id": "v1", "at": "2026-12-14T09:00:00-08:00"}]}`

**2.1 Same validation, no parallel write path.** Each verb handler calls the
library function the route calls (`desk_pieces.update_version`, `create_piece`,
`add_version`, `add_asset`, `desk_suggestion_pieces.materialize`,
`desk_piece_duplicate.duplicate_post`) with **agent-level flags written
explicitly**: `person=False, human=False`. It never inherits "the request came from
a person's browser" (`_persons_save`, `desk_routes.py:766`; `human=not
is_unattended_caller()`, `:802`), which would grade the agent's write as the
person's. With `person=False` the library already refuses text edits on an approved
or sent version (`desk_pieces.py:472-475`) and moving an approved post to another
day (`desk_schedule_rule.py`). Reusing those refusals is the point.

Needing a carve-out first (U0a): campaign create/patch logic sits in the route file;
there is no "remove a version" function (undo of row 10). Loopback HTTP: see Q1.

**2.2 A verb is data.** `registry` lists `verb -> (module, schema, gate-check)`;
each verb body is its own module. An unlisted verb is dropped and named in the
turn's refusal note (as `PlaceTurn.allow` does). `PlaceTurn.operations` gains
`'act'` the way `'edit'` is there now, so a screen can opt out.

**2.3 Order and atomicity.** Actions run in listed order, each in its own Desk
transaction (`desk._store_lock`) on fresh state. A failed action is recorded `failed`
with the library's message and the rest still run. Hard cap per turn (Q6). Every id
must be in the payload the agent was given or created earlier in the same turn.

**2.4 Receipts and undo.** Each action leaves a record on the agent's turn, next
to `outcome` (`desk_agent_turn_outcome`, `KEPT_FIELDS`):

`{id, verb, target:{piece_id,version_id?}, status: applied|failed|undone, before:{field:value}, after:{field:value}, stamp:<piece.updated_at after>, note?}`

Undo is `POST /api/desk/projects/<pid>/chat/<turn>/acts/<id>/undo`, **human-only**
(same refusal as the chat POST). It runs the inverse through the same library with
`person=True`, only if the field still equals `after` (else 409 "changed since").
Inverses: text/title/time/state = write `before` back; create_piece = `delete_piece`
while nothing on it is approved or sent; duplicate = `discard_copy`; asset =
`remove_asset`; materialize = delete the piece it made; attach account = new
`desk_version_discard` (unused draft version only). Nothing the agent does ever holds an approval.

**2.5 What Ron sees.** Under the agent's reply, one line per action (verb in plain
words, the target's title, an **Undo** button; a failed one shows its reason, no
button). The page then calls `store.load()` once so cards, calendar and counts
repaint; a composer open on an acted-on post shows "changed by <agent>, reload"
instead of silently saving over it. Receipts live in the turn record, so they
survive reloads.

**2.6 Composer carve-out.** In a composer with a focused piece, text, time and
prompts stay on today's `edit` path (fills the unsaved field, the person saves); a
server-side write would race the person's unsaved text. `act` applies to records not
open in an editor, which is the phone case.

## 3. Context: what the agent must be able to read

One builder, `desk_agent_context.build(store, project, place)`, used on **every**
surface (campaign and campaign-less), replacing the two inline payloads. Budget
about 24 KB of JSON (about 6k tokens); the existing 12 x 1500-char conversation
stays on top of that.

- `now`, `timezone` (absent on campaign-less turns today).
- `accounts` (<=20): id, label, platform, connected.
- `campaigns` (<=20, newest first): id, title, state (v1 words), cadence, end,
  account ids, counts by version state.
- `pieces` (<=60 project-wide, loose posts included, needs-attention and upcoming
  first; the open campaign's pieces get priority): id, title, kind, campaign_id,
  `planned_at`, and per version: version_id, account_id, state, `scheduled_at`,
  failure (<=200 chars), body excerpt (<=160). Focused piece: full text (<=3000, as now).
- `totals` with `truncated: true` when anything was cut ("I can see 60 of 140").
- **Never in the payload on a turn that can act:** engagement/inbox text, research
  results, harvested signals, anything fetched from outside (see 4.3).
- Unreadable store or jobs: the `generation_jobs_note` pattern (say so, never read it as "nothing there").

## 4. Safety

4.1 **Human-typed turns only.** `act` runs only when `desk_dispatch.chat_caller_refusal()`
is None at apply time (the decision the POST already used) **and** the request is the
chat POST endpoint. The dispatcher is called from `run_reply`, not exposed as a route,
so no other entry point (scheduled, steward, tool callback, outside reply, a dispatch
child's report) reaches it. No mid-turn tool token is needed: actions are parsed from
the finished reply.

4.2 **Kill switch.** `desk_agent_actions_enabled` in config (Settings > Providers >
Advanced, beside "Desk agent dispatch"; precedent `desk_dispatch_enabled`,
`settings_routes.py:323`, `settings-ownership.js:48`). Read every turn, so off stops
the next message with no restart. Off: `act` is removed before anything runs and the
reply says "Not done from this screen: actions are off in Settings."

4.3 **Injection is bounded, not eliminated.** The registry has no gate, spend,
credential, account, approve/publish/submit/start/autopilot verb, so a hijacked turn
cannot reach a gate; it can only edit drafts. Defences: human-typed turn only (4.1);
no third-party text in the payload (3); per-turn cap (Q6); receipts and undo; kill
switch. Residual path: a piece's own body can hold imported text
(`desk-v1-text-import`, article import) the agent reads as data (Q8).

4.4 **Gates by omission, pinned by a test.** A test walks the registry and fails if
any handler can reach `approve_version`, `transition_version`,
`start/approve/renew_campaign`, `autopilot.activate`, an engine submit, an account or
vault write, or writes `needs_review`/`draft_status: in_review`. Row 17 needs it
because the server does not refuse it (Q2).

4.5 **Approved/scheduled/sent are off limits** (Q3): the handler checks
`APPROVED_STATES+SENT_STATES` on every version of the piece first and answers "this
one is approved; send it back to review yourself". That also covers
`_review_media_change`, which withdraws approvals when media changes.

4.6 **Provider.** `act` is plain JSON in the reply: no certified tool boundary needed.

## 5. Build plan (independent units, one file per concern)

Order shows dependencies; units on the same row can be built in parallel worktrees.

| Unit | File(s) | Depends | Tests / smoke |
|---|---|---|---|
| U0a | `mc/desk_campaign_v1_write.py` (create/patch bodies lifted out of `desk_routes.py`, behaviour-preserving); `mc/desk_version_discard.py` (remove an unused draft version) | none | existing `tests/test_desk_*campaign*` unchanged + new `test_desk_version_discard.py` |
| U1 | `mc/desk_agent_context.py` (section 3); wire into `desk_agent_chat._answer`; trim the "cannot edit" lines in `desk_chat_reply` prompts | none | `tests/test_desk_agent_context.py`: Home payload lists loose + campaign pieces, `plannedAt`, accounts, `now`; size under budget at 500 pieces; `truncated` set; no engagement text |
| U2 | `mc/desk_agent_act/registry.py` (data), `guard.py` (4.1, 4.2, 4.5), `journal.py` (2.4 record), one module per verb: `set_text.py`, `set_title.py`, `set_time.py`, `create_piece.py`, `attach_account.py`, `attach_media.py`, `materialize.py`, `duplicate.py`, `set_state.py` | U0a | `tests/test_desk_agent_act_*.py`: per verb success, refusal on approved version, undo restores, undo 409 when changed; gate-walk test (4.4) |
| U3 | `mc/desk_agent_act_turn.py` (`PlaceTurn` hook: `'act'` in `OPERATIONS`, instruction text, `allow`, `finish`); small hook in `run_reply`; `KEPT_FIELDS` += `'acts'` | U2 | `tests/test_desk_agent_act_turn.py`: untyped caller gets no actions; kill switch off drops them; cap; unknown verb named in `refused` |
| U4 | `mc/blueprints/desk_agent_act_undo_routes.py` | U2 | route tests: agent caller 403, human ok, stale 409 |
| U5 | config key `desk_agent_actions_enabled` (`server.py` default, `settings_routes.py` whitelist, `settings-ownership.js` toggle) | none | settings route test; toggle appears |
| U6 | `static/js/desk-v1-agent-actions.js` + `static/css/desk-v1-agent-actions.css` (receipt rows, Undo, `store.load()`, composer stale note) | U3, U4 | `tools/smoke/desk-agent-actions.mjs` (Playwright, run on main checkout; phone viewport 390px included) |
| U7 | live check: Ron types one message ("add a post on X for Friday 9am") on a phone | all | manual; an agent cannot do it (`discovery_desk_dispatch_human_typed_only`) |

Phase 2: campaign create/patch-text verbs (rows 1-2), free reads (21, 24), archive/trash/pause once an undo needs no human-only route.

## 6. Open questions (not decided; Dave picks)

**Q1. How is the write applied?**
- A. In-process library calls with explicit agent flags (**recommended**). Same
  validation, no HTTP hop, no caller-classification guesswork.
- B. Loopback HTTP to the real routes with a one-use ticket (as `desk_dispatch_launch`).
  Literal "same route", but routes grade the caller by session heuristics
  (`is_unattended_caller`, `is_agent_caller`) a server-side call does not satisfy cleanly.
- C. Page applies each action (as storyboard `change`). Only while the page is open; repeats logic in JS.
Cost: A needs U0a; B a ticket path in every route; C JS per verb.

**Q2. Row 17 "Submit for review" is policy, not enforced.**
- A. Omit from the registry, pin by test (**recommended**). No change to the revise flow.
- B. Also make PATCH `needs_review` refuse agent callers except the revise writer.
Cost: B touches the revise path and its tests, and risks stalling revisions.

**Q3. Approved or scheduled posts.**
- A. Agent refuses and tells Ron to send it back to review (**recommended**).
- B. Allow a same-day time move; post returns to review (matches DK2 for non-persons).
- C. Allow any change; it withdraws approval.
Cost: B/C let the agent cancel an approval Ron gave; un-cancelling needs his passcode.

**Q4. Campaign limits on a draft campaign (cadence, end, accounts).**
- A. Agent fills them on `draft`/`proposed` only; Start's passcode gate still checks bounds (**recommended**, phase 2).
- B. Never; Ron types limits himself.
Cost: A needs the U0a carve-out; B leaves "run a campaign by chat" half done.

**Q5. Kill-switch default and scope.**
- A. One global toggle, default ON, like `desk_dispatch_enabled` (**recommended**: Ron asked for this).
- B. Default OFF until Ron turns it on.
- C. Per project.
Cost: B fails the first phone use with a Settings instruction; C adds a per-project row.

**Q6. Blast radius per turn.**
- A. Hard cap 8 actions (**recommended**).
- B. Cap 8 plus an "Apply the rest" button beyond 3.
- C. No cap.
Cost: B adds a pending state to persist and recover.

**Q7. Archive, trash, pause: allow now?**
- A. Hold until an undo needs no human-only route (**recommended**). Unarchive/restore/resume are human-only (DK1); an agent Undo button would 403.
- B. Allow; the receipt says only Ron can bring it back.
Cost: B lets one mistyped message withdraw posts only the dashboard can restore.

**Q8. Imported text inside pieces.**
- A. Accept; rely on caps, receipts, undo (**recommended**).
- B. Pieces whose `source` is an import become read-only to `act`.
- C. Fence piece bodies as quoted data and drop `act` when the focused piece is imported.
Cost: B/C need a reliable "imported" marker; `source` is set on suggestions, not verified for article/text import.

## 7. Not verified in phase 1
Per-verb behaviour is read from library code, not run (read-only phase); whether
`store.load()` repaints every surface after an out-of-band write (U6 smoke decides);
the import marker in Q8.
