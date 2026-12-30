// ── Keyboard and screen-reader access to the project window's chat list ──────
// MC-1288. The rows (chats, people, topics) are divs with an onclick, so no key
// could reach them. The list is one Tab stop: arrows / Home / End move between
// rows, Enter and Space open, and the current row's own buttons follow it in
// the Tab order. Nothing here renders rows; it decorates whatever the list
// renderers put on screen, again after each rebuild.
//
// A row holds buttons, and a button may not contain buttons, so the thing that
// takes focus is the row's text block (.conv-main; the name alone on a Channel
// row, whose text block holds the un-hire button). Its click bubbles to the
// row's own onclick.

const LISTS = '.agent-rail-list, .conv-list-scroll';
const ROWS = '.conv-row, .rail-topic';

const openerOf = row => row.matches('.rail-topic') ? row
  : row.querySelector(row.matches('.channel-row') ? '.conv-name' : '.conv-main');

// Attribute that names a row across rebuilds.
const keyOf = row => row.dataset.charKey ? `p:${row.dataset.charKey}`
  : row.matches('.rail-topic') ? `t:${row.getAttribute('onclick')}`
  : `c:${row.dataset.csid}|${row.dataset.mcsid}`;

const shown = row => row.getClientRects().length > 0;
const rowsOf = list => [...list.querySelectorAll(ROWS)].filter(openerOf);
const scopeOf = list => list.closest('.modal-window')?.dataset.modalId || '';

// The row that holds each list's Tab stop, by key; survives a rebuild.
const stops = new Map();   // modal id -> row key
// Where keyboard focus was in a list, so a rebuild can put it back.
let held = null;           // {scope, key, index, button, el}

function set(el, name, value) {
  if (value == null) { if (el.hasAttribute(name)) el.removeAttribute(name); }
  else if (el.getAttribute(name) !== value) el.setAttribute(name, value);
}

const text = (row, sel) => row.querySelector(sel)?.textContent.trim() || '';

function nameOf(row) {
  if (row.matches('.rail-topic')) {
    return [text(row, '.rail-topic-title'), text(row, '.rail-topic-meta')].filter(Boolean).join(', ');
  }
  // The title is the name's own text; its dot and icons are elements.
  const title = text(row, '.conv-label') || [...(row.querySelector('.conv-name')?.childNodes || [])]
    .filter(n => n.nodeType === Node.TEXT_NODE).map(n => n.textContent).join('').trim();
  const channel = row.matches('.channel-row');
  return [
    title,
    text(row, channel ? '.conv-sub' : '.conv-who'),
    row.querySelector('.conv-inc-icon') ? 'incognito' : '',
    text(row, '.conv-offrecord-tag'),
    text(row, '.conv-readonly-tag'),
    text(row, '.conv-helpers') && `${text(row, '.conv-helpers').replace('+', '')} helpers working`,
    text(row, '.conv-time'),
  ].filter(Boolean).join(', ');
}

function setStop(list, current) {
  for (const row of rowsOf(list)) {
    const tab = row === current ? '0' : '-1';
    set(openerOf(row), 'tabindex', tab);
    for (const b of row.querySelectorAll('button')) set(b, 'tabindex', tab);
  }
  if (current) stops.set(scopeOf(list), keyOf(current));
}

function sync(list) {
  const rows = rowsOf(list);
  if (!rows.length) return;
  for (const row of rows) {
    const opener = openerOf(row);
    set(opener, 'role', 'button');
    set(opener, 'aria-label', nameOf(row));
    set(opener, 'aria-current', row.matches('.active') ? 'true' : null);
    set(opener, 'aria-expanded', row.getAttribute('aria-expanded'));
    set(opener, 'aria-disabled', row.getAttribute('aria-disabled'));
  }
  // A list that is not on screen yet still needs a stop for when it is.
  const visible = rows.filter(shown);
  const pool = visible.length ? visible : rows;
  const key = stops.get(scopeOf(list));
  setStop(list, pool.find(r => keyOf(r) === key)
    || pool.find(r => r.matches('.active')) || pool[0]);
}

function focusRow(row, button) {
  const target = (button && row.querySelector(`button.${button}`)) || openerOf(row);
  setStop(row.closest(LISTS), row);
  target.focus({ preventScroll: true });
  row.scrollIntoView({ block: 'nearest' });
}

// A rebuild threw away the focused node: focus lands on <body>. Put it back on
// the same row, or, if that row is gone (hidden), on the one now in its place.
function restore() {
  if (!held || held.el.isConnected) return;
  const at = document.activeElement;
  if (at && at !== document.body) return;
  for (const list of document.querySelectorAll(LISTS)) {
    if (scopeOf(list) !== held.scope) continue;
    const rows = rowsOf(list).filter(shown);
    if (!rows.length) continue;
    const same = rows.find(r => keyOf(r) === held.key);
    const row = same || rows[Math.min(held.index, rows.length - 1)];
    focusRow(row, same ? held.button : '');
    return;
  }
}

document.addEventListener('focusin', (e) => {
  const row = e.target.closest?.(ROWS);
  const list = row?.closest(LISTS);
  if (!list) { held = null; return; }
  setStop(list, row);
  // Only a keyboard user's place is worth restoring: moving focus back after a
  // tap or a click would draw a ring nobody asked for.
  held = e.target.matches(':focus-visible') ? {
    scope: scopeOf(list), key: keyOf(row), el: e.target,
    index: rowsOf(list).filter(shown).indexOf(row),
    button: e.target.tagName === 'BUTTON' ? e.target.classList[0] : '',
  } : null;
});
document.addEventListener('pointerdown', () => { held = null; }, true);

document.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
  const row = e.target.closest?.(ROWS);
  const list = row?.closest(LISTS);
  if (!list) return;
  if (e.key === 'Enter' || e.key === ' ') {
    // A row's own button handles its own keys.
    if (e.target !== openerOf(row)) return;
    e.preventDefault();
    if (!e.repeat) e.target.click();
    return;
  }
  const rows = rowsOf(list).filter(shown);
  const i = rows.indexOf(row);
  const next = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1 }[e.key];
  if (next === undefined) return;
  e.preventDefault();
  if (rows[next]) focusRow(rows[next]);
});

// The list is rebuilt, filtered and patched in place by several renderers.
const touchesList = m => m.target.closest?.(LISTS)
  || [...m.addedNodes].some(n => n.nodeType === 1 && (n.matches(LISTS) || n.querySelector(LISTS)));

const layer = document.getElementById('modal-layer');
if (layer) {
  new MutationObserver((mutations) => {
    if (!mutations.some(touchesList)) return;
    try {
      document.querySelectorAll(LISTS).forEach(sync);
      restore();
    } catch (e) { console.error('[chat-list-keys] sync failed', e); }
  }).observe(layer, { subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'style'] });
  document.querySelectorAll(LISTS).forEach(sync);
}
