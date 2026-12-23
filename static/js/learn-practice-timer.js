// ── Learn practice: schedules and lead check-ins (browser only) ──────────────
// The part of the practice store behind the "Work on a timer" lesson: the
// practice project's schedules and its check-in setting, held in this tab.
// learn-practice.js owns the fetch routing and asks this module. Nothing here
// reaches the server and nothing here ever fires: there is no scheduler, only
// the list the real Scheduler draws.
//
// Shapes and rules copied from the real app:
//   schedule rows, next_run    mc/blueprints/scheduler_routes.py
//                              (_build_schedule_from_spec, _compute_next_run)
//   check-in settings          mc/lead_checkin_settings.py (validate)
// The other reads the Scheduler window makes (suggestions, stewards, recent
// runs) are answered empty, so no real schedule or run is drawn in practice.
//
// Dormant until the lesson arms it for a run, and scoped to the run id.

import { RESEARCHER, RESEARCHER_REF as LEAD_REF, currentPracticeRef } from './learn-practice-researcher.js';

const LS_KEY = 'learn.practice.timer';
const CHECKIN_KEYS = ['checkin_enabled', 'checkin_interval_minutes', 'checkin_start_hour',
  'checkin_end_hour', 'checkin_channel', 'checkin_email_limit'];
const TYPES = ['once', 'daily', 'weekly', 'interval', 'cron'];
const FIELDS = ['project_id', 'task', 'description', 'continue_session', 'schedule_type', 'time', 'days',
  'interval_minutes', 'enabled', 'run_at', 'cron_expr', 'delete_after_run', 'billing', 'character',
  'run_condition'];
const NOT_STARTED = 'Practice only. Nothing was started.';

// The page's own fetch, taken before learn-practice.js wraps it.
const _realFetch = window.fetch.bind(window);

let _runId = '';

const _empty = () => ({ runId: _runId, armed: false, seq: 0, schedules: [], project: {} });
function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.schedules)) {
      if (s.project?.default_character) s.project.default_character = currentPracticeRef(s.project.default_character);
      for (const schedule of s.schedules) schedule.character = currentPracticeRef(schedule.character);
      return s;
    }
  } catch (e) { /* unreadable reads as not armed */ }
  return _empty();
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice schedules:', e); }
}

const _json = (obj, status) => new Response(JSON.stringify(obj),
  { status: status || 200, headers: { 'Content-Type': 'application/json' } });
const _copy = (x) => (x ? JSON.parse(JSON.stringify(x)) : null);

// ── When a schedule would next run ───────────────────────────────────────────
// Local time, as the server uses the clock of the computer it runs on.
function _cronField(field, lo, hi) {
  const out = new Set();
  for (const raw of field.split(',')) {
    const part = raw.trim();
    const [base, step] = part.split('/');
    let from = lo, to = hi;
    if (base !== '*') {
      const [a, b] = base.split('-').map(Number);
      from = a; to = b === undefined ? (step ? hi : a) : b;
    }
    const by = step ? Number(step) : 1;
    if (![from, to, by].every(Number.isInteger) || by < 1) throw new Error('bad field');
    for (let v = from; v <= to; v += by) if (v >= lo && v <= hi) out.add(v);
  }
  return out;
}

function _nextCron(expr, now) {
  const f = String(expr || '').trim().split(/\s+/);
  if (f.length !== 5) return null;
  let minutes, hours, days, months, weekdays;
  try {
    minutes = _cronField(f[0], 0, 59); hours = _cronField(f[1], 0, 23); days = _cronField(f[2], 1, 31);
    months = _cronField(f[3], 1, 12); weekdays = new Set([..._cronField(f[4], 0, 7)].map((d) => d % 7));
  } catch (e) { return null; }
  const at = new Date(now);
  at.setSeconds(0, 0);
  const end = now.getTime() + 366 * 86400000;
  for (at.setMinutes(at.getMinutes() + 1); at.getTime() <= end;) {
    const dayOk = f[2] === '*' ? f[4] === '*' || weekdays.has(at.getDay())
      : f[4] === '*' ? days.has(at.getDate()) : days.has(at.getDate()) || weekdays.has(at.getDay());
    if (!months.has(at.getMonth() + 1) || !dayOk) { at.setDate(at.getDate() + 1); at.setHours(0, 0, 0, 0); }
    else if (!hours.has(at.getHours())) at.setHours(at.getHours() + 1, 0, 0, 0);
    else if (!minutes.has(at.getMinutes())) at.setMinutes(at.getMinutes() + 1);
    else return at;
  }
  return null;
}

