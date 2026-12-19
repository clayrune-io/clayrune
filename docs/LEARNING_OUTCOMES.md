# Learning outcome records

Step 2 of [LEARNING_PLAN_2026-12.md](LEARNING_PLAN_2026-12.md). One line per
agent session saying how it ended, so a later change to what agents are told
can be compared with a baseline. No model call, no HTTP route.

Off by default. Switch on with `"learning_outcomes_enabled": true` in
`config.json`. Nothing that finished before the switch-on is recorded.

## Where

| What | Where |
|---|---|
| Build one record | `mc/learning_outcomes.py` |
| What other stores say (reviews, test runs, commits) | `mc/learning_outcomes_sources.py` |
| Errors, retries, tokens from a transcript | `mc/learning_outcomes_transcripts.py` |
| The pass, every 10 minutes on the health-watch thread | `mc/learning_outcomes_poll.py` |
| Append, read, forget | `mc/learning_outcomes_store.py` |
| Score | `mc/learning_score.py` |
| Report | `tools/learning-outcomes.py` |

Files are under `data/learning/` (gitignored, not bundled, outside
`data/projects/`): `outcomes/<project>.jsonl`, `human_sends/<project>.jsonl`
(one line per typed follow-up, no text), `state.json` (when counting started).

## When a line is written

* A chat has no clean end, so a session is recorded once it has been quiet for
  6 hours. If it gets more work, or its review changes, a newer line is
  appended. **Readers take the newest line per session.**
* A week after that, one `{"type": "followup", "reverted", "landed"}` line.
  Earlier lines are never edited.
* At most 25 lines per pass.
* Incognito sessions, forgotten conversations, Codex sessions that ran in a
  sandbox, and agent-log rows rebuilt from a transcript are never recorded. An
  unreadable off-record registry means nothing is recorded.
* **Forget** moves a conversation's lines into its forget archive; Undo puts
  them back. This is the one removal.

## Fields

`null` means unknown, never zero.

| Field | From | Null when |
|---|---|---|
| `engine`, `model`, `agent_type`, `trigger`, `spawner_session`, `started_at` | agent-log row | the row lacks it |
| `ended_at` | last message in the transcript; the agent-log row's time when there is none | |
| `end_state` | row status: completed/idle, error, interrupted/stopped, else `unknown` | |
| `attended` | a person joined, typed, or started it | no trigger recorded |
| `human_messages` | follow-ups a person typed, counted at `/agent/send` | session started before counting did |
| `sent_back`, `verdict`, `reason` | merge-review store | no review on record |
| `tool_errors`, `retries`, `error_signatures` | Claude or Codex transcript | other engines; transcript missing |
| `tokens_in`, `tokens_out` | same; input includes cached input | same |
| `tests_passed_at_end` | newest top-level reported test run | no reported run, or the newest was lost or never finished |
| `commits` | usage store `code_delta` | commits could not be attributed (no own worktree) |
| `landed` | `git merge-base` against the checkout's current branch | no commits, or git cannot say |
| `rules_injected`, `rule_arm` | `[]` and `"none"` until step 3 | |

`retries` is a call with identical input repeated after it failed. Claude
agents rarely repeat a call byte for byte (2 in 194 sessions on 2026-12-18,
against 147 in 125 Codex sessions), so do not compare retries across engines.
For Codex, `tool_errors` also counts a refused call and a patch that did not
apply; other script errors are not counted.
`error_signatures` is `{"<tool>:<hash>": count}`; the hash is of the first 400
characters of the error with quoted text, paths, ids and numbers replaced. No
error text and no message text is stored.

Only `/agent/send` counts a typed message. The plan-approve button and a
question answered from a chat whose input box is not on screen use
`/agent/followup` and are not counted.

## Recording accepted or sent back

The verdict is the merge-review store's (`docs/MERGE_REVIEW_GATE.md`):
`pass` is accepted, `changes_requested` is sent back, with an optional `reason`.
With the flag on, the "dispatched agent finished" message for a child with its
own branch ends with the call to make (`mc/review_hint.py`). A `pass` also
satisfies `merge_requires_review` for that commit. A child that worked in the
shared checkout has no branch, so it has no verdict.

## Score and report

Start at 1.0; minus 0.15 per typed message, 0.05 per retry, 0.5 for ending in
error, 0.5 if reverted, 0.25 if sent back; floor 0. Override any weight in
`learning_score_weights`.

A typed message is not always a correction, so the score overstates them. An
unknown field takes nothing off, so **compare only like with like** (same
engine, same fields known).

    python tools/learning-outcomes.py                                    # what is on record
    python tools/learning-outcomes.py --build 14 --out _scratch/outcomes  # read-only rebuild of the past

`--data-root` points at another installation. `--build` writes only to `--out`.

## Known limits

* The agent log keeps 500 rows per project. A session that drops out before it
  has been quiet for 6 hours is missed.
* Codex compresses rollouts after about a week; reading those needs Python
  3.14. Records are written within hours, so this affects only `--build`.
* Followups are computed from the usage store's commits, so a session with no
  attributed commits gets `reverted: null`.
