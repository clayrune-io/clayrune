// ── Learn practice: an agent that needs you (browser only) ───────────────────
// The part of the practice store behind the "When an agent needs you" lesson:
// a question card waiting in a practice chat, the quick-reply chips, and a
// background job with its row above the chat. The chat itself lives in
// learn-practice-main-agent.js; this adds to its record. learn-practice.js owns
// the fetch routing and asks this module. Nothing here reaches the server, so
// no question is emailed or pushed, no job process starts and no model runs:
// every line below is written in advance. The question itself is the seeded
// chat's first answer (ASKING); the lesson seeds it.
//
// Shapes copied from the real app:
//   waiting_for_question, pending_questions   mc/blueprints/agent_routes.py
//     (/agent/status and /conversations)
//   GET /api/project/<pid>/quick-replies      mc/quick_replies.py view()
//   GET /api/background-jobs                  mc/job_view.py view()
//   [background-job:<id>]                     mc/job_anchor.py
//
// Dormant until the lesson arms it for a run, and scoped to the run id.

const LS_KEY = 'learn.practice.needsYou';

const QID = 'learnq';
const PICKS = ['Fix the two bugs', 'Write the release note'];
const QUESTION = {
  header: 'Practice question',
  question: 'This is practice: which should I do first?',
  multiSelect: false,
  options: PICKS.map((label) => ({ label })),
};
// The product's own starting chips (mc/quick_replies.py DEFAULTS), with the one
// the lesson asks for first so a narrow row never clips it.
const CONTINUE = 'Continue';
const CHIPS = [CONTINUE, 'Explain what you did - briefly', 'Simplify it for me', "What's blocking you?"];
// What the chat form sends for an answered card (conversation.js
// _dispatchQuestionAnswer).
const ANSWER_MARK = 'I answered your AskUserQuestion';

const NOTE = '(Practice: no model ran and nothing was changed.)';
const ASKING = 'I can do either one first, so I am asking. ' + NOTE;
const NOT_THE_CARD = 'That went in as an ordinary message, so here is the question again. ' + NOTE;
const AFTER_ANSWER = 'Understood. I have a plan and have not started it. Tell me when to go on. ' + NOTE;
const AFTER_REPLY = 'I started the checks as a background job and ended my turn. It is scripted: no command ran. ' + NOTE;
const NOT_A_CHIP = 'That was a typed message. The quick replies are the buttons above the box. ' + NOTE;

const JOB_COMMAND = 'python run-checks.py --all';

let _runId = '';

// 32 hex characters, as the server's job ids are, and new for every run: the
// app remembers which rows were left open (thin-row.js), so a Replay must not
// find its row already open.
const _jobId = () => Array.from(_runId, (c) => c.charCodeAt(0).toString(16))
  .join('').slice(-32).padStart(32, '0');

const _empty = () => ({ runId: _runId, armed: false, parent: '', sends: [], jobStartedAt: 0 });
function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || 'null');
    if (s && s.runId === _runId && Array.isArray(s.sends)) return s;
  } catch (e) { /* unreadable reads as not armed */ }
  return _empty();
}
function _save(state) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state)); }
  catch (e) { console.warn('[learn] could not save the practice question:', e); }
}

const _userLabel = () => {
  const cfg = window._globalConfig || {};
  return cfg.user_name || cfg.user_display_name || 'User';
};
const _say = (text) => `> ${_userLabel()}: ${text}\n`;

const _answer = (state) => state.sends.find((s) => s.kind === 'answer') || null;
const _reply = (state) => state.sends.find((s) => s.kind === 'reply') || null;

