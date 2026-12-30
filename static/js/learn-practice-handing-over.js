// ── Learn practice: handing work over (browser only) ─────────────────────────
// The part of the practice store behind the "Handing work over" lesson: the
// follow-up that asks for a second agent, that agent's own chat, the line that
// says it is working, and its report arriving in the first chat. The chats
// themselves live in learn-practice-main-agent.js; this adds to their records.
// learn-practice.js owns the fetch routing and asks this module. Nothing here
// reaches the server or runs a model: every reply below is written in advance.
//
// Shapes copied from the real app:
//   children_running   mc/delegation_running.py running_by_parent
//   spawned_by_session_id on /agent/status and /conversations
//   the report message mc/delegation_delivery.py callback_payload
//   (a finished child of the default streaming runtime reports status=idle)
//
// Dormant until the lesson arms it for a run, and scoped to the run id.

import { practiceMainAgent } from './learn-practice-main-agent.js';

const LS_KEY = 'learn.practice.handingOver';

const CHILD_REF = 'project:planner';
const ASKED = /\bsage\b/i;   // the practice message has to ask for the second agent by name

const JOB = 'Plan the next release of this project. Read what is here, list the steps in order and say which one to do first.';
const CHILD_NOTE = '[Practice: no model ran. This chat is scripted.]';
const CHILD_REPORT = 'Release plan: 1. Fix the two open bugs. 2. Write the release note. 3. Tag the release. '
  + 'Start with the bugs. (Practice: no model ran and nothing was changed.)';
const HANDED = 'I handed this to Sage, in a separate chat. Its report will arrive here when it finishes. '
  + '(Practice: no model ran and nothing was changed.)';
const NOT_ASKED = 'That did not ask for Sage. Ask me to bring Sage in. '
  + '(Practice: no model ran and nothing was changed.)';
const SUMMARY = 'Sage’s plan is in: the two open bugs first, then the release note, then the tag. '
  + '(Practice: no model ran and nothing was changed.)';

let _runId = '';

const _empty = () => ({ runId: _runId, armed: false, parent: '', child: '', asks: [], done: false });
function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.asks)) return s;
  } catch (e) { /* unreadable reads as not armed */ }
  return _empty();
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice hand-off:', e); }
}

const _userLabel = () => {
  const cfg = window._globalConfig || {};
  return cfg.user_name || cfg.user_display_name || 'User';
};
const _say = (text) => `> ${_userLabel()}: ${text}\n`;

// The report, in the words the server sends it in. Real event ids differ per
// turn; the run id keeps a Replay's report a different line.
function _reportMessage(state) {
  const event = `${state.child}:${state.runId}:turn:1`;
  return `[dispatched agent finished] Sage (session ${state.child}) ended with status=idle. [event ${event}]\n\n`
    + `Task: ${JOB.slice(0, 97)}...\n\nIts final message:\n${CHILD_REPORT}\n\n`
    + 'This is the callback you asked for at dispatch. Continue the work it was part of -- do not re-dispatch it.';
}

function _parentRecord(rec, state, childRow) {
  const lines = rec.log_lines.slice();
  for (const a of state.asks) lines.push(_say(a.text), (a.handed ? HANDED : NOT_ASKED) + '\n');
  if (state.done) lines.push(_say(_reportMessage(state)), SUMMARY + '\n');
  const out = { ...rec, log_lines: lines, log_line_ts: lines.map(() => null), num_turns: rec.num_turns + state.asks.length };
  if (state.child && !state.done) {
    out.children_running = [{ session_id: childRow.sid, claude_session_id: childRow.csid,
      project_id: window.LearnPractice.PID, project_name: 'Learn practice', name: 'Sage',
      state: 'working', started_at: childRow.startedAt, steps: 0 }];
  }
  return out;
}

function _childRecord(rec, state) {
  const lines = [_say(JOB), CHILD_NOTE + '\n'];
  if (state.done) lines.push(CHILD_REPORT + '\n');
  return { ...rec, status: state.done ? 'completed' : 'running', process_alive: !state.done,
    trigger_type: 'dispatch', spawned_by_session_id: state.parent,
    log_lines: lines, log_line_ts: lines.map(() => null) };
}

const _childChat = (state) => practiceMainAgent.sessions().find((s) => s.sid === state.child) || null;

export const practiceHandingOver = {
  CHILD_REF, JOB, CHILD_REPORT,
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  // Starts answering for `parent`, the chat the user hands work from.
  arm(parent) {
    const state = _load();
    if (!state.armed || state.parent !== parent) _save({ ...state, armed: true, parent });
  },
  // The second agent finishing. A fixture of what happens next, not the user's action.
  finish() {
    const state = _load();
    if (state.child && !state.done) _save({ ...state, done: true });
  },
  // Store state, not DOM: what was asked, the second chat's id, whether it reported.
  state() {
    const s = _load();
    return { parent: s.parent, child: s.child, asks: s.asks.map((a) => ({ ...a })), done: s.done };
  },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  sessionRecords(records) {
    const state = _load();
    if (!state.armed) return records;
    const childRow = _childChat(state);
    return records.map((r) => {
      if (r.session_id === state.parent) return _parentRecord(r, state, childRow);
      if (childRow && r.session_id === state.child) return _childRecord(r, state);
      return r;
    });
  },
  conversationRows(rows) {
    const state = _load();
    if (!state.armed || !state.child) return rows;
    return rows.map((r) => (r.mc_session_id !== state.child ? r : {
      ...r, label: JOB, first_user: JOB, last_user: JOB, turns: 1,
      trigger_type: 'dispatch', spawned_by_session_id: state.parent,
      status: state.done ? 'completed' : 'running', live: !state.done,
    }));
  },
  // A follow-up in the parent chat.
  route(method, path, body, pid) {
    if (method !== 'POST' || path !== '/api/project/' + pid + '/agent/send') return null;
    const state = _load();
    if (!state.armed || String(body.session_id || '') !== state.parent) return null;
    const text = String(body.message || '').trim();
    const reply = (obj, status) => new Response(JSON.stringify(obj),
      { status: status || 200, headers: { 'Content-Type': 'application/json' } });
    if (!text) return reply({ ok: false, error: 'Type a message first.' }, 400);
    const handed = !state.child && ASKED.test(text);
    state.asks.push({ text, handed: handed || !!state.child });
    if (handed) {
      practiceMainAgent.seedChat(CHILD_REF, JOB, '', 'run');
      state.child = (practiceMainAgent.sessions().find((s) => s.seeded && s.ref === CHILD_REF) || {}).sid || '';
    }
    _save(state);
    return reply({ ok: true, session_id: state.parent });
  },
};
