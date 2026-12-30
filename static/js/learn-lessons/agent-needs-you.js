// ── Learn lesson: When an agent needs you (agent-needs-you-v1) ───────────────
// docs/LEARN_CURRICULUM.md row 6. One job: know that an agent is waiting on you,
// answer it, and know where to look while it is busy in the background. One
// lesson, one file (contract: registry.js); its chat comes from
// learn-practice-main-agent.js and what happens in it from
// learn-practice-needs-you.js.
//
// Today's real path, and what the copy claims:
//   - a question ends the agent's turn and draws a card in its chat; up to four
//     short answers are one-tap buttons (static/js/conversation.js
//     renderAgentQuestion), and the answer goes back as the next message
//     (_dispatchQuestionAnswer)
//   - meanwhile the chat list says "Waiting for you" (conversation.js
//     updateRailRowStatus), the Dashboard lists it under "Waiting on you"
//     (static/js/feed.js, mobile.js renderWaitingOnYou) and the Floor says
//     "waiting on your answer" (static/js/floor.js _floorLine)
//   - nobody answers, nothing happens: the agent never picks for itself. With no
//     one watching, the question is emailed if email is set up
//     (mc/question_channel.py)
//   - a quick reply chip sends its words at once; holding or right-clicking puts
//     them in the box instead (static/js/quick-replies.js)
//   - a server job's row is docked above the box while it runs
//     (static/js/background-strip.js). Closing the chat does not stop the job
//     (agent_session_delete cancels none), its result is sent back to the chat
//     (mc/blueprints/agent_routes.py _job_on_complete), and a Clayrune restart
//     loses that link (mc/agent_jobs.py list_open_jobs)
//
// Evidence: the chat on screen, the practice message that was sent as which, and
// the job's row open on screen.

import { inPane } from './in-pane.js';
import { firstShown, rowTarget, chatOutput, clearPracticeChats } from './practice-chats.js';
import { openPracticeTimeline, threaded, timelineShows, viewCopy, viewTarget, workTarget } from './conversation-view.js';

const FIRST = 'project:helper';
const TYPES = [
  { scope: 'project', name: 'helper', agent_name: 'Robin', avatar: '🐦',
    description: 'Answers questions about this project. A practice type.',
    body: 'You answer questions about this project. This is a practice type.' },
];
const FIRST_ASK = 'What should we do next in this project?';
const NOT_THE_CARD = 'That was typed into the box. Answer with a button on the card.';
const NOT_A_CHIP = 'That was typed. Press the Continue button above the box.';

let _used = false;

const _chat = (P) => P.mainAgent.sessions().find((s) => s.seeded && s.ref === FIRST) || null;
const _activeSid = (P) => (typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '');
const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _phone = () => window.innerWidth <= 960;

