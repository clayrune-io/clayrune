// ── Learn lesson: Handing work over (handing-over-v1) ────────────────────────
// docs/LEARN_CURRICULUM.md row 5. One job: know that an agent can hand work to
// another, where to watch it, and where the answer lands. One lesson, one file
// (contract: registry.js); its chats come from learn-practice-main-agent.js and
// what a hand-off adds to them from learn-practice-handing-over.js.
//
// Today's real path, and what the copy claims:
//   - every agent is told how to dispatch another (mc/blueprints/agent_routes.py
//     _CLAYRUNE_API_POINTER_CARD); it gets a chat of its own, unlike the quick
//     in-process helper (same file, _roster_block)
//   - the second agent gets the job the first one writes, not this chat
//     (agent_dispatch starts a new session from `task`)
//   - the dispatch returns at once; a finished child's final message is sent
//     into the chat that asked, with how it ended (mc/delegation_delivery.py
//     callback_payload), reviving that chat if needed
//   - while it runs: the line above the chat (static/js/children-running.js),
//     folded into a count at 960 px and below, a row of its own in the chat
//     list, and "Dispatched by" on the second chat
//
// Evidence: the practice message that was sent, the chats on screen, and the
// report opened on screen.

import { inPane } from './in-pane.js';
import { firstShown, rowTarget, chatOutput, clearPracticeChats } from './practice-chats.js';
import { openPracticeTimeline, threaded, timelinePane, viewCopy, workTarget } from './conversation-view.js';

const FIRST = 'project:helper';
const TYPES = [
  { scope: 'project', name: 'helper', agent_name: 'Robin', avatar: '🐦',
    description: 'Answers questions about this project. A practice type.',
    body: 'You answer questions about this project. This is a practice type.' },
  { scope: 'project', name: 'planner', agent_name: 'Sage', avatar: '🦉',
    description: 'Turns a goal into steps. A practice type.',
    body: 'You turn a goal into steps. This is a practice type.' },
];
const FIRST_ASK = 'What is in this project?';
const EXAMPLE = 'Bring in Sage, in a separate chat, to plan the next release.';
const NOT_ASKED = 'That message did not ask for Sage, so nothing was handed over. Name Sage and send again.';
const REPORT_ROW = 'Sage finished';

// The phone header choice from before the lesson (step 2 has them unfold it).
const HEADER_KEY = 'learn.practice.handingOver.header';

function _keepHeaderChoice() {
  const header = window.mobileChatHeader;
  if (!header || localStorage.getItem(HEADER_KEY) !== null) return;
  try { localStorage.setItem(HEADER_KEY, String(header.expanded)); }
  catch (e) { console.warn('[learn] could not remember the header choice:', e); }
}
function _restoreHeaderChoice() {
  const was = localStorage.getItem(HEADER_KEY);
  if (was === null || !window.mobileChatHeader) return;
  localStorage.removeItem(HEADER_KEY);
  window.mobileChatHeader.set(was === 'true');
}

let _used = false;
let _filled = '';   // the run and send the example was last typed for

const _first = (P) => P.mainAgent.sessions().find((s) => s.seeded && s.ref === FIRST) || null;
const _child = (P) => {
  const sid = P.handingOver.state().child;
  return sid ? P.mainAgent.sessions().find((s) => s.sid === sid) || null : null;
};
const _activeSid = (P) => (typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '');
const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);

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
function _reportRow(out) {
  return Array.from(out.querySelectorAll('.trig-row')).find((r) => r.textContent.includes(REPORT_ROW)) || null;
}

