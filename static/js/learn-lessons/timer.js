// ── Learn lesson: Work on a timer (timer-v1) ─────────────────────────────────
// docs/LEARN_CURRICULUM.md row 9. One job: know how to make work start on its
// own, where to see and stop it, and what a lead check-in is next to a
// schedule. One lesson, one file (contract: registry.js); its schedules and
// check-in setting come from learn-practice-timer.js. Nothing ever fires here.
//
// Today's real path, and what the copy claims:
//   - "Automation" in the side bar, or ☰ then "Automation" on a narrow screen,
//     opens the "Scheduled Tasks" window (static/index.html sidebarNav,
//     mobileDrawerNav; static/js/scheduler.js openScheduler)
//   - "+ Add Schedule" then Create posts the form (scheduler.js
//     showScheduleForm, saveSchedule). Times are read on the clock of the
//     computer running Clayrune (mc/blueprints/scheduler_routes.py
//     _compute_next_run)
//   - a run is a real agent run, so it uses the allowance (scheduler_routes.py
//     _scheduler_loop -> _dispatch_agent_internal). With "Continue previous
//     session" ticked, later runs go into the same chat. "Runs" lists them
//     (scheduler.js toggleScheduleRuns)
//   - a new "Interval" schedule is due at once (_compute_next_run)
//   - the row's switch stops that schedule; the row dims but still shows a Next
//     time, because the server keeps computing it (scheduler.js
//     refreshScheduleList, scheduler_routes.py update_schedule)
//   - the switch at the top of the window stops every schedule, steward and
//     check-in (scheduler_routes.py _scheduler_loop `paused`)
//   - the schedules are run by a thread inside the Clayrune server. A time
//     missed while it was closed is still in the past at the next start, so it
//     runs once then (_scheduler_loop, _start_scheduler)
//   - a scheduled agent's backlog adds are proposals (mc/backlog_proposals.py
//     proposer_from_request, stamp_agent_item). Its own to-do list is the
//     exception (mc/blueprints/agent_routes.py _sync_todowrite_to_backlog),
//     so the copy says "items it suggests", not every item
//   - "Lead check-ins" is in the project's ⋮ menu, "Edit Profile"
//     (static/js/lead-checkin-settings.js). A check-in follows up on work left
//     hanging: a report or job result not delivered, a promise an agent made, a
//     restart still owed (mc/lead_checkin.py THRESHOLD; backlog items are NOT
//     in it) and starts no agent when there is none (fire, `quiet`). It speaks
//     only for something the owner must do (prompt, _nudge), in the lead's
//     chat; email also needs outbound Agent-mail, off until set up
//     (mc/lead_checkin_settings.py capability)
//
// Evidence: the schedules and the check-in setting in the practice store, and
// the schedule rows drawn from them.

import { inPane } from './in-pane.js';
import { firstShown } from './practice-chats.js';

const SCHED = '__scheduler';
const AWAY_PROJECT = 'Check-ins are in the project’s ⋮ menu, under “Edit Profile”.';
const DELETED = 'That schedule was deleted. Add another one.';
const NO_RUN = 'Nothing runs in practice, so there is no run to show. The switch is what stops it.';

let _used = false;
let _hadScheduler = false;

const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _narrow = () => window.matchMedia('(max-width: 960px)').matches;

const _schedules = (ctx) => ctx.P.timer.schedules(ctx.S.runId);
// The newest one, preferring one that is on: that is the row the step is about.
function _mine(ctx) {
  const all = _schedules(ctx);
  return all.slice().reverse().find((s) => s.enabled) || all[all.length - 1] || null;
}

function _card(win, sched) {
  if (!win || !sched) return null;
  const sw = win.element.querySelector(`#schedule-list .schedule-toggle[onclick*="'${sched.id}'"]`);
  return sw ? sw.closest('.schedule-card') : null;
}

// Run Now would start an agent; practice refuses it, and says why up front.
function _stopRunNow(e) {
  const btn = e.target && e.target.closest && e.target.closest('button[onclick*="runScheduleNow"]');
  if (!btn) return;
  e.stopPropagation();
  e.preventDefault();
  if (typeof window.showToast === 'function') window.showToast(NO_RUN, 5000);
}

function _closeProfile() {
  if (typeof window.closeProfileDialog === 'function') window.closeProfileDialog();
}
function _closeWindows() {
  for (const id of [SCHED, '__calendar']) if (_modal(id)) closeModalById(id);
  _closeProfile();
}

// The open "Project profile" dialog, or null. It is appended to the page.
function _profile(dom) {
  const box = dom.q('#profile-dialog-box');
  return box && box.closest('.visible') && dom.measurable(box) ? box : null;
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, S, dom }) {
  const id = _lesson.steps[S.idx].id;
  if (id === 'open') return true;   // it starts wherever the user is
  if (id === 'checkin') return !!_profile(dom) || dom.modalFront(P.PID);
  return dom.modalFront(SCHED);
}

