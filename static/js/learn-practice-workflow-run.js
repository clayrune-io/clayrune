// ── Learn practice: workflow runs and their schedule (browser only) ──────────
// The part of the practice store behind the "Run a workflow" lesson. It answers
// run, runs, decision and cancel with the real routes' shapes, so the real run
// panel draws them unchanged, and it holds the one schedule a saved workflow
// trigger creates. learn-practice.js owns the fetch routing and asks this
// module. Nothing reaches the server, no model runs, no mail is sent.
//
// Rules copied from mc/workflows.py, for the graph the user actually built:
//   start_run          disabled and already-live runs are refused
//   _advance_run       one step at a time, in topological order
//   _edge_state        a branch is taken only if its option or outcome was picked
//   _propagate_skips   a step no taken line leads to is skipped
//   render_template    {{steps.X.output}} is the only way text moves forward
//   resolve_decision   a wrong choice, step or run state is refused
//
// There are no timers. A running step carries the moment it is due and the next
// read moves it on, so a reload resumes the same run and nothing is left ticking
// after practice is left.
//
// Dormant until the lesson arms it for a run, and scoped to the run id.

import { nextRun, quietRead } from './learn-practice-timer.js';

const LS_KEY = 'learn.practice.workflowRun';
const STEP_MS = 2500;
const LIVE = ['running', 'waiting'];
const SLOT = /\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}/g;
const PRACTICE_NOTE = 'Practice text. No model ran.';

let _runId = '';

const _empty = () => ({ runId: _runId, armed: false, seq: 0, runs: [], schedules: [] });
function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.runs)) return s;
  } catch (e) { /* unreadable reads as not armed */ }
  return _empty();
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice runs:', e); }
}

const _json = (obj, status) => new Response(JSON.stringify(obj),
  { status: status || 200, headers: { 'Content-Type': 'application/json' } });
const _copy = (x) => JSON.parse(JSON.stringify(x));
const _now = () => new Date().toISOString();

// ── The graph ────────────────────────────────────────────────────────────────
// Steps in run order; ties keep the order they were added. Null for a loop.
function _order(def) {
  const left = def.nodes.map((n) => n.name), order = [];
  while (left.length) {
    const i = left.findIndex((n) => !(def.edges || []).some((e) => e.to === n && left.includes(e.from)));
    if (i < 0) return null;
    order.push(...left.splice(i, 1));
  }
  return order;
}

const _parents = (def, name) => (def.edges || []).filter((e) => e.to === name);

function _edgeState(steps, e) {
  const st = steps[e.from] || {};
  if (st.status === 'skipped') return 'dead';
  if (st.status !== 'completed') return 'unknown';
  return !e.when || st.chosen_when === e.when ? 'taken' : 'dead';
}

// The next step ready to start, after marking the ones no line leads to.
function _nextStep(run, order) {
  const def = run.definition;
  for (const name of order) {
    const st = run.steps[name];
    if (st.status !== 'pending') continue;
    const states = _parents(def, name).map((e) => _edgeState(run.steps, e));
    if (states.includes('unknown')) continue;
    if (!states.length || states.includes('taken')) return name;
    st.status = 'skipped';
  }
  return null;
}

function _render(run, name, template) {
  const parents = _parents(run.definition, name);
  const ctx = {
    steps: run.steps,
    prev: parents.length === 1 ? run.steps[parents[0].from] : { output: '', result: {} },
    trigger: { fired_at: run.trigger.fired_at },
    run: { id: run.id },
  };
  const missing = [];
  const out = String(template || '').replace(SLOT, (all, path) => {
    let cur = ctx;
    for (const part of path.split('.')) {
      if (cur && typeof cur === 'object' && part in cur) cur = cur[part];
      else { missing.push(all); return all; }
    }
    return String(cur);
  });
  if (missing.length) throw new Error('unresolved slot(s): ' + missing.join(', '));
  return out;
}

// The canned answer. It quotes what the step was actually handed, so a result
// pulled from an earlier step is visible in it.
function _answer(prompt) {
  const text = String(prompt || '').trim();
  const shown = text.length > 420 ? text.slice(0, 417) + '...' : text;
  return `${PRACTICE_NOTE}\n\nThis step was given:\n${shown}\n\nExample answer: two small things are worth a look.`;
}

function _fail(run, message) {
  run.status = 'failed';
  run.error = message;
}

