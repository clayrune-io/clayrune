# Developer harness DH-M6: basic panel, acceptance report

Built 2026-12-24 (MC-960). Spec: `DEV_HARNESS_SPEC.md` section 10.1, DH-M6 row.

**Verdict:** the panel is built and passes on fixtures. The DH-M6 row is **not
fully met**: it also asks for a measured Preview of Clayrune itself and four
vendor probes, and none of those were run.

## What was built

| Spec item | Where |
|---|---|
| Profiles and switches | "Profile and practices" |
| Pinned guidance plan, install | "Guidance for agents", existing download and job |
| Missing tools and prerequisites | "What is needed" |
| Preview and merge results | "Results" |
| Measured cap entry | "Your measured limits" |
| Human Activate | footer, confirmation list, passcode |
| Project link | project window menu, "Engineering practices..." |
| Desk link | **not built** (Desk files were in use; excluded by the brief) |

Two read-only routes were added for it: `GET .../dev-harness/overview` and
`POST .../dev-harness/review` (`mc/dev_harness_panel.py`).

## What was measured

All on throwaway repositories with a stand-in checker program. The harness
routes, passcode gate, native runner and managed merge-back are the real ones.
Replaced: caller identity, the passcode value, the chat session, the job runner
(a thread) and the guidance download.

`node tools/smoke/dev-harness.mjs`, 45 checks:

- Set up from nothing to Enforce through the panel only.
- One agent change **held** (failing check, `master` untouched) and one
  **merged**, both shown in the panel.
- A late answer for project A does not paint over project B; a late answer
  from an earlier run does not paint over a later one.
- Keyboard: focus moves in, Tab stays in, sections and mode work, Escape closes.
- 1440 and 390 wide, light and dark: no sideways cut off, confirm button on
  screen, no page errors. Screenshots: `docs/screenshots/dev-harness-*.png`.

`tests/test_dev_harness_panel.py`, 15 tests: the two routes write nothing,
changed or foreign run records are refused, private and sandboxed chats are not
offered, and both command examples people copy are accepted by the real
inspection.

Checked to fail when broken: route registration, record digest, older-revision
evidence, private chat filter, loss list and drift reporting (server); the
stale-answer guard (smoke, 3 checks fail); the command examples (the first
version was refused).

## What was not measured

- **Clayrune's own measured Preview.** It needs the harness switched on for a
  real project, which this job was not allowed to do.
- **Vendor probes: Claude not run, Codex not run, Gemini not run, Qwen not run.**
- The real guidance download from GitHub (replaced in the smoke).
- A real phone, a screen reader, macOS, Linux.
- A real chat running the check job on the live server.
- Two overlapping reloads inside one open panel: guarded by a ticket number,
  no test drives it.

## Limits a user will meet

- Check commands are typed as JSON. There is no form for them.
- A refused command set gets one general sentence. The server does not say
  which field was wrong.
- Every practice reads "Guidance only", including one that an approved command
  is filed under, because the server reports no practice as fully covered. So
  practices must be set to Warning before Enforce, and each is listed as a loss.
- No findings explorer: a run shows pass or fail per check, not the output.
