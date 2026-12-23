# Learn: curriculum

Status: active, 2026-12-18. Owner: Dave. The engine, practice sandbox and
lesson contract are in `docs/TUTORIALS_SPEC.md`; this file only says which
lessons exist, in what order they get built, and what each one teaches.

Ron, 2026-12-18: tutorials first, usage videos separately. Focus on what was
added since the Floor lesson, most of it about agents.

## Rules for every lesson

- One job per lesson, 3 to 5 actions, practice only. Split it if it needs more
  (the Floor lesson and Run a workflow are the agreed exceptions).
- The user does the action on the real screen. The animated hand shows it.
- A step advances on evidence, never on Next.
- One file per lesson in `static/js/learn-lessons/`, one smoke per lesson.
- Every lesson works on desktop and phone, with no provider signed in.
- A change that moves a lesson's target updates the lesson in the same change.

## Lessons

| # | Lesson | What the user does | State |
| --- | --- | --- | --- |
| 1 | The Floor | Find a figure, open its chat, hire Nora the researcher; then create an agent, pick its vendor and model, hire it | Live, v2 since 2026-12-18 (8 steps) |
| 2 | Your project's main agent | Set the default agent type; open the Floor from the sidebar or phone menu; choose a name and face yourself or use Let it choose; start a chat as that agent | Updated 2026-12-22 (4 actions) |
| 3 | More than one chat | Start a second chat with a different agent; switch between them; pop one out into its own window | Live since 2026-12-18 (3 actions) |
| 4 | Agents working side by side | Compare sharing one folder with separate copies; turn isolation on; see where the work comes back | Live since 2026-12-18 (3 actions) |
| 5 | Handing work over | Ask one agent to bring in another; open the child's chat; see the report return to the parent | Live since 2026-12-18 (3 actions) |
| 6 | When an agent needs you | Answer a question card; use a quick reply; open the background-work row | Live since 2026-12-18 (4 actions) |
| 7 | The backlog | Open the list, add an item, set its priority, accept an agent's proposal, close it | Live since 2026-12-18 (5 actions) |
| 8 | Workflows | Place, connect and save an approval step | Live |
| 9 | Work on a timer | Create a schedule, stop and start it; turn on lead check-ins | Live since 2026-12-18 (4 actions) |
| 10 | The Desk | Write a post, put it on the calendar, review it | Waits until the Desk stops moving |
| 11 | Run a workflow | Add an agent step and an approval gate, save, run, answer, read a result, put it on a schedule | Live since 2026-12-19 (7 actions) |

Lessons 2 to 6 are the agent block and come before 7 to 9. Lesson 4 depends on
git, so its practice fixture must explain the difference without a real repo.

## Story intros

`docs/LEARN_STORY_SCENES.md` (short clay-figure scenes before a lesson) stays a
later layer. Only shot 1A of the Floor scene was accepted. Lessons do not wait
for scenes.

## Build order

One lesson at a time: build, smoke, Dave's review, then the next one.
