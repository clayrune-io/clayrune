// ── Drag-and-drop grid reordering ────────────────────────────────────────────

let dragState = null;

function trimTrailingNulls() {
  while (projectOrder.length > 0 && projectOrder[projectOrder.length - 1] === null) projectOrder.pop();
}

function persistGridOrder() {
  localStorage.setItem(_orderKey, JSON.stringify(projectOrder));
  // Only persist to server from desktop — mobile layout is local-only
  if (!_isMobileDevice) {
    fetch(API_BASE + '/api/projects/order', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({order: projectOrder})
    }).catch(() => {});
  }
}

function getSlotIndexAtPoint(clientX, clientY) {
  const col = document.getElementById('projects-col');
  const colRect = col.getBoundingClientRect();
  const children = col.children;
  if (children.length === 0) return -1;
  const firstRect = children[0].getBoundingClientRect();
  const cellW = firstRect.width;
  const cellH = firstRect.height;
  const gap = parseFloat(getComputedStyle(col).gap) || 16;
  const numCols = Math.max(1, Math.round((colRect.width + gap) / (cellW + gap)));
  const relX = clientX - colRect.left;
  const relY = clientY - colRect.top + col.scrollTop;
  const colIdx = Math.min(numCols - 1, Math.max(0, Math.floor(relX / (cellW + gap))));
  const rowIdx = Math.max(0, Math.floor(relY / (cellH + gap)));
  return rowIdx * numCols + colIdx;
}

function ensureSlotsUpTo(targetSlot) {
  const col = document.getElementById('projects-col');
  while (col.children.length <= targetSlot) {
    const spacer = document.createElement('div');
    spacer.className = 'grid-spacer';
    spacer.dataset.slot = col.children.length;
    col.appendChild(spacer);
  }
}

function startTileDrag(card, clientX, clientY) {
  const rect = card.getBoundingClientRect();
  dragState.offsetX = clientX - rect.left;
  dragState.offsetY = clientY - rect.top;
  dragState.started = true;
  card.classList.add('dragging');
  // Create ghost
  const ghost = card.cloneNode(true);
  ghost.classList.remove('dragging');
  ghost.classList.add('drag-ghost');
  ghost.style.width = rect.width + 'px';
  ghost.style.height = rect.height + 'px';
  ghost.style.left = (clientX - dragState.offsetX) + 'px';
  ghost.style.top = (clientY - dragState.offsetY) + 'px';
  document.body.appendChild(ghost);
  dragState.ghost = ghost;
}

function updateTileDrag(clientX, clientY) {
  if (dragState.ghost) {
    dragState.ghost.style.left = (clientX - dragState.offsetX) + 'px';
    dragState.ghost.style.top = (clientY - dragState.offsetY) + 'px';
  }
  const col = document.getElementById('projects-col');
  col.querySelectorAll('.drop-target').forEach(el => el.classList.remove('drop-target'));
  const targetSlot = getSlotIndexAtPoint(clientX, clientY);
  if (targetSlot >= 0) {
    const maxSlot = Math.min(targetSlot, (allProjects.length * 3));
    ensureSlotsUpTo(maxSlot);
    const targetEl = col.children[maxSlot];
    if (targetEl) targetEl.classList.add('drop-target');
    dragState.targetSlot = maxSlot;
  }
}

function endTileDrag() {
  if (!dragState) return;
  const { id: srcId, started, targetSlot, ghost } = dragState;
  dragState = null;
  if (ghost) ghost.remove();
  const col = document.getElementById('projects-col');
  col.querySelectorAll('.drop-target').forEach(el => el.classList.remove('drop-target'));
  col.querySelectorAll('.card').forEach(c => c.classList.remove('dragging'));
  if (!started) return;
  lastDragEnd = Date.now();
  if (targetSlot === undefined || targetSlot < 0) return;
  moveProjectToSlot(srcId, targetSlot);
}

function moveProjectToSlot(srcId, targetSlot) {
  // Remove src from current position
  const srcIdx = projectOrder.indexOf(srcId);
  if (srcIdx !== -1) projectOrder.splice(srcIdx, 1);

  // Remove nulls (compact) then insert at target position, pushing others right
  projectOrder = projectOrder.filter(e => e !== null);
  const insertAt = Math.min(targetSlot, projectOrder.length);
  projectOrder.splice(insertAt, 0, srcId);

  trimTrailingNulls();
  persistGridOrder();
  applyOrder();
  renderProjects();
}

function compactGrid() {
  projectOrder = projectOrder.filter(e => e !== null);
  persistGridOrder();
  applyOrder();
  renderProjects();
}

// Mouse events
document.getElementById('projects-col').addEventListener('mousedown', (e) => {
  const card = e.target.closest('.card');
  if (!card) return;
  if (e.target.closest('button, a, input, select, textarea, [contenteditable]')) return;
  dragState = { id: card.dataset.id, card, startX: e.clientX, startY: e.clientY, started: false };
});

document.addEventListener('mousemove', (e) => {
  if (!dragState) return;
  if (!dragState.started) {
    if (Math.abs(e.clientX - dragState.startX) + Math.abs(e.clientY - dragState.startY) < 8) return;
    startTileDrag(dragState.card, e.clientX, e.clientY);
  }
  updateTileDrag(e.clientX, e.clientY);
});

document.addEventListener('mouseup', () => endTileDrag());

// Touch events — long-press (300ms) required to start tile drag
// This prevents conflicts with scroll, pinch-to-zoom, and swipe gestures
let tileLongPressTimer = null;

function cancelTileLongPress() {
  if (tileLongPressTimer) { clearTimeout(tileLongPressTimer); tileLongPressTimer = null; }
}

document.getElementById('projects-col').addEventListener('touchstart', (e) => {
  cancelTileLongPress();
  if (e.touches.length > 1) return;  // multi-finger = pinch, ignore
  const card = e.target.closest('.card');
  if (!card) return;
  if (e.target.closest('button, a, input, select, textarea')) return;
  const t = e.touches[0];
  const startX = t.clientX, startY = t.clientY;
  tileLongPressTimer = setTimeout(() => {
    tileLongPressTimer = null;
    dragState = { id: card.dataset.id, card, startX, startY, started: false, isTouch: true };
    // Visual feedback: slight scale
    card.style.transform = 'scale(0.97)';
    card.style.transition = 'transform 0.1s';
    setTimeout(() => { card.style.transform = ''; card.style.transition = ''; }, 200);
  }, 300);
}, { passive: true });

document.addEventListener('touchmove', (e) => {
  // Cancel long-press if finger moves before timer fires
  if (tileLongPressTimer) {
    const t = e.touches[0];
    cancelTileLongPress();  // any movement cancels — let browser handle scroll/pinch
    return;
  }
  if (!dragState || !dragState.isTouch) return;
  const t = e.touches[0];
  if (!dragState.started) {
    if (Math.abs(t.clientX - dragState.startX) + Math.abs(t.clientY - dragState.startY) < 12) return;
    e.preventDefault();
    startTileDrag(dragState.card, t.clientX, t.clientY);
  }
  if (dragState.started) {
    e.preventDefault();
    updateTileDrag(t.clientX, t.clientY);
  }
}, { passive: false });

