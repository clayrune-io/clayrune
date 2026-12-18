# MC-892: letting lines leave the always-loaded memory index (plan, no code)

Backlog `dae8d6e7`. Written 2026-12-18. Plan only: nothing here is built, and
this run edited no code, no config and no memory file. Verbatim lines, the
per-line table and the scripts are in the gitignored journal
`docs/_journal/dae8d6e7-index-eviction-plan-evidence.md`.

## 1. Verdict

**Build the delivery gate, and do not expect it to clear the index.** Run by
hand on today's index it lets 8 of 133 lines leave (1,769 B, 7% of the index).
Only 2 lines (454 B) pass under both ways of defining "needed" that were tried,
and only 1 of those (152 B) is outside the sections that should never leave.
None of the 20 machine-dated lines passes. If hand-curated lines stay
off-limits, the gate frees 0 B.

Three findings change the picture the ruling was made in:

1. **The size limit is a cliff, not a cost.** The CLI itself cuts the index at
   24.4 KB and loads only the part before the cut. 771 of 7,531 sessions since
   2026-08-01 started with trailing index lines missing. The index header says
   nothing truncates it. That is false on the installed CLI.
2. **Dollars are not the reason to shrink it.** With prompt caching measured,
   the whole index is 1.9% of input-side spend. Churn costs nothing extra: the
   index is written to the cache fresh in every session either way.
3. **The fold that shipped with MC-1266 has no delivery check** and sends
   lines to one note that unattended sessions are never given. It has not
   fired yet (no stamped line exists), so closing it now costs nothing.

So the index stays full and bounded by refusal (already live), the gate lets
the few provably redundant lines rotate out, and an alarm watches the cut.

## 2. What was measured (2026-12-18)

| item | value |
|---|---|
| index, on disk / newline-normalised | 24,819 B / 24,667 B, 152 lines, 133 bullets |
| budget (`index_byte_budget`) | 24,576 B, so 91 B over |
| corpus | 7,803 units: 866 topic, 6,801 archive, 130 position, 6 managed |
| real messages replayed | 8,219 unique (3,735 dispatch, 4,484 live turns), 90 days |
| production delivery counters | 12,052 events since 2026-08-24 (6,961 dispatch, 4,903 per-turn) |
| lines with a link to a live note / without | 95 (17,353 B) / 38 (6,673 B) |
| machine-dated lines (none stamped `auto`) | 20 (3,596 B), none linked |
| lines over the 200 B line cap | 28, carrying 1,541 B above the cap |

The replay calls the production search function on each real message at the
production depth (6 + 2 linked at dispatch, 12 + 2 on a live turn). It uses
today's corpus, so every rate is an upper bound.

## 3. The gate

### 3.1 Definitions

- **Line**: one bullet of the index.
- **Distinctive token**: a search-tokenizer token found in at most 0.5% of
  corpus units (39 today).
- **Carrier**: a retrieval unit, other than the line, that holds its
  knowledge. Either (a) a note the line links to and that resolves, or (b) a
  topic, position or archive unit holding at least 60% of the line's
  distinctive tokens (at least 3 required). The line's own moved copy is never
  a carrier before the move.
- **Need event**: a real user message (the first message of a session, or a
  message typed into a live one) from the last 90 days, with injected text
  stripped and exact repeats removed, that shares distinctive tokens with the
  line. Two cut-offs are computed: at least 3 shared tokens (strict) and at
  least 2 (loose). The line's own text is never used as a query.
- **Delivered**: for that message, a carrier is among the hits the production
  search returns at the production depth. Only channels that put text into a
  prompt count: the dispatch read floor and the per-turn refresh. A push
  "would send" does not count while `memory_push_mode` is `report`.

### 3.2 Pass rule

A line may leave only when all of these hold:

1. it has at least one carrier;
2. it has at least 5 need events under the strict cut-off;
3. a carrier was delivered on at least 80% of need events under the strict
   cut-off **and** on at least 80% under the loose one;
4. a carrier has a production delivery in the last 30 days (the live
   counters, not the replay);
5. its section is on the operator's list of sections that may be evicted
   (section 4).

### 3.3 Missing evidence fails closed

The verdict is STAY when any of these is true: no carrier; fewer than 5 need
events; the delivery counters are missing, unreadable or younger than 30 days;
fewer than 1,000 real messages were found; the replay raised; the section list
is absent. A move is allowed only by an explicit PASS record written by a gate
run in the last 7 days whose stored hash equals the line's current text. No
record means the line stays.

### 3.4 After the move