function _openProject(P) {
  if (typeof window.openProjectModal === 'function') window.openProjectModal(P.PID);
}
function _openChat(P, chat) {
  if (chat && typeof window.openConversation === 'function') window.openConversation(P.PID, chat.csid, chat.sid, false);
}
// The chat on screen, with its practice text drawn.
function _onScreen(P, dom, chat) {
  if (!chat || _activeSid(P) !== chat.sid) return null;
  return chatOutput(P, dom, chat.sid);
}
const _card = (out) => out.querySelector('.agent-question:not(.answered)');
const _jobRow = (win, P) => win.element.querySelector(`.bg-strip-row[data-work="job:${P.needsYou.jobId()}"]`);

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, dom }) { return dom.modalFront(P.PID); }
async function openSurface({ P }) { _openProject(P); }

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  const chat = _chat(P);
  if (!chat) return { error: 'missing' };
  if (threaded()) {
    const work = workTarget(ctx, win, chat.sid);
    if (work && st.id !== 'find') return work;
    const card = firstShown(win.element, dom, `.timeline-card[data-thread="${chat.sid}"]`);
    if (st.id === 'find' || card && !window.timelineWorkOpen?.(P.PID)) return viewTarget(ctx, card);
  }
  const out = _onScreen(P, dom, chat);
  if (!out) return { ...rowTarget(ctx, win, chat), around: win.element.querySelector('.modal-content') };
  // The card stays beside the window where there is room: the user has to read
  // the question and reach the box while it is up.
  const around = win.element.querySelector('.modal-content');
  const at = (el) => (el ? { ...inPane(el, S.runId + ':' + st.id), direct: true, around } : { error: 'missing' });

  if (st.id === 'find') return at(_card(out));
  if (st.id === 'answer') {
    const card = _card(out);
    return at(card && card.querySelector('.agent-question-chip:not(.agent-question-chip-other)'));
  }
  if (st.id === 'reply') {
    const row = win.element.querySelector(`.qr-row[data-target="agent-followup-${chat.sid}"]`);
    const chip = row && Array.from(row.querySelectorAll('.qr-chip')).find((c) => c.textContent === P.needsYou.CONTINUE);
    return chip && dom.measurable(chip)
      ? { el: chip, direct: true, around: win.element.querySelector('.modal-content') } : { error: 'missing' };
  }
  // 'background'
  const row = _jobRow(win, P);
  return at(row && firstShown(row, dom, '.trf-toggle'));
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  _used = true;
  P.mainAgent.arm(TYPES);
  P.mainAgent.seedChat(FIRST, FIRST_ASK, P.needsYou.ASKING, 'thread');
  const chat = _chat(P);
  P.needsYou.arm(chat.sid);
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  _openProject(P);
  if (typeof window.fetchAgentStatus === 'function') await window.fetchAgentStatus(P.PID);
  if (typeof window.switchModalTab === 'function') window.switchModalTab(P.PID, 'agent');
  // The first step is finding the waiting chat, so it starts on the list. A wide
  // window opens the newest chat by itself; New chat leaves the list beside an
  // empty box. A phone shows the list alone.
  if (threaded()) {
    if (st.id === 'find' || !window.timelineWorkOpen?.(P.PID)) {
      openPracticeTimeline(P, FIRST, 'Robin', st.id === 'find' ? null : { session: chat.sid });
    }
  } else if (st.id === 'find') {
    if (!_phone()) window.newAgentTab(P.PID);
    else if (_activeSid(P) && typeof window.mcBackFromConv === 'function') window.mcBackFromConv(P.PID);
  } else if (_activeSid(P) !== chat.sid) _openChat(P, chat);
  // The chip list and the job list are read once and kept: read them again now
  // that practice answers for them.
  if (window.mcQuickReplies) window.mcQuickReplies.reload();
  if (window.BackgroundJobs) window.BackgroundJobs.refresh();
}

function prereqRewind({ P, step: st }) {
  const s = P.needsYou.state();
  if ((st.id === 'reply' || st.id === 'background') && !s.answer) return 1;
  return st.id === 'background' && !s.reply ? 2 : -1;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  const chat = _chat(P), win = _modal(P.PID);
  if (!chat || !win) return null;
  if (threaded() && st.id === 'find') {
    return timelineShows(win, chat.sid)
      ? { ok: true, evidence: { session: chat.sid, run: S.runId } } : null;
  }
  const out = _onScreen(P, dom, chat);
  if (!out) return null;
  const s = P.needsYou.state();

  if (st.id === 'find') {
    const card = _card(out);
    return card && dom.measurable(card) ? { ok: true, evidence: { session: chat.sid, run: S.runId } } : null;
  }
  if (st.id === 'answer') {
    return s.answer && out.textContent.includes(P.needsYou.AFTER_ANSWER)
      ? { ok: true, evidence: { sent: s.answer.text, run: S.runId } } : null;
  }
  if (st.id === 'reply') {
    return s.reply && out.textContent.includes(P.needsYou.AFTER_REPLY)
      ? { ok: true, evidence: { sent: s.reply.text, run: S.runId } } : null;
  }
  const row = _jobRow(win, P);
  const command = row && row.dataset.view === 'full' && row.querySelector('.bjr-command');
  return command && dom.measurable(command) && command.textContent === P.needsYou.JOB_COMMAND
    ? { ok: true, evidence: { job: row.dataset.jobId, run: S.runId } } : null;
}

// The open row is what the last step is about: the completion card stays off it.
function keepInView({ P }) {
  const win = _modal(P.PID), row = win && _jobRow(win, P);
  return row ? { el: row, around: win.element.querySelector('.modal-content') } : null;
}

