# Learning loop re-evaluation, December 2026 (MC-890)

Measured 2026-12-18 on one install, read only. No product code, config, skill or
memory file was changed, and no script made a model call.

## Verdict

**Stop. Do not build auto mode, and close MC-890.** The gate the July committee
set for it has been running for 155 days and counted 2 artifacts that would have
installed, 1 of them eligible once the committee's own taint condition is
applied.

The larger finding is outside the ticket. The loop stopped at the review step on
2026-08-29 and has not moved since: 0 promotions and 0 rejections in 111 days,
while the queue grew to 4,245 proposals, now at about 55 a day.
Every part upstream of review reports healthy. The one part with measured use is
exploration readback, and that part does not depend on review or on auto mode.

Recommended shape: **shrink.** Keep signals and exploration readback. Stop
rendering preferences and skills that nobody reads (78% of the distiller's model
calls). Fix what "recurrence" counts before any automatic step is trusted to it.

## 1. Does the loop work end to end?

It works up to the queue and stops there.

| Stage | Last 30 d | Last 90 d | All time |
|---|---|---|---|
| Signals collected | 3,157 | 8,903 | 11,574 (9,549 hot, 2,025 archived) |
| Sessions that produced a signal | 402 | 1,044 | not counted |
| Artifacts proposed (still queued) | 1,657 | 3,609 | 4,245 |
| Promoted by a person | 0 | 0 | 139 (last 2026-08-29) |
| Rejected by a person | 0 | 0 | 23 (last 2026-08-29) |
| Learned artifacts installed | 0 new | 0 new | 113 live (newest 2026-08-29) |
| Explorations delivered into a task | 472 of 472 replayed tasks (28 d, one project) | no dated counter | 10,464 hits on 12,302 queries |
| Delivered exploration file opened | 2 sessions | 23 sessions | 34 sessions |
| Learned skill invoked | 0 | 0 | 4 |

All projects are included except where the row says otherwise. 18 scopes hold
queued artifacts; the largest holds 1,502.

**Who feeds it.** In the last 30 days 349 of the 402 signal-producing sessions
were unattended (87%). 388 of the 390 queued skills are stamped
`origin: unattended`. The loop is mostly agents writing lessons from agent runs.

**The 390 SKILL.md files.** They are real queued skill proposals, not installed
skills and not copies of promoted ones. 68 were created since 2026-12-01 (file
time and `created_at` agree). None can reach a session: a queued skill is only
delivered after a person promotes it.

**What "delivered" means here.** Only explorations are delivered straight from
the queue. Skills and preferences wait for a click that has not come since
August, so 2,412 queued artifacts (390 skills, 2,022 preferences) reach nobody.

## 2. Does it help?

There is thin evidence that explorations help and no evidence that learned
skills or preferences do.

**Learned skills.** Across 74,381 Claude transcripts since 2026-06-01 (21.3 GB,
subagents included) there are 78 Skill tool calls. 4 name a learned skill:

- 2 scheduled runs (2026-07-31, 2026-08-08) hit a failure, invoked the matching
  learned skill, and took the step it prescribes next. These are the only two
  cases where a learned skill visibly steered a run.
- 2 calls on 2026-09-07 were a misfire: mobile-layout skills invoked for a bug
  that was not a layout fault.
- Nothing since. Last 90 days: 23 Skill calls, 0 learned. The production usage
  report for the last 30 days agrees: 6 invocations, 0 learned.
- Opening the file directly is the other way to use a skill. 16 sessions opened
  an installed learned SKILL.md with a tool call; all 16 were soak checks,
  learning audits or maintenance of the skill files themselves. 0 were a
  working session reading a learned skill to do its job.

**Explorations.** 34 working sessions opened an exploration file the read floor
had named (2 in the last 30 days, 23 in the last 90). 19 opened it by their 11th
tool call. In 6 the next statement follows from the file's subject: two recovered an
earlier conversation, two went from the file to "found it" or "root cause
found", one retracted its own numbers after reading it, one used the recorded
request as its comparison. In the other 28 the transcript does not show the file
being used. No case has a counterfactual, so this is evidence of use, not proof
of a changed outcome.

Against 10,464 deliveries, 34 opens is 0.3%. The delivery also places a short
excerpt in the prompt, and use of that excerpt cannot be measured.

**Preferences.** 101 were promoted. An installed one sits in the skill list of
every session in its scope as a name and one line. No transcript shows one
being invoked, and nothing measures
whether the listed line changes behaviour. Not demonstrated either way.

