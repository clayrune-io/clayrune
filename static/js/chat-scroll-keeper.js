// Keeps a chat where the reader left it while the things around it change size.
//
// Two ways the thread lost its place (Ron, 2026-12-18: every open chat "jumps"
// up a couple of lines, all together):
//   1. refreshModal rebuilds every open window. The thread's scroll was put back
//      before the lines above it ("Tobin is working in…", "report waiting")
//      were, so the browser clamped it against a taller thread. Once they
//      returned, the chat sat that many pixels short of the bottom, often past
//      the 80px auto-follow tolerance, so new text stopped scrolling too.
//   2. In the desktop layout CSS sizes the thread and sizeAgentChat bails, so a
//      line appearing above it, or the message box growing, covered the last
//      lines of a chat that was being read at the bottom.

import { chatSelectionActive } from './chat-selection.js';

const AT_BOTTOM_PX = 8;   // same strict tolerance sizeAgentChat uses

const gapOf = (out) => out.scrollHeight - out.scrollTop - out.clientHeight;
const toBottom = (out) => { out.scrollTop = out.scrollHeight; };

/** Call before a rebuild detaches the thread. Returns the function that puts
 * the reader back, to call once everything around the thread is in place. */
window.captureChatScroll = function(out) {
  if (!out || !out.clientHeight) return () => {};   // hidden: nothing to keep
  const atBottom = gapOf(out) <= AT_BOTTOM_PX;
  const scroll = out.scrollTop;
  const put = () => { if (atBottom) toBottom(out); else out.scrollTop = scroll; };
  return () => {
    if (!out.isConnected) return;
    put();
    // The background strip returns in a microtask, after this. Skip the second
    // pass if anything else (a send, a search hit) has moved the thread since.
    const left = out.scrollTop;
    requestAnimationFrame(() => {
      if (out.isConnected && Math.abs(out.scrollTop - left) < 1) put();
    });
  };
};

/** Follow the thread's own box: when it is resized while read at the bottom,
 * stay at the bottom. Idempotent; the observer lives and dies with the node. */
window.keepChatAtBottom = function(out) {
  if (!out || out._bottomKeeper || typeof ResizeObserver !== 'function') return;
  let atBottom = gapOf(out) <= AT_BOTTOM_PX;
  let height = out.clientHeight;
  out.addEventListener('scroll', () => {
    // A resize also fires scroll when the browser clamps; judge only real ones.
    if (out.clientHeight === height) atBottom = gapOf(out) <= AT_BOTTOM_PX;
  }, { passive: true });
  out._bottomKeeper = new ResizeObserver(() => {
    const now = out.clientHeight;
    if (!now || now === height) return;
    height = now;
    if (atBottom && !chatSelectionActive(out)) toBottom(out);
    else atBottom = gapOf(out) <= AT_BOTTOM_PX;
  });
  out._bottomKeeper.observe(out);
};
