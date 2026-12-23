// ── Learn lesson: the Floor, "make your own agent" block (floor v3) ──────────
// docs/TUTORIALS_SPEC.md "Floor lesson v3". The six steps after Hire Nora:
// open the form, choose a name and face, choose a vendor and model, save, hire. floor.js
// composes them into its lesson; this file owns their copy, targets and proof.
//
// The path is today's real one: Floor "+ Hire someone new" -> Claydo's character
// workshop -> "Save character" -> the save form. Every step before the hire
// walks that path from wherever the user is, so closing a window or reloading
// never strands the lesson: the hand points at the next control on the way back.
//
// Evidence: the form steps read the real form's own values; Save and the hire
// read the practice store (learn-practice.js). No step passes on a click.

import { inPane } from './in-pane.js';

const CLAYDO = '__claydo';
const EXAMPLE = 'A scout that looks around a project and reports what it finds.';
const NO_MODELS = 'That vendor lists no models here. Choose another one.';
const FORM_STEPS = ['new-agent', 'identity', 'vendor', 'model', 'save'];
let _usedClaydo = false;

export const isAgentStep = (id) => FORM_STEPS.includes(id) || id === 'hire-new';

const _claydo = () => (typeof openModals !== 'undefined' ? openModals.get(CLAYDO) : null);
const _panel = () => { const e = _claydo(); return e ? e.element.querySelector('.claydo-save-panel') : null; };
const _form = (p) => ({ provider: p.querySelector('#claydo-save-provider'), model: p.querySelector('#claydo-save-model'),
  save: p.querySelector('#claydo-save-go') });
const _hasModels = (sel) => Array.from(sel.options).some((o) => o.value);

// The agent this run saved, with both halves of its engine, or null.
export function savedAgent({ S, P }) {
  const list = P.agents(S.runId).filter((c) => c.run_id === S.runId && c.provider && c.model);
  return list.length ? list[list.length - 1] : null;
}

// The next control on the way to this step's own.
function _next(ctx) {
  const { step: st, dom, S } = ctx;
  const key = S.runId + ':' + st.id;
  const at = (el, win) => (el ? { ...inPane(el, key), around: win && win.querySelector('.modal-content') } : { error: 'missing' });
  if (!dom.modalFront(CLAYDO)) {
    return at(dom.q('#floor-body [data-fl-action="new-agent"]'), null);
  }
  const win = _claydo().element;
  const panel = _panel();
  if (panel) {
    if (st.id === 'identity') return at(panel.querySelector('#claydo-save-identity-gen'), win);
    const f = _form(panel);
    if (st.id === 'vendor' || !f.provider.value) return at(f.provider, win);
    if (st.id === 'model' || !f.model.value) return at(f.model, win);
    return at(f.save, win);
  }
  const ready = win.querySelectorAll('[data-claydo-act="save-character"]');
  if (ready.length) return at(ready[ready.length - 1], win);
  const history = win.querySelector('#claydo-history');
  if (!history || history.dataset.claydoMode !== 'character') {
    return at(win.querySelector('[data-claydo-act="character-mode"]') || win.querySelector('#claydo-home-btn'), win);
  }
  const input = win.querySelector('#claydo-input'), send = win.querySelector('#claydo-send');
  if (send.disabled) return at(history, win);                  // the practice draft is arriving
  // A fixture, not the action: each fresh workshop starts with an example
  // description the user can change. Sending it is still theirs.
  const greeting = history.firstElementChild;
  if (greeting && !greeting.dataset.lrnExample && !input.value && !history.querySelector('.claydo-msg.user')) {
    greeting.dataset.lrnExample = '1';
    input.value = EXAMPLE;
  }
  return at(input.value.trim() ? send : input, win);
}

export function resolveAgentStep(ctx, resolveHire) {
  if (ctx.step.id !== 'hire-new') return _next(ctx);
  const a = savedAgent(ctx);
  return a ? resolveHire(ctx, a.scope + ':' + a.name) : { error: 'missing' };
}

export function agentSurfaceFront({ step: st, dom }) {
  if (FORM_STEPS.includes(st.id)) return dom.modalFront(CLAYDO) || dom.modalFront('__floor');
  return dom.modalFront('__floor');
}

export async function openAgentSurface({ step: st }) {
  if (FORM_STEPS.includes(st.id) && _claydo()) { await window.openClaydo(); return; }
  if (typeof window.openFloor === 'function') await window.openFloor();
}

export async function prepareAgentStep(ctx) {
  const { step: st, dom } = ctx;
  // A workshop already open before this run first uses it holds the user's own
  // conversation (usually minimized). Close it so practice starts from the Floor;
  // it is stored, and cleanup brings it back. Whatever the workshop shows from
  // here on is practice; cleanup closes that.
  if (!_usedClaydo && _claydo()) closeModalById(CLAYDO);
  _usedClaydo = true;
  if (st.id === 'hire-new') {
    if (_claydo()) closeModalById(CLAYDO);
    if (typeof window.openFloor === 'function') await window.openFloor();
    if (typeof window.refreshFloor === 'function') await window.refreshFloor();
    const a = savedAgent(ctx);
    const card = a && document.querySelector(`#floor-body .fl-bench-card[data-fl-type="${a.scope}:${a.name}"]`);
    if (card) card.scrollIntoView({ block: 'nearest' });
    return;
  }
  // The first form step starts from the Floor (the hire before it may have left
  // a chat in front); later ones only need whichever window holds the path.
  if (!dom.modalFront(CLAYDO) && (st.id === 'new-agent' || !dom.modalFront('__floor'))) await openAgentSurface(ctx);
}

