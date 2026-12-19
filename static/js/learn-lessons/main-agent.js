// ── Learn lesson: Your project's main agent (main-agent-v1) ──────────────────
// docs/LEARN_CURRICULUM.md row 2. One job: a project has one main agent, and you
// choose who it is. One lesson, one file (contract: registry.js); its practice
// data is learn-practice-main-agent.js.
//
// Today's real path: project window menu -> Edit Profile -> Default agent type;
// Floor -> the type's pencil -> Goes by and Face; New conversation. Every step
// walks its path from wherever the user is, so closing a window or reloading
// never strands the lesson.
//
// Evidence: the practice project record, the saved practice agent, and the
// agent the new chat resolved to. No step passes on a click.

import { inPane } from './in-pane.js';

const EXAMPLE = 'What is in this project?';
const REPLY_MARK = 'no model ran';   // in the practice reply (learn-practice-main-agent.js)
const FIXED_TYPE = 'Guide is a fixed practice type. Pick helper or planner, so you can name it next.';
let _used = false;

const _main = (P) => P.mainAgent;
const _isType = (P, ref) => _main(P).TYPE_REFS.includes(ref);
const _named = (P, ref) => {
  const a = _main(P).agent(ref);
  return !!(a && String(a.agent_name || '').trim() && String(a.avatar || '').trim()) ? a : null;
};
const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _dialog = () => {
  const o = document.getElementById('profile-dialog-overlay');
  return o && o.classList.contains('visible') ? o : null;
};
const _editor = () => document.querySelector('.persona-editor');

function _closeOverlays() {
  if (_dialog() && typeof window.closeProfileDialog === 'function') window.closeProfileDialog();
  const e = _editor();
  if (e) e.remove();
}

// The first of `selectors` that is actually on screen inside `root`.
function _shown(root, dom, ...selectors) {
  for (const sel of selectors) {
    const el = dom.qa(sel, root).find((n) => dom.measurable(n));
    if (el) return el;
  }
  return null;
}

function _openProject(P) {
  if (typeof window.openProjectModal === 'function') window.openProjectModal(P.PID);
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, step: st, dom }) {
  if (st.id === 'choose') return !!_dialog() || dom.modalFront(P.PID);
  if (st.id === 'identity') return !!_editor() || dom.modalFront('__floor');
  return dom.modalFront(P.PID);
}

async function openSurface({ P, step: st }) {
  if (st.id === 'identity') {
    if (typeof window.openFloor === 'function') await window.openFloor();
    return;
  }
  _openProject(P);
}

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const key = S.runId + ':' + st.id;
  const at = (el, around) => (el ? { ...inPane(el, key), around } : { error: 'missing' });

  if (st.id === 'choose') {
    const overlay = _dialog();
    if (overlay) {
      const box = overlay.querySelector('.mc-dialog');
      const sel = box && box.querySelector('#pfd-character');
      if (sel && !_isType(P, sel.value)) return at(sel, box);
      return at(box && box.querySelector('[data-pfd-action="save"]'), box);
    }
    const win = _modal(P.PID);
    if (!win) return { error: 'missing' };
    const menu = win.element.querySelector('.modal-menu-dropdown');
    if (menu && menu.classList.contains('open')) return at(menu.querySelector('[data-pm-action="profile"]'), menu);
    return at(_shown(win.element, dom, '.modal-menu-btn'), null);
  }

  const ref = _main(P).defaultCharacter();
  if (st.id === 'identity') {
    const panel = _editor();
    if (!panel) return at(dom.q(`#floor-body .fl-bench-card[data-fl-type="${ref}"] .fl-edit`), null);
    const box = panel.querySelector('.persona-editor-inner');
    if (panel.querySelector('#pe-name').value !== ref.split(':')[1]) return at(panel.querySelector('#pe-cancel'), box);
    const name = panel.querySelector('#pe-agent-name');
    if (!name.value.trim()) return at(name, box);
    if (!panel.querySelector('#pe-avatar').value.trim()) {
      return at(panel.querySelector('.pe-fig') || panel.querySelector('.pe-face-pick'), box);
    }
    return at(panel.querySelector('#pe-save'), box);
  }

  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  const input = _shown(win.element, dom, `#agent-task-${P.PID}`);
  if (input) {
    // A fixture, not the action: a fresh composer starts with an example the
    // user can change. Sending it is still theirs.
    if (!input.dataset.lrnExample && !input.value) {
      input.dataset.lrnExample = '1';
      input.value = EXAMPLE;
      // The phone composer swaps its mic for Send only when told there is text.
      if (typeof window.syncComposerAction === 'function') window.syncComposerAction(input.id);
    }
    if (!input.value.trim()) return at(input, null);
    return at(_shown(win.element, dom, '.btn-dispatch', '.composer-action .btn-send-arrow') || input, null);
  }
  return at(_shown(win.element, dom, '.agent-rail-new', '.conv-newbtn', '.agent-tab-new', '.modal-dashboard-btn'), null);
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  _used = true;
  _main(P).arm();
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  // The profile dialog lists whatever types are cached when it opens.
  if (typeof window.reloadCharacters === 'function') window.reloadCharacters(P.PID);
  for (let i = 0; i < 40; i++) {
    const list = (window.characterCacheFor && window.characterCacheFor(P.PID)) || [];
    if (list.some((c) => c.name === 'helper')) break;
    await new Promise((r) => setTimeout(r, 50));
  }
  _closeOverlays();
  await openSurface(ctx);
  if (st.id === 'identity') {
    if (typeof window.refreshFloor === 'function') await window.refreshFloor();
    const card = document.querySelector(`#floor-body .fl-bench-card[data-fl-type="${_main(P).defaultCharacter()}"]`);
    if (card) card.scrollIntoView({ block: 'nearest' });
  }
}

