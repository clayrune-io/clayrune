// ── Learn lesson: the Floor (floor-v1, lesson version 3) ─────────────────────
// One lesson, one file: its copy, the elements each step points at, the
// evidence each step is verified against, and how its window is opened. The
// engine (static/js/learn.js) owns progress, cues and navigation and calls the
// hooks below; the contract is documented in learn-lessons/registry.js.
// The six "make your own agent" steps live in floor-new-agent.js and are
// composed in here; this file routes each hook to whichever block owns the step.

import {
  agentSteps, isAgentStep, resolveAgentStep, agentSurfaceFront, openAgentSurface,
  prepareAgentStep, verifyAgentStep, watchAgentStep, hireAgent, cleanupAgentSteps,
} from './floor-new-agent.js';
import { RESEARCHER, RESEARCHER_REF } from '../learn-practice-researcher.js';
import { timelinePane, timelineShows } from './conversation-view.js';

export const FLOOR_ID = 'floor-v1';

// The part of `tile` that is actually on screen and not under another window:
// sample it on an 8px grid and keep the cells that hit-test to the tile. Returns
// the bounding box of those cells plus the hit cell nearest its centre (the
// drop point), or null when less than EXPOSED_MIN x EXPOSED_MIN is exposed.
const EXPOSED_MIN = 40, EXPOSED_STEP = 8;
function _exposedOf(tile) {
  if (!tile || !tile.isConnected) return null;
  const r = tile.getBoundingClientRect();
  const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top);
  const x1 = Math.min(window.innerWidth, r.right), y1 = Math.min(window.innerHeight, r.bottom);
  if (x1 - x0 < EXPOSED_MIN || y1 - y0 < EXPOSED_MIN) return null;
  const hits = [];
  let L = Infinity, T = Infinity, R = -Infinity, B = -Infinity;
  const h = EXPOSED_STEP / 2;
  for (let y = y0 + h; y < y1; y += EXPOSED_STEP) {
    for (let x = x0 + h; x < x1; x += EXPOSED_STEP) {
      const hit = document.elementFromPoint(x, y);
      if (!hit || !tile.contains(hit)) continue;
      hits.push([x, y]);
      L = Math.min(L, x - h); T = Math.min(T, y - h); R = Math.max(R, x + h); B = Math.max(B, y + h);
    }
  }
  // Area as well as extent, so a thin L-shaped strip cannot pass for a drop zone.
  if (R - L < EXPOSED_MIN || B - T < EXPOSED_MIN || hits.length * EXPOSED_STEP * EXPOSED_STEP < EXPOSED_MIN * EXPOSED_MIN) return null;
  const cx = (L + R) / 2, cy = (T + B) / 2;
  let best = hits[0], bd = Infinity;
  for (const p of hits) { const d = Math.hypot(p[0] - cx, p[1] - cy); if (d < bd) { bd = d; best = p; } }
  return { rect: { left: L, top: T, right: R, bottom: B, width: R - L, height: B - T }, x: best[0], y: best[1] };
}
// A stand-in element for the exposed part of a tile, so the arrow, the bubble
// placement and the hand can treat it like any other destination. Re-sampled at
// most every 250ms; the caller hands over a fresh one on every lesson tick.
function _exposedTarget(tile, first) {
  let snap = first, at = performance.now();
  const get = () => {
    const n = performance.now();
    if (n - at > 250) { snap = _exposedOf(tile); at = n; }
    return snap;
  };
  const none = { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
  return {
    virtual: true, tile,
    get isConnected() { return tile.isConnected && !!get(); },
    getBoundingClientRect() { const sn = get(); return sn ? sn.rect : none; },
    get point() { const sn = get(); return sn ? { x: sn.x, y: sn.y } : null; },
  };
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront(ctx) {
  return isAgentStep(ctx.step.id) ? agentSurfaceFront(ctx) : ctx.dom.modalFront('__floor');
}

async function openSurface(ctx) {
  if (isAgentStep(ctx.step.id)) return openAgentSurface(ctx);
  if (typeof window.openFloor === 'function') await window.openFloor();
}

function resolveStep(ctx) {
  const { P, step: st, dom } = ctx;
  if (isAgentStep(st.id)) return resolveAgentStep(ctx, _resolveHire);
  if (st.id === 'open-chat') {
    const fig = dom.only('#floor-body .fl-room .fl-fig');
    if (!fig) return { error: 'missing' };
    if (fig.dup) return { error: 'duplicate' };
    if (fig.dataset.flSession !== P.SID) return { error: 'missing' };
    return { el: fig, cue: fig.querySelector('.fl-cta') || fig };
  }
  if (st.id === 'open-type') {
    const main = dom.only(`#floor-body .fl-bench-card[data-fl-type="${RESEARCHER_REF}"] .fl-bench-main`);
    if (!main) return { error: 'missing' };
    if (main.dup) return { error: 'duplicate' };
    return { el: main.closest('.fl-bench-card') || main, cue: main };
  }
  return _resolveHire(ctx, RESEARCHER_REF);
}

// A Bench card to drag onto the practice project: Nora, or the agent just made.
function _resolveHire({ P, dom }, ref) {
  const card = dom.only(`#floor-body .fl-bench-card.fl-draggable[data-fl-type="${ref}"]`);
  if (!card) return { error: 'missing' };
  if (card.dup) return { error: 'duplicate' };
  const destSel = dom.isMobile()
    ? `#projects-col .mc-chat-row[data-id="${P.PID}"]`
    : `#projects-col .card[data-id="${P.PID}"]`;
  const tile = dom.q(destSel);
  // Desktop: the tile is usually half under the Floor window; the drag lands on the
  // part that is showing. Phone: the row is behind the full-screen Floor, so null.
  const ex = tile && dom.measurable(tile) ? _exposedOf(tile) : null;
  return { el: card, cue: card, dest: ex ? _exposedTarget(tile, ex) : null };
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st, dom } = ctx;
  if (isAgentStep(st.id)) {
    await prepareAgentStep(ctx);
    if (st.id === 'hire-new') _exposeDestination(P, dom);
    return;
  }
  if (st.id === 'open-chat') {
    // The chat must be opened by the user DURING this step, so a leftover open
    // practice chat from an earlier pass is closed first.
    if (typeof openModals !== 'undefined' && openModals.has(P.PID) && typeof closeModalById === 'function') closeModalById(P.PID);
    await openSurface(ctx);
  } else if (typeof window.floorClosePicker === 'function') {
    window.floorClosePicker();
  }
  if (st.id === 'hire') {
    if (!surfaceFront(ctx)) await openSurface(ctx);
    _exposeDestination(P, dom);
  }
}

// Spec, step 3 desktop: put the real Floor and the dashboard where the practice
// tile is visible BEFORE the user grabs anything (never while a pointer is
// held, and only the Floor window moves). When the viewport cannot show both,
// the window stays put and the "Hire to practice" control is the path.
function _exposeDestination(P, dom) {
  if (dom.isMobile() || document.body.classList.contains('hire-active')) return;
  const tile = dom.q(`#projects-col .card[data-id="${P.PID}"]`);
  const e = (typeof openModals !== 'undefined') ? openModals.get('__floor') : null;
  if (!tile || !e || e.minimized) return;
  const win = e.element, content = win.querySelector('.modal-content') || win;
  const t = tile.getBoundingClientRect(), w = content.getBoundingClientRect();
  if (t.right <= w.left || t.left >= w.right || t.bottom <= w.top || t.top >= w.bottom) return;  // already clear
  const left = Math.round(t.right + 16);
  if (left + w.width > window.innerWidth - 8) return;                                              // no room: fallback control
  win.style.left = left + 'px';
}

// Authoritative evidence for the active step, or null. The engine has already
// checked that practice is active and belongs to this run.
function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  if (isAgentStep(st.id)) return verifyAgentStep(ctx);
  const acted = (kind) => S.actions.some((a) => a.kind === kind && a.at >= S.stepStartedMs);
  if (st.id === 'open-chat') {
    if (!acted('open-figure')) return null;
    const out = document.getElementById('agent-output-' + P.SID);
    const win = typeof openModals !== 'undefined' ? openModals.get(P.PID) : null;
    if (timelineShows(win, P.SID)) return { ok: true, evidence: { project: P.PID, session: P.SID } };
    if (!out || !win || win.minimized || !dom.measurable(out)) return null;
    if (!(out.textContent || '').includes(P.TRANSCRIPT)) return null;
    return { ok: true, evidence: { project: P.PID, session: P.SID } };
  }
  if (st.id === 'open-type') {
    if (!acted('toggle-type')) return null;
    const card = dom.q(`#floor-body .fl-bench-card[data-fl-type="${RESEARCHER_REF}"]`);
    if (!card || !card.classList.contains('fl-bench-open')) return null;
    const row = card.querySelector('.fl-pick-row');
    if (!row || !dom.measurable(row)) return null;
    return { ok: true, evidence: { type: RESEARCHER_REF } };
  }
  if (st.id === 'hire') {
    // Any hire from this run counts: Nora can be hired only once, so one made
    // before this step was reached could never be repeated.
    const hit = P.roster(S.runId).find((r) => r.character === RESEARCHER_REF && !r.removed_at && r.run_id === S.runId
      && (r.hired_by === 'drag' || r.hired_by === 'menu'));
    return hit ? { ok: true, evidence: { type: RESEARCHER_REF, seq: hit.seq } } : null;
  }
  return null;
}

