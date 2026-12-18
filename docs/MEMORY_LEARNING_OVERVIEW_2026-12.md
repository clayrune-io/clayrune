# Memory and learning: what the system can do today (December 2026)

Measured 2026-12-18 on one install, read only. Nothing in the product was
changed and no script made a model call. The inventory and conclusions were
written before the two earlier reviews were read. Evidence log: `docs/_journal/memory-learning-overview-2026-12.md`
(gitignored).

## Verdict

**The system records well and looks things up automatically. Nothing shows that
it makes agents better, and the one part built to turn experience into new
behaviour has been stopped since late August.**

- **Memory is a working project diary.** It wrote 2,828 session summaries, 8,389
  mid-session notes and 765 automatic notes, and it pushes notes into every
  task's prompt. Whether those notes change what an agent does has never been
  measured. The one quality figure that exists is falling: pinned test facts
  reached the agent 82% of the time in September and 68% today.
- **Learning is a suggestion box nobody opens.** It files 50 to 60 proposals a
  day. No person has approved or rejected one for 16 weeks; 4,264 are waiting.
- **Nothing records whether a task went better or worse afterwards.** The system
  can keep what the operator said and what agents found. It cannot tell what
  worked.
- **Distance to the goal** (agents that improve from their own experience, not
  only from the operator's judgment): capture is mostly there. The step from
  "stored" to "behaves differently" has no evidence behind it. And by a
  deliberate safety rule, sessions not started by a person may not read notes
  written by other such sessions. That covers more than 9 in 10 recent
  sessions (37 of the last 500 were started by a person).

## Abilities

**Works**: does its stated job. **Fires, effect unproven**: runs and reaches
agents, with no evidence it changed an action. Switches were read from the
running server, not from a doc.

| Ability | Meant to | Fires (measured) | Changed an agent's action? | Verdict |
|---|---|---|---|---|
| Session summary (Scribe) | One line per finished session, plus the cause of its main problem | 2,828 model-written; 2,220 (44%) fell back to a raw output tail; 2,098 cause notes | Not measured | Works on Claude. **Broken on Codex**: 176 summary calls refused in 10 days, because Codex is not yet certified for tool-free calls |
| Mid-session notes | Save progress before a crash or a context rollover | 8,389 notes; 166 mid-turn rollovers in 8 days, all but 2 flushed first | Not measured | Works |
| Automatic notes on shipped work | A note when a backlog item closes or a doc lands | 765 notes; 256 wait for a one-word human answer, 8 got one | Not measured | Fires, effect unproven. 95% are withheld from sessions no person started |
| Standing positions | Stop agents re-proposing what was already decided | 131 positions, 21,604 deliveries, own prompt block | Anecdotes both ways; no count | Fires, effect unproven |
| Storage: archive, topic notes, links, snapshots | Keep everything, lose nothing | 3.2 MB archive; 312 verified snapshots; linked notes are delivered | Not applicable | Works |
| Always-loaded index, with condense | The front page every Claude session reads, kept small | 877 clean condense runs. Index is 24.8 KB against a 24.6 KB budget; new lines refused 10 times and pointers rolled back 44 times in 4 days | Not measured | Works but **full**. Only a person can free space (decided 2026-12-18) |
| Notes pushed at task start (read floor) | Put relevant notes in the prompt | 7,002 prompts since 2026-08-24; 50 notes make up 48% of all deliveries | Not measured | Fires, effect unproven; recall 82% to 68% |
| Notes refreshed each turn | Keep lookup tied to the current message | 4,951 turns; 68% of recent ones hit the size limit and dropped lines | Not measured | Fires, effect unproven |
| Agent looks things up itself | Search or open a note on demand | Sample of 169 sessions: 1 opened a note, 2 used search, 20 searched the folder by hand | Not measured | Rarely used. The cold search fired 0 times in 8 days |
| Mid-task note push; note-write gate | Offer a note when a tool result matches; check notes before saving | Logs only | No: nothing reaches the agent | **Not built** (report mode) |
| Other engines | Same memory for every vendor | Index and notes are injected for non-Claude engines (read from code). Codex ran 27% of recent sessions | Not measured | **Partly broken**: Codex sessions get no summary and no learning pass. Gemini and Qwen ran no recent session here |
| Distiller: proposals | Turn sessions into skills, preferences and explorations | 4,431 proposed, 5,578 refused at writing; a quarter of session ends are skipped for lack of a Claude session id | No | Works as a generator; output unread |
| Human approval queue | A person promotes or rejects each proposal | 139 promoted, 23 rejected, none since late August; queue 4,264 | No | **Broken (stalled)** |
| Promoted skills (procedures) | A reusable how-to an agent opens when needed | 0 calls in the 169-session sample; the re-evaluation found 4 ever, 2 of which steered a run | Two cases, both last summer | Effectively unused |
| Promoted preferences | A standing rule from what the operator said | One line in every session's skill list (38 here); several near-duplicates | Not measured | Fires, effect unproven |
| Exploration readback | Hand a past investigation to a new task; needs no approval | Every task gets one; 0 files opened in the sample (34 ever, per the re-evaluation) | Not measured | Fires, effect unproven. Matching is by common words: one exploration reaches 17% of all tasks |
| Skill updates | Correct a skill from later experience | 0 ever; no writer exists | No | **Not built** |
| Safety rails | Block lessons that grant permissions; keep a person on one side of every loop | 434 authority refusals; 932,673 withheld reads | Yes, as a block | Works |
| Outcome record and effect check | Know whether a note or lesson helped | Nothing | No | **Not built** |

## Gaps, ranked by how much they block the goal

1. **No outcome signal anywhere.** Every number above counts something sent,
   stored or opened. Until one recorded outcome exists, no part can be shown to
   help, and nothing can be retired for failing to.
2. **Approval is the only door, and it is shut.** Skills and preferences reach
   agents only after a click that stopped 16 weeks ago. Everything distilled
   since then went nowhere.
3. **Agent experience cannot reach agent work.** The rule "a person on one side
   of every loop" is working as built. With over 90% of sessions not started
   by a person, it also means almost no agent-written lesson can reach the
   sessions that do most of the work. No design gets to the goal without
   deciding what may safely cross that line.
4. **Codex is outside both halves.** A quarter of recent sessions leave no
   summary and feed no learning. The fix is either to finish the Codex
   certification pass, or to let a certified engine write the summary, which
   sends one vendor's transcript to another and is a policy call.
5. **Lookup gets worse as the store grows.** Recall fell 14 points in three
   months while automatic notes went from 17 to 765. The index is full.
   Exploration matching rewards common words.
6. **Nothing is ever corrected or retired.** No skill update, no expiry, and
   near-duplicate preferences sit side by side.

## The two earlier reviews

`docs/LEARNING_LOOP_REEVAL_2026-12.md` and the unmerged
`docs/LEARNING_REDESIGN_2026-12.md` were read after the above was written.

**Agree.** The loop stopped at review. Learned skills are not used. The 85%
readback "hit rate" measures shared words, not relevance. Auto mode should not
be built. An outcome signal is the missing piece, and work sent back by a
reviewing agent is the best candidate so far.

**Disagree, or missing.**

- Both cover learning only. Memory is the larger half, has the same absence
  of effect evidence plus a measured decline, and belongs under the same scorer.
- "Every part upstream of review reports healthy" is not right: a quarter of
  session ends never enter the Distiller, and Codex sessions are not summarised.
- "Keep exploration readback as the only part with observed use" rests on 34
  opened files in 10,464 deliveries. Keep the capture, but fix the matching
  first (weight rare words, require a minimum score). A holdout on a matcher
  known to be broken wastes the test.
- The rail question is deferred as "not asked now". It is the real decision
  for this goal and the operator should see it coming before approving the test.

## The three questions

**1. Change test 3 of the locked definition? Yes, with different wording.** The
proposed text ("a measured comparison shows it helps; human review is not the
signal") swings from too loose to unreachable. By the redesign's own figures
this install yields about 50 send-backs a month, enough to read one large
effect in two to three months. If every lesson must show a measured gain,
almost nothing will ever count. Suggested: "A lesson must come from a recorded
outcome and be delivered under a held-back comparison. Where the comparison has
enough data to read, it decides. Human review is not required, and a human no
always binds." Under either wording, memory delivery stops counting as
learning until it is under a comparison too.

**2. Approve the 8-week test? Yes, with three changes.** Build verdict recording
whatever happens to the test: it would be the product's first outcome record. Fix the length at 12 weeks before starting: by the redesign's own odds a
real one-third improvement is missed half the time at 8 weeks, and a fail would
probably end the work. Keep the reviewer blind to which half a build is in. And
write down first what a pass means: three human-written checklist lines reduce
send-backs. It would not show that agents learn by themselves. That needs the
next step, where counts from unattended reviews pick lines for unattended
builders, and that step needs the committee review the rail requires.

**3. Start the deletions now? Split it.**

- Stop preference and skill writing: **yes.** About 4,400 model calls a month
  (the re-evaluation's count) for output nobody reads. One setting, reversible.
  Archive the 2,412 unread items without review.
- Remove the installed procedure skills: **yes.** No use in 90 days.
- Remove the installed preferences: **no.** "0 uses" is the wrong measure. A
  preference works by being read in the prompt, not by being opened, and the
  re-evaluation itself says its effect is "not demonstrated either way". A
  person approved each one. On 2026-11-18 the operator ruled to keep three of
  them for exactly that reason, and the proposal does not mention the ruling.
  Instead: merge the near-duplicates and move the keepers into the rules file,
  which reaches every engine. Skill folders do not.

## Not verified

- **Effect.** No with-and-without comparison exists. Every "fires" is a count.
- **The transcript sample** is 169 of 724 sessions from 30 days, chosen at
  random, Claude engine only. Codex transcripts were not read.
- **Codex gaps** are read from refusal lines and code. That the skipped
  Distiller runs are the Codex sessions is inferred from matching shares (26%
  and 27%). Mid-session notes on Codex were not checked.
- **Gemini and Qwen delivery** was read from code only.
- **Lifetime counters** include test stub files the re-evaluation found; their
  share was not separated.
- **Recall** uses 21 pinned facts, none younger than 30 days, and one
  contradiction pair.
- **Figures quoted from the two reviews** were not re-measured.