// An earlier choice that is no longer there sends the user back to redo it.
function prereqRewind({ P, step: st }) {
  if (st.id === 'choose') return -1;
  const ref = _main(P).defaultCharacter();
  if (!_isType(P, ref)) return 0;
  if (st.id === 'chat' && !_named(P, ref)) return 1;
  return -1;
}

// The chat this step is waiting for: one that opened as the main agent.
function _leadChat(P) {
  const ref = _main(P).defaultCharacter();
  return _main(P).sessions().find((s) => s.ref === ref) || null;
}
const _cached = (sid) => (typeof agentStatusCache !== 'undefined' ? agentStatusCache[sid] : null);

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  const ref = _main(P).defaultCharacter();
  if (!_isType(P, ref)) return null;
  if (st.id === 'choose') return { ok: true, evidence: { default_character: ref, run: S.runId } };
  const agent = _named(P, ref);
  if (!agent) return null;
  if (st.id === 'identity') return { ok: true, evidence: { type: ref, name: agent.agent_name, face: agent.avatar } };
  const chat = _leadChat(P);
  if (!chat) return null;
  const out = document.getElementById('agent-output-' + chat.sid);
  const seen = _cached(chat.sid);
  if (!out || !dom.modalFront(P.PID) || !dom.measurable(out)) return null;
  if (!out.textContent.includes(REPLY_MARK)) return null;
  if (!seen || !seen.character || seen.character.name !== agent.name) return null;
  return { ok: true, evidence: { session: chat.sid, character: ref, name: seen.character.agent_name } };
}

// Practice has no live stream, so the open chat never hears its reply: read the
// chat's record and redraw it, the way a finished turn would.
function _deliverReply({ S, P }) {
  const sid = typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '';
  if (S.reading || !_main(P).sessions().some((s) => s.sid === sid)) return;
  const out = document.getElementById('agent-output-' + sid);
  if (!out || out.textContent.includes(REPLY_MARK)) return;
  S.reading = true;
  Promise.resolve(window.fetchAgentStatus(P.PID)).then(() => {
    window._repaintAgentOutput(sid);
    if (typeof window.refreshModalById === 'function') window.refreshModalById(P.PID);
  }).catch((e) => console.warn('[learn] could not read the practice chat:', e))
    .finally(() => { S.reading = false; });
}

function watchTick(ctx) {
  const { S, P, step: st, renderBubble } = ctx;
  let next = S.notice;
  if (st.id === 'choose') {
    const sel = _dialog() && document.getElementById('pfd-character');
    const ref = sel ? sel.value : _main(P).defaultCharacter();
    next = ref && !_isType(P, ref) ? FIXED_TYPE : (S.notice === FIXED_TYPE ? '' : S.notice);
  } else if (st.id === 'chat') {
    const other = _main(P).sessions().find((s) => s.ref !== _main(P).defaultCharacter());
    if (other && !_leadChat(P)) next = 'That chat opened as a different agent. Start another and leave Persona on Project default.';
    _deliverReply(ctx);
  }
  if (next !== S.notice) { S.notice = next; renderBubble(true); }
}

// Runs on every leave, whichever lesson was active: clear only what this one
// put into the page for the practice project.
function cleanup() {
  if (!_used) return;
  _used = false;
  _closeOverlays();
  const pid = window.LearnPractice.PID;
  if (typeof agentHistory !== 'undefined') {
    for (let i = agentHistory.length - 1; i >= 0; i--) {
      if (agentHistory[i].projectId !== pid) continue;
      if (typeof agentStatusCache !== 'undefined') delete agentStatusCache[agentHistory[i].sessionId];
      delete agentOutputBuffers[agentHistory[i].sessionId];
      delete agentServerLines[agentHistory[i].sessionId];
      agentHistory.splice(i, 1);
    }
  }
  if (typeof activeAgentTab !== 'undefined') delete activeAgentTab[pid];
  if (typeof agentConvNew !== 'undefined') delete agentConvNew[pid];
  if (typeof conversationsCache !== 'undefined') delete conversationsCache[pid];
  if (typeof agentLogCache !== 'undefined') delete agentLogCache[pid];
}

export const mainAgentLesson = {
  id: 'main-agent-v1', version: 1,
  title: 'Your main agent',
  subtitle: 'Choose who a project’s agent is, name it, and chat with it.',
  meta: '3 actions · Practice only',
  chip: 'Start main agent practice',
  offer: 'Choose your project’s main agent, all in practice. Want to try?',
  done: 'This project now has a main agent with a name and a face, and your chat opened as it. Your real projects are untouched.',
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'main-agent',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'That choice is no longer saved, so let’s redo it.',
  steps: [
    {
      id: 'choose', short: 'Choose the main agent',
      copy: 'A project has one main agent. Open this project’s menu (the three dots), choose Edit Profile, pick helper or planner under Default agent type, then Save.',
      ack: 'That is this project’s main agent. Now make it yours.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'identity', short: 'Name it and give it a face',
      copy: 'On the Floor, open your agent’s pencil. Type a name under Goes by, pick a face, then Save changes.',
      ack: 'Named. Now talk to it.',
      nudge: true, needsSurface: true, backLabel: 'Back to the Floor',
    },
    {
      id: 'chat', short: 'Start a chat',
      copy: 'Press New conversation, then send the message. Your main agent keeps one continuing chat, so your next new message lands back in it.',
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, cleanup,
};