The ruling says "delivered afterwards", so a pass before the move is not
enough. A moved line is on probation for 60 days, with its full text and its
carriers in a ledger. Each week the gate recomputes on messages since the
move. Three need events with at least 80% delivered confirms it. A carrier
that no longer exists, a rate under 80%, or day 60 without confirmation puts
the line back (or raises a finding when there is no room).

### 3.5 Why it is not green in the seat 7 F1 scenario

In F1 the 67 lines were copied into the archive, the unit count rose by
exactly 67 (the M5 gate passed), and the lines were delivered on 0 of 160
tasks. This gate differs at each step that failed there:

- A copy existing is not evidence. The moved copy is not a carrier, and rule 3
  asks for measured top-k delivery on real messages.
- A line retrieving itself is not evidence. Queries are real messages only.
- Zero deliveries is a fail (0% is under 80%), and no need events is also a
  fail (rule 2).

Today's index shows the same gap F1 found: 118 of 133 lines have a carrier
somewhere (an existence check would be green for all of them), 8 pass delivery
under one cut-off and 2 under both. The looser test once suggested for this
gate, "the carrier was delivered at least once on any task", would pass 100
lines (18,059 B). That measures delivery in general, not delivery when the
line is needed, and is rejected here.

## 4. Lines that matter mid-session

"The ranker runs once at dispatch" is no longer accurate. Since 2026-09-06 it
also runs on every message typed into a live session (4,903 of the 12,052
recorded deliveries). It still never runs on what the agent is doing: the
tool-stream push observer only logs.

Measured for the gotchas section (39 lines, 8,024 B): 25 lines link to a note.
For 22 of them that note would have been pushed during tool use in at least 5
sessions each (60 to 538), against a median of 7 user messages that needed the
line. Their need shows up in tool output far more often than in what the user
types, and nothing delivers there. Those push counts are an upper bound: push
precision has not been graded by a person.

**Rule.** Eviction is opt-in by section. The gate reads a config list of index
headings whose lines may leave. The default is empty, so with no list nothing
moves. The proposed list leaves out the feedback section (standing
instructions, which must reach every prompt unconditionally) and the gotchas
section. That keeps 59 lines (11,230 B, 47% of bullet bytes) resident whatever
their delivery numbers say. They become candidates only when a tool-stream
channel really delivers and the gate counts tool-stream need events. Neither
is in this plan.

**Limit, stated plainly.** A line in any other section can also matter at a
moment no user message announces. The gate cannot see that. Probation and the
ledger bound the damage; they do not remove it.

## 5. The gate run by hand on today's index

Loose cut-off (need = 2 shared tokens):

| verdict | lines | bytes |
|---|---|---|
| PASS | 8 | 1,769 |
| carrier exists, delivered on under 80% of need events | 29 | 5,859 |
| carrier exists, fewer than 5 need events | 81 | 13,787 |
| no carrier | 15 | 2,611 |

Lines passing (delivered / need events; strict in brackets):

| section | line topic | B | loose | strict |
|---|---|---|---|---|
| architecture | Windows autostart pointer | 166 | 10/10 | (0/0) |
| architecture | stale front-end delivery pointer | 186 | 5/5 | (0/0) |
| gotchas | worktree junction wipe pointer | 302 | 27/32 | (8/8) |
| gotchas | Windows installer pinning pointer | 237 | 12/15 | (0/1) |
| testing | mobile emulator harness pointer | 152 | 18/19 | (6/6) |
| testing | Codex allowance note pointer | 228 | 6/6 | (4/4) |
| decisions | steward scope pointer | 179 | 10/12 | (0/0) |
| memory | index byte-cap note pointer | 319 | 6/6 | (0/0) |

Under the strict cut-off a different set of 8 passes (1,787 B): two feedback
lines, the settings-modal pointer, two more gotchas, the learning-safety-rails
pointer, and the two that pass under both. The verdict of 12 of the 14 lines
flips with one parameter, which is why rule 3 requires both.

| what may move | lines | bytes freed |
|---|---|---|
| pass under either cut-off | 14 | 3,102 |
| pass under both (rule 3) | 2 | 454 |
| pass under both, section list applied (the full rule) | 1 | 152 |
| machine-dated lines only (the MC-1266 scope) | 0 | 0 |

All 14 are hand-curated lines linking to a note, and every carrier was
delivered in production in the last 3 days. The 8 oldest dated lines that were
proposed for a move on 2026-12-18 all fail: 5 have under 5 need events, 2 have
no carrier, and one (the 2026-09-01 Windows networking line) had 12 need
events with its archive twin delivered on none of them. A twin sharing 69 to
92% of the words was not a delivery.