export function nextRun(s) {
  const now = new Date();
  if (s.schedule_type === 'once') {
    const at = new Date(s.run_at || '');
    return at > now ? at.toISOString() : null;
  }
  if (s.schedule_type === 'interval') {
    const mins = Number(s.interval_minutes);
    // A new interval schedule is due at once on a real install.
    return mins > 0 ? new Date(now.getTime() + 5000).toISOString() : null;
  }
  if (s.schedule_type === 'cron') {
    const at = _nextCron(s.cron_expr, now);
    return at ? at.toISOString() : null;
  }
  const [h, m] = String(s.time || '09:00').split(':').map(Number);
  let days = (s.days || []).map(Number).filter((d) => d >= 1 && d <= 7);
  if (s.schedule_type === 'weekly' && !days.length) days = [1];
  for (let i = 0; i < 8; i++) {
    const at = new Date(now);
    at.setDate(at.getDate() + i);
    at.setHours(h || 0, m || 0, 0, 0);
    if (at > now && (!days.length || days.includes(at.getDay() || 7))) return at.toISOString();
  }
  return null;
}

// What the real list route adds to each row. An interval whose moment has passed
// shows the following one: a real install would have run it and moved on.
function _row(s) {
  const out = { ..._copy(s), project_name: 'Learn practice', workflow_display: null,
    character_display: { name: RESEARCHER.agent_name, avatar: RESEARCHER.avatar, inherited: !s.character } };
  if (s.schedule_type === 'interval' && out.next_run) {
    const step = Number(s.interval_minutes) * 60000, at = Date.parse(out.next_run), now = Date.now();
    if (step > 0 && at <= now) out.next_run = new Date(at + step * Math.ceil((now - at + 1) / step)).toISOString();
  }
  return out;
}

// ── Writes ───────────────────────────────────────────────────────────────────
function _create(state, body, pid) {
  if ('steward_role' in body) return _json({ error: 'Practice only: leave “Run as a steward role” off.' }, 400);
  const task = String(body.task || '').trim();
  if (!task || body.project_id !== pid) return _json({ error: 'project_id and task required' }, 400);
  if (!TYPES.includes(body.schedule_type)) return _json({ error: 'unknown schedule_type' }, 400);
  state.seq += 1;
  const s = {
    id: `lp-${_runId}-${state.seq}`, enabled: true, description: '', continue_session: true, billing: 'auto',
    time: '09:00', days: [], interval_minutes: 60, run_at: '', cron_expr: '', delete_after_run: false,
    character: '', run_condition: null, last_run: null,
  };
  for (const k of FIELDS) if (k in body) s[k] = body[k];
  s.task = task;
  s.next_run = nextRun(s);
  state.schedules.push(s);
  _save(state);
  return _json(_row(s), 201);
}

function _update(state, s, body) {
  // Kept so "it was stopped" is read from the store, not from a click.
  if (s.enabled && body.enabled === false) s.was_off = true;
  for (const k of FIELDS) if (k in body) s[k] = body[k];
  s.next_run = nextRun(s);
  _save(state);
  return _json(_row(s));
}