async function openSurface({ P, step: st }) {
  if (st.id === 'checkin') { window.openProjectModal(P.PID); return; }
  await window.openScheduler();
}

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const key = S.runId + ':' + st.id;
  const at = (el, around) => (el ? { ...inPane(el, key), direct: true, around } : { error: 'missing' });

  if (st.id === 'open') {
    if (window.GroupedSideMenu?.enabled()) {
      const target = window.GroupedSideMenu.target('scheduler');
      if (target && dom.measurable(target) && dom.unobscured(target)) return at(target);
      return at(document.querySelector('.modal-window.focused .modal-close'));
    }
    if (!_narrow()) return at(dom.q('.sidebar-item[data-nav="scheduler"]'));
    const item = dom.q('.mobile-drawer-item[data-nav="scheduler"]');
    if (item && dom.measurable(item) && dom.unobscured(item)) return at(item);
    const burger = dom.q('#mc-hamburger-btn');
    if (burger && dom.measurable(burger)) return at(burger);
    // A window covers the menu button on a phone: close it first.
    const front = document.querySelector('.modal-window.focused .modal-close');
    return at(front);
  }

  if (st.id === 'checkin') {
    const box = _profile(dom);
    if (box) {
      const tick = dom.q('[name="checkin_enabled"]', box);
      return at(tick && !tick.checked ? tick : dom.q('[data-pfd-action="save"]', box), box);
    }
    const win = _modal(P.PID);
    if (!win) return { error: 'missing' };
    const menu = win.element.querySelector('.modal-menu-dropdown.open');
    if (menu) return at(dom.q('[data-pm-action="profile"]', menu), menu);
    return at(firstShown(win.element, dom, '.modal-menu-btn'));
  }

  const win = _modal(SCHED);
  if (!win) return { error: 'missing' };
  const around = win.element.querySelector('.modal-content');
  // Adding one: the button, then the empty task box, then Create. Step 3 comes
  // back here if the schedule was deleted.
  const card = st.id === 'create' ? null : _card(win, _mine(ctx));
  // `keep`: on a phone the card stays clear of the row, so its next run shows.
  if (card) return { ...at(card.querySelector('.schedule-toggle'), around), keep: card };
  const form = dom.q('#schedule-form-area .schedule-form', win.element);
  if (!form) return at(dom.q('button[onclick="showScheduleForm()"]', win.element), around);
  const task = dom.q('#sched-task', form);
  return at(task && !task.value.trim() ? task : dom.q('.btn-sched-save', form), around);
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  if (!_used) {
    document.addEventListener('click', _stopRunNow, true);
    // A Scheduler already open holds the real list; it comes back afterwards.
    _hadScheduler = !!_modal(SCHED);
    _used = true;
    _closeWindows();
  }
  P.timer.arm();
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  // The profile dialog lists the project's agent types from this cache, and a
  // cold cache would save "no default agent".
  if (typeof window._ensureCharacters === 'function') {
    window._ensureCharacters(P.PID);
    for (let i = 0; i < 40 && !window.characterCacheFor(P.PID).length; i++) {
      await new Promise((r) => setTimeout(r, 50));
    }
  }
  _closeProfile();
  if (st.id === 'open') {
    if (_modal(SCHED)) closeModalById(SCHED);
    return;
  }
  if (st.id === 'checkin') {
    window.openProjectModal(P.PID);
    return;
  }
  await window.openScheduler();
  await window.refreshScheduleList();
  if (typeof window.refreshSchedulerPause === 'function') await window.refreshSchedulerPause();
}

function prereqRewind(ctx) {
  return ctx.step.id === 'stop' && !_schedules(ctx).length ? 1 : -1;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  const done = (evidence) => ({ ok: true, evidence: { ...evidence, run: S.runId } });

  if (st.id === 'open') {
    const win = _modal(SCHED);
    const list = win && win.element.querySelector('#schedule-list');
    return list && dom.modalFront(SCHED) ? done({ window: 'scheduler' }) : null;
  }
  if (st.id === 'create') {
    const mine = _mine(ctx);
    const card = _card(_modal(SCHED), mine);
    return mine && mine.enabled && mine.next_run && card ? done({ schedule: mine.id }) : null;
  }
  if (st.id === 'stop') {
    const win = _modal(SCHED);
    const s = _schedules(ctx).find((x) => x.was_off && x.enabled);
    const card = _card(win, s);
    return card && !card.classList.contains('disabled') ? done({ schedule: s.id }) : null;
  }
  return P.timer.checkin().checkin_enabled === true ? done({ setting: 'checkin_enabled' }) : null;
}

// The side bar rows and the schedule switch take no keyboard focus, so those two
// steps also offer a card button that makes the same real call.
function fallback(ctx) {
  if (ctx.step.id === 'open') { window.openScheduler(); return; }
  const card = _card(_modal(SCHED), _mine(ctx));
  if (card) card.querySelector('.schedule-toggle').click();
}

