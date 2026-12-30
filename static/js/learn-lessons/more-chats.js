// ── Learn lesson: More than one chat (more-chats-v1) ─────────────────────────
// docs/LEARN_CURRICULUM.md row 3. One job: a project can hold several chats at
// once, each with its own agent. One lesson, one file (contract: registry.js);
// its practice chats come from learn-practice-main-agent.js and the popped-out
// window from learn-practice-popout.js.
//
// Today's real path: New conversation -> Persona -> send; a row in the chat
// list; Pop Out in the chat header. A phone-size screen (CSS hides Pop Out at
// 960 px and below) and a blocked pop-up open no window, and the last step then
// says so and asks for a chat switch instead.
//
// Evidence: the practice chats, the agent each one resolved to, the chat on
// screen, and the popped window reporting the chat it shows.

import { inPane } from './in-pane.js';
import { firstShown, rowTarget, chatOutput, cachedStatus, deliverReply, clearPracticeChats } from './practice-chats.js';
import { threaded, viewCopy } from './conversation-view.js';
import { practiceThread, prepareMoreThreads, resolveMoreThreads, verifyMoreThreads } from './more-chats-threaded.js';

const FIRST = 'project:helper', SECOND = 'project:planner';
const TYPES = [
  { scope: 'project', name: 'helper', agent_name: 'Robin', avatar: '🐦',
    description: 'Answers questions about this project. A practice type.',
    body: 'You answer questions about this project. This is a practice type.' },
  { scope: 'project', name: 'planner', agent_name: 'Sage', avatar: '🦉',
    description: 'Turns a goal into steps. A practice type.',
    body: 'You turn a goal into steps. This is a practice type.' },
];
const FIRST_ASK = 'What is in this project?';
const EXAMPLE = 'Plan my next step.';
const NO_PICK = 'That chat did not open as Sage. Press New conversation and choose Sage under Persona.';

let _used = false;
let _popped = false;      // the run ended with a chat in its own window
let _blockedSid = '';     // the chat whose window the browser refused to open

window.addEventListener('clayrune:popout-blocked', (e) => { _blockedSid = String((e.detail && e.detail.sid) || ''); });

const _phone = () => window.matchMedia('(max-width: 960px)').matches;
const _chats = (P) => P.mainAgent.sessions();
const _first = (P) => _chats(P).find((s) => s.seeded) || null;
const _second = (P) => _chats(P).find((s) => !s.seeded && s.ref === SECOND) || null;
const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _activeSid = (P) => (typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '');
// How the last step is finished: by a second window, or honestly without one.
const _mode = () => (_phone() ? 'phone' : (_blockedSid ? 'blocked' : 'window'));
// Without a window, the last step is a switch away from the chat that stayed.
function _otherChat(P) {
  const from = _mode() === 'blocked' ? _blockedSid : (_first(P) || {}).sid;
  return from === (_second(P) || {}).sid ? _first(P) : _second(P);
}

function _openProject(P) {
  if (typeof window.openProjectModal === 'function') window.openProjectModal(P.PID);
}

// ── Hooks ────────────────────────────────────────────────────────────────────
function surfaceFront({ P, dom }) { return dom.modalFront(P.PID); }
async function openSurface({ P }) { _openProject(P); }

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  const win = _modal(P.PID);
  if (!win) return { error: 'missing' };
  if (threaded()) return resolveMoreThreads(ctx, win, _blockedSid);
  const at = (el, around) => (el ? { ...inPane(el, S.runId + ':' + st.id), around } : { error: 'missing' });

  if (st.id === 'second') {
    const saved = _second(P);
    if (saved) return rowTarget(ctx, win, saved);
    const sheet = win.element.querySelector('.composer-sheet-overlay.visible .composer-sheet');
    if (sheet) {
      const sel = sheet.querySelector('.composer-character-row select');
      return at(sel && sel.value !== SECOND ? sel : sheet.querySelector('.composer-sheet-done'), sheet);
    }
    const input = firstShown(win.element, dom, `#agent-task-${P.PID}`);
    if (!input) {
      return at(firstShown(win.element, dom, '.agent-rail-new', '.conv-newbtn', '.agent-tab-new'), null);
    }
    const sel = win.element.querySelector('.composer-character-row select');
    if (sel && sel.value !== SECOND) {
      return at(firstShown(win.element, dom, '.composer-plus-status .cps-change', '.composer-character-row select'), null);
    }
    // A fixture, not the action: the composer starts with an example the user
    // can change. Sending it is still theirs.
    if (!input.dataset.lrnExample && !input.value) {
      input.dataset.lrnExample = '1';
      input.value = EXAMPLE;
      if (typeof window.syncComposerAction === 'function') window.syncComposerAction(input.id);
    }
    if (!input.value.trim()) return at(input, null);
    return at(firstShown(win.element, dom, '.btn-dispatch', '.composer-action .btn-send-arrow') || input, null);
  }

  if (st.id === 'switch') return rowTarget(ctx, win, _first(P));

  if (_mode() !== 'window') return rowTarget(ctx, win, _otherChat(P));
  const pop = firstShown(win.element, dom, '.btn-popout-window');
  return pop ? at(pop, null) : rowTarget(ctx, win, _first(P));
}

