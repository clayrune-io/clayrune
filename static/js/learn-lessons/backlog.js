// ── Learn lesson: The backlog (backlog-v1) ───────────────────────────────────
// docs/LEARN_CURRICULUM.md row 7. One job: know that the backlog is the
// project's work list, that what an agent suggests on its own waits for your
// yes, and how to mark work finished. One lesson, one file (contract:
// registry.js); its list comes from learn-practice-backlog.js.
//
// Today's real path, and what the copy claims:
//   - the Backlog tab is opened from the project window's ⋮ menu: the tab bar is
//     hidden at every width (static/css/app.css, static/js/render-core.js
//     modalContentHTML)
//   - "+ Add" posts the box's text to the list (static/js/backlog-actions.js
//     addBacklogItem)
//   - the priority badge cycles normal, high, low (cyclePriority). High gets a
//     red edge and low is faded (app.css .backlog-item.priority-*). All Backlog
//     Items sorts by it (static/js/cross-backlog.js renderAllBacklog); this
//     project's list does not (render-core.js backlogViewState). No Clayrune
//     code starts work because of it
//   - an agent's add goes straight on the list from a chat the user started, and
//     is a proposal from any other run (mc/blueprints/project_routes.py
//     add_backlog_item, mc/backlog_proposals.py stamp_agent_item). An agent's own
//     to-do list is the exception: it is mirrored straight onto the list, marked
//     "agent" (mc/blueprints/agent_routes.py _sync_todowrite_to_backlog)
//   - Accept makes it an ordinary open item that still names who suggested it;
//     Dismiss closes it as dismissed and deletes nothing
//     (mc/blueprints/backlog_proposal_routes.py). An agent in a chat the user
//     started can also move a proposal to open (backlog_proposals.py
//     refuse_proposal_patch)
//   - the box ticks an item done; done items hide behind "Show N done" and the
//     same box reopens them (backlog-actions.js toggleDone, render-core.js)
//   - "▶" only puts the item's text in the message box (dispatchBacklogItem).
//     In practice it is stopped here, so the lesson stays on the list
//
// Evidence: the items in the practice store, and the rows drawn from them.

import { inPane } from './in-pane.js';

const PLAY_NOTE = 'Practice only. In a real project ▶ puts the item in the message box, and nothing starts until you press Send.';
const AWAY = 'The list is under the ⋮ menu, as “Backlog”.';
const DELETED = 'That item was deleted. Add another one.';
const CLOSED_EARLY = 'You ticked that one done, so it is hidden. The “done” button above the list shows it again.';
const DISMISSED = 'Dismiss closed it, and nothing was deleted. For practice it is waiting again.';
const REMOVED = 'That suggestion was deleted. For practice it is back.';
const HIDDEN = 'Your search is hiding the item. Clear it.';
const CLOSED = ['done', 'wontdo'];

let _used = false;

const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _tabOpen = (P) => (typeof modalActiveTab !== 'undefined' && modalActiveTab[P.PID] === 'backlog');
const _box = (P) => document.getElementById('backlog-input-' + P.PID);
const _closed = (i) => CLOSED.includes(i.status);

// The item the user added: an open one when there is one, newest first.
function _mine(P) {
  const own = P.backlog.items().filter((i) => i.source === 'dashboard');
  return own.find((i) => !_closed(i)) || own[0] || null;
}
const _proposal = (P) => P.backlog.items().find((i) => i.id === P.backlog.PROPOSAL_ID) || null;
const _accepted = (P) => { const p = _proposal(P); return p && p.accepted_at ? p : null; };
// Closed by the user: done, and not a proposal turned down.
const _finished = (P) => P.backlog.items().find((i) => i.status === 'done' && i.done_reason !== 'dismissed') || null;

const _row = (win, item) => (item ? win.element.querySelector(`.backlog-item[data-item-id="${item.id}"]`) : null);

