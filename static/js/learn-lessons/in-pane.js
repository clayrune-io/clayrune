// ── Learn: a target inside a scrolling pane ──────────────────────────────────
// Shared by the lesson modules. A target is scrolled to once per step (`key`).
// If the user scrolls it away afterwards the pane itself is the target, so a
// lesson never fights their scrolling or reports a control as missing.

export function inPane(el, key) {
  let pane = el.parentElement;
  while (pane && !(pane.scrollHeight > pane.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(pane).overflowY))) pane = pane.parentElement;
  if (!pane) return { el };
  const seen = () => {
    const r = el.getBoundingClientRect(), b = pane.getBoundingClientRect();
    const mid = r.top + r.height / 2;
    return mid > b.top && mid < b.bottom;
  };
  if (!seen() && el.dataset.lrnScrolled !== key) el.scrollIntoView({ block: 'center', inline: 'nearest' });
  el.dataset.lrnScrolled = key;
  return { el: seen() ? el : pane };
}