// An opened report is long, and on a small screen the lesson's card covers the
// foot of the chat: bring the report line to the top so the report can be read.
function _bringUp(out, row) {
  const below = () => row.getBoundingClientRect().top - out.getBoundingClientRect().top - 8;
  const short = out.scrollTop + below() + out.clientHeight - out.scrollHeight;
  if (short > 0) out.style.paddingBottom = `${parseFloat(getComputedStyle(out).paddingBottom) + Math.ceil(short)}px`;
  out.scrollTop += below();
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, dom }) { return dom.modalFront(P.PID); }
async function openSurface({ P }) { _openProject(P); }

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  const at = (el) => (el ? { ...inPane(el, S.runId + ':' + st.id), direct: true } : { error: 'missing' });
  const first = _first(P);
  if (!first) return { error: 'missing' };

  if (st.id === 'ask') {
    const work = workTarget(ctx, win, first.sid);
    if (work) return work;
    if (timelinePane(win)?.state.agent === FIRST) return { error: 'loading' };
    const input = firstShown(win.element, dom, `#agent-followup-${first.sid}`);
    if (!input) return rowTarget(ctx, win, first);
    // A fixture, not the action: the box starts with an example the user can
    // change. Sending it is still theirs.
    const sent = String(P.handingOver.state().asks.length);
    // The app redraws the box from its saved drafts, so the example is saved as
    // one: once per send, and never over something the user typed or cleared.
    const handed = P.handingOver.state().asks.some((a) => a.handed);
    if (!handed && _filled !== S.runId + ':' + sent && !input.value) {
      _filled = S.runId + ':' + sent;
      if (typeof textareaValues !== 'undefined') textareaValues[input.id] = EXAMPLE;
      input.value = EXAMPLE;
      if (typeof window.syncComposerAction === 'function') window.syncComposerAction(input.id);
    }
    if (!input.value.trim()) return at(input);
    return at(firstShown(win.element, dom, `button[onclick^="sendFollowup("][onclick*="'${first.sid}'"]`) || input);
  }

  const child = _child(P);
  if (!child) return { error: 'missing' };

  if (st.id === 'watch') {
    const work = workTarget(ctx, win, child.sid);
    if (work) return work;
    // Where a small screen folds the running line away, the bar that unfolds it.
    const open = firstShown(win.element, dom, `.children-running-open[data-child="${child.sid}"]`,
      '.mch-expand');
    return open ? at(open) : rowTarget(ctx, win, child);
  }

  // 'report'
  const work = workTarget(ctx, win, first.sid);
  if (work) return work;
  const out = _onScreen(P, dom, first);
  if (out) {
    const row = _reportRow(out);
    // Once it is open, the report itself is the thing to read.
    if (row && row.getAttribute('aria-expanded') === 'true') return at(row);
    return row ? at(row) : { el: out };
  }
  const link = firstShown(win.element, dom, `#dispatched-by-${child.sid} .dispatched-by-link`);
  return link ? at(link) : rowTarget(ctx, win, first);
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  _used = true;
  _keepHeaderChoice();
  P.mainAgent.arm(TYPES);
  P.mainAgent.seedChat(FIRST, FIRST_ASK);
  const first = _first(P);
  P.handingOver.arm(first.sid);
  // What happens next in the story: the second agent finishes and reports.
  if (st.id === 'report') P.handingOver.finish();
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  _openProject(P);
  if (typeof window.fetchAgentStatus === 'function') await window.fetchAgentStatus(P.PID);
  if (typeof window.switchModalTab === 'function') window.switchModalTab(P.PID, 'agent');
  // The last step starts in the second chat, where the step before left off.
  const chat = st.id === 'report' ? _child(P) : first;
  if (threaded() && chat) {
    if (st.id === 'report' && _activeSid(P) !== chat.sid) {
      await window.openConversation(P.PID, chat.csid, chat.sid, false, true);
    } else if (!window.timelineWorkOpen?.(P.PID) && st.id !== 'report') {
      openPracticeTimeline(P, FIRST, 'Robin');
    }
  } else if (chat && _activeSid(P) !== chat.sid) _openChat(P, chat);
}

function prereqRewind({ P, step: st }) {
  return st.id !== 'ask' && !_child(P) ? 0 : -1;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  const first = _first(P), child = _child(P);
  if (!first || !child) return null;
  const win = _modal(P.PID);
  if (!win) return null;

  if (st.id === 'ask') {
    const out = _onScreen(P, dom, first);
    const ask = P.handingOver.state().asks.find((a) => a.handed);
    // At 960 px and below the chat header folds that line into a count in the
    // top bar (static/js/mobile-chat-header.js), so the count is the line there.
    const line = firstShown(win.element, dom, `.children-running-open[data-child="${child.sid}"]`)
      || (win.element.querySelector(`.children-running-open[data-child="${child.sid}"]`)
        && firstShown(win.element, dom, '.mch-bg'));
    return out && ask && line && out.textContent.includes(ask.text)
      ? { ok: true, evidence: { sent: ask.text, child: child.sid, run: S.runId } } : null;
  }
  if (st.id === 'watch') {
    const out = _onScreen(P, dom, child);
    const banner = firstShown(win.element, dom, `#dispatched-by-${child.sid}`);
    return out && banner && out.textContent.includes(P.handingOver.JOB) && banner.textContent.includes('Robin')
      ? { ok: true, evidence: { session: child.sid, run: S.runId } } : null;
  }
  const out = _onScreen(P, dom, first);
  if (!out || !P.handingOver.state().done) return null;
  const row = _reportRow(out);
  const body = row && row.parentElement.querySelector(':scope > .trig-body');
  if (!body || !dom.measurable(body) || !body.textContent.includes(P.handingOver.CHILD_REPORT)) return null;
  _bringUp(out, row);
  return { ok: true, evidence: { report: child.sid, into: first.sid, run: S.runId } };
}