**Delivery is not selective.** The read floor counts a hit when any exploration
name shares one word with the task (`mc/distiller.py:2620`). Replayed over 472
real tasks it hit 472 times. On a seeded sample of 30 of those, the top result
was on topic 6 times and off topic 24. The words doing the matching are the
product's own name, "user", "agent", "start". The reported 85% hit rate measures
word overlap, not relevance.

## 3. What happens to the proposal queue?

Nobody is reviewing it.

- **Review.** The decision log's last promote is 2026-08-29 19:31 UTC and its
  last reject is 9 seconds later. Nothing in the 111 days since. The loop-health endpoint raises "promotion
  backlog: 2412 promotable artifacts queued"; the alert reaches no channel that
  interrupts anyone.
- **Size and age.** 4,245 queued: 2,022 preferences, 1,833 explorations, 390
  skills. Median age 28 days (preferences), 37 (skills), 62 (explorations);
  oldest 199 days.
- **Growth.** Of what is queued, 358 date from June to August combined, 1,476
  from November and 1,088 from the first 18 days of December.
- **Duplicates by fingerprint.** 1,622 of 2,022 preferences and 266 of 390
  skills repeat a fingerprint already in the queue. Only 2,063 of the 4,245 are
  distinct by (scope, fingerprint, kind). The median gap between copies is 7.1
  days, which is the dedupe window: an item nobody reviews is proposed again a
  week later.
- **The fingerprint is a topic, not an identity.** It is a two-word bucket such
  as `monitor-health` or `debug-test`. One bucket holds 31 queued skills under
  22 different names. One preference bucket holds 22 rules across 4 projects
  that share only a verb and a noun. "Recurrence 3" therefore means "this topic
  came up three times", not "this lesson was learned three times".
- **Near-duplicate titles** (word overlap 0.6 or more): 48% of preferences, 13%
  of skills, 3% of explorations.

**Quality, sample of 36.** Method: all 4,245 queued artifacts sorted by path,
`random.Random(890).sample` of 12 per kind, so equal per kind and not
proportional to queue share. Each was read in full by one reader.

