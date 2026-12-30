// ── Learn lesson: Agents working side by side (side-by-side-v1) ──────────────
// docs/LEARN_CURRICULUM.md row 4. One job: know when agents can share a folder
// and when each needs its own copy. One lesson, one file (contract:
// registry.js); its practice chats come from learn-practice-main-agent.js and
// its saved setting and activity lines from learn-practice-side-by-side.js.
//
// Today's real path: project menu -> Safety -> "Isolate agents in their own
// worktree" -> Save; the outcome of each copy is a line in the project's
// Activity tab. What the copy claims is what the server does:
//   - only an agent that starts while another is open gets a copy
//     (mc/blueprints/agent_routes.py _maybe_isolate_worktree)
//   - it needs git, else the folder is shared (mc/agent_worktree.py create)
//   - the box only counts while the install-wide worktree_isolation_enabled is
//     on; it is off by default (server.py) and set in Settings > System >
//     Runtime and availability (settings-worktree-isolation.js)
//   - only committed work merges back; a conflict or uncommitted changes keep
//     the copy, and a busy or other-branch project folder is skipped without a
//     line in Activity (mc/agent_worktree.py _merge_back_locked)
//
// Evidence: the chat on screen, the practice project's saved setting, and the
// merged-back line on screen.

import { inPane } from './in-pane.js';
import { firstShown, rowTarget, chatOutput, deliverReply, clearPracticeChats } from './practice-chats.js';
import { openPracticeTimeline, threaded, timelineShows } from './conversation-view.js';

const FIRST = 'project:helper', SECOND = 'project:planner';
const TYPES = [
  { scope: 'project', name: 'helper', agent_name: 'Robin', avatar: '🐦',
    description: 'Answers questions about this project. A practice type.',
    body: 'You answer questions about this project. This is a practice type.' },
  { scope: 'project', name: 'planner', agent_name: 'Sage', avatar: '🦉',
    description: 'Turns a goal into steps. A practice type.',
    body: 'You turn a goal into steps. This is a practice type.' },
];
const FIRST_ASK = 'Add a discount line to pricing.txt';
const SECOND_ASK = 'Rename the plan in pricing.txt';
const FIRST_REPLY = 'Done. I added the discount line to pricing.txt. '
  + '(Practice: no model ran and nothing was changed.)';
const SECOND_REPLY = 'Done. My script renamed the plan and rewrote pricing.txt from the copy I had read before '
  + 'Robin’s edit, so Robin’s discount line is not in it any more. Nothing warned either of us. '
  + '(Practice: no model ran and nothing was changed.)';
const MERGED = 'merged back';

let _used = false;
let _switchOff = false;   // the install-wide worktree switch, read from /api/config

const _phone = () => window.matchMedia('(max-width: 960px)').matches;
const _chat = (P, ref) => P.mainAgent.sessions().find((s) => s.seeded && s.ref === ref) || null;
const _activeSid = (P) => (typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '');
const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);

function _openProject(P) {
  if (typeof window.openProjectModal === 'function') window.openProjectModal(P.PID);
}
function _closeSafety() {
  if (window.ProjectSafetySettings) window.ProjectSafetySettings.close();
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, dom }) { return dom.modalFront(P.PID); }
async function openSurface({ P }) { _openProject(P); }

// The open Safety dialog, or null. It is appended to the page, not the window.
function _safety(dom) {
  const box = dom.q('#project-safety-box');
  return box && box.closest('.mc-dialog-overlay.visible') ? box : null;
}

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  const at = (el, around) => (el ? { ...inPane(el, S.runId + ':' + st.id), around } : { error: 'missing' });

  if (st.id === 'shared') return rowTarget(ctx, win, _chat(P, SECOND));

  if (st.id === 'copies') {
    const box = _safety(dom);
    if (box) {
      const tick = dom.q('#pss-worktree_isolation', box);
      return at(tick && !tick.checked ? tick : dom.q('#pss-save', box), box);
    }
  }
  const action = st.id === 'copies' ? '[data-pm-action="safety"]' : '[data-tab-name="activity"]';
  const menu = win.element.querySelector('.modal-menu-dropdown.open');
  if (menu) return at(dom.q(action, menu), menu);
  return at(firstShown(win.element, dom, '.modal-menu-btn'), null);
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st, dom } = ctx;
  _used = true;
  P.mainAgent.arm(TYPES);
  P.sideBySide.arm();
  P.mainAgent.seedChat(FIRST, FIRST_ASK, FIRST_REPLY);
  P.mainAgent.seedChat(SECOND, SECOND_ASK, SECOND_REPLY);
  if (st.id === 'return') P.sideBySide.addActivity();
  // A read about the whole install, so it is the real answer even in practice.
  try {
    const r = await fetch(API_BASE + '/api/config');
    _switchOff = r.ok && !(await r.json()).worktree_isolation_enabled;
  } catch (e) { console.warn('[learn] could not read the worktree switch:', e); }
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  _closeSafety();
  _openProject(P);
  if (typeof window.fetchAgentStatus === 'function') await window.fetchAgentStatus(P.PID);
  // Every step starts on the Agent tab. Only the first moves to another chat:
  // after it, Sage's chat stays up to be read. A phone has no on-screen way back
  // out of a chat, so it goes to the list for the first step, and afterwards
  // only if the chat hides the project's menu.
  if (typeof window.switchModalTab === 'function') window.switchModalTab(P.PID, 'agent');
  if (threaded() && st.id === 'shared') {
    openPracticeTimeline(P, FIRST, 'Robin');
    return;
  }
  if (_phone()) {
    const win = _modal(P.PID);
    const stuck = st.id === 'shared' || !(win && firstShown(win.element, dom, '.modal-menu-btn'));
    if (stuck && _activeSid(P) && typeof window.mcBackFromConv === 'function') window.mcBackFromConv(P.PID);
  } else if (st.id === 'shared' && typeof window.switchAgentTab === 'function') {
    window.switchAgentTab(P.PID, _chat(P, FIRST).sid);
  }
}