// Practice has no live stream, so an open chat never hears what the store added:
// redraw it from the store's record, the way a finished turn would.
function _redraw(ctx) {
  const { S, P } = ctx;
  const sid = _activeSid(P);
  const st = P.handingOver.state();
  if (!sid || S.reading || (sid !== st.parent && sid !== st.child)) return;
  const want = `${sid}:${st.asks.length}:${st.done}`;
  const out = document.getElementById('agent-output-' + sid);
  if (!out || (S.drawn === want && out.textContent.includes('no model ran'))) return;
  S.reading = true;
  // The chat list too: the status read gives a chat it has never listed an
  // empty row, which the real app replaces on its next list poll.
  Promise.resolve(window.fetchAgentStatus(P.PID)).then(() => window.loadConversations(P.PID)).then(() => {
    if (typeof window.hideTypingIndicator === 'function' && sid === st.parent) window.hideTypingIndicator(sid);
    window._repaintAgentOutput(sid);
    if (typeof window.refreshModalById === 'function') window.refreshModalById(P.PID);
    S.drawn = want;
  }).catch((e) => console.warn('[learn] could not read the practice chat:', e))
    .finally(() => { S.reading = false; });
}

function watchTick(ctx) {
  const { S, P, step: st, renderBubble } = ctx;
  if (st.id === 'ask') {
    const asks = P.handingOver.state().asks;
    const notice = asks.length && !asks.some((a) => a.handed) ? NOT_ASKED : '';
    if (notice !== S.notice) { S.notice = notice; renderBubble(true); }
  }
  _redraw(ctx);
}

function cleanup() {
  if (!_used) return;
  _used = false;
  clearPracticeChats(window.LearnPractice.PID);
  _restoreHeaderChoice();
}

export const handingOverLesson = {
  id: 'handing-over-v1', version: 1,
  conversationView: true,
  title: 'Handing work over',
  subtitle: 'Let one agent bring in another, watch it, and get the answer back.',
  meta: '3 actions · Practice only',
  chip: 'Start handing over practice',
  offer: 'See one agent bring in another and get its report back, all in practice. Want to try?',
  done: 'An agent can hand work to another, which runs in its own chat and uses your allowance too. Watch it from '
    + 'the line above the chat that asked, or from that second chat. The report comes back to the chat that asked '
    + 'and says how it ended. In a real project the second agent also shows on the Floor. Your real projects are '
    + 'untouched.',
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'handing-over',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  rewindMsg: 'The second chat is no longer there, so let’s hand the work over again.',
  steps: [
    {
      id: 'ask', short: 'Ask for a second agent',
      get copy() {
        return viewCopy('Robin can bring in another agent. Press Send to ask for Sage. Say “in a separate chat” when you want to '
          + 'watch: an agent may also use a quick helper inside its own turn, which has no chat.',
          'Press Show work, then Send to ask Robin to bring in Sage in a separate chat.');
      },
      ack: 'Robin wrote Sage a job and did not have to wait for it.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'watch', short: 'Open the second chat',
      get copy() {
        return viewCopy('Sage has a chat of its own, in the chat list. The line above Robin’s chat says Sage is working: '
          + 'press Open on it. On a small screen, tap the top bar first to unfold that line.',
          'Tap the top bar if the work row is folded. Press Open beside Sage. If you see Show work, press it to see who sent the task.');
      },
      ack: 'Sage got the job Robin wrote, not your chat. The note on top says who sent it.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'report', short: 'See the report come back',
      get copy() {
        return viewCopy('Practice: Sage has now finished, and the report went to Robin’s chat. Press “Open its chat” in the note '
          + 'on top, then open the “Sage finished” line.',
          'Press “Open its chat” to return to Robin. Press Show work if it’s visible, then open the “Sage finished” row.');
      },
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, cleanup,
};