| Kind | Worth keeping | Redundant or already in rules/memory | Should not be a rule |
|---|---|---|---|
| Skill (12) | 6 | 5 | 1 (tells the reader to repair the test because the code "is correct") |
| Preference (12) | 4 | 4 | 4 (one task's instruction turned into a standing rule) |
| Exploration (12) | 6 | 5 dated snapshots | 1 one-off |

None of the 12 skills was malformed or a refusal. Three covered one incident. In two
preferences the quoted "user" evidence was the agent's own sentence. Several
preferences restate the limits written into dispatch briefs ("branch only, do
not merge or push"), which is the unattended majority echoing its own
instructions back as lessons.

## 4. What the soak check shows

It shows the files exist. All 11 skills in the soak baseline are present after
169 days. Across the cohort there is 1 invocation (the 2026-07-31 run above);
10 of the 11 have never been invoked. The soak measured survival, and survival
was never in doubt because nothing deletes an installed skill. It says nothing
about usefulness, and the one figure that does (1 use in 169 days) is close to
none.

## 5. The five decisions

A four-seat committee reviewed auto mode on 2026-07-16 (brief `e04341f8`,
synthesis `7d9d6cf1`), two weeks after the scope doc and 18 days before MC-890
was filed. The ticket cites only the scope doc. Four of its five decisions were
already ruled on.

| | Question | Status | Recommendation |
|---|---|---|---|
| D-A1 | Should high-recurrence preferences auto-install too? | **Answered**, `7d9d6cf1` condition M5: preference leg dropped, skills only. | No, permanently. Today 1,749 of 2,022 queued preferences have recurrence 1, and the ones above 3 are topic buckets. |
| D-A2 | Is there reliable "fired?" telemetry? | **Answered by later work**: the skill usage report covers subagent transcripts (`d84da988`) and survives vanishing files (`69219456`). | Use it. Note it took over 120 s to answer and it reads 0 for learned skills. |
| D-A3 | Does an auto-write race a live session? | **Answered**, `e9db855c`: atomic install write plus collision guard (M8). The claim-token design (M6) matters only if the installer is built. | Nothing further. |
| D-A4 | Is "since I last opened the panel" enough, or is a pushed digest needed? | **Still real**, and now measured: with the panel alone, review lapsed for 111 days. | A pushed digest is required for any design that counts on a person. It applies to today's human queue, not only to auto mode. |
| D-A5 | Cross-project auto, ever? | **Answered**, `e04341f8` section 3.1 rule 4: never, human only, permanently. | Keep. Three global preferences installed before the paraphrase guard are refused by today's guard and are still installed (`f1646ac2` left them in place). |

**The gate the committee set.** The synthesis built the installer "only if the
measured yield justifies it" and `e9db855c` shipped the counter. Today
`auto_scope_would_install` reads 2, both in one project, first on 2026-11-18.
One shares its fingerprint with two unattended-origin skills, so condition M1
excludes it. The other restates a fact already in the memory index. Yield: 1
install in 155 days, of something already known.

## 6. Recommendation

| Option | Build cost | Running cost | What it yields |
|---|---|---|---|
| Build auto mode | Installer plus conditions M1, M2, M5 to M7, M9 to M11; two review rounds | Unchanged: 5,605 model calls per 30 days | About 1 install per 155 days at the measured rate |
| **Shrink (recommended)** | One setting change, then one small code unit | 1,234 calls per 30 days if preference and skill renders both stop (extraction plus exploration renders) | Keeps the only part with measured use |
| Stop everything | None; the existing global switch | 0 | Loses new explorations; whether existing ones keep being delivered was not checked |

Running cost, measured from the one-shot transcripts for the last 30 days, all
on the small model: 807 extraction calls, 4,149 preference renders, 427
exploration renders, 222 skill renders. Totals: 24.7 M cache-write, 16.2 M
cache-read and 4.9 M output tokens. Those 4,149 preference renders produced
1,073 queued preferences that nobody has read.

The daily token cap that is meant to bound this cannot fire. `_within_cost_cap`
(`mc/distiller.py:1523`) reads a `cost` entry that no code writes; 0 of 31
stats files contain one. It has been that way since `3264c447` (2026-05-29).

**First small unit (no code).** Set `distiller_preference_min_recurrence` to 3.
It is unset, so the default of 1 applies (`mc/distiller.py:1351`). By the queued
distribution 78 of 2,022 preferences (3.9%) clear 3. This is a setting the
operator changes; it loosens no gate.

**Second unit (code, small).** Stop re-proposing an artifact that is already in
the queue under the same scope, fingerprint and kind, instead of once a week.
That removes about half of the queue's inflow by the measured duplicate rate.

**Not recommended now.** A review digest (D-A4) would be the right third unit
only if the operator wants to review; a digest of a 4,245-item queue is not
reviewable, so the two units above come first.

**What would change this verdict.**

- The would-install counter reaching 5 eligible artifacts in any 30 days, after
  the fingerprint is made an identity. Today it is 2 in 155 days.
- Any 30-day window in which a learned skill is invoked 5 times or more. Today
  it is 0 in 90 days.
- A person reviewing the queue again. Auto mode was designed to remove a click;
  it is not worth removing a click nobody is making on artifacts nobody uses.

The safety rails are untouched by all of the above. Nothing here promotes,
installs or widens what an agent may do.

## Not verified

- **Codex, Gemini and Qwen transcripts were not scanned.** 190 of the 1,127
  sessions logged in the last 30 days ran on Codex. Use by those sessions is
  unknown.
- **Use of the delivered excerpt.** An agent can act on the excerpt in its
  prompt without opening the file. Not measurable from transcripts.
- **Whether listed preferences change behaviour.** No measurement exists.
- **90-day delivery count.** The readback counters carry no dates. The 30-day
  figure is a replay of one project's 472 tasks, not a production count.
- **Stub contamination.** 7 of the 31 stats files are test stubs written into
  the live data directory; 1,419 of the 12,302 readback queries are theirs.
  Their share of the 10,464 hits was not separated.
- **Session totals are floors.** The per-project agent log keeps 500 rows.
- **Dollar cost.** No price for the small model is recorded in the repo; cost
  is given in calls and tokens only. The 31-to-90-day figure covers 43 days,
  because the oldest surviving one-shot transcript is 2026-10-06.
- **Effect of the proposed setting.** The 3.9% is read off the queue; the
  change was not applied or simulated.
- **Quality ratings** are one reader's judgment on 36 items, and "on topic" for
  the 30 replayed deliveries is the same reader.
- **No counterfactual anywhere.** Every "helped" claim above is a transcript
  showing use, never a comparison against a run without the artifact.

## Evidence

Verbatim counts, names, samples and commands are in the evidence journal,
`docs/_journal/268852eb-reeval-2026-12-18.md` (gitignored, not carried by a
merge). Scripts are in `_scratch/mc890/` of the session worktree.
