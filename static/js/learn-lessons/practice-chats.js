// ── Learn: helpers for lessons that use practice chats ───────────────────────
// Shared by the lessons that show chats. The chats themselves live in
// learn-practice-main-agent.js; these touch only what the page holds about them.

import { inPane } from './in-pane.js';

export const REPLY_MARK = 'no model ran';   // in the practice reply

// The first of `selectors` that is actually on screen inside `root`.
export function firstShown(root, dom, ...selectors) {
  for (const sel of selectors) {
    const el = dom.qa(sel, root).find((n) => dom.measurable(n));
    if (el) return el;
  }
  return null;
}

// The chat's row in the list; on a phone inside a chat there is no list on
// screen, so the bubble's own button is the target.
export function rowTarget(ctx, win, chat) {
  const { S, P, step: st, dom } = ctx;
  const row = firstShown(win.element, dom, `.conv-row[data-mcsid="${chat.sid}"]`);
  if (row) return { ...inPane(row, S.runId + ':' + st.id), direct: true };
  const btn = dom.q('#lrn-bubble [data-lrn="fallback"]');
  return btn && P ? { el: btn } : { error: 'missing' };
}

// The chat's output when it is on screen in the frontmost window with its
// practice reply drawn, else null.
export function chatOutput(P, dom, sid) {
  const out = document.getElementById('agent-output-' + sid);
  if (!out || !dom.modalFront(P.PID) || !dom.measurable(out)) return null;
  return out.textContent.includes(REPLY_MARK) ? out : null;
}

export const cachedStatus = (sid) => (typeof agentStatusCache !== 'undefined' ? agentStatusCache[sid] : null);

// Practice has no live stream, so the open chat never hears its reply: read the
// chat's record and redraw it, the way a finished turn would.
export function deliverReply({ S, P }) {
  const sid = typeof activeAgentTab !== 'undefined' ? activeAgentTab[P.PID] : '';
  if (S.reading || !P.mainAgent.sessions().some((s) => s.sid === sid)) return;
  const out = document.getElementById('agent-output-' + sid);
  if (!out || out.textContent.includes(REPLY_MARK)) return;
  S.reading = true;
  Promise.resolve(window.fetchAgentStatus(P.PID)).then(() => {
    window._repaintAgentOutput(sid);
    if (typeof window.refreshModalById === 'function') window.refreshModalById(P.PID);
  }).catch((e) => console.warn('[learn] could not read the practice chat:', e))
    .finally(() => { S.reading = false; });
}

// Forget every page-side trace of the practice project's chats.
export function clearPracticeChats(pid) {
  if (typeof agentHistory !== 'undefined') {
    for (let i = agentHistory.length - 1; i >= 0; i--) {
      if (agentHistory[i].projectId !== pid) continue;
      if (typeof agentStatusCache !== 'undefined') delete agentStatusCache[agentHistory[i].sessionId];
      delete agentOutputBuffers[agentHistory[i].sessionId];
      delete agentServerLines[agentHistory[i].sessionId];
      // A draft left in a practice chat would refill the next run's box.
      if (typeof textareaValues !== 'undefined') delete textareaValues['agent-followup-' + agentHistory[i].sessionId];
      agentHistory.splice(i, 1);
    }
  }
  if (typeof activeAgentTab !== 'undefined') delete activeAgentTab[pid];
  if (typeof agentConvNew !== 'undefined') delete agentConvNew[pid];
  if (typeof conversationsCache !== 'undefined') delete conversationsCache[pid];
  if (typeof agentLogCache !== 'undefined') delete agentLogCache[pid];
  // The composer's Persona pick and phone options sheet live in conversation.js.
  if (typeof window.clearPendingCharacter === 'function') window.clearPendingCharacter(pid);
  if (typeof window.closeComposerSheet === 'function') window.closeComposerSheet(pid);
}
