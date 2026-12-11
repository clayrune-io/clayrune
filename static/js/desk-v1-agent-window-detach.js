// A Desk chat starts docked on the agent bar and follows it. Once the person drags
// it anywhere but back onto the bar it is DETACHED: a free window whose geometry is
// in viewport pixels, remembered, and independent of where the Desk sits. Before
// this, every layout pass re-derived the chat's spot from the bar's rect and every
// drag was limited to stay above the bar, so the chat was bound to the Desk window.
// desk-v1-agent-window.js owns the window; this module owns only the geometry rules.

// Same limits the shared drag handler (interactions.js) applies while dragging, so a
// drop is never moved again by the layout pass that follows it.
const KEEP_LEFT = 100; // px of the window that must stay on screen sideways
const KEEP_TOP = 50; // px of the header that must stay on screen at the bottom
const DOCK_SLACK = 2; // a drop this close to the bar's top edge docks again

const clamp = (value, lo, hi) => Math.max(lo, Math.min(hi, value));

// A remembered top is what detaches it: a docked chat has none, it takes the bar's.
export const isDetached = (geometry) => typeof geometry.top === 'number';

// The window's box for a detached chat, in viewport pixels.
export function frameFor(geometry, vw, vh) {
  const width = clamp(geometry.width || 420, 240, vw);
  const height = clamp(geometry.height || vh * .58, 120, vh);
  return {
    width, height,
    left: clamp(geometry.left ?? 0, 0, Math.max(0, vw - KEEP_LEFT)),
    top: clamp(geometry.top ?? 0, 0, Math.max(0, vh - KEEP_TOP)),
  };
}

// What to remember after the window was moved by hand: a drop flush on the bar docks
// it again (it keeps its sideways spot), anywhere else detaches it.
export function afterMove({ left, top, height, barTop }) {
  const docked = Math.abs(top + height - barTop) <= DOCK_SLACK;
  return { left, top: docked ? null : top };
}