// Practice has no live stream, so an open chat never hears what the store added:
// redraw it from the store's record, the way a finished turn would.
function _redraw(ctx) {
  const { S, P } = ctx;
  const sid = _activeSid(P);
  const s = P.needsYou.state();
  if (!sid || S.reading || sid !== s.parent) return;
  const want = `${sid}:${s.sends.length}`;
  const out = document.getElementById('agent-output-' + sid);
  if (!out || (S.drawn === want && out.textContent.includes('no model ran'))) return;
  S.reading = true;
  // The chat list too, so "Waiting for you" comes off when the answer is in.
  Promise.resolve(window.fetchAgentStatus(P.PID)).then(() => window.loadConversations(P.PID)).then(() => {
    if (typeof window.hideTypingIndicator === 'function') window.hideTypingIndicator(sid);
    window._repaintAgentOutput(sid);
    if (typeof window.refreshModalById === 'function') window.refreshModalById(P.PID);
    S.drawn = want;
  }).catch((e) => console.warn('[learn] could not read the practice chat:', e))
    .finally(() => { S.reading = false; });
}

function watchTick(ctx) {
  const { S, P, step: st, renderBubble } = ctx;
  const sends = P.needsYou.state().sends;
  const last = sends.length ? sends[sends.length - 1].kind : '';
  const notice = st.id === 'answer' && last === 'other' ? NOT_THE_CARD
    : st.id === 'reply' && last === 'typed' ? NOT_A_CHIP : '';
  if (notice !== S.notice) { S.notice = notice; renderBubble(true); }
  _redraw(ctx);
}

// The bubble's button: the same call a row in the chat list makes.
function fallback({ P }) { _openChat(P, _chat(P)); }

function cleanup() {
  if (!_used) return;
  _used = false;
  clearPracticeChats(window.LearnPractice.PID);
}

export const agentNeedsYouLesson = {
  id: 'agent-needs-you-v1', version: 1,
  conversationView: true,
  title: 'When an agent needs you',
  subtitle: 'See that an agent is waiting, answer it, and check what it is doing.',
  meta: '4 actions · Practice only',
  chip: 'Start agent questions practice',
  offer: 'See how an agent asks you something, how to answer, and where its background work shows. '
    + 'All in practice. Want to try?',
  get done() {
    return viewCopy('A waiting agent shows as “Waiting for you” in the chat list, under “Waiting on you” on the Dashboard, '
      + 'and as “waiting on your answer” on the Floor. It does not pick for you. In a real project, if nobody has the chat open, Clayrune can email you the '
      + 'question once email is set up. A background job keeps running if you close its chat, and its result comes '
      + 'back there; restarting Clayrune loses that link. Your real projects are untouched.',
      'A waiting thread shows “Waiting for you” on its card. The agent also appears under “Waiting on you” on the Dashboard '
      + 'and as “waiting on your answer” on the Floor. If nobody has the chat open, Clayrune can email you the question once email is set up. '
      + 'A background job keeps running if you close its chat, and its result comes back there. Restarting Clayrune loses that link.');
  },
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'agent-needs-you',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'That part of the practice chat is no longer there, so let’s do it again.',
  steps: [
    {
      id: 'find', short: 'Find the waiting chat',
      get copy() {
        return viewCopy('Open the chat marked “Waiting for you”. Robin has a question, and that is how the chat list '
          + 'shows it. This is practice, so no model is running.',
          'Open Robin’s thread marked “Waiting for you”.');
      },
      ack: 'The card is the question. Robin has stopped until it is answered.',
      nudge: true, needsSurface: true,
      get fallback() { return threaded() ? undefined : { label: 'Open the waiting chat' }; },
    },
    {
      id: 'answer', short: 'Answer the question',
      get copy() {
        return viewCopy('Pick either answer on the card. One press sends it. “Other…” lets you type your own.',
          'Press Show work, then pick an answer on the question card.');
      },
      ack: 'Your answer went to Robin as your next message.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'reply', short: 'Send a quick reply',
      get copy() {
        return viewCopy('Press Continue, above the box. It is a quick reply: one press sends those words, and anything typed '
          + 'in the box stays. To edit the words first, hold or right-click instead.',
          'If you see Show work, press it first. Press Continue above the box. It sends those words and keeps what you typed in the box. '
          + 'Hold or right-click to edit Continue before sending.');
      },
      ack: 'Sent. Robin left work running in the background and ended its turn.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'background', short: 'Look at the background work',
      get copy() {
        return viewCopy('Press the row docked above the box. A background job stays there while it runs, and the open row '
          + 'shows its command, when it started and how long it has run. This one is scripted: no command ran.',
          'If you see Show work, press it first. Press the row above the box. It shows the job’s command, start time, '
          + 'and how long it has run. This one is scripted.');
      },
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
  keepInView,
};
