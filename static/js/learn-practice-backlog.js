// ── Learn practice: the backlog (browser only) ───────────────────────────────
// The part of the practice store behind "The backlog" lesson: the practice
// project's work list, held in this tab. learn-practice.js owns the fetch
// routing and asks this module. Nothing here reaches the server, so no item is
// added to a real project and no agent reads it. The one "agent proposed" item
// is scripted: no agent wrote it.
//
// Shapes and rules copied from the real app:
//   list, add, PATCH, DELETE   mc/blueprints/project_routes.py
//   accept, dismiss            mc/blueprints/backlog_proposal_routes.py
//   a proposal's status        mc/backlog_proposals.py (PROPOSED, SOURCE)
//   the tile's counts          project_routes.py get_projects
// List rows carry no `detail_pending`, so the app never asks for one item's
// notes or attachments; those writes are refused like any other in practice.
//
// Dormant until the lesson arms it for a run, and scoped to the run id.

const LS_KEY = 'learn.practice.backlog';
const PROPOSAL_ID = 'learn-proposal';
const PROPOSAL_TEXT = 'Practice suggestion: write a short Getting started note';
const PROPOSER = 'Practice agent';
const CLOSED = ['done', 'wontdo'];

let _runId = '';

const _empty = () => ({ runId: _runId, armed: false, seq: 0, items: [] });
function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.items)) return s;
  } catch (e) { /* unreadable reads as not armed */ }
  return _empty();
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice backlog:', e); }
}

const _now = () => new Date().toISOString();
function _record(state, fields) {
  state.seq += 1;
  return {
    priority: 'normal', status: 'open', source: 'dashboard', created_at: _now(), done_at: null,
    updated_at: _now(), links: [], attachments: [], notes: [], num: state.seq, key: 'LP-' + state.seq,
    ...fields,
  };
}

const _json = (obj, status) => new Response(JSON.stringify(obj),
  { status: status || 200, headers: { 'Content-Type': 'application/json' } });

function _setStatus(item, status) {
  item.status = status;
  item.done_at = CLOSED.includes(status) ? (item.done_at || _now()) : null;
}

function _add(state, body) {
  const text = String(body.text || '').trim();
  if (!text) return _json({ error: 'text required' }, 400);
  const item = _record(state, { id: `lp-${_runId}-${state.seq + 1}`, text, priority: body.priority || 'normal' });
  // Kept so "the priority was changed" is read from the store, not from a click.
  item.added_priority = item.priority;
  state.items.unshift(item);
  _save(state);
  return _json({ ok: true, item });
}

function _patch(state, item, body) {
  if (item.status === 'proposed' && ['open', 'in_progress', 'blocked'].includes(body.status)) {
    return _json({ error: 'proposed item: use dashboard Accept', status: 'proposed' }, 409);
  }
  if (typeof body.text === 'string') item.text = body.text.trim();
  if (body.priority) {
    if (body.priority !== (item.priority || 'normal')) item.repriced = true;
    item.priority = body.priority;
  }
  if (body.status) _setStatus(item, body.status);
  item.updated_at = _now();
  _save(state);
  return _json({ ok: true, item });
}

function _decide(state, item, verb) {
  if (item.status !== 'proposed') return _json({ error: `item is not a proposal (status ${item.status})` }, 409);
  if (verb === 'accept') { _setStatus(item, 'open'); item.accepted_at = _now(); item.accepted_by = 'dashboard'; }
  else { _setStatus(item, 'done'); item.done_reason = 'dismissed'; }
  item.updated_at = _now();
  _save(state);
  return _json({ ok: true, item });
}

const _copy = (x) => (x ? JSON.parse(JSON.stringify(x)) : null);

export const practiceBacklog = {
  PROPOSAL_ID,
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  arm() {
    const state = _load();
    if (!state.armed) _save({ ...state, armed: true });
  },
  // Puts the scripted proposal on the list, or puts it back as proposed. An
  // accepted one is left alone.
  propose() {
    const state = _load();
    const old = state.items.find((i) => i.id === PROPOSAL_ID);
    if (old && (old.status === 'proposed' || old.accepted_at)) return;
    const item = _record(state, {
      id: PROPOSAL_ID, text: PROPOSAL_TEXT, status: 'proposed', source: 'agent',
      proposed_by: { kind: 'agent', session_id: '', agent_name: PROPOSER, attended: false },
    });
    state.items = [item, ...state.items.filter((i) => i.id !== PROPOSAL_ID)];
    _save(state);
  },
  // Store state, not DOM. Newest first, as the server keeps them.
  items(runId) {
    const s = _load();
    return !runId || s.runId === runId ? _copy(s.items) : [];
  },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  projectFields() {
    const state = _load();
    if (!state.armed) return {};
    const open = state.items.filter((i) => !CLOSED.includes(i.status) && i.status !== 'proposed');
    return {
      backlog_open_count: open.length,
      backlog_proposed_count: state.items.filter((i) => i.status === 'proposed').length,
      backlog_done_count: state.items.filter((i) => CLOSED.includes(i.status)).length,
      backlog_total_count: state.items.length,
      backlog_next_text: open.length ? open[0].text.slice(0, 200) : '',
      backlog_seq: state.seq,
    };
  },
  route(method, path, body, pid) {
    const state = _load();
    if (!state.armed) return null;
    const m = path.match(/^\/api\/project\/([^/]+)\/backlog(?:\/([^/]+))?(?:\/(accept|dismiss))?$/);
    if (!m || decodeURIComponent(m[1]) !== pid) return null;
    const [, , id, verb] = m;
    const read = method === 'GET' || method === 'HEAD';
    if (!id) {
      if (read) return _json(state.items);
      return method === 'POST' ? _add(state, body) : null;
    }
    const item = state.items.find((i) => i.id === decodeURIComponent(id));
    if (!item) return _json({ error: 'item not found' }, 404);
    if (verb) return method === 'POST' ? _decide(state, item, verb) : null;
    if (read) return _json(item);
    if (method === 'PATCH') return _patch(state, item, body);
    if (method === 'DELETE') {
      state.items = state.items.filter((i) => i !== item);
      _save(state);
      return _json({ ok: true });
    }
    return null;
  },
};