function _notice(ctx) {
  const { P, step: st, dom } = ctx;
  if (st.id === 'stop') {
    if (!_schedules(ctx).length) return DELETED;
    const off = _schedules(ctx).some((s) => !s.enabled);
    return off ? 'It is off and will not run. It still shows a Next time, so trust the switch. Press it again.' : '';
  }
  return st.id === 'checkin' && !_profile(dom) && !_modal(P.PID) ? AWAY_PROJECT : '';
}

function watchTick(ctx) {
  const { S, renderBubble } = ctx;
  const notice = _notice(ctx);
  if (notice) {
    S.own = notice;
    if (S.notice !== notice) { S.notice = notice; renderBubble(true); }
  } else if (S.own && S.notice === S.own) {
    S.own = ''; S.notice = ''; renderBubble(true);
  }
}

function cleanup() {
  if (!_used) return;
  _used = false;
  document.removeEventListener('click', _stopRunNow, true);
  const reopen = _hadScheduler;
  _hadScheduler = false;
  _closeWindows();
  // After practice routing is off, so these read the real schedules again.
  setTimeout(() => {
    if (typeof window.refreshScheduleBanner === 'function') window.refreshScheduleBanner();
    if (typeof window.refreshSchedulerPause === 'function') window.refreshSchedulerPause();
    if (reopen && typeof window.openScheduler === 'function') window.openScheduler();
  }, 0);
}

const _lesson = {
  id: 'timer-v1', version: 1,
  title: 'Work on a timer',
  subtitle: 'Make work start on its own, see it, stop it, and turn on lead check-ins.',
  meta: '4 actions · Practice only',
  chip: 'Start timer practice',
  offer: 'Set up work that starts on its own, then stop it and turn it on again. All in practice. Want to try?',
  done: 'Clayrune has to be running: a time missed while it was closed runs once when it starts again. '
    + 'The switch at the top of Automation stops every schedule and check-in. '
    + 'Backlog items a scheduled agent suggests wait for your yes. '
    + 'This practice schedule will never start, and your real projects are untouched.',
  backLabel: 'Back to Automation', returnLabel: 'Return to the project', surfaceKey: 'timer',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'That practice schedule is gone, so let’s add one again.',
  steps: [
    {
      id: 'open',
      get short() { return window.GroupedSideMenu?.enabled() ? 'Open Schedules' : 'Open Automation'; },
      get copy() {
        if (window.GroupedSideMenu?.enabled()) {
          return `${_narrow() ? 'Open the menu and choose' : 'Choose'} “Work”, then “Schedules”. This is practice and the schedule will never run.`;
        }
        return (_narrow() ? 'Press ☰, then “Automation”.' : 'Press “Automation” in the side bar.')
          + ' It holds the work that starts on its own. This is practice: nothing here will ever start.';
      },
      ack: 'The schedule list is at the bottom of this window.',
      nudge: true,
      get fallback() { return { label: window.GroupedSideMenu?.enabled() ? 'Open Schedules' : 'Open Automation' }; },
    },
    {
      id: 'create', short: 'Create a schedule',
      copy: 'Press “+ Add Schedule”. Say what to do, pick how often and when, then press Create. '
        + 'Times follow the clock of the computer running Clayrune.',
      ack: 'It is on the list with its next run. On a real project each run uses your plan allowance '
        + 'or API credits, and “Runs” lists what it did.',
      needsSurface: true,
    },
    {
      id: 'stop', short: 'Stop it and start it again',
      // True with the switch in either position, and after a delete.
      get copy() {
        const P = window.LearnPractice;
        return P && P.timer.schedules().length
          ? 'A switch with its knob to the right is on. Press it to stop the schedule, then press it again '
            + 'to turn it back on.'
          : 'Press “+ Add Schedule” and Create. Then press its switch off, and on again.';
      },
      ack: 'Off means it does not run. On means it runs at the Next time.',
      // Only step 1 has the nudge arrow: later it sits on the label beside the target.
      needsSurface: true,
      // No button once the schedule is deleted: there is no switch to press.
      get fallback() {
        const P = window.LearnPractice;
        return P && P.timer.schedules().length ? { label: 'Press the switch' } : null;
      },
    },
    {
      id: 'checkin', short: 'Turn on lead check-ins',
      backLabel: 'Back to the project',
      copy: 'A schedule runs its task every time. A check-in has your project’s main agent follow up on '
        + 'work left hanging, like a promise or an undelivered result. It tells you only if you must act, '
        + 'in its chat, and by email if set up. In the project’s ⋮ menu press “Edit Profile”, tick '
        + '“Lead check-ins”, then Save.',
      ack: '', needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
};

export const timerLesson = _lesson;