function prereqRewind({ P, step: st }) {
  return st.id === 'return' && !P.sideBySide.isolated() ? 1 : -1;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  if (st.id === 'shared') {
    const chat = _chat(P, SECOND);
    if (threaded() && chat && timelineShows(_modal(P.PID), chat.sid)) {
      return { ok: true, evidence: { session: chat.sid, run: S.runId } };
    }
    if (!chat || _activeSid(P) !== chat.sid) return null;
    const out = chatOutput(P, dom, chat.sid);
    return out && out.textContent.includes(SECOND_ASK) ? { ok: true, evidence: { session: chat.sid, run: S.runId } } : null;
  }
  if (st.id === 'copies') {
    return P.sideBySide.isolated() ? { ok: true, evidence: { setting: 'worktree_isolation', run: S.runId } } : null;
  }
  const win = _modal(P.PID);
  if (!win || !dom.modalFront(P.PID)) return null;
  const line = dom.qa('.log-entry .log-msg', win.element)
    .find((n) => n.textContent.includes(MERGED) && dom.measurable(n));
  return line ? { ok: true, evidence: { line: line.textContent, run: S.runId } } : null;
}

function watchTick(ctx) { deliverReply(ctx); }

// The bubble's button: the same call a row in the chat list makes (rows are not
// reachable by keyboard).
function fallback({ P }) {
  const chat = _chat(P, SECOND);
  if (threaded() && chat) return openPracticeTimeline(P, SECOND, 'Sage', { session: chat.sid });
  if (chat && typeof window.openConversation === 'function') window.openConversation(P.PID, chat.csid, chat.sid, false);
}

function cleanup() {
  if (!_used) return;
  _used = false;
  _closeSafety();
  clearPracticeChats(window.LearnPractice.PID);
}

const SWITCH_NOTE = ' The main switch is off here, so real projects still share. Turn on '
  + '“Separate copy for each extra agent” in Settings, System. Practice acts as if it were on.';

export const sideBySideLesson = {
  id: 'side-by-side-v1', version: 1,
  conversationView: true,
  title: 'Agents working side by side',
  subtitle: 'When agents can share a folder, and when each needs its own copy.',
  meta: '3 actions · Practice only',
  chip: 'Start side by side practice',
  offer: 'See what two agents in one folder can do to each other, all in practice. Want to try?',
  done: 'Sharing is fine when only one agent edits at a time. When two might edit at once, give each its own copy. '
    + 'That needs a git project. Only committed work comes back, and only while your folder has no uncommitted '
    + 'edits and is on the merge-back branch. Your real projects are untouched.',
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'side-by-side',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'Separate copies are off again, so let’s turn them on first.',
  steps: [
    {
      id: 'shared', short: 'See what sharing can do',
      copy: 'Robin and Sage worked in the same folder. Robin added a discount line to pricing.txt. '
        + 'Open Sage’s chat to see what happened to it.',
      ack: 'In one folder, a later save can replace an earlier one.',
      nudge: true, needsSurface: true,
      fallback: { label: 'Open Sage’s chat' },
    },
    {
      id: 'copies', short: 'Give each its own copy',
      get copy() {
        // Restates what step 1 showed: a phone leaves Sage's chat for the list.
        return 'Sage’s save dropped Robin’s line. To give each agent its own copy, press ⋮, then Safety. '
          + 'Tick “Isolate agents in their own worktree” and press Save. A new project has it ticked already; '
          + 'this one does not.'
          + (_switchOff ? SWITCH_NOTE : '');
      },
      // With the install-wide switch off, the saved tick alone isolates nothing.
      get ack() {
        return (_switchOff ? 'Saved. With the main switch on, an' : 'Saved. An')
          + ' agent that starts while another is open gets its own copy, on its own branch.';
      },
      nudge: true, needsSurface: true,
    },
    {
      id: 'return', short: 'See where work comes back',
      copy: 'Practice added what the next agents would leave. Press ⋮, then Activity. A “merged back” line is '
        + 'committed work, now in the project folder. A “needs manual merge” line kept its copy for you.',
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
};
