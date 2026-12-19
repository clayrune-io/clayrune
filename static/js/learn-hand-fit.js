// ── Learn: keep the pointing hand on screen ──────────────────────────────────
// The hand is drawn with its fingertip on the target and its body below and to
// the right. Next to the right or bottom edge that body would be cut off, so the
// hand is mirrored there (the fingertip is the transform origin in app.css, so a
// mirrored hand still points at the same spot). Where neither way round fits,
// the fingertip is nudged in by the few pixels that keep the hand whole.
//
// `size` is the hand's box and fingertip: { w, h, tipX, tipY }. A flip is
// { sx, sy }, each 1 or -1, decided once for every point of one gesture so the
// hand never turns over halfway through a drag.

const viewport = () => ({ w: window.innerWidth, h: window.innerHeight });

export function handFlip(points, size, view = viewport()) {
  const over = (v, after, max) => v + after > max;
  const room = (v, after) => v - after >= 0;
  const right = size.w - size.tipX, below = size.h - size.tipY;
  return {
    sx: points.some((p) => over(p.x, right, view.w)) && points.every((p) => room(p.x, right)) ? -1 : 1,
    sy: points.some((p) => over(p.y, below, view.h)) && points.every((p) => room(p.y, below)) ? -1 : 1,
  };
}

export function fitTip(tip, flip, size, view = viewport()) {
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const beforeX = flip.sx > 0 ? size.tipX : size.w - size.tipX;
  const beforeY = flip.sy > 0 ? size.tipY : size.h - size.tipY;
  return {
    x: clamp(tip.x, beforeX, view.w - (size.w - beforeX)),
    y: clamp(tip.y, beforeY, view.h - (size.h - beforeY)),
  };
}