// ── Moving a run on ──────────────────────────────────────────────────────────
function _advance(run) {
  if (!LIVE.includes(run.status)) return false;
  const before = JSON.stringify(run.steps) + run.status;
  const order = _order(run.definition);
  const node = (name) => run.definition.nodes.find((n) => n.name === name);

  // Finish whatever is due: an agent step, or a wait.
  for (const name of order) {
    const st = run.steps[name];
    if (!st.due_at || st.due_at > Date.now()) continue;
    if (st.status === 'running') {
      const outcomes = node(name).outcomes || [];
      Object.assign(st, { status: 'completed', output: _answer(st.prompt), due_at: 0,
        result: outcomes.length ? { outcome: outcomes[0] } : {}, chosen_when: outcomes[0] || null });
    } else if (st.status === 'waiting') {
      Object.assign(st, { status: 'completed', due_at: 0 });
      run.status = 'running';
    }
  }

  while (run.status === 'running' && !Object.values(run.steps).some((s) => s.status === 'running')) {
    const name = _nextStep(run, order);
    if (!name) { run.status = 'completed'; break; }
    const n = node(name), st = run.steps[name];
    if (n.type === 'agent') {
      try {
        const prompt = _render(run, name, n.prompt);
        const tail = (n.outcomes || []).length ? '\n\nOutcomes to choose from: ' + n.outcomes.join(', ') : '';
        Object.assign(st, { status: 'running', prompt: prompt + tail, project_id: n.project_id,
          dispatched_at: _now(), due_at: Date.now() + STEP_MS });
      } catch (e) {
        _fail(run, `step '${name}': ${e.message}`);
      }
    } else if (n.type === 'approval') {
      st.status = 'waiting';
      run.status = 'waiting';
    } else if (n.type === 'wait') {
      // A real wait lasts as long as it says; practice cuts it short.
      const due = Date.now() + STEP_MS;
      Object.assign(st, { status: 'waiting', due_at: due, resume_at: new Date(due).toISOString() });
      run.status = 'waiting';
    } else {
      Object.assign(st, { status: 'completed', output: 'Practice only: this action did not run.' });
    }
  }
  const changed = before !== JSON.stringify(run.steps) + run.status;
  if (changed) run.updated = _now();
  return changed;
}

function _refresh(state) {
  let changed = false;
  for (const run of state.runs) changed = _advance(run) || changed;
  if (changed) _save(state);
  return state;
}

// ── Writes ───────────────────────────────────────────────────────────────────
function _start(state, wf, trigger) {
  if (!wf) return _json({ error: 'workflow not found' }, 404);
  if (!wf.enabled) return _json({ error: 'workflow is disabled' }, 400);
  if (state.runs.some((r) => r.workflow_id === wf.id && LIVE.includes(r.status))) {
    return _json({ error: 'a run of this workflow is already live', busy: true }, 409);
  }
  const definition = _copy({ id: wf.id, name: wf.name, format: wf.format, trigger: wf.trigger,
    nodes: wf.nodes, edges: wf.edges });
  if (!_order(definition)) return _json({ error: 'workflow has a cycle' }, 400);
  state.seq += 1;
  const run = {
    id: `run-practice-${state.seq}`, workflow_id: wf.id, status: 'running',
    trigger: { type: trigger, fired_at: _now() }, billing_preference: 'auto', definition,
    steps: Object.fromEntries(definition.nodes.map((n) => [n.name,
      { status: 'pending', output: '', result: {}, error: null, chosen_when: null }])),
    error: null, created: _now(), updated: _now(),
  };
  _advance(run);
  state.runs.push(run);
  _save(state);
  return _json({ ok: true, run });
}

function _decide(state, run, body) {
  const choice = String(body.choice || '').trim(), step = String(body.step || '').trim();
  if (!choice) return _json({ error: 'choice required' }, 400);
  if (run.status !== 'waiting') return _json({ error: `run is not waiting (status=${run.status})` }, 400);
  const name = Object.keys(run.steps).find((n) => run.steps[n].status === 'waiting');
  if (step && step !== name) return _json({ error: `step '${step}' is no longer waiting for an answer` }, 400);
  const node = run.definition.nodes.find((n) => n.name === name);
  if (!node || node.type !== 'approval') return _json({ error: 'current step is not an approval gate' }, 400);
  if (!(node.options || []).includes(choice)) {
    return _json({ error: `choice must be one of ${(node.options || []).join(', ')}` }, 400);
  }
  Object.assign(run.steps[name], { status: 'completed', output: choice, result: { choice }, chosen_when: choice });
  run.status = 'running';
  run.updated = _now();
  _advance(run);
  _save(state);
  return _json({ ok: true, run });
}

