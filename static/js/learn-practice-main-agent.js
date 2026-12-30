// ── Learn practice: a project's main agent (browser only) ────────────────────
// The part of the practice store behind the "Your project's main agent" lesson:
// the practice project's default agent type, the two types on offer, and the
// chats started in it. learn-practice.js owns the fetch routing and asks this
// module first; nothing here reaches the server and nothing runs a model.
//
// Dormant until the lesson arms it for a run, so every other lesson keeps the
// practice project exactly as it was. Scoped to the run id like the roster.

import { practiceCharacters } from './learn-practice-characters.js';
import { RESEARCHER, RESEARCHER_REF, currentPracticeRef } from './learn-practice-researcher.js';
import { practiceMain } from './learn-practice-timeline.js';

const LS_MAIN = 'learn.practice.mainAgent';

// Both are editable practice types with no name and no face yet: giving them
// one is the lesson's identity step.
const TYPES = [
  { scope: 'project', name: 'helper', description: 'Answers questions about this project. A practice type.',
    body: 'You answer questions about this project. This is a practice type.' },
  { scope: 'project', name: 'planner', description: 'Turns a goal into steps. A practice type.',
    body: 'You turn a goal into steps. This is a practice type.' },
];
const TYPE_REFS = TYPES.map((t) => t.scope + ':' + t.name);

let _runId = '';
let _signInGate = null;   // the real check, restored on leave

// No model runs in practice, so the composer's "log in first" gate must not
// stop the practice chat. `providerAuthKnownBad` is provider-auth.js's.
function _openSignInGate() {
  if (_signInGate || typeof window.providerAuthKnownBad !== 'function') return;
  _signInGate = window.providerAuthKnownBad;
  window.providerAuthKnownBad = () => false;
}
function _restoreSignInGate() {
  if (!_signInGate) return;
  window.providerAuthKnownBad = _signInGate;
  _signInGate = null;
}

