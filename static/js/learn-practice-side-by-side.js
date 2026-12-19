// ── Learn practice: separate copies (browser only) ───────────────────────────
// The part of the practice store behind the "Agents working side by side"
// lesson: the practice project's saved Safety settings and the activity lines
// its agents leave. learn-practice.js owns the fetch routing and asks this
// module; nothing here reaches the server, touches git or runs a model.
//
// Dormant until the lesson arms it for a run, so every other lesson keeps the
// practice project exactly as it was. Scoped to the run id like the roster.

const LS_KEY = 'learn.practice.sideBySide';

// The keys the project Safety dialog saves (mc/project_safety_settings.py).
const SAFETY_KEYS = [
  'merge_requires_review', 'cold_review_required', 'verify_command', 'verify_timeout_seconds',
  'worktree_isolation', 'worktree_base_branch', 'worktree_shared_runtime',
];

let _runId = '';

function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && s.fields) return s;
  } catch (e) { /* unreadable reads as not armed */ }
  return { runId: _runId, armed: false, fields: { worktree_isolation: false }, activity: [] };
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice settings:', e); }
}

// The same sentences the server writes to a project's activity log
// (mc/agent_worktree.py, mc/blueprints/agent_routes.py), newest first.
const ACTIVITY = [
  { ts_relative: 'now', msg: 'Agent worktree merged back: 7c1a9e02 → master' },
  { ts_relative: '2 min ago', msg: 'Agent worktree needs manual merge (conflict): branch clayrune/agent/b3f40d11 — both changed pricing.txt' },
  { ts_relative: '6 min ago', msg: 'Agent isolated in worktree: 7c1a9e02' },
];

export const practiceSideBySide = {
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  // Starts answering, with separate copies off so there is something to turn on.
  arm() {
    const state = _load();
    if (!state.armed) _save({ ...state, armed: true });
  },
  // What the next agents would leave behind. Fixture, not the user's action.
  addActivity() {
    const state = _load();
    if (!state.activity.length) _save({ ...state, activity: ACTIVITY });
  },
  // The saved setting: store state, not DOM.
  isolated() { const s = _load(); return s.armed && s.fields.worktree_isolation === true; },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  projectFields() {
    const state = _load();
    return state.armed ? { ...state.fields, activity_log: state.activity } : {};
  },
  route(method, path, body, pid) {
    if (method !== 'POST' || path !== '/api/project/' + pid) return null;
    const state = _load();
    const keys = Object.keys(body);
    // Only the Safety dialog's own keys; anything else stays with the store.
    if (!state.armed || !keys.length || keys.some((k) => !SAFETY_KEYS.includes(k))) return null;
    _save({ ...state, fields: { ...state.fields, ...body } });
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  },
};
