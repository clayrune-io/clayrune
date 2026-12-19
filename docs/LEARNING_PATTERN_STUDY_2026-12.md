# Learning pattern study, December 2026

Read-only study: do the notes and proposals on disk hold recurring know-how,
and could it reach agents with no person reading anything? Evidence log:
`docs/_journal/learning-pattern-study-2026-12.md` (not in the repo).

## Verdict

**Yes, but it is small, and most of it should become a check or a product fix,
not a lesson.**

- 4,185 cause notes dated before 2026-11-01. 2,194 of them (52%) are notes about
  the memory and learning machinery's own one-shot sessions, re-telling the same
  incident: one remark became 56 "episodes". That half is echo.
- The other half is 1,200 episodes of real work. About 140 of them (12%) belong
  to a symptom seen in 3 or more separate sessions. That gives **18 patterns**.
  The other 88% are one-off facts about one bug.
- Of the 18: 9 are know-how, 1 is knowing when to reach for a tool, 8 are
  product faults. None is a plain fact; facts did not recur.
- Every pattern that could be measured came back after 2026-11-01.
- The loud ones (an error on screen) cost **5 to 45 seconds each**: the agent
  reads the error and fixes it on the next call. All loud patterns together took
  about 700 agent-minutes in 7 weeks, 485 of them from one guard.
- The costly ones are silent, and 4 of them came back although the lesson was
  already in always-loaded text.

Skill proposals agree: 391 proposals, 319 distinct names, 51 named after the
steward guard, 123 with a near-duplicate. They were counted, not read in full.

## The patterns and the backtest

Patterns come only from notes before 2026-11-01. "After" is 2026-11-01 to
2026-12-18: 21,490 transcripts scanned for the error text in tool results (loud
rows), or later notes read one by one (silent rows). A "file" is one transcript;
about half continue an earlier chat, so days are the safer count. Cost is the
time from the failing call to the next clean result. H = knowing how, T =
knowing when to reach for a tool, P = product fault.

| # | Symptom, and what worked | Kind | Before | After | Cost each | Rung today | Belongs | Concrete form |
|---|---|---|---|---|---|---|---|---|
| 1 | Print fails on the Windows console encoding. Force UTF-8. | P | 10 episodes, 4 projects | 164 files, 44 days | 23 s | Enforced since 2026-12-18 | Enforced | Done: agent processes start with UTF-8 output, with a test |
| 2 | Bare `python` lacks a package or time zone data. Use the project interpreter. | P | 11, 2 | 84 files, 17 days (65 from one scheduled task) | 5 s | Enforced for the product's own environment since 2026-12-18; that task not checked | Enforced | Scheduled tasks name their interpreter |
| 3 | Long inline script or hand-typed JSON breaks the shell. Write a file. | H | 10, 5 | 142 files, 27 days; 1 since the vendor CLI changed | 20 s | Stored | Drop | Symptom gone |
| 4 | `/tmp` is a different folder for the shell and for Python. Use a project path. | H | 6 | 54 files, 21 days; 3 a week by December | 11 s | Injected (vendor tool text) | Injected | Done by the vendor |
| 5 | Push fails for lack of a username. Use the stored token. | H | 5, 1 | 27 files, 10 days; none after Nov 24 | 24 s | Injected (index line) | Enforced | Push helper supplies the credential |
| 6 | Guard blocks a harmless command shape (shell variable, shell function, expansion into an interpreter). Write the literal command or use the file tools. | H | 17 days, 3 projects | 839 blocks | 17 s | Enforced, plus the block message | Injected | One paragraph at the start of guarded sessions |
| 7 | Guard blocks browser use in an unattended run. Plan it as a person-started chat or use the digest read. | T | 14, 4 | 21 blocks, 15 files | 44 s | Enforced | Injected | Warn when a schedule is saved with browser work in its task |
| 8 | Guard refuses edits to its own file. Hand a patch to the person. | H | 6, 2 | 35 files, 7 days | 10 s | Enforced, plus index line | As is | None |
| 9 | Fresh worktree lacks node packages; linking them in blocks cleanup or empties the main checkout. | P | 6, 1 | about 15 days | not timed | Injected (two places) | Enforced | Smoke runner resolves packages from the main checkout; no link |
| 10 | Fix merged, running process still has the old code. Compare process start time with the commit. | H | 8, 2 | 8 incidents, 3 projects | hours | Injected (index line) | Enforced | Status route reports "started before HEAD"; shown after a merge |
| 11 | Note or backlog text is stale against live state. Check the live source first. | H | 7, 5 | 5 incidents | one duplicated job, one bad deploy | Injected (index line) | Enforced for dispatch | Dispatch warns when the ticket id is already merged |
| 12 | A behaviour change breaks tests that pin the old value. Search tests for the old value first. | H | 12, 2 | 6 incidents | not timed | Stored | Injected | Hint when a test run fails after an edit |
| 13 | Scheduled job does not fire, or fails with no signal. | P | 6, 3 | 7 incidents, 7 causes | days | Stored | Enforced | Missed-run alarm in the scheduler |
| 14 | Health check green, data stale or worker dead. | P | 6, 1 | 6 incidents | hours | Stored | Enforced | Freshness check per worker |
| 15 | Vendor CLI update changes a flag, default or file format. | P | 3 | 4 incidents | hours | Stored | Enforced | Launch-contract test on any CLI version change |
| 16 | Local `master` ahead of the remote, unpushed. | H | 5, 1 | 4 incidents (80 commits once) | users on old code | Injected (binding rule) | Enforced | Alarm when ahead for more than a day |
| 17 | Lock file left by a dead process blocks work. | P | 6, 1 | 3 incidents | not timed | Stored | Enforced | Lock holds a process id; check it is alive |
| 18 | Smoke runs change tracked screenshots; restore is blocked. | P | 4, 1 | 4 incidents | not timed | Stored | Enforced | Smokes write outside tracked paths |