// ▶ only fills the message box, but practice has no agent to send it to.
function _stopPlay(e) {
  const play = e.target && e.target.closest && e.target.closest('.backlog-dispatch');
  const win = play && _modal(window.LearnPractice.PID);
  if (!win || !win.element.contains(play)) return;
  e.stopPropagation();
  e.preventDefault();
  if (typeof window.showToast === 'function') window.showToast(PLAY_NOTE, 5000);
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, dom }) { return dom.modalFront(P.PID); }
async function openSurface({ P }) { window.openProjectModal(P.PID); }

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  const around = win.element.querySelector('.modal-content');
  const at = (el) => (el ? { ...inPane(el, S.runId + ':' + st.id), direct: true, around } : { error: 'missing' });

  if (!_tabOpen(P)) {
    const entry = document.querySelector(`#modal-menu-${P.PID}.open button[onclick*="'backlog')"]`);
    return at(entry || win.element.querySelector('.modal-menu-btn'));
  }
  const box = _box(P);
  if (!box) return { error: 'missing' };
  const addTarget = () => at(box.value.trim() ? win.element.querySelector('.backlog-add .btn-add') : box);
  if (st.id === 'add') return addTarget();

  const mine = _mine(P);
  if (st.id === 'priority' && !mine) return addTarget();
  const item = st.id === 'accept' ? _proposal(P)
    : st.id === 'close' && (!mine || _closed(mine)) ? _accepted(P) : mine;
  const row = _row(win, item);
  if (!row) {
    // Drawn nowhere: a search is hiding it, or it is closed and tucked away.
    return at(dom.q('.backlog-search .search-clear', win.element) || dom.q('.toggle-done', win.element));
  }
  const part = st.id === 'priority' ? '.priority-badge' : st.id === 'accept' ? '.proposal-accept' : '.backlog-check';
  return at(row.querySelector(part));
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { S, P, step: st } = ctx;
  if (!_used) document.addEventListener('click', _stopPlay, true);
  _used = true;
  S.own = '';
  S.proposalNote = '';
  P.backlog.arm();
  if (st.id === 'accept') P.backlog.propose();
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  window.openProjectModal(P.PID);
  // The first step is opening the list, so it starts on the chat.
  window.switchModalTab(P.PID, st.id === 'open' ? 'agent' : 'backlog');
  if (st.id !== 'open') await window.refreshProjectBacklog(P.PID);
}

function prereqRewind({ P, step: st }) {
  if (st.id === 'priority' && !_mine(P)) return 1;
  return st.id === 'close' && !_mine(P) && !_accepted(P) ? 1 : -1;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return null;
  const done = (evidence) => ({ ok: true, evidence: { ...evidence, run: S.runId } });

  if (st.id === 'open') {
    const box = _box(P);
    return _tabOpen(P) && dom.modalFront(P.PID) && box && dom.measurable(box) ? done({ tab: 'backlog' }) : null;
  }
  if (st.id === 'add') {
    const mine = _mine(P);
    return mine && _row(win, mine) ? done({ item: mine.id }) : null;
  }
  if (st.id === 'priority') {
    const item = P.backlog.items().find((i) => i.source === 'dashboard' && i.repriced);
    return item ? done({ item: item.id, priority: item.priority }) : null;
  }
  if (st.id === 'accept') {
    const p = _accepted(P), row = _row(win, p);
    return row && !row.querySelector('.proposal-accept') ? done({ item: p.id }) : null;
  }
  const item = _finished(P);
  return item ? done({ item: item.id }) : null;
}

// Say what happened when the list is not in the state the step expects. A
// dismissed or deleted suggestion comes back: the step is to accept one.
function _notice(ctx) {
  const { S, P, step: st } = ctx;
  if (st.id === 'open') return '';
  if (!_tabOpen(P)) return AWAY;
  if (st.id === 'accept') {
    const p = _proposal(P);
    if (!p || p.done_reason === 'dismissed') {
      S.proposalNote = p ? DISMISSED : REMOVED;
      P.backlog.propose();
      window.refreshProjectBacklog(P.PID);
    }
  }
  const win = _modal(P.PID), box = _box(P), mine = _mine(P);
  if (!win || !box) return '';
  const added = P.backlog.items().some((i) => i.source === 'dashboard');
  if (st.id === 'priority') {
    if (!added) return S.verifiedAdd ? DELETED : '';
    if (!_row(win, mine)) return _closed(mine) ? CLOSED_EARLY : HIDDEN;
  }
  return st.id === 'accept' ? S.proposalNote : '';
}