function _cancel(state, run) {
  if (!LIVE.includes(run.status)) return _json({ error: `run is not live (status=${run.status})` }, 409);
  for (const st of Object.values(run.steps)) if (LIVE.includes(st.status)) Object.assign(st, { status: 'cancelled', due_at: 0 });
  Object.assign(run, { status: 'cancelled', error: 'cancelled by operator', cancelled_at: _now(), left_running: [] });
  _save(state);
  return _json({ ok: true, run });
}

// ── The schedule a workflow trigger creates ──────────────────────────────────
const FIELDS = ['workflow_id', 'schedule_type', 'time', 'days', 'interval_minutes', 'run_at', 'cron_expr', 'enabled'];

function _row(s, workflows) {
  const wf = workflows.find((w) => w.id === s.workflow_id);
  return { ..._copy(s), task: '', project_id: '', project_name: '', character_display: null,
    workflow_display: { id: s.workflow_id, name: wf ? wf.name : s.workflow_id,
      enabled: !!(wf && wf.enabled), missing: !wf } };
}

function _scheduleRoute(state, method, path, body, workflows) {
  const read = method === 'GET' || method === 'HEAD';
  if (path === '/api/schedules') {
    if (read) return _json(state.schedules.map((s) => _row(s, workflows)));
    if (method !== 'POST' || !body.workflow_id) return null;
    if (!workflows.some((w) => w.id === body.workflow_id)) return _json({ error: 'workflow not found' }, 400);
    state.seq += 1;
    const s = { id: `lw-${_runId}-${state.seq}`, billing: 'auto', last_run: null };
    for (const k of FIELDS) if (k in body) s[k] = body[k];
    s.next_run = nextRun(s);
    state.schedules.push(s);
    _save(state);
    return _json(_row(s, workflows), 201);
  }
  const one = path.match(/^\/api\/schedules\/([^/]+)$/);
  if (!one) return null;
  const s = state.schedules.find((x) => x.id === decodeURIComponent(one[1]));
  if (!s) return _json({ error: 'not found' }, 404);
  if (method === 'DELETE') {
    state.schedules = state.schedules.filter((x) => x !== s);
    _save(state);
    return _json({ ok: true });
  }
  if (method !== 'PUT') return null;
  for (const k of FIELDS) if (k in body) s[k] = body[k];
  s.next_run = nextRun(s);
  _save(state);
  return _json(_row(s, workflows));
}

export const practiceWorkflowRun = {
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  arm() {
    const state = _load();
    if (!state.armed) _save({ ...state, armed: true });
  },
  // Store state, not DOM.
  runs(runId) {
    const s = _refresh(_load());
    return !runId || s.runId === runId ? _copy(s.runs) : [];
  },
  schedules(runId) {
    const s = _load();
    return !runId || s.runId === runId ? _copy(s.schedules) : [];
  },
  // `workflows` reads the practice records Save committed.
  route(method, path, body, workflows) {
    const state = _load();
    if (!state.armed) return null;
    const read = method === 'GET' || method === 'HEAD';

    // Opening a step asks which engine would run it. A read in a POST's shape:
    // answered here, so practice does not report a refused write.
    if (method === 'POST' && path === '/api/engine/preview') {
      return _json({ provider: 'claude', model: '', effort: '' });
    }

    const list = path.match(/^\/api\/workflows\/([^/]+)\/(runs|run)$/);
    if (list) {
      const id = decodeURIComponent(list[1]);
      if (list[2] === 'runs') {
        return read ? _json(_refresh(state).runs.filter((r) => r.workflow_id === id).reverse()) : null;
      }
      return method === 'POST' ? _start(_refresh(state), workflows().find((w) => w.id === id), 'manual') : null;
    }
    const one = path.match(/^\/api\/workflow-runs\/([^/]+)(?:\/(decision|cancel))?$/);
    if (one) {
      _refresh(state);
      const run = state.runs.find((r) => r.id === decodeURIComponent(one[1]));
      if (!run) return _json({ error: 'run not found' }, 404);
      if (read && !one[2]) return _json(run);
      if (method !== 'POST') return null;
      return one[2] === 'decision' ? _decide(state, run, body) : one[2] === 'cancel' ? _cancel(state, run) : null;
    }
    const sched = _scheduleRoute(state, method, path, body, workflows());
    if (sched) return sched;
    if (/^\/api\/schedule\/[^/]+\/runs$/.test(path)) return _json({ kind: 'workflow', runs: [], total: 0 });
    // What else the Automation window reads, so no real item is drawn there.
    return quietRead(method, path);
  },
};