function _chatRecord(rec, state) {
  const lines = rec.log_lines.slice();
  for (const s of state.sends) {
    lines.push(_say(s.text));
    if (s.kind === 'other') lines.push(NOT_THE_CARD + '\n');
    else if (s.kind === 'answer') lines.push(AFTER_ANSWER + '\n');
    else if (s.kind === 'typed') lines.push(NOT_A_CHIP + '\n');
    else {
      lines.push(AFTER_REPLY + '\n');
      lines.push(`[background-job:${_jobId()}]\n`);
    }
  }
  const asking = !_answer(state);
  const turns = state.sends.filter((s) => s.kind === 'other').length;
  return {
    ...rec, status: asking ? 'idle' : 'completed',
    log_lines: lines, log_line_ts: lines.map(() => null), num_turns: rec.num_turns + state.sends.length,
    waiting_for_question: asking,
    // A fresh id each time it is asked again, as the server's would be.
    pending_questions: asking ? [{ question_id: `${QID}-${_runId}-${turns}`, questions: [QUESTION] }] : [],
  };
}

function _jobRow(state) {
  return {
    job_id: _jobId(), project_id: window.LearnPractice.PID, session_id: state.parent,
    short: JOB_COMMAND, command: JOB_COMMAND, state: 'running', outcome: 'Running', exit_code: null,
    started_at: state.jobStartedAt / 1000, finished_at: null,
    elapsed_seconds: Math.max(0, Math.round((Date.now() - state.jobStartedAt) / 1000)),
    log_path: 'none (practice)', recent: true,
  };
}

const _json = (obj, status) => new Response(JSON.stringify(obj),
  { status: status || 200, headers: { 'Content-Type': 'application/json' } });

export const practiceNeedsYou = {
  PICKS, CONTINUE, ASKING, AFTER_ANSWER, AFTER_REPLY, JOB_COMMAND,
  jobId: _jobId,
  enter(runId, fresh) {
    _runId = runId;
    if (fresh) localStorage.removeItem(LS_KEY);
  },
  // Starts answering for `parent`, the chat where the question is waiting.
  arm(parent) {
    const state = _load();
    if (!state.armed || state.parent !== parent) _save({ ...state, armed: true, parent });
  },
  // Store state, not DOM: what was sent as which, and whether the job started.
  state() {
    const s = _load();
    return { parent: s.parent, sends: s.sends.map((x) => ({ ...x })), answer: _answer(s), reply: _reply(s),
      job: !!s.jobStartedAt };
  },

  // ── What learn-practice.js merges into its own answers ─────────────────────
  sessionRecords(records) {
    const state = _load();
    if (!state.armed) return records;
    return records.map((r) => (r.session_id === state.parent ? _chatRecord(r, state) : r));
  },
  conversationRows(rows) {
    const state = _load();
    if (!state.armed) return rows;
    return rows.map((r) => (r.mc_session_id !== state.parent ? r
      : { ...r, status: _answer(state) ? 'completed' : 'idle', waiting_for_question: !_answer(state) }));
  },
  route(method, path, body, pid) {
    const state = _load();
    if (!state.armed) return null;
    if (method === 'GET' || method === 'HEAD') {
      if (path === '/api/project/' + pid + '/quick-replies') return _json({ global: CHIPS, project: [], hidden: [] });
      // Practice shows the practice job and no real one.
      if (path === '/api/background-jobs') {
        return _json({ jobs: state.jobStartedAt ? [_jobRow(state)] : [], covered: [], now: Date.now() / 1000 });
      }
      return null;
    }
    if (method !== 'POST' || path !== '/api/project/' + pid + '/agent/send') return null;
    if (String(body.session_id || '') !== state.parent) return null;
    const text = String(body.message || '').trim();
    if (!text) return _json({ ok: false, error: 'Type a message first.' }, 400);
    // The card first, then the reply: anything typed before the card is
    // answered is an ordinary message and the question is asked again.
    let kind = 'other';
    if (!_answer(state)) { if (text.startsWith(ANSWER_MARK)) kind = 'answer'; }
    else if (!_reply(state)) kind = CHIPS.includes(text) ? 'reply' : 'typed';
    else kind = 'more';
    if (kind !== 'more') state.sends.push({ kind, text });
    if (kind === 'reply') state.jobStartedAt = Date.now();
    _save(state);
    return _json({ ok: true, session_id: state.parent });
  },
};