document.addEventListener('touchend', () => { cancelTileLongPress(); endTileDrag(); });

// ── Conversation-row long-press → delete (mobile) ───────────────────────────
// Press-and-hold a chat row for 550ms to delete it (confirm dialog). A normal
// tap (released before the timer, or any finger movement) still opens the chat.
// Delegated on document so it survives the list's frequent innerHTML rebuilds.
let convLongPressTimer = null;
let convLongPressFired = false;
function cancelConvLongPress() {
  if (convLongPressTimer) { clearTimeout(convLongPressTimer); convLongPressTimer = null; }
}
document.addEventListener('touchstart', (e) => {
  cancelConvLongPress();
  convLongPressFired = false;
  if (e.touches.length > 1) return;
  const row = e.target.closest('.conv-row');
  if (!row) return;
  if (e.target.closest('button, a, input, textarea')) return;  // let ✕/hide work
  const oc = row.getAttribute('onclick') || '';
  const m = oc.match(/openConversation\('([^']*)','([^']*)'/);
  if (!m) return;
  const projectId = m[1], csid = m[2];
  const label = (row.querySelector('.conv-name') || {}).textContent || '';
  convLongPressTimer = setTimeout(() => {
    convLongPressTimer = null;
    convLongPressFired = true;   // suppress the click that follows touchend
    if (navigator.vibrate) { try { navigator.vibrate(15); } catch (_) {} }
    if (typeof promptDeleteConversation === 'function') promptDeleteConversation(projectId, csid, label);
  }, 550);
}, { passive: true });
document.addEventListener('touchmove', () => { cancelConvLongPress(); }, { passive: true });
document.addEventListener('touchend', () => { cancelConvLongPress(); }, { passive: true });
// Capture-phase click swallow: after a long-press fired, kill the row's tap-open
// so deleting doesn't also open the chat.
document.addEventListener('click', (e) => {
  if (convLongPressFired && e.target.closest('.conv-row')) {
    e.preventDefault(); e.stopPropagation();
  }
  convLongPressFired = false;
}, true);

// ── Modal drag-to-move (multi-modal) ────────────────────────────────────────

// ── Aero-Snap engine ────────────────────────────────────────────────────────
// Drag a modal near a viewport edge / corner → translucent preview shows the
// target zone → release commits the snap. Dragging a snapped modal more than
// SNAP_UNSNAP_THRESHOLD px restores it to its pre-snap geometry and lets it
// follow the cursor. Mobile (< 961px) is full-screen-by-CSS and skipped.

const SNAP_TRIGGER = 24;                 // px from screen edge to activate a zone
const SNAP_UNSNAP_THRESHOLD = 24;        // px dragged before a snapped modal pops free

// Live workspace rect = viewport minus the page header and the sidebar.
// Sidebar width is pinned to its BASE (collapsed) value — not the live
// getBoundingClientRect — so transient `:hover` expansion (52 → 220 px)
// doesn't shift the snap target out from under the cursor mid-drag. If the
// user explicitly toggles `.sidebar.expanded`, we honor that as the new base.
function _workspaceRect() {
  const headerEl = document.querySelector('.header') || document.querySelector('.mc-app-bar');
  const headerH = headerEl ? headerEl.getBoundingClientRect().height : 48;
  const sidebar = document.querySelector('.sidebar');
  let sidebarW = 0;
  if (sidebar && getComputedStyle(sidebar).display !== 'none') {
    if (sidebar.classList.contains('expanded')) {
      sidebarW = sidebar.getBoundingClientRect().width;
    } else {
      const baseW = parseFloat(
        getComputedStyle(document.documentElement).getPropertyValue('--sidebar-w'));
      sidebarW = baseW || 52;
    }
  }
  return {
    left: sidebarW,
    top: headerH,
    width: Math.max(0, window.innerWidth - sidebarW),
    height: Math.max(0, window.innerHeight - headerH),
  };
}

function _snapEnabled() {
  return !_isMobileDevice && window.innerWidth > 960;
}

// Compute the rect that zone `id` should occupy within the current workspace.
function _zoneRect(zoneId) {
  const w = _workspaceRect();
  const halfW = Math.round(w.width / 2);
  const halfH = Math.round(w.height / 2);
  const thirdW = Math.round(w.width / 3);
  switch (zoneId) {
    // Maximize covers the ENTIRE viewport — over the top app bar and the
    // sidebar rail — for a true full-screen. (The half/quarter/third zones
    // still respect the workspace rect below.) Pairs with the .is-maximized
    // CSS that squares the corners and raises the modal-layer above the
    // sidebar (z-400) so nothing paints over the maximized window.
    case 'full':         return { left: 0,                  top: 0,             width: window.innerWidth,   height: window.innerHeight };
    case 'left-half':    return { left: w.left,             top: w.top,         width: halfW,               height: w.height };
    case 'right-half':   return { left: w.left + halfW,     top: w.top,         width: w.width - halfW,     height: w.height };
    case 'top-half':     return { left: w.left,             top: w.top,         width: w.width,             height: halfH };
    case 'bottom-half':  return { left: w.left,             top: w.top + halfH, width: w.width,             height: w.height - halfH };
    case 'tl-quarter':   return { left: w.left,             top: w.top,         width: halfW,               height: halfH };
    case 'tr-quarter':   return { left: w.left + halfW,     top: w.top,         width: w.width - halfW,     height: halfH };
    case 'bl-quarter':   return { left: w.left,             top: w.top + halfH, width: halfW,               height: w.height - halfH };
    case 'br-quarter':   return { left: w.left + halfW,     top: w.top + halfH, width: w.width - halfW,     height: w.height - halfH };
    case 'left-third':   return { left: w.left,             top: w.top,         width: thirdW,              height: w.height };
    case 'center-third': return { left: w.left + thirdW,    top: w.top,         width: thirdW,              height: w.height };
    case 'right-third':  return { left: w.left + 2*thirdW,  top: w.top,         width: w.width - 2*thirdW,  height: w.height };
    default: return null;
  }
}

// Map pointer position (x,y) to a snap zone, or null if not inside any.
// Detection uses VIEWPORT edges (0, 0, innerWidth, innerHeight) — not the
// workspace rect — so the cursor naturally crossing into the sidebar strip
// or above the page header (as it must, to drag to a screen edge) still
// triggers a snap. The zone TARGET is computed by _zoneRect against the
// workspace rect, so the modal lands inside the page chrome.
// Layout: a 24×24 px square in each corner triggers a quarter; a 24 px strip
// along each edge (outside the corners) triggers a half / maximize. There's
// intentionally no bottom-edge full-width snap (matches Aero / Windows).
function _zoneFromPointer(x, y) {
  if (x < -8 || x > window.innerWidth + 8) return null;
  if (y < -8 || y > window.innerHeight + 8) return null;
  const nearTop    = y <= SNAP_TRIGGER;
  const nearBottom = y >= window.innerHeight - SNAP_TRIGGER;
  const nearLeft   = x <= SNAP_TRIGGER;
  const nearRight  = x >= window.innerWidth - SNAP_TRIGGER;
  if (nearTop && nearLeft)     return 'tl-quarter';
  if (nearTop && nearRight)    return 'tr-quarter';
  if (nearBottom && nearLeft)  return 'bl-quarter';
  if (nearBottom && nearRight) return 'br-quarter';
  if (nearTop)    return 'full';        // top edge → maximize
  if (nearLeft)   return 'left-half';
  if (nearRight)  return 'right-half';
  return null;                          // bottom edge alone: no snap
}

let _snapPreviewEl = null;
function _ensureSnapPreview() {
  if (_snapPreviewEl && document.body.contains(_snapPreviewEl)) return _snapPreviewEl;
  _snapPreviewEl = document.createElement('div');
  _snapPreviewEl.className = 'mc-snap-preview';
  document.body.appendChild(_snapPreviewEl);
  return _snapPreviewEl;
}
function _drawSnapPreview(zoneId) {
  const el = _ensureSnapPreview();
  const r = _zoneRect(zoneId);
  if (!r) { _clearSnapPreview(); return; }
  el.style.left = r.left + 'px';
  el.style.top = r.top + 'px';
  el.style.width = r.width + 'px';
  el.style.height = r.height + 'px';
  el.classList.add('visible');
}
function _clearSnapPreview() {
  if (!_snapPreviewEl) return;
  _snapPreviewEl.classList.remove('visible');
}

// A maximized (fullscreen) modal must paint OVER the sidebar rail, which sits
// at z-400 — above the modal-layer's z-300. We can't beat that from inside the
// layer's stacking context, so we raise the whole layer via a body class while
// any visible modal is maximized, and drop it back otherwise. Recomputed from
// live DOM state so close / minimize / restore all converge without each having
// to know about maximize.
function _syncMaximizedBodyClass() {
  let any = false;
  for (const e of openModals.values()) {
    const el = e && e.element;
    if (el && el.classList.contains('is-maximized')
        && !el.classList.contains('minimized')) { any = true; break; }
  }
  document.body.classList.toggle('mc-modal-maximized', any);
}
window._syncMaximizedBodyClass = _syncMaximizedBodyClass;

// Apply a snap zone to a modal window. Captures pre-snap geometry on the
// first snap so unSnap can restore it. Persists snap + preSnap in
// mc_modal_prefs and the open-modals snapshot for restore-on-reload.
function applySnap(modalId, zoneId) {
  if (!_snapEnabled()) return;
  const entry = openModals.get(modalId);
  if (!entry) return;
  const win = entry.element;
  const content = win.querySelector('.modal-content');
  if (!content) return;
  const r = _zoneRect(zoneId);
  if (!r) return;

  // Capture pre-snap geometry the first time we snap (so unsnap restores).
  if (!entry.snap) {
    const cr = win.getBoundingClientRect();
    entry.preSnap = {
      left: Math.round(cr.left),
      top: Math.round(cr.top),
      width: content.offsetWidth,
      height: content.offsetHeight,
    };
  }
  entry.snap = zoneId;
  win.classList.add('is-snapped');
  win.classList.toggle('is-maximized', zoneId === 'full');
  _syncMaximizedBodyClass();
  win.style.left = r.left + 'px';
  win.style.top = r.top + 'px';
  content.style.width = r.width + 'px';
  content.style.height = r.height + 'px';

  // Persist (skip for synthetic modals; _setModalPref already guards mobile).
  if (entry.projectId && !modalId.startsWith('__')) {
    _setModalPref(entry.projectId, {
      snap: zoneId,
      preSnap: entry.preSnap,
      // Don't overwrite width/height — those are the user-resized "free" size.
    });
  }
  _saveOpenModalsSnapshot();
  _syncMaximizeBtn(modalId);
}

// (The modal "pin" toggle was removed — by the time the desktop header cleanup
// landed, the only thing it still collapsed was the status/time-ago row, and
// that row is gone too. The header is now permanently in its compact form.)

// Restore a snapped modal to its pre-snap geometry. If preSnap is missing
// (shouldn't happen, but defensive), center the modal at its previous size.
function unSnap(modalId) {
  const entry = openModals.get(modalId);
  if (!entry || !entry.snap) return;
  const win = entry.element;
  const content = win.querySelector('.modal-content');
  const ps = entry.preSnap;
  if (ps && content) {
    win.style.left = ps.left + 'px';
    win.style.top = ps.top + 'px';
    content.style.width = ps.width + 'px';
    content.style.height = ps.height + 'px';
  }
  entry.snap = null;
  entry.preSnap = null;
  win.classList.remove('is-snapped');
  win.classList.remove('is-maximized');
  _syncMaximizedBodyClass();
  if (entry.projectId && !modalId.startsWith('__')) {
    _setModalPref(entry.projectId, { snap: null, preSnap: null });
  }
  _saveOpenModalsSnapshot();
  _syncMaximizeBtn(modalId);
}
window.unSnap = unSnap;

// ── Maximize / restore button (Windows-style) ───────────────────────────────
// Rides the existing snap machinery: maximize == the 'full' zone (which already
// captures preSnap and persists), restore == unSnap. So a window maximized by
// the button and one dragged to the top edge are the same state, and both
// restore to the same pre-maximize geometry.
function _maxBtnInner(isFull) {
  return isFull
    // Restore: two offset squares.
    ? `<svg width="12" height="12" viewBox="0 0 14 14" fill="none" aria-hidden="true">
         <rect x="1.5" y="4.5" width="8" height="8" rx="1.5" stroke="currentColor" stroke-width="1.3"/>
         <path d="M4.7 4.3V2.8a1.3 1.3 0 0 1 1.3-1.3h5.2a1.3 1.3 0 0 1 1.3 1.3V8a1.3 1.3 0 0 1-1.3 1.3H9.8" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>
       </svg>`
    // Maximize: one square.
    : `<svg width="12" height="12" viewBox="0 0 14 14" fill="none" aria-hidden="true">
         <rect x="2" y="2" width="10" height="10" rx="1.5" stroke="currentColor" stroke-width="1.3"/>
       </svg>`;
}
// Keep the button's icon/tooltip in step with the actual snap state — it can
// change without the button being clicked (drag-to-top-edge, restore-on-reload).
function _syncMaximizeBtn(modalId) {
  const entry = openModals.get(modalId);
  if (!entry) return;
  const btn = entry.element.querySelector('.modal-maximize');
  if (!btn) return;
  const isFull = entry.snap === 'full';
  btn.innerHTML = _maxBtnInner(isFull);
  btn.title = isFull ? 'Restore down' : 'Maximize';
  btn.setAttribute('aria-label', btn.title);
}
function toggleModalMaximize(modalId) {
  if (!_snapEnabled()) return;             // desktop-only, like the snap system
  const entry = openModals.get(modalId);
  if (!entry) return;
  if (entry.snap === 'full') unSnap(modalId);
  else applySnap(modalId, 'full');         // syncs the button itself
}

// ── Multi-modal tile templates (header "Tile" button) ──────────────────────
// Templates are keyed by the count of currently-visible modals. Each template
// is `{ id, label, zones }` — `zones` is an ordered array; the modal with the
// highest zIndex (most-recently focused) goes to zones[0], next to zones[1],
// etc. A template only shows in the popover if its zones.length === modalCount
// (so the user can't half-tile a set; we keep it deterministic).
//
// Extra entries with N+1 zones are added for "primary + leftovers stacked"
// scenarios, but we keep Phase 1 strict-match for simplicity.
const _TILE_TEMPLATES = {
  1: [
    { id: 'full',        label: 'Maximize',          zones: ['full'] },
  ],
  2: [
    { id: '2-h',         label: 'Side by side',      zones: ['left-half', 'right-half'] },
    { id: '2-v',         label: 'Top / bottom',      zones: ['top-half', 'bottom-half'] },
  ],
  3: [
    { id: '3-cols',      label: 'Three columns',     zones: ['left-third', 'center-third', 'right-third'] },
    { id: '3-l-stack',   label: 'Large left + stack',zones: ['left-half', 'tr-quarter', 'br-quarter'] },
    { id: '3-r-stack',   label: 'Stack + large right',zones:['right-half', 'tl-quarter', 'bl-quarter'] },
  ],
  4: [
    { id: '2x2',         label: '2 × 2 quadrants',   zones: ['tl-quarter', 'tr-quarter', 'bl-quarter', 'br-quarter'] },
  ],
};

// Returns visible (non-minimized) project modal entries ordered by zIndex
// descending so the most-recently-focused modal is first.
function _visibleModalsByFocus() {
  const list = [];
  for (const [modalId, entry] of openModals) {
    if (!entry || entry.minimized) continue;
    if (modalId.startsWith('__')) continue;  // skip synthetic (terminal pop-outs, etc.)
    list.push({ modalId, zIndex: entry.zIndex || 0 });
  }
  list.sort((a, b) => b.zIndex - a.zIndex);
  return list.map(x => x.modalId);
}

function _templatesForCount(n) {
  return _TILE_TEMPLATES[n] || [];
}

// Apply a template by id. The N most-recently-focused modals get assigned to
// the template's zones in order. Idempotent — re-applies cleanly even if some
// modals are already snapped.
function tileAllModals(templateId) {
  if (!_snapEnabled()) return;
  const ids = _visibleModalsByFocus();
  const tpl = (_TILE_TEMPLATES[ids.length] || []).find(t => t.id === templateId);
  if (!tpl) return;
  tpl.zones.forEach((zone, i) => {
    if (ids[i]) applySnap(ids[i], zone);
  });
}

// Render a mini-thumbnail of a template by stacking labelled cells in the
// same proportions as their zones. The number on each cell indicates which
// focused modal goes there (1 = most-recently-focused, 2 = next, etc.).
function _renderTileThumbnail(zones) {
  const ws = _workspaceRect();
  if (!ws.width || !ws.height) return '<div class="tile-thumb"></div>';
  const cells = zones.map((zone, i) => {
    const r = _zoneRect(zone);
    if (!r) return '';
    const left = ((r.left - ws.left) / ws.width * 100).toFixed(2);
    const top = ((r.top - ws.top) / ws.height * 100).toFixed(2);
    const w = (r.width / ws.width * 100).toFixed(2);
    const h = (r.height / ws.height * 100).toFixed(2);
    return `<div class="ttb-cell" style="left:${left}%;top:${top}%;width:${w}%;height:${h}%">${i + 1}</div>`;
  }).join('');
  return `<div class="tile-thumb">${cells}</div>`;
}

// Open/close the popover. Renders templates based on the live visible-modal
// count each time it opens — so it always reflects the current state.
function toggleTileModalsPopover(event) {
  if (event) event.stopPropagation();
  const pop = document.getElementById('tile-modals-popover');
  if (!pop) return;
  if (pop.classList.contains('open')) {
    pop.classList.remove('open');
    return;
  }
  const ids = _visibleModalsByFocus();
  const tpls = _templatesForCount(ids.length);
  if (ids.length === 0) {
    pop.innerHTML = '<div class="tmp-empty">No open modals to tile</div>';
  } else if (tpls.length === 0) {
    pop.innerHTML = `<div class="tmp-empty">No tile layout for ${ids.length} modals<br><span style="font-size:11px;opacity:0.7">(supported: 1–4)</span></div>`;
  } else {
    const heading = `<div class="tmp-title">${ids.length} modal${ids.length === 1 ? '' : 's'} open</div>`;
    pop.innerHTML = heading + tpls.map(t => `
      <button class="tile-tpl-btn" onclick="tileAllModals('${t.id}'); toggleTileModalsPopover()">
        ${_renderTileThumbnail(t.zones)}
        <span>${t.label}</span>
      </button>
    `).join('');
  }
  pop.classList.add('open');
}

// Close popover on outside click / Escape
document.addEventListener('click', (e) => {
  const pop = document.getElementById('tile-modals-popover');
  if (!pop || !pop.classList.contains('open')) return;
  if (e.target.closest('#tile-modals-btn')) return;
  pop.classList.remove('open');
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  const pop = document.getElementById('tile-modals-popover');
  if (pop && pop.classList.contains('open')) pop.classList.remove('open');
});

// Re-apply current snap zones after a viewport resize. Debounced so a continuous
// resize drag doesn't thrash. Sidebar hover-expand transitions take ~200ms;
// we listen on `.sidebar mouseleave` separately to recompute once the sidebar
// has settled, avoiding mid-transition jitter.
let _snapResizeTimer = null;
function _reapplyAllSnaps() {
  if (!_snapEnabled()) return;
  for (const [, entry] of openModals) {
    if (entry.snap) {
      const r = _zoneRect(entry.snap);
      if (!r) continue;
      const content = entry.element.querySelector('.modal-content');
      entry.element.style.left = r.left + 'px';
      entry.element.style.top = r.top + 'px';
      if (content) {
        content.style.width = r.width + 'px';
        content.style.height = r.height + 'px';
      }
    }
  }
}
window.addEventListener('resize', () => {
  clearTimeout(_snapResizeTimer);
  _snapResizeTimer = setTimeout(_reapplyAllSnaps, 100);
});
// Sidebar collapses back from 220→52 on mouseleave; recompute after the
// 200ms CSS transition has settled so snapped modals don't sit on stale
// geometry.
document.addEventListener('DOMContentLoaded', () => {
  const sb = document.querySelector('.sidebar');
  if (sb) sb.addEventListener('mouseleave', () => setTimeout(_reapplyAllSnaps, 220));
});

// Purge legacy per-project prompt-history entries (feature removed 2026-05-22).
try {
  for (let i = localStorage.length - 1; i >= 0; i--) {
    const k = localStorage.key(i);
    if (k && k.startsWith('prompt_history_')) localStorage.removeItem(k);
  }
} catch (e) {}

let modalDrag = null;
const modalDragHeader = '.modal-header, [data-modal-drag-handle]';

function modalDragStart(x, y, target) {
  const header = target.closest(modalDragHeader);
  if (!header) return false;
  if (target.closest('input, button, select, textarea, a, label, summary, [role="button"], [contenteditable]')) return false;
  const win = target.closest('.modal-window');
  if (!win) return false;
  // A phone window is a full-screen sheet at 0,0: dragging it can only push it
  // off the right/bottom edge, and the gap beside the title is easy to swipe by
  // accident (MC-1258).
  if (_isMobileDevice || window.innerWidth <= 960) return false;
  if (win.__mcPinPosition && win.querySelector(':scope > .is-maximized, :scope > :fullscreen')) return false;
  // Docked "Pages" surfaces are pinned to the main area — no dragging. Matches
  // the CSS dock allow-list: project chats (non-__) + the primary surfaces.
  if (document.body.classList.contains('surface-pages')) {
    const _id = String(win.dataset.modalId || '');
    const _dockable = win.classList.contains('side-menu-attached') || !_id.startsWith('__') || [
      '__extensions', '__history', '__inbox', '__all_backlog', '__all_social',
      '__scheduler', '__all_hivemind', '__shared_rules', '__processes',
    ].includes(_id);
    if (_dockable) return false;
  }
  const rect = win.getBoundingClientRect();
  const origin = win.__mcPinPosition?.(rect) || { left: 0, top: 0 };
  // Find the modal entry so we can read/clear snap state during the drag.
  let entryRef = null, modalIdRef = null;
  for (const [mid, ent] of openModals) {
    if (ent.element === win) { entryRef = ent; modalIdRef = mid; break; }
  }
  modalDrag = {
    element: win,
    header, origin,
    entry: entryRef,
    modalId: modalIdRef,
    startX: x, startY: y,
    origLeft: rect.left, origTop: rect.top,
    wasSnapped: !!(entryRef && entryRef.snap),
    activeZone: null,
    unsnapped: false,
  };
  header.classList.add('dragging');
  return true;
}

function modalDragMove(x, y) {
  if (!modalDrag) return;
  const dx = x - modalDrag.startX;
  const dy = y - modalDrag.startY;
  if (dx || dy) window.GroupedSideMenu?.detachSubmenuScreen(modalDrag.modalId, true);

  // If we started on a snapped modal, hold position until the user has dragged
  // far enough to "tear it off" — then pop it free at the cursor (Aero-Snap
  // tear-off: the modal recenters on the cursor at its pre-snap size, not its
  // snapped size, so it doesn't visually leap).
  if (modalDrag.wasSnapped && !modalDrag.unsnapped) {
    if (Math.hypot(dx, dy) < SNAP_UNSNAP_THRESHOLD) return;
    const entry = modalDrag.entry;
    const ps = entry && entry.preSnap;
    if (entry) {
      entry.snap = null;
      modalDrag.element.classList.remove('is-snapped');
      modalDrag.element.classList.remove('is-maximized');
      _syncMaximizedBodyClass();
      const content = modalDrag.element.querySelector('.modal-content');
      if (ps && content) {
        content.style.width = ps.width + 'px';
        content.style.height = ps.height + 'px';
      }
      entry.preSnap = null;
      // Tear-off must clear the persisted snap too, else the per-project pref
      // (mc_modal_prefs) re-snaps the modal on every reopen. Mirrors unSnap().
      if (entry.projectId && modalDrag.modalId && !modalDrag.modalId.startsWith('__')) {
        _setModalPref(entry.projectId, { snap: null, preSnap: null });
      }
      _syncMaximizeBtn(modalDrag.modalId);
    }
    // Recenter the un-snapped window under the cursor so it tracks naturally.
    const w = modalDrag.element.offsetWidth;
    const h = modalDrag.element.offsetHeight;
    modalDrag.origLeft = x - w / 2;
    modalDrag.origTop = y - 12;
    modalDrag.startX = x;
    modalDrag.startY = y;
    modalDrag.unsnapped = true;
    return;
  }

  modalDrag.element.style.left = (Math.max(0, Math.min(window.innerWidth - 100, modalDrag.origLeft + dx)) - modalDrag.origin.left) + 'px';
  const bottom = modalDrag.element.__mcBottomLimit?.();
  const topLimit = bottom == null ? window.innerHeight - 50 : bottom - modalDrag.element.offsetHeight;
  modalDrag.element.style.top = (Math.max(0, Math.min(topLimit, modalDrag.origTop + dy)) - modalDrag.origin.top) + 'px';

  // Update snap-zone preview based on cursor position
  if (!modalDrag.element.__mcPinPosition && _snapEnabled()) {
    const zone = _zoneFromPointer(x, y);
    if (zone !== modalDrag.activeZone) {
      modalDrag.activeZone = zone;
      if (zone) _drawSnapPreview(zone); else _clearSnapPreview();
    }
  }
}

function modalDragEnd() {
  if (!modalDrag) return;
  modalDrag.header.classList.remove('dragging');
  const zone = modalDrag.activeZone;
  const modalId = modalDrag.modalId;
  _clearSnapPreview();
  modalDrag = null;
  if (zone && modalId) {
    applySnap(modalId, zone);
  } else {
    _saveOpenModalsSnapshot();
  }
}

function modalMouseDragStart(e) {
  if (e.button === 0 && modalDragStart(e.clientX, e.clientY, e.target)) e.preventDefault();
}
document.getElementById('modal-layer').addEventListener('mousedown', modalMouseDragStart);
document.addEventListener('mousemove', (e) => modalDragMove(e.clientX, e.clientY));
document.addEventListener('mouseup', modalDragEnd);

function modalTouchDragStart(e) {
  if (e.touches.length !== 1) return;
  const t = e.touches[0];
  if (modalDragStart(t.clientX, t.clientY, e.target)) e.preventDefault();
}
document.getElementById('modal-layer').addEventListener('touchstart', modalTouchDragStart, { passive: false });
document.addEventListener('touchmove', (e) => {
  if (!modalDrag) return;
  e.preventDefault();
  modalDragMove(e.touches[0].clientX, e.touches[0].clientY);
}, { passive: false });
document.addEventListener('touchend', modalDragEnd);
document.addEventListener('touchcancel', modalDragEnd);

// ── Agent chat separator drag (resize input area) ───────────────────────────

let chatResize = null;

function separatorDragStart(y, target) {
  const handle = target.closest('.agent-chat-separator');
  if (!handle) return false;
  const chat = handle.closest('.agent-chat');
  const textarea = handle.nextElementSibling?.querySelector('.agent-task-input');
  if (!textarea || !chat) return false;
  const chatH = chat.offsetHeight;
  // Capture the modal+session so we can re-run sizeAgentChat live during the drag.
  const win = chat.closest('.modal-window');
  const sessionId = textarea.id ? textarea.id.replace(/^agent-followup-/, '') : null;
  chatResize = { textarea, chat, win, sessionId, startY: y, origH: textarea.offsetHeight, chatH };
  document.body.style.cursor = 'ns-resize';
  document.body.style.userSelect = 'none';
  return true;
}

function separatorDragMove(y) {
  if (!chatResize) return;
  const dy = chatResize.startY - y;  // drag up = positive = grow textarea
  const maxH = chatResize.chatH - 80;  // leave at least 80px for output + separator
  const newH = Math.max(38, Math.min(maxH, chatResize.origH + dy));
  chatResize.textarea.style.height = newH + 'px';
  // Keep the persisted cache in lock-step with the live drag so any refresh
  // that fires mid-drag (SSE event, status update, etc.) restores the
  // in-progress height instead of snapping back to the default rows="1".
  if (chatResize.textarea.id) {
    textareaHeights[chatResize.textarea.id] = newH + 'px';
  }
  // Re-run the chat geometry pass live. Without this the flex children only
  // recompute when the next periodic refresh fires (SSE tick, status update),
  // which the user sees as the conversation suddenly jumping up by the amount
  // they grew the textarea — the deferred layout finally catching up.
  if (chatResize.win && chatResize.sessionId) {
    sizeAgentChat(chatResize.win, chatResize.sessionId);
  }
}

function separatorDragEnd() {
  if (!chatResize) return;
  document.body.style.cursor = '';
  document.body.style.userSelect = '';
  // Persist the user's drag explicitly so it survives every refresh path,
  // not just refreshModalById's snapshot/restore cycle. Keyed by textarea id
  // (which encodes the session id), shared with refreshModalById's restore loop.
  const ta = chatResize.textarea;
  if (ta && ta.id) {
    const h = ta.style.height || (ta.offsetHeight + 'px');
    textareaHeights[ta.id] = h;
  }
  chatResize = null;
}

document.getElementById('modal-layer').addEventListener('mousedown', (e) => {
  if (separatorDragStart(e.clientY, e.target)) e.preventDefault();
});
document.addEventListener('mousemove', (e) => separatorDragMove(e.clientY));
document.addEventListener('mouseup', separatorDragEnd);

document.getElementById('modal-layer').addEventListener('touchstart', (e) => {
  if (separatorDragStart(e.touches[0].clientY, e.target)) e.preventDefault();
}, { passive: false });
document.addEventListener('touchmove', (e) => {
  if (!chatResize) return;
  e.preventDefault();
  separatorDragMove(e.touches[0].clientY);
}, { passive: false });
document.addEventListener('touchend', separatorDragEnd);

// ── Touch resize for modal windows (mobile) ─────────────────────────────────

let modalTouchResize = null;
const RESIZE_ZONE = 40; // px from bottom-right corner

// Corner drag resize (single finger)
function modalTouchResizeStart(e) {
  if (e.defaultPrevented || modalDrag || chatResize || e.touches.length !== 1) return;
  // Two defects lived here (4th "split screen" recurrence, 2026-10-02, Z Fold):
  //  1. On the phone layout the sheet is full-viewport and its height belongs to
  //     --mc-app-vh (app.css: .modal-content height). The grip is invisible there
  //     (`::after { display:none }`, `resize:none`), yet this zone still claimed the
  //     touch — and its touchmove writes an INLINE px height on .modal-content, which
  //     outranks the var. A thumb that rolled 15px while pressing Send froze the
  //     sheet at keyboard height for good: --mc-app-vh recovered to full, the sheet
  //     did not, and no viewport signal could ever see it.
  //  2. e.preventDefault() on touchstart cancels the synthesized click, so Send —
  //     which sits inside the 40px bottom-right zone once the composer hugs the
  //     edge (82b38155) — silently did nothing whenever the tap landed low-right.
  // So: no corner resize at all on the phone layout, and elsewhere a control under
  // the finger always wins over the zone.
  if (window.innerWidth <= 960) return;
  if (e.target.closest('input, textarea, select, button, a, label, [role="button"], [contenteditable]')) return;
  const modal = e.target.closest('.modal-window');
  const content = modal?.__mcPinPosition ? modal.__mcSizeEl : e.target.closest('.modal-content');
  if (!content) return;
  const t = e.touches[0];
  const rect = content.getBoundingClientRect();
  if (t.clientX < rect.right - RESIZE_ZONE || t.clientY < rect.bottom - RESIZE_ZONE) return;
  e.preventDefault();
  modalTouchResize = { content, startX: t.clientX, startY: t.clientY, origW: content.offsetWidth, origH: content.offsetHeight };
}
document.getElementById('modal-layer').addEventListener('touchstart', modalTouchResizeStart, { passive: false });

// Pinch-to-resize (two fingers anywhere on modal)
let modalPinch = null;

function pinchDist(e) {
  const a = e.touches[0], b = e.touches[1];
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
}

function modalPinchStart(e) {
  if (!e.defaultPrevented && e.touches.length === 2) {
    const modal = e.target.closest('.modal-window');
    const content = modal?.__mcPinPosition ? modal.__mcSizeEl : e.target.closest('.modal-content');
    if (!content || !modal) return;
    e.preventDefault();
    if (modal.__mcPinPosition && modalDrag?.element === modal) modalDragEnd();
    if (_isMobileDevice || window.innerWidth <= 960) {
      // On mobile: pinch = text zoom
      const modalId = modalPreferenceKey(modal);
      if (!modalZoomLevels[modalId]) modalZoomLevels[modalId] = 13;
      modalPinch = { modal, modalId, startDist: pinchDist(e), startZoom: modalZoomLevels[modalId], isZoom: true };
    } else {
      // On desktop: pinch = resize modal
      modalPinch = { content, startDist: pinchDist(e), origW: content.offsetWidth, origH: content.offsetHeight, isZoom: false };
    }
  }
}
document.getElementById('modal-layer').addEventListener('touchstart', modalPinchStart, { passive: false });

document.addEventListener('touchmove', (e) => {
  // Corner drag
  if (modalTouchResize && e.touches.length === 1) {
    e.preventDefault();
    const t = e.touches[0];
    const dx = t.clientX - modalTouchResize.startX;
    const dy = t.clientY - modalTouchResize.startY;
    const minW = _isMobileDevice ? 260 : 380, minH = _isMobileDevice ? 200 : 300;
    modalTouchResize.content.style.width = Math.max(minW, modalTouchResize.origW + dx) + 'px';
    modalTouchResize.content.style.height = Math.max(minH, modalTouchResize.origH + dy) + 'px';
    return;
  }
  // Pinch
  if (modalPinch && e.touches.length === 2) {
    e.preventDefault();
    const scale = pinchDist(e) / modalPinch.startDist;
    if (modalPinch.isZoom) {
      // Text zoom: scale font size from start zoom level
      const newSize = Math.max(8, Math.min(28, Math.round(modalPinch.startZoom * scale)));
      modalZoomLevels[modalPinch.modalId] = newSize;
      applyModalZoom(modalPinch.modal, newSize);
    } else {
      // Modal resize
      const minW = 380, minH = 300;
      modalPinch.content.style.width = Math.max(minW, Math.round(modalPinch.origW * scale)) + 'px';
      modalPinch.content.style.height = Math.max(minH, Math.round(modalPinch.origH * scale)) + 'px';
    }
  }
}, { passive: false });

function modalTouchResizeEnd(e) {
  if (modalTouchResize) {
    const { content, origW, origH } = modalTouchResize;
    if (content.offsetWidth !== origW || content.offsetHeight !== origH) {
      saveAttachedModalSize(content.closest('.modal-window'), content);
    }
  }
  modalTouchResize = null;
  // #3: persist a pinch-zoom text-size change so it survives a modal reopen.
  // (Button/keyboard zoom already saves via _setModalPref at applyZoom; the
  // pinch handler updated modalZoomLevels + applied it live but never saved the
  // pref, so reopening the modal reverted to the default size.)
  if (modalPinch && modalPinch.isZoom) {
    // Persist via the mobile-inclusive zoom store (the geometry pref no-ops on
    // mobile, which is exactly where pinch-zoom lives). Keep the geometry-pref
    // write too so existing desktop prefs stay consistent.
    if (typeof _setModalZoom === 'function') _setModalZoom(modalPinch.modalId, modalZoomLevels[modalPinch.modalId]);
    if (typeof _setModalPref === 'function') _setModalPref(modalPinch.modalId, { zoom: modalZoomLevels[modalPinch.modalId] });
  } else if (modalPinch && e.touches.length < 2 &&
      (modalPinch.content.offsetWidth !== modalPinch.origW || modalPinch.content.offsetHeight !== modalPinch.origH)) {
    saveAttachedModalSize(modalPinch.content.closest('.modal-window'), modalPinch.content);
  }
  if (e.touches.length < 2) modalPinch = null;
}
document.addEventListener('touchend', modalTouchResizeEnd);
document.addEventListener('touchcancel', modalTouchResizeEnd);

// ── Multi-directional modal resize (mouse) ──────────────────────────────────
// Replaces the CSS `resize: both` (bottom-right corner only) with 8 drag
// handles (4 edges + 4 corners). One helper applied centrally to every managed
// .modal-content window (via the #modal-layer observer below) plus the two
// stand-alone overlays (mermaid/image viewer, persona editor) that live outside
// #modal-layer and call makeResizable() themselves.
//
// Handles are hung on a HOST element that survives the periodic
// content.innerHTML rebuild in refreshModalById: the .modal-window wrapper for
// managed modals, or the sized element itself for the refresh-free overlays.
// The sized element (what actually gets width/height) is stored on the host as
// __mcSizeEl. For N/W drags the window's left/top must also move so the
// opposite edge stays anchored; that move target is the .modal-window (managed)
// or the pinned sized element (overlay).
const _MC_RESIZE_DIRS = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

function makeResizable(sizeEl, host) {
  if (!sizeEl) return;
  host = host || sizeEl;
  if (host.__mcResizable) return;
  host.__mcResizable = true;
  host.__mcSizeEl = sizeEl;
  for (const dir of _MC_RESIZE_DIRS) {
    const h = document.createElement('div');
    h.className = 'mc-resize-handle mc-resize-' + dir;
    h.dataset.resizeDir = dir;
    host.appendChild(h);
  }
}
window.makeResizable = makeResizable;

let modalResize = null;

function _mcReadPx(v, fallback) {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : fallback;
}

function modalResizeStart(x, y, target) {
  const handle = target.closest && target.closest('.mc-resize-handle');
  if (!handle) return false;
  const host = handle.parentElement;
  const sizeEl = host && host.__mcSizeEl;
  if (!sizeEl) return false;
  const dir = handle.dataset.resizeDir || '';
  const win = host.classList && host.classList.contains('modal-window') ? host : null;
  // The element whose left/top move for N/W drags.
  let moveEl = win || sizeEl;

  if (win) {
    // Managed modal: clear any snap/maximize so resizing yields a free-form
    // size, mirroring the drag tear-off (interactions.js modalDragMove).
    let entry = null, modalId = null;
    for (const [mid, ent] of openModals) {
      if (ent.element === win) { entry = ent; modalId = mid; break; }
    }
    if (entry && entry.snap) {
      entry.snap = null; entry.preSnap = null;
      win.classList.remove('is-snapped');
      win.classList.remove('is-maximized');
      if (typeof _syncMaximizedBodyClass === 'function') _syncMaximizedBodyClass();
      if (entry.projectId && modalId && !modalId.startsWith('__') && typeof _setModalPref === 'function') {
        _setModalPref(entry.projectId, { snap: null, preSnap: null });
      }
      if (typeof _syncMaximizeBtn === 'function') _syncMaximizeBtn(modalId);
    }
  } else {
    // Stand-alone overlay child (mermaid / persona): it is flex-centered until
    // now. Pin it to explicit fixed geometry so N/W edges track the cursor
    // instead of the box growing symmetrically about its center.
    const r = sizeEl.getBoundingClientRect();
    sizeEl.style.position = 'fixed';
    sizeEl.style.margin = '0';
    sizeEl.style.left = r.left + 'px';
    sizeEl.style.top = r.top + 'px';
  }

  const cs = getComputedStyle(sizeEl);
  const mr = moveEl.getBoundingClientRect();
  const origin = win?.__mcPinPosition?.(mr) || { left: 0, top: 0 };
  modalResize = {
    sizeEl, moveEl, win, dir, origin,
    startX: x, startY: y,
    startW: sizeEl.offsetWidth, startH: sizeEl.offsetHeight,
    startLeft: mr.left, startTop: mr.top,
    minW: _mcReadPx(cs.minWidth, 220), minH: _mcReadPx(cs.minHeight, 160),
    maxW: _mcReadPx(cs.maxWidth, window.innerWidth),
    maxH: _mcReadPx(cs.maxHeight, window.innerHeight),
  };
  document.body.style.userSelect = 'none';
  document.body.style.cursor = getComputedStyle(handle).cursor;
  return true;
}

function modalResizeMove(x, y) {
  if (!modalResize) return;
  const s = modalResize;
  const dx = x - s.startX, dy = y - s.startY;
  if (dx || dy) window.GroupedSideMenu?.detachSubmenuScreen(s.win?.dataset.modalId, true);
  const east = s.dir.includes('e'), west = s.dir.includes('w');
  const south = s.dir.includes('s'), north = s.dir.includes('n');
  let w = s.startW, h = s.startH, left = s.startLeft, top = s.startTop;
  if (east) w = s.startW + dx;
  if (west) w = s.startW - dx;
  if (south) h = s.startH + dy;
  if (north) h = s.startH - dy;
  w = Math.max(s.minW, Math.min(s.maxW, w));
  const bottom = s.moveEl.__mcBottomLimit?.();
  const maxHeight = bottom == null ? s.maxH : Math.min(s.maxH, north ? s.startTop + s.startH : bottom - s.startTop);
  h = Math.max(s.minH, Math.min(maxHeight, h));
  // Anchor the opposite edge: shift the origin by the ACTUAL applied delta
  // (respecting min/max clamping), clamped on-screen.
  if (west) left = Math.max(0, s.startLeft + (s.startW - w));
  if (north) top = Math.max(0, s.startTop + (s.startH - h));
  s.sizeEl.style.width = w + 'px';
  s.sizeEl.style.height = h + 'px';
  if (west) s.moveEl.style.left = (left - s.origin.left) + 'px';
  if (north) s.moveEl.style.top = (top - s.origin.top) + 'px';
}

function modalResizeEnd() {
  if (!modalResize) return;
  const s = modalResize;
  document.body.style.userSelect = '';
  document.body.style.cursor = '';
  modalResize = null;
  if (s.sizeEl.offsetWidth !== s.startW || s.sizeEl.offsetHeight !== s.startH) {
    saveAttachedModalSize(s.win, s.sizeEl);
  }
  // Managed project windows persist geometry. width/height is saved live by the
  // ResizeObserver in openProjectModal; here we persist the left/top that N/W
  // drags moved. Synthetic (__) and overlay surfaces aren't persisted.
  if (s.win && typeof _saveOpenModalsSnapshot === 'function') _saveOpenModalsSnapshot();
}

document.addEventListener('mousedown', (e) => {
  if (modalDrag || chatResize) return;
  if (modalResizeStart(e.clientX, e.clientY, e.target)) e.preventDefault();
});
document.addEventListener('mousemove', (e) => modalResizeMove(e.clientX, e.clientY));
document.addEventListener('mouseup', modalResizeEnd);

// Attach handles to every managed modal window. They're built dynamically by
// ~25 modules but all land as a .modal-window inside #modal-layer, so one
// observer covers them; the stand-alone overlays call makeResizable directly.
function _mcInitModalResize() {
  const layer = document.getElementById('modal-layer');
  if (!layer) return;
  const attach = (win) => {
    const content = win.querySelector(':scope > .modal-content') || win.querySelector('.modal-content');
    if (content) makeResizable(content, win);
    // Mobile: swap the header's second button (Minimize) for Back and wire it
    // to the hardware-back sentinel stack. One hook for every modal, since
    // they all land here regardless of which module built them.
    if (typeof _mcApplyMobileModalHeader === 'function') _mcApplyMobileModalHeader(win);
  };
  layer.querySelectorAll(':scope > .modal-window').forEach(attach);
  new MutationObserver((muts) => {
    for (const m of muts) {
      for (const node of m.addedNodes) {
        if (node.nodeType === 1 && node.classList && node.classList.contains('modal-window')) {
          attach(node);
        }
      }
    }
  }).observe(layer, { childList: true });
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', _mcInitModalResize);
} else {
  _mcInitModalResize();
}

// ── Ctrl+Scroll zoom on all modal content ───────────────────────────────────


function applyModalZoom(modal, size) {
  // Set on modal-content for elements that inherit
  const content = modal.__mcPinPosition ? modal.__mcSizeEl : modal.querySelector('.modal-content');
  if (content) {
    if (window.DeskV1Window?.applyTextZoom(modal, content, size)) return;
    content.style.fontSize = size + 'px';
    // Drive the zoomable agent-chat text via a CSS var too. Streamed/appended
    // agent lines never pass back through this function, and on mobile the
    // explicit `.agent-line { font-size: 12.5px }` rule blocks inheritance — so
    // a follow-up message kept its CSS default size instead of the user's zoom.
    // The var cascades from .modal-content to every current AND future line, so
    // new bubbles match without a per-append hook. See app.css var(--mc-zoom-font).
    content.style.setProperty('--mc-zoom-font', size + 'px');
  }
  if (modal.__mcPinPosition) return;
  // Also set directly on elements with explicit font-size in CSS (overrides inheritance)
  modal.querySelectorAll(
    '.agent-output, .ac-session-output, .plan-viewer-body, ' +
    'textarea, pre, code, .agent-line, .agent-activity, ' +
    '.memory-hint, .rules-hint, .rules-label, ' +
    '.backlog-text, .backlog-input, .log-entry, ' +
    '.hm-overview, .hm-ws-detail, .agent-status-label'
  ).forEach(el => { el.style.fontSize = size + 'px'; });
}

function modalPreferenceKey(modal) {
  return modal.dataset.modalZoomKey || modal.dataset.modalPrefKey || modal.dataset.modalId;
}

function saveAttachedModalSize(modal, content) {
  if (modal?.dataset.modalPrefKey && content.offsetWidth && content.offsetHeight) {
    _setModalPref(modalPreferenceKey(modal), { width: content.offsetWidth, height: content.offsetHeight });
  }
}

function modalWheelZoom(e) {
  if (!e.ctrlKey) return;
  const modal = e.target.closest('.modal-window');
  if (!modal) return;
  e.preventDefault();
  const modalId = modalPreferenceKey(modal);
  if (!modalZoomLevels[modalId]) modalZoomLevels[modalId] = 13;
  const delta = e.deltaY > 0 ? -1 : 1;
  modalZoomLevels[modalId] = Math.max(8, Math.min(24, modalZoomLevels[modalId] + delta));
  applyModalZoom(modal, modalZoomLevels[modalId]);
  if (typeof _setModalZoom === 'function') _setModalZoom(modalId, modalZoomLevels[modalId]);
  _setModalPref(modalId, { zoom: modalZoomLevels[modalId] });
}
document.getElementById('modal-layer').addEventListener('wheel', modalWheelZoom, { passive: false });

// A window can keep its own overlay or native dialog lifecycle while using
// the same gesture handlers as the modal layer.
window.attachModalInteractions = (modal, content, pinPosition) => {
  modal.__mcPinPosition = pinPosition;
  makeResizable(content, modal);
  if (!modal.closest('#modal-layer')) {
    modal.addEventListener('mousedown', modalMouseDragStart);
    modal.addEventListener('touchstart', modalTouchDragStart, { passive: false });
    modal.addEventListener('touchstart', modalTouchResizeStart, { passive: false });
    modal.addEventListener('touchstart', modalPinchStart, { passive: false });
    modal.addEventListener('wheel', modalWheelZoom, { passive: false });
  }
  const key = modalPreferenceKey(modal);
  const zoom = _getModalZoom(key);
  if (zoom) {
    modalZoomLevels[key] = zoom;
    applyModalZoom(modal, zoom);
  }
};

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.trimTrailingNulls = trimTrailingNulls;
window.persistGridOrder = persistGridOrder;
window._snapEnabled = _snapEnabled;
window._zoneRect = _zoneRect;
window.toggleModalMaximize = toggleModalMaximize;
window._syncMaximizeBtn = _syncMaximizeBtn;
window._maxBtnInner = _maxBtnInner;
window.toggleTileModalsPopover = toggleTileModalsPopover;
window.applyModalZoom = applyModalZoom;
window.tileAllModals = tileAllModals;