// Preparation may navigate and load fixtures. It never performs the action.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  _used = true;
  if (st.id !== 'popout') _popped = false;
  _blockedSid = '';
  P.mainAgent.arm(TYPES);
  P.mainAgent.seedChat(FIRST, FIRST_ASK);
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  // The composer's Persona list is whatever is cached when it draws.
  if (typeof window.reloadCharacters === 'function') window.reloadCharacters(P.PID);
  for (let i = 0; i < 40; i++) {
    const list = (window.characterCacheFor && window.characterCacheFor(P.PID)) || [];
    if (list.some((c) => c.name === 'planner')) break;
    await new Promise((r) => setTimeout(r, 50));
  }
  _openProject(P);
  if (typeof window.fetchAgentStatus === 'function') await window.fetchAgentStatus(P.PID);
  if (threaded()) return prepareMoreThreads(ctx);
  // Start each step looking at the chat it moves away from. A phone starts on
  // the list: it has no on-screen way back out of a chat (device Back only).
  const from = st.id === 'switch' ? _second(P) : _first(P);
  if (_phone()) {
    if (_activeSid(P) && typeof window.mcBackFromConv === 'function') window.mcBackFromConv(P.PID);
  } else if (from && typeof window.switchAgentTab === 'function') {
    window.switchAgentTab(P.PID, from.sid);
  }
}

function prereqRewind({ P, step: st }) {
  return st.id !== 'second' && !(threaded() ? practiceThread(P) : _second(P)) ? 0 : -1;
}

// The chat is on screen and resolved to the agent it was started with.
function _onScreen(P, dom, chat, ref) {
  if (!chat || chat.ref !== ref || _activeSid(P) !== chat.sid) return null;
  const out = chatOutput(P, dom, chat.sid);
  const seen = cachedStatus(chat.sid);
  if (!out || !seen || !seen.character || seen.character.name !== ref.split(':')[1]) return null;
  // Its own message, not another chat's.
  return out.textContent.includes(chat.messages[0]) ? seen.character : null;
}

function verify(ctx) {
  const { S, P, step: st, dom } = ctx;
  if (threaded()) {
    const evidence = verifyMoreThreads(ctx, _modal(P.PID), _blockedSid);
    if (evidence?.evidence.window) _popped = true;
    return evidence;
  }
  const first = _first(P), second = _second(P);
  if (!first || !second) return null;
  if (st.id === 'second') {
    const who = _onScreen(P, dom, second, SECOND);
    return who ? { ok: true, evidence: { session: second.sid, name: who.agent_name, run: S.runId } } : null;
  }
  if (st.id === 'switch') {
    const who = _onScreen(P, dom, first, FIRST);
    return who ? { ok: true, evidence: { session: first.sid, name: who.agent_name, other: second.sid } } : null;
  }
  const shown = P.popoutShown(S.runId);
  if (shown && _chats(P).some((s) => s.sid === shown)) {
    _popped = true;
    return { ok: true, evidence: { window: shown, run: S.runId } };
  }
  if (_mode() === 'window') return null;
  const chat = _otherChat(P);
  if (!_onScreen(P, dom, chat, chat.ref)) return null;
  _popped = false;
  return { ok: true, evidence: { session: chat.sid, no_window: _mode() } };
}

function watchTick(ctx) {
  const { S, P, step: st, renderBubble } = ctx;
  if (st.id === 'second' && !threaded()) {
    const saved = _second(P);
    const wrong = _chats(P).some((s) => !s.seeded && s.ref !== SECOND);
    const notice = saved ? 'Sage’s chat is ready. Open it to continue.' : wrong ? NO_PICK : '';
    if (notice !== S.notice) { S.notice = notice; renderBubble(true); }
  } else if (st.id === 'popout' && S.mode !== _mode()) {
    S.mode = _mode();
    renderBubble(true);
  }
  deliverReply(ctx);
}