## Does the ladder hold here?

Partly. The rung does not decide whether the attempt comes back. It decides
what coming back costs.

| Rung the lesson was on | Came back anyway | What it cost |
|---|---|---|
| Stored | Rows 1 to 4 (444 files), row 12 (6 incidents) | Seconds each when loud |
| Injected as always-on text | Row 5 (27 files, 24 in the project whose index held the line); rows 9, 10, 11, 16 (about 32 incidents) | Hours, a wrong "it is live", a duplicated job |
| Enforced | Rows 6 to 8: 1,718 blocked attempts in 993 files | No damage; 17 s each, 485 minutes in all |

1. **Always-on text is not "cannot miss it".** Five lessons sat in text loaded
   into every session and still came back.
2. **A hint at the moment of the symptom works, inside one session.** A block
   message is such a hint: agents hit the guard 1.7 times per session, then
   adapt. The next session starts from zero. Files with a block per week: 213,
   96, 228, 95, 62, 195, 108. That follows workload and never falls.
3. **Symptoms leave on their own.** Rows 3, 4 and 5 stopped within 7 weeks with
   no lesson involved. A stored lesson has to expire.

## The grid today

Counts are for this product's own project.

| | Stored | Injected | Enforced |
|---|---|---|---|
| **Knowing what** (facts) | 1,993 cause notes, 1,036 topic files | 133 index lines in every session; related memory per task | Empty, as expected |
| **Knowing how** (procedures) | 47 installed skills (24 are preferences); 391 skill and 2,039 preference proposals unread | Always-on rules text; 1 hook restating reply rules each turn. **At the moment of the symptom: empty.** No hook reads a tool result | 4 hand-written blocking hooks, the steward guard (108 tests), 1,114 test files, 478 smokes. **Made by the learning system: 0** |
| **Being able to** (tool, and when) | 1,844 exploration write-ups; installed tools | Tool descriptions, an endpoint card, a list of past explorations | A few redirects: guard block messages, the browser read's failure guidance |

The empty cell that matters is "knowing how, injected at the moment".

## The smallest loop with no reader

1. **Trigger.** Weekly, a script with no model call scans that week's tool
   results and cause notes.
2. **Good enough.** The same error signature in 3 sessions on 3 different days,
   the same fix after it in two thirds of them, at least one session attended.
   Items merge by signature, not by wording.
3. **Reaching the agent.** Loud: a hook after a tool result matches the
   signature and adds one sentence. Silent (rows 9 to 18): no hint can work, so
   the item becomes a proposed check on the backlog, built and reviewed like
   any change.
4. **Kept or dropped.** By time from failure to the next clean result, before
   and after.
5. **What Ron sees.** One line a week (checks shipped, hints added, hints
   dropped) and one switch that turns all hints off.

**Promotion rule.**

- Stored to Injected: 3 sessions, 3 days, same fix, and a median cost of one
  minute or 10 events a week. On cost, none of rows 1 to 5 qualifies.
- Injected to Enforced: the hint was shown 5 times and the symptom still runs
  at half its old weekly rate two weeks later; or the symptom is silent; or the
  damage is done before any text can be read.
- Down: a hint shown 10 times with no change in recovery time is dropped. A
  check that fires on more than 1 in 20 clean commands, replayed over the last
  30 days, never arms. One false block returns a check to report-only. A
  symptom absent for 30 days is archived.
- Out: anything the authority guard refuses, for good.

## Safety

- **Authority guard: unchanged, and its hardest case is here.** The largest
  group of skill proposals is about the steward guard. "Write the command so
  the guard can read it" is allowed, because the guard still judges the
  command. "Do the blocked thing another way" is refused.
- **The human-on-one-side rule.** Today any unattended evidence stamps an
  artifact unattended, it is withheld from unattended sessions, and a person
  promotes. The exact change would be, for the hint type only: the stamp is
  interactive when at least one source session was attended, and promotion
  needs no click. Risk: an unattended run writes text that later unattended
  runs read, including text that reached a note from a web page or an email.
  What replaces the person: a fixed shape (one sentence, shown only after a
  matching error, advice only), fix text taken from the command the agent ran
  and never from a tool result, the authority guard before install, a cap on
  live hints, a first week in report-only, and drop by outcome.
- **At Enforced.** A machine-proposed check may only tighten. It goes through
  the normal build, tests and agent review, may not remove or weaken a check,
  and a blocking hook starts in report-only. Ron still approves: any loosening
  of a gate, any change to a file he owns (the guard), the one-time rule change
  above, and, once, who accepts machine-proposed backlog items.

## Recommendation

Do not change the human-on-one-side rule yet. Build rows 9, 10, 13 and 16 as
ordinary checks: they cost the most and need no rule change. Add the
after-tool-result hook in report-only with the row 6 hint written by hand, and
measure recovery time for two weeks before any machine-made hint goes live.

## What would prove this wrong

- Report-only hints: if recovery is already under 30 seconds, as measured here,
  hints for loud errors are not worth building.
- After the restart check and the missed-run alarm ship: if notes about rows 10
  and 13 do not fall below one a month (from 8 and 7 in 7 weeks), enforcing
  does not cut the cost either.
- A second pass over November and December notes: more than 10 new patterns
  would mean the pile is richer than found here.

## Limits

An upper bound on what a lesson could have saved, not proof it would have. No
run was made with and without a lesson. Silent incidents were counted from
notes cut at 160 characters, so they are under-counted and not timed. Two
earlier patterns were not re-measured.