function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_MAIN) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.sessions)) {
      s.defaultCharacter = currentPracticeRef(s.defaultCharacter);
      for (const session of s.sessions) session.ref = currentPracticeRef(session.ref);
      return s;
    }
  } catch (e) { /* unreadable reads as not armed */ }
  return { runId: _runId, armed: false, defaultCharacter: '', description: null, sessions: [] };
}
function _save(state) {
  try { localStorage.setItem(LS_MAIN, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice project:', e); }
}

const _agent = (ref) => practiceCharacters.list(_runId).find((c) => c.scope + ':' + c.name === ref) || null;

// The same shape mc/blueprints/agent_routes.py::_resolve_character puts on a
// session record, read at answer time so a rename shows on an open chat.
function _meta(ref, source) {
  const c = ref === RESEARCHER_REF ? RESEARCHER : _agent(ref);
  const [scope, name] = ref.split(':');
  if (!c) return name ? { name, scope, display_name: name, source } : null;
  const meta = { name: c.name, scope: c.scope, display_name: c.name, source };
  if (c.agent_name) meta.agent_name = c.agent_name;
  if (c.avatar) meta.avatar = c.avatar;
  return meta;
}
const _who = (meta) => (meta && (meta.agent_name || meta.display_name)) || 'The agent';

function _sessionRecord(s) {
  const meta = s.ref ? _meta(s.ref, s.picked ? 'picked' : 'project') : null;
  const reply = `${_who(meta)} here. This is practice, so no model ran and nothing was changed.`;
  // A seeded chat may carry its own answer to its first message.
  const cfg = window._globalConfig || {};
  const user = cfg.user_name || cfg.user_display_name || 'User';
  const lines = [], times = [];
  s.messages.forEach((m, i) => {
    lines.push(`> ${user}: ${m}\n`, ((i === 0 && s.reply) || reply) + '\n');
    const at = Date.parse(s.sentAt?.[i] || s.startedAt) / 1000;
    times.push(at, at);
  });
  return {
    session_id: s.sid, status: 'completed', task: s.messages[0] || 'Practice chat',
    started_at: s.startedAt, claude_session_id: s.csid, provider_session_id: '', provider: 'claude',
    character: meta,
    identity: meta ? { key: s.ref, name: _who(meta), avatar: meta.avatar || '' } : null,
    process_alive: false, log_lines: lines, log_line_ts: times,
    log_epoch: 0, usage: {}, cost_usd: 0, num_turns: s.messages.length,
  };
}

function _json(obj, status) {
  return new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
}

// The New chat write. Mirrors mc/lead_conversation.py: a chat that starts as the
// project's default agent is the one continuing chat, so a later unpicked New
// chat lands back in it.
function _dispatch(body) {
  const state = _load();
  const task = String(body.task || '').trim();
  if (!task) return _json({ ok: false, error: 'Type a message first.' }, 400);
  const picked = String(body.character || '');
  const ref = picked || state.defaultCharacter;
  const mode = body.conversation || '';
  if (mode && (!['main', 'thread'].includes(mode) || body.source !== 'ui' || !picked
      || typeof (body.main_id ?? '') !== 'string')) {
    return _json({ error: 'A fresh interactive conversation and an agent identity are required.' }, 400);
  }
  const prior = mode === 'main' ? practiceMain(state.sessions, ref)
    : !mode && ref && ref === state.defaultCharacter
      ? state.sessions.find(s => s.ref === ref && s.conversation !== 'thread' && s.conversation !== 'run') : null;
  if (mode === 'main' && (body.main_id ?? '') !== (prior?.sid || '')) {
    return _json({ error: 'Main changed while you were writing.' }, 409);
  }
  if (prior) {
    if (mode === 'main') prior.conversation = mode;
    _appendMessage(prior, task);
    _save(state);
    return _json({ ok: true, session_id: prior.sid, reopened_lead: true });
  }
  const n = state.sessions.length + 1;
  const now = new Date().toISOString();
  const s = { sid: 'learn-main-' + n, csid: 'learn-main-' + n + '-transcript', ref, picked: !!picked,
    conversation: mode, messages: [task], startedAt: now, lastAt: now, run_id: _runId };
  state.sessions.push(s);
  _save(state);
  return _json({ ok: true, session_id: s.sid });
}

function _appendMessage(session, message) {
  session.sentAt ||= session.messages.map(() => session.startedAt);
  session.lastAt = new Date().toISOString();
  session.messages.push(message);
  session.sentAt.push(session.lastAt);
}

export const practiceMainAgent = {
  TYPE_REFS,
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_MAIN);
  },
  leave() { _restoreSignInGate(); },
  // Called by a lesson before each step: seed its types and start answering.
  arm(types = TYPES) {
    const state = _load();
    _openSignInGate();
    for (const t of types) practiceCharacters.seed(t);
    if (!state.armed) _save({ ...state, armed: true });
  },
  // A popped-out window reads an armed run; it seeds and writes nothing.
  openGateIfArmed() { if (_load().armed) _openSignInGate(); },
  // A chat that is already there when a lesson starts. Once per run and type.
  seedChat(ref, task, reply = '', conversation = '') {
    const state = _load();
    const previous = state.sessions.find(s => s.seeded && s.ref === ref);
    if (previous) {
      if (conversation && previous.conversation !== conversation) {
        previous.conversation = conversation;
        _save(state);
      }
      return;
    }
    const now = new Date().toISOString();
    const n = state.sessions.length + 1;
    state.sessions.push({ sid: 'learn-main-' + n, csid: 'learn-main-' + n + '-transcript', ref, picked: true,
      seeded: true, reply, conversation, messages: [task], startedAt: now, lastAt: now, run_id: _runId });
    _save(state);
  },
  defaultCharacter() { return _load().defaultCharacter; },
  hasSeededChat() { return _load().sessions.some((s) => s.seeded); },
  // The saved practice agent behind `ref`, or null.
  agent: _agent,
  // Chats started this run: store state, not DOM.
  sessions() { return _load().sessions.map((s) => ({ ...s })); },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  projectFields() {
    const state = _load();
    if (!state.armed) return {};
    const fields = { default_character: state.defaultCharacter };
    if (state.description !== null) fields.description = state.description;
    return fields;
  },
  sessionRecords() { return _load().sessions.map(_sessionRecord); },
  conversationRows() {
    return _load().sessions.map((s) => ({
      claude_session_id: s.csid, mc_session_id: s.sid, status: 'completed',
      label: s.messages[0], first_user: s.messages[0], last_user: s.messages[s.messages.length - 1],
      turns: s.messages.length, ts_relative: 'now', ts: s.lastAt, live: false, provider: 'claude',
      character: s.ref ? _meta(s.ref, s.picked ? 'picked' : 'project') : null,
    }));
  },
  route(method, path, body, pid) {
    const state = _load();
    if (!state.armed) return null;
    const base = '/api/project/' + pid;
    if ((method === 'GET' || method === 'HEAD') && path === base + '/lead-checkin') {
      return _json({ checkin_reason: 'Check-ins are off in practice.', mail_supported: false });
    }
    if (method !== 'POST') return null;
    // The Project profile dialog's Save.
    if (path === base && body.default_character !== undefined) {
      const ref = String(body.default_character || '');
      state.defaultCharacter = ref;
      if (body.description !== undefined) state.description = String(body.description || '');
      _save(state);
      return _json({ ok: true });
    }
    // Save pressed with the default unchanged: nothing to teach, nothing refused.
    if (path === base && body.description !== undefined) {
      state.description = String(body.description || '');
      _save(state);
      return _json({ ok: true });
    }
    if (path === base + '/agent/dispatch') return _dispatch(body);
    if (path === base + '/agent/send' && body.require_existing) {
      const session = state.sessions.find(s => s.sid === body.session_id);
      const msg = String(body.message || '').trim();
      if (!session || !msg) return _json({ error: 'A practice thread and message are required.' }, 400);
      _appendMessage(session, msg);
      _save(state);
      return _json({ ok: true, session_id: session.sid });
    }
    return null;
  },
};