function _saveProject(state, body) {
  const next = { ...state.project };
  for (const k of [...CHECKIN_KEYS, 'description', 'default_character']) if (k in body) next[k] = body[k];
  const lead = 'default_character' in next ? next.default_character : LEAD_REF;
  if (next.checkin_enabled) {
    if (!lead) return _json({ error: 'Choose a default agent type to enable lead check-ins.' }, 400);
    if ((next.checkin_start_hour ?? 8) >= (next.checkin_end_hour ?? 20)) {
      return _json({ error: 'Waking hours must end after they start' }, 400);
    }
  }
  state.project = next;
  _save(state);
  return _json({ ok: true });
}

// The install's own settings, with the pause shown as off: the practice list
// must not read "paused" because the user's real schedules are.
async function _config(url) {
  try {
    const cfg = await (await _realFetch(url)).json();
    return _json({ ...cfg, scheduler_paused: false });
  } catch (e) {
    console.warn('[learn] could not read the config for practice:', e);
    return _json({ error: 'config unavailable' }, 503);
  }
}

// Reads the Scheduler window and the dashboard banner make that are not about
// the practice project, and would otherwise draw the user's real items.
const EMPTY_READS = {
  '/api/automation/suggestions': [],
  '/api/steward/loop-health': { enabled: [] },
  '/api/steward-role/assignments': { assignments: [], blockers: [] },
  '/api/recent-runs': { runs: [] },
};

// The same answers for another lesson's Scheduler reads, or null.
export function quietRead(method, path) {
  if (method !== 'GET' && method !== 'HEAD') return null;
  if (path === '/api/config') return _config(path);
  return path in EMPTY_READS ? _json(EMPTY_READS[path]) : null;
}

export const practiceTimer = {
  LEAD_REF,
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  arm() {
    const state = _load();
    if (!state.armed) _save({ ...state, armed: true });
  },
  // Store state, not DOM.
  schedules(runId) {
    const s = _load();
    return !runId || s.runId === runId ? _copy(s.schedules) : [];
  },
  checkin() {
    const p = _load().project;
    return Object.fromEntries(CHECKIN_KEYS.filter((k) => k in p).map((k) => [k, p[k]]));
  },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  projectFields() {
    const state = _load();
    if (!state.armed) return {};
    return { default_character: LEAD_REF, checkin_enabled: false, ...state.project };
  },
  route(method, path, body, pid) {
    const state = _load();
    if (!state.armed) return null;
    const read = method === 'GET' || method === 'HEAD';

    const quiet = quietRead(method, path);
    if (quiet) return quiet;
    if (read && path === '/api/steward-role/options') return _json({ error: 'Not available in practice.' }, 404);

    if (path === '/api/schedules') {
      if (read) return _json(state.schedules.map(_row));
      return method === 'POST' ? _create(state, body, pid) : null;
    }
    const one = path.match(/^\/api\/schedules\/([^/]+)$/);
    if (one) {
      const s = state.schedules.find((x) => x.id === decodeURIComponent(one[1]));
      if (!s) return _json({ error: 'not found' }, 404);
      if (method === 'PUT') return _update(state, s, body);
      if (method !== 'DELETE') return null;
      state.schedules = state.schedules.filter((x) => x !== s);
      _save(state);
      return _json({ ok: true });
    }
    const run = path.match(/^\/api\/schedule\/[^/]+\/(run-now|runs)$/);
    if (run) {
      return run[1] === 'runs' ? _json({ runs: [], total: 0 }) : _json({ ok: false, error: NOT_STARTED }, 403);
    }

    const base = '/api/project/' + pid;
    if (read && path === base + '/steward') return _json({ enabled: false });
    if (read && path === base + '/lead-checkin') {
      // The dialog asks about the agent picked in it.
      return _json('default_character' in state.project && !state.project.default_character
        ? { checkin_reason: 'Choose a default agent type to enable lead check-ins.', mail_supported: true }
        : { checkin_reason: '', email_reason: '', mail_supported: true });
    }
    if (method !== 'POST') return null;
    if (path === base + '/lead-checkin/viewed') return _json({ ok: true });
    return path === base ? _saveProject(state, body) : null;
  },
};