**Is it enough?** It clears today's 91 B overrun with 61 B to spare, which is
less than one new line. It does not make the index self-limiting, and no
fail-closed gate can: 81 lines (13,787 B) have had fewer than 5 moments of
need in 90 days, so there is no evidence either way for them.

## 6. How this joins the MC-1266 guard

State today: the guard folds only `[date auto]` lines, the index holds none,
and the fold file does not exist. So new machine lines are refused. A refused
line is not lost: its source entry is already in the archive.

- **Stamped lines get the same gate.** As shipped, the fold moves the oldest
  stamped line with no delivery check, into one shared note marked
  `origin: unattended`. Unattended sessions are never given that note, and
  every folded line competes as a single growing document. That is the F1
  shape again. The fold must ask the gate and fold only a PASS (unit U1, U3).
- **Existing unstamped dated lines stay where they are.** A date does not
  prove a machine wrote the line. Stamping them would change nothing today,
  because 0 of the 20 pass.
- **Lines a person typed** are moved by machinery only if Ron says so (Q1),
  only when they link to a live note (the existing demoter already refuses a
  line with no target), only on PASS, and with the text kept in the ledger.
- **Where a moved line goes.** A linked line is removed by the existing
  `demote_line`; its note stays. Its text goes to a JSON ledger beside the
  notes (not a `.md`, so it is not a retrieval unit, and not under
  `data/projects/`). The shared fold note stops receiving lines.

## 7. Is size the real cost?

| measurement (358 sessions, 2026-11-20 to 12-18) | value |
|---|---|
| prompt tokens that were cache reads / writes | 93.5% / 6.5% |
| blended price per prompt token (1.0 = uncached) | 0.22 |
| turns per session, median / mean | 46 / 108 |
| index share of prompt tokens (at 4 B per token) | 3.7% |
| index share of input-side spend, cache-adjusted | 1.9% |
| first call of a session: cache read / write, median | 17,600 / 61,618 tokens |

- **Size, in money: small.** Removing 2 KB saves about 0.15% of input-side
  spend. The 44-line variant's 7.9 KB would have saved about 0.6%.
- **Churn: no extra cost.** A session's first call reads a median 17,600
  cached tokens (p10 17,476, p90 17,787) and writes 61,618. The index sits
  after per-session text in the prompt, so it is in the written part: it is
  re-written to the cache in each session whether it changed or not.
- **Size, as a cliff: this is the real constraint.** The CLI's own warning
  reads "MEMORY.md is 24.5KB (limit: 24.4KB) ... 1 of 150 lines were cut off".
  Seen in 771 sessions: 2 in September, 717 from 2026-10-28 to 11-10 (1 or 2
  lines cut), 52 from 2026-12-11 to 12-18. The cut takes the end of the file.
  Today the index is about 465 characters under it.
- **Raising the budget is not available.** 24,576 B already sits about 550
  characters under the cut. Lowering it buys nothing measurable.

Recommendation: keep the budget, keep refusal as the limiter, add an alarm on
the harness cut (U0). Writers that bypass the guard (a direct file write, a
hand edit) are how the index got past the cut, and nothing reports it today.

The standing position's two reopen clauses, checked: the caching clause is
met in dollars (the saving is under 2%) but a new reason replaces it (the
cut). The mid-session clause is met only by keeping those lines resident.
Both are put to Ron in Q2 and Q3.

## 8. Build units

Each is one new file where possible, off or inert by default, with its undo.