function keepInView({ P, step }) {
  if (step.id !== 'open-chat' && step.id !== 'open-type') return null;
  const win = openModals.get(P.PID);
  if (!timelineShows(win, P.SID) || win.minimized || !win.element.classList.contains('focused')) return null;
  const pane = timelinePane(win);
  const message = pane.node.querySelector('.timeline-message');
  return message ? { el: message, around: win.element } : null;
}

// A failed practice hire keeps the step and shows the real error with Retry.
function watchTick(ctx) {
  const { S, step: st, renderBubble } = ctx;
  if (isAgentStep(st.id)) watchAgentStep(ctx);
  if (!st.hire) return;
  const at = window._floorLastHireErrorAt || 0;
  if (at >= S.stepStartedMs && window._floorLastHireError && !S.hirePending) {
    if (!S.hireFailed || S.error !== window._floorLastHireError) {
      S.hireFailed = true; S.error = window._floorLastHireError;
      renderBubble(true);
    }
  }
}

// The explicit control for a hire step: the same real call the Bench's drag ends
// in, reached without a pointer. It performs the hire; it does not mark the step.
// (The engine owns the pending/failed flags around this call.)
async function hire(ctx) {
  const { P, step: st } = ctx;
  window._floorLastHireError = ''; window._floorLastHireErrorAt = 0;
  if (isAgentStep(st.id)) return hireAgent(ctx);
  if (typeof window.floorHireMenu === 'function') await window.floorHireMenu(P.PID, RESEARCHER.scope, RESEARCHER.name, RESEARCHER.agent_name);
}