// The bubble's button: the same call a row in the chat list makes (rows are not
// reachable by keyboard).
function fallback({ P, step: st }) {
  const chat = st.id === 'second' ? _second(P) : st.id === 'switch' ? _first(P) : _otherChat(P);
  if (chat && typeof window.openConversation === 'function') window.openConversation(P.PID, chat.csid, chat.sid, false);
}

function cleanup() {
  if (!_used) return;
  _used = false;
  _blockedSid = '';
  clearPracticeChats(window.LearnPractice.PID);
}

const POPOUT_COPY = {
  window: 'Pop Out puts one chat in its own window, beside the rest. Press Pop Out in the chat header. If your browser blocks it, allow pop-ups for this site and press it again.',
  phone: 'A screen this narrow has no Pop Out button, so no second window opens here. On a wider screen it sits in the chat header. To finish, open Sage’s chat again.',
  blocked: 'Your browser blocked the window, so nothing opened. Allow pop-ups for this site and press Pop Out again. Or open the other chat to finish without a second window.',
};

export const moreChatsLesson = {
  id: 'more-chats-v1', version: 1,
  conversationView: true,
  title: 'More than one chat',
  get subtitle() {
    return viewCopy('Keep several chats in one project, each with its own agent.',
      'Keep a Main chat and separate threads with one agent.');
  },
  meta: '3 actions · Practice only',
  chip: 'Start more chats practice',
  get offer() {
    return viewCopy('Run two chats side by side, each with its own agent, all in practice. Want to try?',
      'Keep a Main chat and a separate thread going with one agent, all in practice. Want to try?');
  },
  get done() {
    return viewCopy('One project, two chats, each with its own agent and messages. ',
      'Robin has one Main chat and a separate thread. ')
      + (_popped ? 'One now has its own window, which closes when you leave practice. ' : 'No second window was opened here. ')
      + 'Your real projects are untouched.';
  },
  backLabel: 'Back to the project', returnLabel: 'Return to the project', surfaceKey: 'more-chats',
  leftMsg: 'You left the lesson’s window. Your progress is saved.',
  get rewindMsg() {
    return viewCopy('The second chat is no longer there, so let’s start it again.',
      'Start a thread with Robin to continue in this view.');
  },
  steps: [
    {
      id: 'second', short: 'Start a second chat',
      get copy() {
        if (threaded()) return 'Robin has one Main chat. Press New thread, then Send to start a separate conversation with Robin.';
        if (_second(window.LearnPractice)) return '';
        return 'This project already has a chat with Robin. Start another: press New conversation, '
          + (_phone() ? 'tap Change, choose Sage under Persona, tap Done' : 'choose Sage under Persona')
          + ', then send the message.';
      },
      get ack() { return viewCopy('Two chats now, each with its own agent.', 'Robin now has a separate thread.'); },
      nudge: true, needsSurface: true,
      get fallback() {
        return !threaded() && _second(window.LearnPractice) ? { label: 'Open Sage’s chat' } : undefined;
      },
    },
    {
      id: 'switch', short: 'Switch between them',
      get copy() {
        if (threaded()) return 'Press Back to Main. The thread stays here as a card. Threads lists all of Robin’s threads.';
        return 'Both chats are in the list. Open Robin’s chat to switch back to it.'
          + (_phone() ? ' On a phone, your device’s Back button returns to this list.' : '');
      },
      get ack() { return viewCopy('Robin’s chat kept its own agent and messages. So did Sage’s.', 'Main and the thread each kept their messages.'); },
      nudge: true, needsSurface: true,
      get fallback() { return threaded() ? undefined : { label: 'Open Robin’s chat' }; },
    },
    {
      id: 'popout',
      get short() { return _mode() === 'window' ? 'Give a chat its own window' : 'No second window here'; },
      get copy() {
        if (!threaded()) return POPOUT_COPY[_mode()];
        if (_phone()) return 'Open the thread card again. On wider screens, Show work opens the chat controls, including Pop Out.';
        if (_blockedSid) return 'Your browser blocked Pop Out. You can finish here with the thread open.';
        return 'Open the thread card, press Show work, then press Pop Out in the chat header.';
      },
      get fallback() { return threaded() || _mode() === 'window' ? undefined : { label: 'Open that chat' }; },
      ack: '', nudge: true, needsSurface: true,
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
};