function watchTick(ctx) {
  const { S, P, step: st, renderBubble } = ctx;
  if (st.id === 'priority' && _mine(P)) S.verifiedAdd = true;
  const notice = _notice(ctx);
  if (notice) {
    S.own = notice;
    if (S.notice !== notice) { S.notice = notice; renderBubble(true); }
  } else if (S.own && S.notice === S.own) {
    S.own = ''; S.notice = ''; renderBubble(true);
  }
}

// The priority badge is not a button, so a keyboard cannot reach it: the same
// call its click makes.
function fallback({ P }) {
  const item = _mine(P);
  if (item) window.cyclePriority({ stopPropagation() {} }, P.PID, item.id, item.priority || 'normal');
}

// Where the closed item went, so the completion card stays off it.
function keepInView({ P }) {
  const win = _modal(P.PID), el = win && win.element.querySelector('.toggle-done');
  return el ? { el, around: win.element.querySelector('.modal-content') } : null;
}

function cleanup() {
  if (!_used) return;
  _used = false;
  document.removeEventListener('click', _stopPlay, true);
  const pid = window.LearnPractice.PID;
  // Undo entries for practice items would otherwise stay on the app's stack.
  for (let i = undoStack.length - 1; i >= 0; i--) {
    if (undoStack[i].projectId === pid) undoStack.splice(i, 1);
  }
  delete modalActiveTab[pid];
  delete showDoneMap[pid];
  delete backlogSearchQuery[pid];
  for (const id of ['backlog-input-', 'backlog-search-', 'agent-task-']) delete textareaValues[id + pid];
  pendingFiles.delete(pid);
  try { localStorage.removeItem('mc_backlog_sort_' + pid); }
  catch (e) { console.warn('[learn] could not clear the practice sort choice:', e); }
}

export const backlogLesson = {
  id: 'backlog-v1', version: 1,
  title: 'The backlog',
  subtitle: 'Keep the project’s work list, say yes to a suggestion, and tick work off.',
  meta: '5 actions · Practice only',
  chip: 'Start backlog practice',
  offer: 'See the project’s work list: add to it, set a priority, accept a suggestion and tick work off. '
    + 'All in practice. Want to try?',
  done: 'Done items are tucked behind the “done” button above the list, where the same box reopens one. In a real '
    + 'project, an agent in a chat you started adds items directly. One running on its own (scheduled, or sent by '
    + 'another agent) proposes them, and you accept, or an agent in your chat can. An agent’s own to-do list also '
    + 'shows here, marked “agent”. Priority starts nothing. Your real projects are untouched.',
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'backlog',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'That practice item is no longer there, so let’s add one again.',
  steps: [
    {
      id: 'open', short: 'Open the backlog',
      copy: 'Press ⋮ at the top of the window, then “Backlog”. It is this project’s work list.',
      ack: 'This is the work list. You and your agents both read it.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'add', short: 'Add an item',
      copy: 'Type something that needs doing, then press “+ Add”. This is a practice list: no agent will see it.',
      ack: 'Your item is on the list.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'priority', short: 'Set its priority',
      copy: 'Press the priority badge on your item. Each press moves it: normal, high, low. Any change counts.',
      ack: 'High gets a red edge and low fades. “All Backlog Items” sorts by it; this project’s list does not.',
      nudge: true, needsSurface: true,
      fallback: { label: 'Change its priority' },
    },
    {
      id: 'accept', short: 'Accept a suggestion',
      copy: 'Press Accept on the suggestion. It is scripted for practice: no agent wrote it. “Agent proposed” '
        + 'means it is not work yet. Dismiss would close it without deleting it.',
      ack: 'It is an ordinary open item now, still marked with who suggested it.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'close', short: 'Mark one done',
      copy: 'When work is finished, tick the box at the left of the item.',
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
  keepInView,
};