export function verifyAgentStep(ctx) {
  const { S, P, step: st } = ctx;
  const a = savedAgent(ctx);
  const ok = (evidence) => ({ ok: true, evidence });
  if (st.id === 'hire-new') {
    const hit = P.roster(S.runId).find((r) => !r.removed_at && r.run_id === S.runId
      && (r.hired_by === 'drag' || r.hired_by === 'menu')
      && P.agents(S.runId).some((c) => c.provider && c.model && r.character === c.scope + ':' + c.name));
    return hit ? ok({ type: hit.character, seq: hit.seq }) : null;
  }
  // A quick user can be past a form step before the lesson gets to it; the
  // saved agent proves all of them.
  if (a) return ok({ agent: a.name, provider: a.provider, model: a.model });
  const panel = _panel();
  if (!panel || st.id === 'save') return null;
  if (st.id === 'new-agent') return ok({ form: true });
  if (st.id === 'identity') {
    const name = panel.querySelector('#claydo-save-agent-name').value.trim();
    const input = panel.querySelector('#claydo-save-avatar');
    const face = input.value.trim();
    if (!name || !face || panel.querySelector('#claydo-save-identity-gen').disabled) return null;
    const chosen = panel.querySelector('.pe-fig.sel');
    (chosen?.dataset.face === face ? chosen : input).scrollIntoView({ block: 'nearest', inline: 'nearest' });
    return ok({ name, face });
  }
  const f = _form(panel);
  if (!f.provider.value || !_hasModels(f.model)) return null;
  if (st.id === 'vendor') return ok({ provider: f.provider.value });
  return f.model.value ? ok({ provider: f.provider.value, model: f.model.value }) : null;
}

export function watchAgentStep(ctx) {
  const { S, step: st, renderBubble } = ctx;
  if (st.id !== 'vendor') return;
  const panel = _panel(), f = panel && _form(panel);
  const none = !!(f && f.provider.value && !_hasModels(f.model));
  const next = none ? NO_MODELS : (S.notice === NO_MODELS ? '' : S.notice);
  if (next !== S.notice) { S.notice = next; renderBubble(true); }
}

export async function hireAgent(ctx) {
  const a = savedAgent(ctx);
  if (!a || typeof window.floorHireMenu !== 'function') return;
  await window.floorHireMenu(ctx.P.PID, a.scope, a.name, a.agent_name || a.name, true);
}

// Close the workshop this run used, then bring back the conversation the user
// had before practice. Practice never saved over it (claydo.js), so what is in
// storage is theirs.
export function cleanupAgentSteps() {
  if (!_usedClaydo) return;
  _usedClaydo = false;
  if (_claydo()) closeModalById(CLAYDO);
  if (localStorage.getItem('mc_claydo_session') && typeof window.restoreClaydoSession === 'function') {
    Promise.resolve(window.restoreClaydoSession())
      .catch((e) => console.warn('[learn] could not restore the Claydo conversation:', e));
  }
}

export const agentSteps = [
  {
    id: 'new-agent', short: 'Start a new agent',
    copy: 'Make an agent for a job your project needs. Choose Hire someone new, describe the job, press Send, then choose Save character.',
    ack: 'The form is ready. Give the agent an identity.',
    emphasis: true, needsSurface: true,
  },
  {
    id: 'identity', short: 'Give it a name and face',
    copy: 'Make your agent easy to spot. Set Goes by and Face yourself, or press Choose name & face. Practice uses a ready-made example. Outside practice, a model suggests both.',
    ack: 'This is how your agent will look on the Bench.',
    nudge: true, needsSurface: true, backLabel: 'Back to the agent form',
  },
  {
    id: 'vendor', short: 'Choose its vendor',
    copy: 'Each agent can run on a different vendor. Pick this agent’s vendor under Provider. Practice needs no vendor sign-in.',
    ack: 'Now pick one of that vendor’s models.',
    nudge: true, needsSurface: true, backLabel: 'Back to the agent form',
  },
  {
    id: 'model', short: 'Choose its model',
    copy: 'Pick the engine for this job under Model / version.',
    ack: 'The agent has its own engine.',
    nudge: true, needsSurface: true, backLabel: 'Back to the agent form',
  },
  {
    id: 'save', short: 'Save the agent',
    copy: 'Put your agent on the practice Bench. Press Save character.',
    ack: 'Saved. Your agent is on the Bench.',
    nudge: true, needsSurface: true, backLabel: 'Back to the agent form',
  },
  {
    id: 'hire-new', short: 'Hire your agent',
    copy: 'With more agents, your project can run more jobs at once. Drag your agent onto Learn practice, or press Hire to practice.',
    ack: '',
    nudge: true, hire: true, needsSurface: true,
  },
];
