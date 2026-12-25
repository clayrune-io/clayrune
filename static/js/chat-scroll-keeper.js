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

const NEARBY = 6;         // rows a line may shift by when a thread is replayed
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

/** Call before a thread is cleared and replayed. Returns the function that puts
 * the line being read back at the same height on screen, or null when nobody is
 * reading (hidden, or not placed yet).
 *
 * `grewAbove`: earlier lines are about to be added on top. The same line then
 * sits as far from the END as before; otherwise as far from the start. */
window.holdReaderPlace = function(out, grewAbove) {
  if (!out || !out.clientHeight || !out.dataset.scrollInitialized) return null;
  const box = out.getBoundingClientRect().top;
  const kids = [...out.children];
  // Lines on screen, top one first. More than one, because replaying can change
  // a line itself: a date or a speaker's name moves up to the lines added above.
  const lines = [];
  for (let i = 0; i < kids.length && lines.length < 12; i++) {
    const k = kids[i], r = k.getBoundingClientRect();
    if (r.bottom <= box + 1 || k.matches('.chat-date-divider, .rollover-load-part')) continue;
    const text = k.textContent;
    if (text.trim()) lines.push({ text, y: r.top - box, at: i, fromEnd: kids.length - i });
  }
  const scroll = out.scrollTop, height = out.scrollHeight;
  return () => {
    const now = [...out.children];
    // The same words can appear further up (a loaded part may repeat lines), so
    // only a copy near the old position counts as the same line.
    const find = (l) => {
      const want = grewAbove ? now.length - l.fromEnd : l.at;
      for (let off = 0; off <= NEARBY; off++) {
        for (const i of [want - off, want + off]) if (now[i] && now[i].textContent === l.text) return now[i];
      }
      return null;
    };
    for (const l of lines) {
      const k = find(l);
      if (!k) continue;
      out.scrollTop += k.getBoundingClientRect().top - out.getBoundingClientRect().top - l.y;
      return;
    }
    out.scrollTop = grewAbove ? scroll + out.scrollHeight - height : scroll;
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