// Runs on every leave, whichever lesson was active.
function cleanup() {
  window._floorLastHireError = ''; window._floorLastHireErrorAt = 0;
  cleanupAgentSteps();
}

// A lesson lives in one window (the Floor); the bubble offers `backLabel` when
// the user leaves it on a step marked `needsSurface`. A step's `fallback` is the
// explicit control for a gesture that needs a pointer (the Floor's hire has its
// own, `hire`): it makes the same real call the gesture ends in.
export const floorLesson = {
  id: FLOOR_ID, version: 3,
  migrateProgress(record) {
    if (record.version !== 2) return null;
    // Form fields don't survive reload. Guide unfinished forms through
    // identity, keeping credit for verified actions. A saved agent already
    // proves the form, so its run goes directly to Hire your agent.
    if (record.step < 7) return { version: 3, step: Math.min(record.step, 4) };
    return { version: 3, step: 8, verified: [...(record.verified || []), {
      id: record.runId + ':identity', run: record.runId, step: 'identity', at: Date.now(),
    }] };
  },
  title: 'The Floor',
  subtitle: 'Open a chat, hire an agent, make your own.',
  meta: '9 actions · Practice only',
  chip: 'Start Floor practice',
  offer: 'Meet the Floor and make your first agent, all in practice. Want to try?',
  offerOn: 'floor-opened',
  done: 'You opened a chat, hired Nora, then made and hired an agent with its own identity and engine. Your real projects are untouched.',
  backLabel: 'Back to Floor', returnLabel: 'Return to Floor', surfaceKey: 'floor',
  leftMsg: 'You left the Floor. Your progress is saved.',
  steps: [
    {
      id: 'open-chat', short: 'Open Pip’s chat',
      copy: 'Find Pip in Learn practice. Open this chat to see what this figure is doing.',
      ack: 'That’s Pip’s session. A figure opens a conversation.',
      nudge: true,
    },
    {
      id: 'open-type', short: 'Meet Nora',
      copy: 'Find Nora, a researcher, on the Bench. Open her card.',
      ack: 'Nora is on the Bench. Now bring her into the project.',
      emphasis: true, needsSurface: true,
    },
    {
      id: 'hire', short: 'Hire Nora',
      copy: 'Drag Nora onto Learn practice, or use Hire to practice. Hiring assigns her to the project. It does not start a task.',
      ack: 'Nora is assigned to Learn practice. Next, make your own.',
      nudge: true, hire: true, needsSurface: true,
    },
    ...agentSteps,
  ],
  surfaceFront, openSurface, resolveStep, prepare, verify, watchTick, hire, cleanup, keepInView,
};
