// ── The thin row: one line until tapped (MC-1238, shared since MC-1236) ──────
// What the test-flow row and the background-job row have in common: the
// remembered open/closed choice, the head-line toggle and two formatters. The
// shared look is static/css/test-run-flow-row.css.

const STORE = 'mc.testFlowExpanded';
const MAX_REMEMBERED = 100;

// Storage can be absent or refuse (private mode, sandboxed frame): the choice
// then lives for this page only.
function _stored() {
  try { return JSON.parse(globalThis.sessionStorage?.getItem(STORE) || '[]'); } catch (e) { return []; }
}
const _expanded = new Set(_stored());

export const isExpanded = (key) => _expanded.has(key);

export function setExpanded(key, on) {
  if (on) _expanded.add(key); else _expanded.delete(key);
  try {
    globalThis.sessionStorage?.setItem(STORE, JSON.stringify([..._expanded].slice(-MAX_REMEMBERED)));
  } catch (e) { console.warn('[thin-row] could not remember the row state', e); }
}

export function duration(sec) {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

export const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

/** `dom` = { root, key, toggle, body, chevron }. */
export function applyThinView(dom) {
  const full = isExpanded(dom.key);
  dom.root.dataset.view = full ? 'full' : 'thin';
  dom.body.hidden = !full;
  dom.toggle.setAttribute('aria-expanded', full ? 'true' : 'false');
  dom.chevron.textContent = full ? '▾' : '▸';
}

export function bindThinToggle(dom) {
  dom.toggle.addEventListener('click', () => {
    setExpanded(dom.key, !isExpanded(dom.key));
    applyThinView(dom);
    // The row is often the last line of a chat: keep what was just opened in view.
    dom.root.scrollIntoView?.({ block: 'nearest' });
  });
}
