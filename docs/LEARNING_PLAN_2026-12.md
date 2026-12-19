# Learning plan, December 2026

The one plan for the learning system. It merges an outside blueprint ("Clayrune
learning loop blueprint", 2026-12-18) with the two local studies
(`LEARNING_LOOP_REEVAL_2026-12.md`, `LEARNING_PATTERN_STUDY_2026-12.md`).

Definition: the system learns when experience changes what agents do later and
that change measurably improves similar work. That needs a behaviour change, a
baseline, and selection.

## Taken from the blueprint

| Principle | How it lands here |
|---|---|
| Stop the write-only generator, archive its pile, delete nothing | Step 1 |
| One append-only outcome record per session, before anything else | Step 2 |
| A candidate needs a pattern that recurs: 3 sessions, 3 days | Step 3 |
| Hard caps: 8 pending candidates, weakest evidence drops out | Step 3 |
| An expired idea is not proposed again for 60 days | Step 3 |
| Comparison against sessions that did not get the rule; drop what stops helping | Step 4 |
| One weekly digest; skipping it stalls nothing | Step 3 |
| A person approves enforced checks, nothing routine | Steps 3 and 4 |
| Every step behind its own flag | All |

## Changed, and why

| Blueprint | Here | Reason |
|---|---|---|
| Archive all generated files | Archive skill and preference proposals only | Explorations are in the same folder and are read back into agent prompts |
| "Never loaded" | True of the queue. Promoted artifacts are installed and stay | A person promoted them |
| Session-end hook of one vendor's CLI | Server-side recorder over Clayrune's own records | Sessions run on several engines, and a chat is revived after it "ends" |
| Main signal: human messages per session | Work sent back by the reviewing agent, with human messages recorded beside it | Over 90% of sessions have no person in them; about 8% of dispatched work is sent back |
| Promote at 10 against 10 sessions | No promotion on so few | At an 8% send-back rate, 10 sessions hold less than one event. A one-third improvement needs months at this volume |
| Every lesson starts as a text rule, and may become a check after 30 days | Silent failures go straight to a proposed check | Text already failed for them: about 32 incidents while the lesson was in every prompt |
| ntfy notification | Clayrune's Inbox and push | Already there, and nothing leaves the machine |
| Rules promote with no person | Not built yet | Conflicts with the safety rule that a person is on one side of every loop. Changing that rule is a separate review, with step 2's numbers in hand |

## Steps

1. **Stop and archive.** Flag `distiller_write_lessons` (off): no skill or
   preference is extracted or written. Exploration capture stays. The queued
   skill and preference proposals move to `data/skills/_archive/` with a manifest.
2. **Outcome record.** Flag `learning_outcomes_enabled`. One line per session,
   append-only; corrections are new lines. No model call. Unknown is null, never 0.
3. **Weekly scan** over at least two weeks of records: at most 8 candidates,
   each with its evidence, each offered as a check. One digest a week.
4. **Comparison.** Only after step 2 shows how much the score varies; the
   sample size comes from that, not from a guess.

## Done when

One candidate has been kept on evidence, one dropped on evidence, and similar
work scores better than the step 2 baseline.
