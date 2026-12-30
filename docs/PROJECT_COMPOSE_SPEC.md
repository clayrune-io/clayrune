# Compose projects from chat history

Status: unit 1 in build (2026-12-29). Extends **Bring in projects**.

## Problem

The import list has one row per folder. People do not work that way: one real
project can be spread over throwaway app folders, a moved or renamed folder, a
temp folder, the home folder, and two engines. Today those chats show up as
separate, badly named rows, or are only counted under "skipped".

Goal: a new user opens Clayrune and sees their real projects, each with all of
its chats, files and a sensible name, without knowing which folder anything ran in.

## Split of work

Code does everything that has a right answer. The model does only judgment.

| Step | Who | Why |
| --- | --- | --- |
| Find every chat on both engines | code | A model reading a sample silently misses chats |
| Use what an app already recorded (moved chats, app projects) | code | Recorded facts beat a guess |
| Reduce each chat to a small card | code | History can be over 1 GB |
| Decide which chats are one project, name it, describe it | model, low effort | Judgment |
| Check the answer | code | Unknown, repeated or lost chat IDs are detectable |
| Accept, split, merge, rename | user | Nothing is added without a click |

## Rules

1. **Every chat is accounted for.** Each inventoried chat is in exactly one
   group, or in "not sorted" with a reason. The counts must add up, and the
   window shows them. Folders the list drops today (missing, temp, home, app
   scratch) are included here. Incognito chats and Clayrune's own agent
   worktree and helper runs are not; they are counted.
2. **The model cannot act.** Chat text is untrusted. It goes only through
   `agent_runtime.run_text_transform` (no tools, no MCP), and the reply is data:
   parsed strictly, IDs checked against the inventory, text length-limited.
3. **The engine the user works with now reads all of the history**, whichever
   engine each chat came from (Ron, 2026-12-29). Someone who switched from Claude
   to Codex yesterday has a Claude history and wants Codex to sort it. Old chats
   are read from disk, so the old engine need not be signed in or installed.
   Preselect the default engine set in Clayrune. On a new install with none set,
   use the signed-in engine; with several, the one with the most recent chat,
   not the one with the most chats. The user can switch before starting.
   The window says how many chats will be read and which provider gets the
   excerpts, naming the other provider's chats when there are any. It is one
   line, not an extra step. Nothing is sent before the click.
   The window does not ship until this works on both Claude and Codex.
4. **Secrets are removed from cards** before they are sent.
5. **Without a model it still works.** Recorded facts and folder grouping give
   the result; the model step only improves it. A failed or refused call says so.
6. **Precision before recall.** Wrongly merging two projects is worse than
   leaving two rows. Below the confidence bar, groups are shown as "may belong
   together", not merged.
7. **Results are cached** by chat ID, size and modification time, so a second
   scan reads and sends only what changed. Cache lives outside `data/projects/`.
8. No user's folder, chat file or engine database is ever changed.

## Card

Chat ID, engine, folder now and at the start, whether the folder exists, first
and last date, message count, title, the first few and last few things the user
typed (shortened), folders and file names the chat worked on, git remote if known.

## Units

1. **Inventory, cards, grouping, accuracy test.** No UI and no import change.
2. **Chats from several folders in one project.** Attach by chat ID: list, open
   and resume in the chat's own folder, media import, delete. Depends on 1.
3. **The window.** Progress, review, split, merge, rename, not-sorted list, at
   desktop and phone sizes. Depends on 1 and 2.

Unit 2 starts only when unit 1 reaches its accuracy bar on real history.

## Accuracy bar for unit 1

Score pairs of chats against known answers: chats an app records as one project,
with that record hidden from the grouping. Report precision and recall for each
engine at low effort, and for no model at all.

- Precision at least 0.98 and recall at least 0.90.
- Chats unaccounted for: 0.
- If the bar is missed, report the misses. Do not lower it or tune to the test set.

### Backend and offline verification

`mc.project_compose.compose_projects()` returns the inventory and composition.
The caller can pass a progress callback and a cancellation check. A cancelled
scan raises `ScanCancelled`. The local cache checkpoints completed transcript
reads so they can be reused on retry. The default cache is under Clayrune's
local cache directory. Pass a provider only after the user agrees to send
redacted excerpts.

Run `python tools/project-compose-accuracy.py` for the local baseline. The
script uses the Codex app's explicit local-project assignments and its current
thread folders where they match a declared local-project root. It keeps both
records out of the grouping input, runs each pass over the full inventory,
and splits the labeled chats by entire project for scoring. `--engines
claude`, `--engines codex` or `--engines both` opts into
the corresponding transforms. A refused transform has no model score.
Use `--journal` with a private file to retain the error examples alongside
the aggregate counts. A fresh standalone process with a passphrase-protected
vault can use `--unlock-vault` to unlock it for this run via a hidden prompt.
