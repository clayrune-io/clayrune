# Learn: Floor pilot

Status: specification, 2026-10-01. Owner: Dave. Scope changed to one pilot before expanding the curriculum. Q1-Q3 DECIDED by Dave 2026-10-01 (see DECISIONS at the end); where a decision differs from a recommended contract in the body, the DECISIONS section wins.

## Outcome and scope

Learn is a permanent place to practice Clayrune. The pilot teaches a user to find a session figure, open its chat, and hire an agent type from the Bench onto a practice project. Success requires those actions, not advancing explanatory cards. Claydo is the narrator; Clayrune is the product.

The release contains the lesson engine, Learn hub shell, and one three-step Floor lesson. It will not add other lessons, replace provider setup, run agents, create credentials, publish, render media, or schedule execution. Practice never changes the user's work. No prerequisite lesson or provider login is required.

## Current implementation anchors

These files were read on the spec branch. They are implementation anchors, not evidence that Learn already exists.

| Source | Existing behavior and implication |
| --- | --- |
| `static/js/walkthrough.js` | `WT_STEPS` has 12 declared steps with viewport skips, despite the older 10-step description. `target`, `demo`, `onEnter`, `onLeave`, `skip`, measurable-target checks and viewport clamping exist. `wtNext()` advances without verifying actions; missing targets can fall back to demo markup or centered cards. |
| `static/css/app.css`, `.wt-*` | Overlay allows pointer passthrough, backdrop blocks input, highlight pulses indefinitely, cards capture input. Reuse visual primitives only after fixing input regions, bounded motion and mobile placement. Setup shares these styles. |
| `static/js/first-run.js` | Setup is separate; `setupTakeTour()` finishes setup then starts the tour. Server `setup_completed` differs from browser `walkthrough_done`. Learn must not alter either setup gate. |
| `mc/blueprints/guide_routes.py`, `create_sample_project()` | `POST /api/walkthrough/sample-project` idempotently seeds ID `clayrune`. Its workspace and backlog are real, editable, dispatchable and explicitly repurposable. It is not an isolated sandbox. Never reset it for a lesson. |
| `static/js/floor.js` | `_floorFigure` renders sessions; `_floorBench` renders types. `floorOpenFigure` opens a conversation. `_hireCharacter` persists roster membership; drag uses `_hireDrop`. Bench picker `floorPlace` only selects a type for a new chat, so picker navigation alone must not count as hiring. Polls rebuild `#floor-body`; drag activation suppresses competing refreshes. |
| `static/js/claydo.js` | Ask Claydo uses `/api/guide/stream` and parses a fixed marker allowlist (`goto`, `open-modal`, `highlight`, etc.). There is no lesson action today. |
| `tools/smoke/walkthrough.mjs` | Hermetic real-page/real-module browser harness with intercepted fixture APIs. Extend this testing pattern, not its Next-button completion assumption. |

## Learn hub and entry

Add one persistent **Learn** navigation item, reachable in the desktop sidebar and mobile navigation drawer, plus a command-palette entry. Hub title: **Learn with Claydo**. One card: **The Floor**, subtitle **Find a figure, open a chat, hire a type.**, metadata **3 actions · Practice only**. States: Start, Resume, Replay. Completion does not hide the card. No locked cards, empty categories, streaks or placeholder lessons.

On the first user-initiated Floor opening, after setup has closed, offer a nonblocking Claydo bubble: **Meet the Floor in three actions. Want to try?** Controls: **Start practice**, **Not now**. Show this offer once per progress owner; dismissal must survive reload. Never auto-start or cover a dialog, active drag or unsaved editor. Add **Learn the Floor** to the Floor header for replay. Hub, offer, header and Claydo all start the same lesson ID `floor-v1`.

Ask Claydo gains an allowlisted lesson-launch action with a registered lesson ID only. A question such as "Teach me the Floor" produces a **Start Floor practice** chip. Clicking it launches the engine; model output alone cannot launch, reset or complete practice. Reject unknown IDs and arbitrary selectors/commands. One active lesson at a time; switching offers Resume or Leave practice without losing progress.

## Engine contract

Recommended under Q1: a lesson engine beside `walkthrough.js`, sharing extracted presentation utilities but no tour index, demo factories or completion flag. Keep the legacy tour and setup behavior during the pilot. The tour is a viewport-skipping orientation; lessons require action evidence, persistent state, sandbox routing and recoverable failures. Combining their state machines risks setup regressions.