| unit | what | file | test that fails on today's code | undo |
|---|---|---|---|---|
| U0 | Alarm when the index is within 256 characters of the harness cut, or over. Counts raw characters as the CLI does. One mail per crossing. | new `tools/memory-eval/index_cap_rule.py`, one registry line in `memory_health.py` | `tests/test_index_cap_rule.py`: a 25,001-character index raises a finding; today no rule exists | delete the file and the line; no restart |
| U1 | Close the ungated fold. `plan()` takes `may_fold`; with none given no stamped line folds and the new line is refused. Config `index_fold_gate`: `closed` (default), `verdict`, `ungated`. | `mc/memory_index_guard.py` | `tests/test_memory_index_guard.py`: over budget with old stamped lines and no verdict, nothing folds; today it folds | set `ungated`; one restart to load |
| U2 | The gate as a weekly report. Pure rules in a module, a script that collects messages, replays, and writes verdicts beside the notes. Moves nothing. | new `mc/memory_index_gate.py`, new `tools/memory-eval/index_gate.py` | `tests/test_memory_index_gate.py`: F1 fixture (twin exists, retrieves itself at rank 1, never in the top hits for real messages) must return not-delivered; missing counters, 4 need events, no section list each return STAY | delete both files; the verdict file is inert |
| U3 | Fold reads verdicts: `index_fold_gate: verdict` lets a stamped line fold only on a fresh PASS with a matching hash. | `mc/memory_index_gate.py` (reader), one argument at the two guard call sites | stamped line with a PASS folds, with a stale or mismatched record does not; after U1 nothing folds | set `closed`, live |
| U4 | Only if Q1 is yes: demote a linked hand-curated line on PASS when a guarded write needs room. Uses `demote_line`, writes the ledger. Flag `index_evict_curated_enabled`, default off. | new `mc/memory_index_evictor.py` | `tests/test_memory_index_evictor.py`: flag off changes 0 bytes over 20 writes; flag on removes the PASS line and the ledger holds its text; a link-less line is refused | flag off, live; `restore` puts lines back from the ledger |
| U5 | Probation: weekly confirm or restore (section 3.4). | new `tools/memory-eval/index_probation.py` | ledger entry whose carrier is gone is restored; three delivered need events confirm | stop the schedule; the ledger stays |

Order and gates:

- **U0 and U1 first.** Both close gaps that are live now and neither moves a
  line.
- **U2 next**, then two weekly reports before anything else. The hand run took
  628 s for 816 searches, fine for a weekly job.
- **U3 to U5 only if** two consecutive reports show at least 1 KB passing the
  full rule. On today's numbers (152 B) they would not be built. That is the
  honest reading of section 5, not a way around the ruling: the ruling stands,
  its yield is what is small.
- U2 and U5 write only their own files. U4 is the only unit that removes a
  line, and its flag is flipped by Ron, not by the plan.
- New `mc/` modules pass pyright basic. Nothing new goes under
  `data/projects/`. Memory work is dispatched on the model Ron named for it.

Not in this plan: the 8,192 B terminal cap from the V2 spec (gated on minting
the link-less lines), any stamp added to existing lines, any change to push
mode, any edit to the index by this work.

## 9. Questions for Ron

**Q1. May machinery move a hand-curated line that passes the gate?** The
2026-09-01 ruling's 44 lines were all hand-curated. The 2026-12-17 ask says
hand-curated lines never move.
- (a) No, machine lines only. Frees 0 B today; the index stays full until a
  person trims.
- (b) Yes, for lines that link to a live note, outside the feedback and
  gotchas sections, with the ledger and probation. Frees 152 B today.
  **Recommended.**
- (c) Yes, in every section. Frees 454 B today and removes gotcha warnings
  from the only channel that reaches an agent mid-task.

**Q2. Is "they stay resident" an acceptable answer for mid-session lines?**
The ruling reopens if the gate cannot cover them.
- (a) Yes. Feedback and gotchas (59 lines, 11,230 B) never leave by machine.
  **Recommended.**
- (b) No. Then tool-stream push has to become a delivering channel first,
  which is its own plan and its own risk.

**Q3. How much to build now?**
- (a) U0, U1, U2 now. U3 to U5 wait until two weekly reports show at least
  1 KB passing. **Recommended.**
- (b) All six now, for a mechanism that frees 152 B today.
- (c) U0 and U1 only: no gate, the index stays full, people trim. That
  reopens the ruling. The 28 lines over 200 B hold 1,541 B that a hand rewrite
  could recover, which is the human cut declined on 2026-09-01.

## 10. Not verified

- The unit of the harness limit. "24.4KB" is the CLI's own text. That it
  counts raw characters, carriage returns included, is inferred from one data
  point (2026-12-14) and was not read from CLI source.
- Need is matched by shared tokens. A need expressed in other words is
  invisible, in both directions.
- The replay does not model the per-conversation "already delivered" set, and
  ran every message as an attended consumer. Carriers marked
  `origin: unattended` are overstated for unattended sessions.
- Tool-stream need comes from push "would send" rows whose precision nobody
  has graded.
- The cost share uses 4 B per token and one cache write of the index per
  session. Rollovers and cache expiry inside a session are not counted.
- Inflow of new index lines was not measured. Only what survived is visible:
  20 dated lines over 108 days.
- The 60% carrier threshold, the 0.5% distinctiveness cut-off, 5 events and
  80% are choices. The first is the value the archive dedupe already uses; the
  others were not calibrated against a hand-labelled set.