**Code layout (2026-10-03, Ron's one-unit-one-file rule).** `static/js/learn.js` is the generic engine (progress, cues, hand, bubble, hub, offer). Each lesson is its own module under `static/js/learn-lessons/` (`floor.js`, `workflows.js`) holding its descriptor and its behaviour (target resolution, evidence, surface opening, prepare, cleanup); `registry.js` imports them as data, and the hook contract is documented at its top. Adding a lesson is a new file plus one registry entry, with no change to `learn.js`. Any smoke harness that boots `learn.js` must also serve `static/js/learn-lessons/`.

Each lesson declares stable lesson/version/step IDs, preparation, desktop and mobile target resolvers, Claydo copy, accepted user action, authoritative completion predicate, effects and cleanup. State sequence: preparing → active → verifying → acknowledged → next step or completed. Paused and target-unavailable are resumable states, never completion.

Preparation may navigate and load fixtures. It may not perform the taught action. A step advances only after a user action made while that step is active and its predicate succeeds. Clicks, elapsed time, a Next control, optimistic DOM changes and automatic navigation do not prove mutations. Match evidence to practice project, session/type, run ID and step ID. Ignore stale, duplicate and unrelated events. Failed operations keep the current step and show the actual error with Retry; retries must be idempotent.

The bubble has **Pause**, **Leave practice**, and **Hint**. Hint repeats the cue, never performs the action. Navigation controls and the explicit Hire control below perform real operations; none marks a step complete directly. After verification, show the short acknowledgment, then reveal the next task without a Next button. Navigation away pauses. Leaving removes overlays, listeners and fixture routing and restores the prior surface/focus. It does not reset progress.

## Practice contract

Recommended under Q2: persistent tutorial records in a separate server store outside `data/projects/`, selected by an explicit practice context. No tutorial sidecars may pollute project-record discovery. Proposed practice operations are new implementation work, not existing API claims.

Seed exactly one practice project **Learn practice**, one idle session figure **Pip** and one project-scoped Bench agent **Nora** (`researcher`, `fig:scholar`), initially absent from the roster. The Bench describes her as **Researches questions and brings back sources. A practice agent.** Older practice records referencing `project:guide` resolve to `project:researcher` on read. If an old run used that type ID for a custom practice agent, it keeps its display name and gets the next available type ID. Pip's canned chat reads **This is a practice conversation. No agent is running.** The fixture must render through the actual Floor, project tile/list, chat and Channel components with their normal layout and labels. An additional persistent **Practice only** banner identifies the context. Do not fabricate screenshots, duplicate card markup or represent Pip as a real running process.

Practice context scopes all reads and mutations, including background refresh and asynchronous callbacks, to the fixture. No real projects/types appear in practice pickers. The hire service records Nora in the practice roster and returns the usual roster result; the execution boundary refuses dispatch, publish, render, credentials and scheduled execution in practice, even if the normal control is reachable. Other tabs retain their own context. A late practice callback cannot update live caches after exit.

Resume reuses the same fixture. Replay creates a fresh practice run and empty practice roster while preserving historical completion; it never overwrites or deletes real projects, including `clayrune`. Fixture migration failure offers **Restart practice**, clearly naming that only practice state resets. Do not silently claim old evidence is valid against new fixtures.

## Fully written pilot: The Floor

The selectors below exist in the read source. While practicing, `#floor-body` contains exactly the one fixture room, figure and Bench type, making their resolution unambiguous. Require exactly one match; do not use `first-child` against a live board. Proposed stable hooks in the maintenance section are additional implementation work.

### 1. Find Pip and open the chat

- **Preparation:** mount the actual Floor with the fixture. Target `#floor-body .fl-room .fl-fig .fl-cta`, rendered by `_floorFigure`; its ancestor `.fl-fig` calls `floorOpenFigure`. Highlight the whole `.fl-fig` so name/avatar edit controls are not the suggested hit area.
- **Claydo:** **Find Pip in Learn practice. Open this chat to see what this figure is doing.**
- **Action and advance:** user activates the figure's chat area. Verify the practice project and Pip session are the selected conversation and its canned transcript has rendered through `openConversation` in `static/js/conversation.js`. A renamed avatar, a drag, or a failed transcript load does not advance. Acknowledge: **That's Pip's session. A figure opens a conversation.**
- **Effect:** Claydo arrival and two arrow nudges toward `.fl-cta`; success tick when the transcript is visible. Preserve reading time: step 2 appears in the chat, without automatically closing it.
- **Mobile:** same card and predicate; tap rather than hover. Keep the bubble clear of the chat area; scroll the figure into view only before interaction starts. No skipped step or desktop sidebar target.

### 2. Choose a type from the Bench

- **Preparation:** bubble navigation control **Back to Floor** calls `openFloor()`; it does not complete the step. On return, target `#floor-body .fl-bench-card .fl-bench-main`, rendered by `_floorBench`.
- **Claydo:** **Find Nora, a researcher, on the Bench. Open her card.**
- **Action and advance:** user activates Nora's `.fl-bench-main`, invoking `floorTogglePicker`. Verify its card has `.fl-bench-open` and its `.fl-pick-row` is visible. This is type selection, not a hire; do not instruct the user to select the `.fl-pick` room link, which calls `floorPlace`.
- **Effect:** one soft Bench outline and a speech-bubble tail toward the card. Tick on picker opening; acknowledgment **Nora is on the Bench. Now bring her into the project.** No confetti.
- **Mobile:** tap the same Bench card after **Back to Floor**; retain native vertical scrolling and do not require long press for this step. Keyboard activation must perform the same operation.

### 3. Hire Nora into Learn practice

- **Targets:** source `#floor-body .fl-bench-card.fl-draggable`; desktop destination `#projects-col .card[data-id="<practiceProjectId>"]`, mobile destination `#projects-col .mc-chat-row[data-id="<practiceProjectId>"]`. These are the real source and destination shapes used by `floorFigDown`/`HIRE_TILE_SEL`; `data-id` is rendered by `render-core.js` and `mobile.js`. Resolve the actual fixture ID, not a hardcoded `clayrune` ID.
- **Claydo:** **Drag Nora onto Learn practice, or use Hire to practice. Hiring assigns her to the project. It does not start a task.**
- **Action and advance:** accept a valid drag/drop using `_hireDrop`, or the new lesson bubble control **Hire to practice**, invoking existing `floorHireMenu(practiceProjectId, 'project', 'researcher', 'Nora')`. The type is project-scoped, so this existing handler selects its own project without a native project-number prompt. The control is a tutorial accessibility fallback, not a fake Bench control. Disable it while a hire is pending.
- **Verification:** successful practice hire response plus Nora in the authoritative practice roster, correlated to this run. `_hireOpenChannel` may navigate automatically; that navigation alone does not count. Already-hired state on replay must be reset before activation. Cancelled drag, wrong target or refused write leaves the step active.
- **Effect:** two slow arrow nudges from source toward destination, stopping at drag activation. On verified hire, one progress seal and the completion celebration. Completion copy: **You found a figure, opened its chat, and hired a type. Your real projects are untouched.** Controls: **Return to Floor**, **Replay**, **Learn**.
- **Mobile:** **Hire to practice** is the primary path and uses the same predicate; long-press drag remains optional. On desktop, position the real Floor and dashboard so the practice tile is visible before activation; if the viewport cannot expose both, use the same fallback. Never move windows while a pointer is held. Keyboard users can complete all three steps without dragging.

## Delight, placement and accessibility

| Cue | Exact use | Bound and reduced-motion behavior |
| --- | --- | --- |
| Claydo arrival | Narrator enters once when starting/resuming; 180 ms rise, 6 px travel. Speech bubble: one task, no typewriter text. | Static face and fully visible text with reduced motion. No arrival on every poll. |
| Pointer arrow | Two 6 px nudges, 600 ms each, on steps 1 and 3; optional Hint repeats once. | Static arrow and outline with reduced motion. No continuous flashing, strobe, sound or cursor chasing. Stops on input/drag. |
| Soft emphasis | Step 2 outline fades in over 200 ms; bubble tail points at target. | Static high-contrast outline; never rely on color alone. |
| Action tick | 180 ms checkmark pop after each verified action; labeled progress changes to 1/3, 2/3, 3/3. | Instant checkmark and polite status announcement. Never replay a tick after refresh. |
| Finish | Claydo waves once; six small paper dots disperse around the completion bubble for 700 ms. | Static completion seal. No full-screen confetti, audio, automatic replay or animation blocking controls. |

Desktop uses a bubble beside the target with a restrained local spotlight. The target, required navigation and Pause/Leave remain operable. Pointer decorations never intercept input. Do not reuse the existing backdrop unchanged: drag must cross the backdrop to reach the destination.

At widths <=960 px use a bottom-docked compact bubble above navigation and safe-area insets, with a collapse control leaving the task/progress visible. Use visual viewport measurements for the keyboard. Keep both the task and required action visible; permit scrolling, avoid fixed `touch-action: none`, and recompute anchors after scroll, resize, orientation and rerender without repeating preparation or effects. Tutorial controls have >=44 px touch targets. Honor `prefers-reduced-motion`; **Quiet effects** within the lesson also disables motion. Respect current theme and contrast.

Bubble text is accessible by keyboard and screen reader. Convert the pilot's clickable figure and Bench affordances to keyboard-operable semantic controls without changing their visual composition. Do not steal focus during typing or drag; announce verified progress politely and return focus on exit. Escape pauses, never completes. All new user-facing copy must contain no em-dashes.

## Persistence and maintenance

Recommended under Q3: install-shared progress, matching the current single-install setup model. Persist lesson/version, offered/dismissed, run/fixture version, active step, verified action IDs, completion and quiet-effects preference. Keep this outside `data/projects/`. Save each verified action before advancing; a failed save stays retryable without repeating the hire. Local recovery buffers are not completion evidence. Starting from another browser offers Resume; only one client may mutate a practice run at once, with an explicit takeover that pauses the previous client. Reload resumes the saved step and validates fixture identity. Completed history survives lesson revisions; changed unfinished step contracts require an explained restart.

Add stable identity hooks for practice room/project, session figure and Bench type, plus semantic action hooks for open-chat/open-type. These are proposed additions: `.fl-fig` currently lacks a session data attribute. Resolve by identity and action hook, not text, array order or inline `onclick` parsing. Reacquire nodes after Floor polls; freeze highlights during an active drag. Runtime guards require one connected, visible, measurable, unobscured target. After 5 seconds of unsuccessful resolution, pause with **This lesson needs an update. Your progress is saved.** Offer Retry, Leave practice, Learn. Never substitute demo markup or mark an absent step completed.

Implement `tools/smoke/learn-floor.mjs` using the existing hermetic browser pattern. One release guard for this lesson must exercise all actions and predicates on desktop, 390 px touch and 960 px boundary, plus reduced motion and keyboard fallback. Assert fixture-only writes, no dispatch/execution, failed-hire nonadvance, missing/duplicate/hidden target pause, poll replacement, mid-drag refresh, reload/resume, offer dismissal, replay isolation and cross-client takeover. Capture each step against actual components. Target-hook changes must update the lesson and its smoke in the same change. Run existing walkthrough/setup smokes as regression guards.

## Acceptance and pilot review

Release only when every entry point reaches this single lesson; all three actions are verifiable; completion cannot be earned through Next/click counting; and a before/after sentinel of real projects, rosters and settings is unchanged. A fresh install with no provider must finish the pilot. Touch and keyboard users must finish without drag. Pausing, returning and replaying must work after reload.

Before adding lessons, Dave reviews the pilot with Ron: where help was needed, whether figure versus type became clear, whether hiring felt real, and which cues became annoying. Record step starts, verified completions, pauses, target failures and Hint use locally, without chat contents or remote analytics. No additional lesson implementation until this review adjusts or accepts the pilot.

## Floor lesson v2 — create a new agent (Ron, 2026-10-02)

Ron, after using the pilot: the Floor lesson "should also guide on how to hire new agent, assign its base vendor and agent". This counts as the pilot review the spec gates new lessons on: the pilot is accepted, and the Floor lesson grows by one block of steps.

- New steps after Hire: create a new agent type from the Bench, choose its vendor (provider), choose its model, save it, then hire it onto Learn practice. Steps advance on evidence from the practice store (the saved practice character with that provider and model, then a practice roster entry), never on clicks.
- Practice only: `POST /api/characters` and the character mutation routes go to the in-tab practice store while a run is active. No real character is created. A human click still creates every practice character; the agent-creation position (2026-09-14) is unaffected.
- The vendor step must work on a fresh install with no provider signed in: picking a vendor in practice does not require it to be signed in, and the copy says so.
- Bump the lesson version. Completed v1 history stays completed; an unfinished v1 run gets the explained restart.
- Sequenced after `learn-workflows` (Tobin, 2026-10-02) because both changed `static/js/learn.js`. Since the 2026-10-03 split the Floor lesson lives in `static/js/learn-lessons/floor.js`, so it no longer collides with other lessons.

### As built (2026-12-18, lesson version 2)

Steps 4 to 8: **Start a new agent** (Bench "+ Hire someone new", Claydo's character workshop, describe, Send, "Save character"), **Choose its vendor**, **Choose its model**, **Save the agent**, **Hire your agent** (drag, or "Hire to practice"). Code: `learn-lessons/floor-new-agent.js` (steps) and `learn-practice-characters.js` (practice store).

- **Where today's UI differs from the text above.** The Bench has no agent form of its own; creating a type goes through Claydo's workshop. The Floor's agent editor (c92bd0cc) edits existing types only, so the lesson does not use it.
- **No model runs.** The practice store answers the workshop with a fixed draft that says so, and prefills an example description the user can change. Name, face and voice generation are refused in practice.
- **Vendors.** Every provider the install knows is offered, installed or signed in or not. A vendor with no models does not pass the vendor step.
- **Practice gate.** Saving without both a vendor and a model is refused with the reason.
- **Evidence.** Step 4 passes on the real save form being open, steps 5 and 6 on the form's own values, step 7 on the saved practice character, step 8 on the practice roster entry.
- **Claydo conversation.** Practice never writes `mc_claydo_session`; leaving restores the user's own conversation (minimized unless the page was reloaded).

## Floor lesson v3 (MC-1293)

The nine actions include **Give it a name and face** after the workshop opens its save form and before **Choose its vendor**. The example describes a scout that looks around a project and reports what it finds. **Choose name & face** fills the real fields with a ready-made name and figurine in practice. Users can also fill **Goes by** and **Face** themselves. Both fields must be present for the identity step, and the selected face stays in view during acknowledgment. The saved name and face appear on the Bench in the hire step.

The hire step explains that agents in one project can work on different jobs at the same time. Hiring puts the scout on the project, ready to take a task.

A saved practice agent also proves the form steps when the user saves early. Version 2 runs with an unsaved form resume at identity with their earlier credit intact. A version 2 run with a saved agent resumes at **Hire your agent**. The oldest unfinished version still offers an explained restart.

## LATER

- Backlog: create, prioritize and complete a practice item.
- Workflows: place nodes, connect them and save a practice canvas. **Built 2026-10-02 as `workflows-v1`** (see Lesson 2 at the end).
- Scheduler/Automation: configure and inspect an inert practice schedule.
- Desk campaigns: create and edit a practice campaign draft.
- Desk storyboards: add and revise scenes with real product pictures.

## OPEN QUESTIONS for Dave

1. **Engine boundary.** A: lesson engine beside the tour, sharing presentation helpers (**recommended**); cost: new state machine and helper extraction, preserves tour/setup semantics. B: extend the tour with lesson mode; cost: fewer modules but mode branches across Next, skips, demos, persistence and shared setup styles. If B is selected, it must implement every lesson contract above with separate state/flags; no behavioral shortcuts.
2. **Sandbox storage.** A: dedicated persistent server practice store and explicit scoped adapters (**recommended**); cost: backend isolation, fixture handlers and executor guards, strongest cross-browser resume. B: browser-only practice store/adapters using the same real renderers; cost: no backend fixture store, but extensive client routing/cache isolation and browser-local recovery; authoritative evidence means committed practice-store state, not a DOM click. B cannot share a practice run across browsers; Q3 must then use browser-local progress. Neither option can use/reset the existing `clayrune` starter.
3. **Progress owner.** A: install-shared state and one-client practice lease (**recommended**); cost: server persistence and takeover handling, continuity across remote clients, people sharing an install also share lesson completion. B: browser-local state; cost: simpler persistence, independent progress on each device/profile, no cross-browser resume. Use the same fields and verification contracts; do not invent a user account system for this pilot.

## DECISIONS (Dave, 2026-10-01, decided without Ron on his standing instruction)

1. **Engine boundary: A.** Lesson engine beside the tour, sharing extracted presentation helpers. The tour and setup flow keep their current behaviour untouched. Reversing later means folding two state machines together; nothing in the pilot blocks that.
2. **Sandbox storage: B, browser-only.** For the pilot, practice lives entirely in the client: while the practice context is active, the lesson engine routes the Floor's reads (`/api/floor` and whatever the dashboard grid/list reads to draw the practice tile) and the hire write to an in-browser practice store, using the same intercept pattern `tools/smoke/walkthrough.mjs` already uses for fixtures. Nothing practice-related is created on the server, so there is no practice project for an agent, scheduler or publish path to execute against: safety comes from construction, not from new executor guards. Any request that would leave the practice context for the real server (dispatch, send, publish) is refused client-side with a visible "Practice only" message. The real renderers still draw everything; the "never invent UI" rule holds. Why not A: a server store plus scoped adapters plus executor guards is the most expensive part of the spec, and the pilot exists to test how the lesson FEELS, which B tests just as well. Reversal: when more lessons land, swap the in-browser store for a server store behind the same adapter interface; lesson definitions do not change.
3. **Progress owner: B, browser-local** (forced by decision 2). Same fields as the Persistence section, stored in localStorage under a `learn.*` namespace. No cross-browser resume, no takeover lease; drop those requirements and their smoke assertions. Completion survives reload and lesson revisions as specified.

Everything else in this spec stands as written, including every acceptance criterion that does not depend on a server practice store or cross-client lease.

The practice project renders the selected Conversation view. In Main chat and threads, `learn-practice-timeline.js` builds the feed and paged thread cards from browser-local practice chats. Main sends reuse the agent's Main session. New thread sends create a separate session. Both use the practice fetch boundary. Lessons keep stable step IDs and resolve targets for the current view. More than one chat repeats its first action if the saved chat was created in the other view.

## Lesson 2: Workflows (`workflows-v1`, built 2026-10-02 after Ron accepted the Floor pilot)

Four actions: open a blank canvas from the practice project's Workflows tab, place an Approval gate (drag, or a tap on the toolbar tool), connect the Trigger's dot to it (drag, or the bubble's explicit "Connect it for me"), save. Same browser-only practice store as the Floor: `learn-practice.js` answers `/api/workflows` and `/api/schedules` in the tab; Run, Draft, Schedule and cancel get the "Practice only" refusal. Smoke: `tools/smoke/learn-workflows.mjs`.

- **Evidence.** Steps 1 to 3 read the builder's own model through `window._wfLearn.state()` (nodes and `trigger.entry` live in `def`, not the DOM); step 4 reads the practice store's saved record. Connecting from the Trigger writes `trigger.entry`, not an edge, so that is the evidence for "trigger wired to the step".
- **No-drag fallbacks.** "Place it for me" calls `_wfPlaceToolAtFreeSpot('approval')` and "Connect it for me" calls `_wfMakeRoot(name)`: the same calls a toolbar tap and a port drag end in. No new builder UI was added.
- **Reload.** The canvas is in memory, so a reload empties it. Resume restores an empty canvas and, if the saved step needs a placed or wired step, goes back to the step that makes it and says so. Only practice state resets.
- **Engine.** Lesson definitions carry `surfaceKey`, `backLabel`, `returnLabel` and an optional per-step `fallback`; progress, telemetry and the hub are per lesson id.

## Lesson: Your project's main agent (`main-agent-v1`, built 2026-12-18)

Curriculum row 2. Four actions. **Choose the main agent** (project menu > Edit Profile > Default agent type > Save). **Open the Floor** (sidebar on desktop, menu then Floor at 960 px and below). **Name it and give it a face** (the Floor's pencil > Goes by and Face > close the editor). **Start a chat** (New conversation > send). Code: `learn-lessons/main-agent.js`, `learn-practice-main-agent.js`, smoke `tools/smoke/learn-main-agent.mjs`.

- **Practice types.** Two editable types with no name or face, `helper` and `planner`. The Floor lesson's Nora is fixed, so choosing it is explained and does not pass.
- **Evidence.** Step 1: `default_character` on the practice project record. Step 2: the Floor comes to the front after the lesson reveals navigation. Step 3: the saved practice agent has both a name and a face, and the editor is closed. Step 4: a chat that opened as the default, resolved to that agent, with its reply on screen. A chat opened as another agent does not pass.
- **Identity.** Enter a name and choose a face directly, or use **Let it choose** for either field. Practice supplies ready-made examples and shows that in the editor. The real buttons ask the agent's model. Both picks save immediately, so closing the editor with **Cancel** can finish this step when both fields are already saved. Use **Save changes** to keep manual edits.
- **Saved progress.** The previous three-action version keeps the same practice run. A pending identity step resumes at Floor navigation. A pending chat keeps its saved identity and resumes at chat.
- **No model runs.** The practice store answers the dispatch with a fixed reply that says so. It mirrors the continuing lead chat: a later unpicked New chat reopens it.
- **No live stream.** The stream is inert in practice, so the lesson reads the chat's record and redraws it to show the reply.
- **Sign-in gate.** While this lesson's store is armed, the composer's "log in first" check is off; leaving restores it.
- **Engine changes that help every lesson.** The lesson layer sits above open `.mc-dialog-overlay` dialogs; leaving re-reads character lists, which practice had overwritten for real projects too; the scroll-pane helper moved to `learn-lessons/in-pane.js`. The Floor and Workflows smokes now find hub cards by lesson id.
- **Product hooks.** `data-pm-action="profile"`, `data-pfd-action="save"`, `window.dropCharacters`. No new UI.

## Lesson: More than one chat (`more-chats-v1`, built 2026-12-18)

Curriculum row 3. Three actions: **Start a second chat** (New conversation > Persona: Sage > send), **Switch between them** (Robin's row in the chat list), **Give a chat its own window** (Pop Out in the chat header). Code: `learn-lessons/more-chats.js`, `learn-lessons/practice-chats.js` (shared with the main-agent lesson), `learn-practice-popout.js`, smoke `tools/smoke/learn-more-chats.mjs`.

- **Fixtures.** Two practice types, `helper` (Robin) and `planner` (Sage), and one chat with Robin already there.
- **Evidence.** Step 1: an unseeded chat that resolved to `planner`, on screen with its reply. Step 2: Robin's chat on screen with its own message. Step 3: the popped window reports, through localStorage, that it is showing a chat of this run.
- **No window.** At 960 px and below CSS hides Pop Out. The pop-out code raises `clayrune:popout-blocked` when a window cannot open. Both cases change the step's title and copy, and it passes on a switch to the other chat. The completion text says no window was opened.
- **Popped window.** It is the same app loaded again, so `learn-practice-popout.js` puts it in practice before the chat loads, answers the window-slot claim and release in the tab, and closes the window on Leave or Replay. It stays open across a reload of the lesson window.
- **Keyboard.** Chat rows take no focus today, so steps 2 and 3 offer a bubble button that makes the same `openConversation` call.
- **Phone.** A chat has no on-screen back button (device Back only), so each step starts on the chat list.
- **Engine and store changes.** A lesson step with a fallback button can still put the hand on the real control (`direct`). The Floor's placeholder chat is not listed once a lesson has seeded its own. `bootPopoutChat` awaits `window.beforePopoutChat`. No new UI.

## Lesson: Agents working side by side (`side-by-side-v1`, built 2026-12-18)

Curriculum row 4. Three actions: **See what sharing can do** (open Sage's chat), **Give each its own copy** (project menu > Safety > tick "Isolate agents in their own worktree" > Save), **See where work comes back** (project menu > Activity). Code: `learn-lessons/side-by-side.js`, `learn-practice-side-by-side.js`, smoke `tools/smoke/learn-side-by-side.mjs`.

- **Evidence.** Step 1: Sage's chat on screen with its reply. Step 2: `worktree_isolation === true` on the practice project's saved record. Step 3: a "merged back" line on screen in Activity.
- **Fixtures.** Two chats (Robin, Sage) whose replies describe a script rewriting a file from a stale read, and, from step 3, three Activity lines worded like the server's. The conflict detail ("both changed pricing.txt") is written for the lesson.
- **What the copy rests on.** A copy is made only for an agent that starts while another is open, and only with both switches on (`agent_routes.py` `_maybe_isolate_worktree`); it needs git (`agent_worktree.py` `create`). Only committed work merges; uncommitted changes or a conflict keep the copy and write an Activity line; a dirty project folder or another checked-out branch is skipped with a server log line only (`agent_worktree.py` `_merge_back_locked`).
- **Global switch.** `worktree_isolation_enabled` is off by default (`server.py`); the control is Settings > System > Runtime and availability > "Separate copy for each extra agent" (`static/js/settings-worktree-isolation.js`). The lesson reads `/api/config` and, when it is off, says the real projects still share and names that row.
- **No git.** The practice project has no git, so the lesson states the requirement in the completion text and does not show the fallback.
- **Engine and store changes.** `rowTarget` moved to `learn-lessons/practice-chats.js`; a seeded practice chat may carry its own reply, and seeding is once per type. No new UI. Product hooks: `data-pm-action="safety"`, `data-tab-name="activity"`.

## Lesson: Handing work over (`handing-over-v1`, built 2026-12-18)

Curriculum row 5. Three actions: **Ask for a second agent** (send "Bring in Sage, in a separate chat, to plan the next release."), **Open the second chat** ("Open" on the "Sage is working" line), **See the report come back** ("Open its chat" on the "Dispatched by" note, then the "Sage finished" line). Code: `learn-lessons/handing-over.js`, `learn-practice-handing-over.js`, smoke `tools/smoke/learn-handing-over.mjs`.

- **Evidence.** Step 1: the sent text, naming Sage, on screen with the running line (or the folded count). Step 2: the second chat on screen with the job and the "Dispatched by Robin" note. Step 3: the report row opened with Sage's final message in it. A message that does not name Sage hands nothing over and the card says so.
- **Fixtures.** The example text in the box, Robin's and Sage's replies, and Sage finishing before step 3 are scripted. The report uses the wording of `mc/delegation_delivery.py` `callback_payload`.
- **What the copy rests on.** Agents are told how to dispatch (`agent_routes.py` `_CLAYRUNE_API_POINTER_CARD`); the quick in-process helper has no chat (`_roster_block`); dispatch returns at once (`agent_dispatch`); the finished child's final message and status go to the chat that asked (`callback_payload`, `_maybe_notify_spawner`); the second agent has its own Floor figure (`floor_routes.py`, every session in `agent_sessions`).
- **Not said in the lesson.** No report is sent for an incognito child; one that asks a question sends the question instead; one held on a usage limit reports later (all `_maybe_notify_spawner`).
- **Small screens.** At 960 px and below the hand first unfolds the header. The lesson saves the choice and restores it on leaving (`window.mobileChatHeader`, added for this). An opened report is scrolled to the top of the chat so the lesson card does not cover it.
- **Engine and store changes.** `clearPracticeChats` also drops saved drafts, for every lesson. No new UI.

## Lesson: When an agent needs you (`agent-needs-you-v1`, built 2026-12-18)

Curriculum row 6. Four actions: **Find the waiting chat** (the row marked "Waiting for you"), **Answer the question** (a button on the card), **Send a quick reply** (the Continue chip), **Look at the background work** (open the row docked above the box). Code: `learn-lessons/agent-needs-you.js`, `learn-practice-needs-you.js`, smoke `tools/smoke/learn-agent-needs-you.mjs`.

- **Evidence.** Step 1: the unanswered card on screen. Step 2: the card's answer in the practice store and Robin's next line on screen. Step 3: the chip's words in the store and the job line on screen. Step 4: the job's row open with its command visible. Text typed into the box answers neither step 2 nor step 3, and the card says so.
- **Fixtures.** The question, Robin's lines, the four chips and the job (`python run-checks.py --all`, always running) are scripted. The practice store answers `/quick-replies` and `/api/background-jobs`, so no real chip list or job shows during the lesson. The send never reaches the server, so no question is emailed or pushed.
- **What the copy rests on.** List label (`conversation.js` `updateRailRowStatus`); Dashboard "Waiting on you" (`mobile.js`); Floor line (`floor.js` `_floorLine`); nothing answers for the user, and an unwatched question is emailed after a grace period (`question_channel.py` `is_attended`, `_deliver_if_still_unattended`); a chip sends without touching the box, hold or right-click inserts (`quick-replies.js` `_qrSend`, `_qrHeld`); closing a chat cancels no job and the result revives it (`agent_routes.py` `agent_session_delete`, `_job_on_complete`, `_revive_parent_for_delegation`); a restart loses the link (`agent_jobs.py` `list_open_jobs`).
- **Not said in the lesson.** An incognito chat does not receive a job result after it is closed. A free-text question is not answered by email reply. The engine's own background commands are not in the docked row.
- **Engine change.** `keepInView` on a lesson places the completion card clear of what the last step opened.
- **Engine fix, every lesson.** Once a tab has practised, a practice-project URL is never sent to the server, active or not (`learn-practice.js` `_ofPractice`). `sendFollowup` in `conversation.js` reconciles 1.5 s and reconnects 4 s after a send, so leaving soon after one used to reach the server. Smoke section 7.

## Lesson: The backlog (`backlog-v1`, built 2026-12-18)

Curriculum row 7. Five actions: **Open the backlog** (⋮ > Backlog), **Add an item** ("+ Add"), **Set its priority** (the badge), **Accept a suggestion** (Accept), **Mark one done** (the box). Code: `learn-lessons/backlog.js`, `learn-practice-backlog.js`, smoke `tools/smoke/learn-backlog.mjs`.

- **Evidence.** Step 1: the list on screen. Step 2: an item the user added, in the practice store and drawn. Step 3: that item's stored priority was changed, to anything. Step 4: the suggestion carries `accepted_at` and is drawn without Accept. Step 5: an item with status done that was not dismissed.
- **Recoveries.** A dismissed or deleted suggestion is put back. A deleted item sends the lesson back to adding one. An item ticked early, or hidden by a search, is pointed out.
- **Fixtures.** One suggestion from "Practice agent", added at step 4. The practice store answers list, add, PATCH, DELETE, accept and dismiss, and the tile counts.
- **What the copy rests on.** An add from a chat the user started is ordinary work, any other agent run proposes (`project_routes.py` `add_backlog_item`, `backlog_proposals.py` `proposer_from_request`, `stamp_agent_item`); an agent in a user-started chat can also open a proposal (`refuse_proposal_patch`); Dismiss closes and deletes nothing (`backlog_proposal_routes.py`); an agent's own to-do list is mirrored straight onto the list (`agent_routes.py` `_sync_todowrite_to_backlog`); All Backlog Items sorts by priority (`cross-backlog.js` `renderAllBacklog`), a project's list does not (`render-core.js` `backlogViewState`); ▶ only fills the message box (`backlog-actions.js` `dispatchBacklogItem`).
- **Not said in the lesson.** Priority is also written to GitHub labels when sync is on (`github_sync.py`). A scheduled agent may choose items by priority if its own instructions say so.
- **Keyboard.** The priority badge is not a button, so step 3 offers a card button that makes the same `cyclePriority` call.
- **Engine and store changes.** None in `learn.js`. `learn-practice.js` routes `/backlog` to the lesson's store. No new UI.

## Lesson: Work on a timer (`timer-v1`, built 2026-12-18)

Curriculum row 9. Four actions: **Open Automation**, **Create a schedule** (+ Add Schedule, task, Create), **Stop it and start it again** (the row's switch), **Turn on lead check-ins** (⋮ > Edit Profile > tick > Save). Code: `learn-lessons/timer.js`, `learn-practice-timer.js`, smoke `tools/smoke/learn-timer.mjs`.

- **Evidence.** Step 1: the Scheduler in front. Step 2: an enabled schedule with a next run, in the practice store and drawn (any type, any time). Step 3: a stored schedule that was switched off and is on again. Step 4: `checkin_enabled` saved in the practice store.
- **Practice guards.** Run Now is stopped with a toast; the pause write is refused and the list reads as not paused; steward, suggestion and recent-run reads answer empty; the real Scheduler and banner are redrawn on Leave.
- **What the copy rests on.** Times use the server's local clock and a missed time runs once at the next start (`scheduler_routes.py` `_compute_next_run`, `_scheduler_loop`); the pause covers schedules, stewards and check-ins (`_scheduler_loop`); a check-in looks at undelivered reports and job results, agent promises and owed restarts, not backlog items (`lead_checkin.py` `THRESHOLD`), starts no agent when there is none (`fire`), and emails only with outbound Agent-mail on (`lead_checkin_settings.py` `capability`); a scheduled agent's adds are proposals (`backlog_proposals.py`), its own to-do list is not (`agent_routes.py` `_sync_todowrite_to_backlog`).
- **Keyboard.** The side bar row and the schedule switch take no focus, so steps 1 and 3 offer card buttons that make the same calls.
- **Engine change.** A lesson may return `keep` from `resolveStep`: the phone card docks at the top when that clears it (`learn.js` `_placeBubble`).

## Lesson: Run a workflow (`workflow-run-v1`, built 2026-12-19)

Curriculum row 11. Seven actions: **Add an agent step** (+ New Workflow, the Trigger's +, Nora, write the prompt), **Add an approval gate** (the step's +), **Save it**, **Run it now**, **Read it and answer**, **Read a step result** (the Last run list), **Put it on a schedule** (Trigger > Run on a schedule > Update). Code: `learn-lessons/workflow-run.js`, `learn-practice-workflow-run.js`, smoke `tools/smoke/learn-workflow-run.mjs`.

- **Practice run.** The store answers run, runs, decision, cancel and the workflow's schedule with the real routes' shapes, so the real run panel draws them. It follows `mc/workflows.py` for the graph the user built: one step at a time, a branch is taken only on its own answer, other branches are skipped, text moves only through a slot, a second live run is refused. No timers: a running step carries its due time and the next read moves it on, so a reload resumes the same run. Step text is labelled practice text.
- **Evidence.** Step 1: an agent step with a prompt and project in the builder's definition, its panel closed. Step 2: an approval gate reached from that step. Step 3: the saved practice record. Step 4: a run in the store. Step 5: a recorded answer. Step 6: the agent step opened in the Last run list. Step 7: a schedule-triggered workflow with an enabled schedule in the store.
- **"No".** The card after the answer names the choice, says only a line from that answer runs next and the rest are skipped, and that what the agent already did stays done. No second run is forced.
- **What the copy rests on.** A line sets order only; text moves through `{{steps.X.output}}` (`mc/workflows.py` `render_template`); the approval panel shows the step before without a slot (`workflow-run-panel.js` `_approvalHTML`); Save, answering and Cancel ask for the passcode, Run now does not (`workflow_routes.py`, `workflow_human_gate.py`); a real agent step is a real chat (`_dispatch_step`); one live run per workflow (`start_run`); a scheduled time that finds one live is skipped (`scheduler_routes.py` `_scheduler_loop`); a waiting gate emails the operator if mail is set up (`_notify_approval_waiting`).
- **Engine and product hooks, not lesson logic.** `resolveStep` may return `still` to show something to watch with no hand (`learn.js` `_syncHand`). `window._wfLearn.park` / `unpark` sets another project's canvas aside, unsaved edits included, and brings it back (`workflow-builder.js`); `workflows-v1` uses it too. `learn-practice-timer.js` exports `nextRun` and `quietRead`.

## Lessons on a phone (MC-1287, built 2026-12-18)

Rules for every lesson, held by the engine, not by the lesson.

- **Practice notice.** At 600 px and narrower it is a strip of its own (`--lrn-strip`); the app, drawer, toasts, dialogs and the popped-out window start below it (`static/css/learn-phone.css`). Wider screens keep the floating pill.
- **Dialogs.** The lesson card stays docked at the bottom and the dialog gets the room above it (`static/js/learn-phone-layout.js`).
- **Hand.** Kept wholly on screen, mirrored next to the right or bottom edge, at every width (`static/js/learn-hand-fit.js`). `#lrn-hand[data-flip]` says which way.
- **Check.** `tools/smoke/_learn-phone-fit.mjs` samples every step of every lesson at 390. A new lesson smoke calls `watchPhoneFit` before loading and `checkPhoneFit` after playing.
