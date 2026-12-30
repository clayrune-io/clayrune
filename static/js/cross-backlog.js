// ── Cross-project Backlog View ──────────────────────────────────────────────
// sort persists per-browser (not per-project — this view spans all projects).
let _allBacklogFilter = { status: 'open', search: '', priority: 'all', project: 'all', sort: _ablLoadSort() };

function _ablLoadSort() {
  try { return localStorage.getItem('mc_all_backlog_sort') || 'default'; } catch (_) { return 'default'; }
}

// /api/projects ships backlog COUNTS, not items (it was 91% of that payload).
// This view is the one surface that needs every project's items at once, so it
// fetches them itself when opened — the cost lands on the click that needs it
// instead of on every boot and every 30 s poll for everyone.
//
// Marks each project `_backlogFull` so the shared list-refresh preserver
// (_preserveOpenBacklogs) keeps the items across a poll, exactly as it does for
// a project modal. Sequential-with-concurrency-cap rather than a 20-way fan-out:
// this is a background hydrate, not a race.
let _allBacklogHydrating = false;
async function _hydrateAllBacklogs() {
  if (_allBacklogHydrating) return;
  _allBacklogHydrating = true;
  try {
    const need = allProjects.filter(p => !p._backlogFull &&
                                         (p.backlog_total_count || 0) > 0);
    for (let i = 0; i < need.length; i += 4) {
      await Promise.all(need.slice(i, i + 4).map(p => refreshProjectBacklog(p.id)));
    }
  } finally {
    _allBacklogHydrating = false;
  }
}

async function openAllBacklog() {
  window.GroupedSideMenu?.detachSubmenuScreen('__all_backlog');
  const modalId = '__all_backlog';
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    renderAllBacklog();
    _hydrateAllBacklogs();
    return;
  }

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 860);
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">All Backlog Items</span>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
        <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div style="padding:4px 24px 20px 28px">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap">
        <input type="text" id="abl-search" placeholder="Search # or text..." value="${esc(_allBacklogFilter.search)}"
          style="flex:1;min-width:180px;padding:6px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          oninput="_allBacklogFilter.search=this.value;renderAllBacklog()">
        <select id="abl-project" aria-label="Project" style="max-width:200px;padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allBacklogFilter.project=this.value;renderAllBacklog()"></select>
        <select id="abl-status" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allBacklogFilter.status=this.value;renderAllBacklog()">
          <option value="open"${_allBacklogFilter.status==='open'?' selected':''}>Open</option>
          <option value="done"${_allBacklogFilter.status==='done'?' selected':''}>Done</option>
          <option value="all"${_allBacklogFilter.status==='all'?' selected':''}>All</option>
        </select>
        <select id="abl-priority" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allBacklogFilter.priority=this.value;renderAllBacklog()">
          <option value="all"${_allBacklogFilter.priority==='all'?' selected':''}>All priorities</option>
          <option value="high"${_allBacklogFilter.priority==='high'?' selected':''}>High</option>
          <option value="normal"${_allBacklogFilter.priority==='normal'?' selected':''}>Normal</option>
          <option value="low"${_allBacklogFilter.priority==='low'?' selected':''}>Low</option>
        </select>
        <select id="abl-sort" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allBacklogFilter.sort=this.value;try{localStorage.setItem('mc_all_backlog_sort',this.value)}catch(e){};renderAllBacklog()">
          <option value="default"${_allBacklogFilter.sort==='default'?' selected':''}>Default</option>
          <option value="num_desc"${_allBacklogFilter.sort==='num_desc'?' selected':''}>Ticket # (newest first)</option>
          <option value="num_asc"${_allBacklogFilter.sort==='num_asc'?' selected':''}>Ticket # (oldest first)</option>
        </select>
        <span id="abl-count" style="font-size:11px;color:var(--text-faint)"></span>
      </div>
      <div id="abl-list" style="max-height:65vh;overflow-y:auto"></div>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);

  renderAllBacklog();
  _hydrateAllBacklogs();
}

// Projects that have backlog items, by name. The 30 s poll re-renders this view,
// so the options are only rewritten when they changed: a rewrite would close a
// dropdown the user has open.
function _ablFillProjects() {
  const sel = document.getElementById('abl-project');
  if (!sel) return;
  const f = _allBacklogFilter;
  const list = allProjects
    .filter(p => (p.backlog_total_count || 0) > 0 || (p.backlog || []).length)
    .sort((a, b) => String(a.name || a.id).localeCompare(String(b.name || b.id)));
  if (f.project !== 'all' && !list.some(p => p.id === f.project)) f.project = 'all';
  const html = '<option value="all">All projects</option>'
    + list.map(p => `<option value="${esc(p.id)}">${esc(p.name || p.id)}</option>`).join('');
  if (sel._optionsHTML !== html) { sel.innerHTML = html; sel._optionsHTML = html; }
  if (sel.value !== f.project) sel.value = f.project;
}

function renderAllBacklog() {
  const container = document.getElementById('abl-list');
  const countEl = document.getElementById('abl-count');
  if (!container) return;
  _ablFillProjects();
  const f = _allBacklogFilter;
  const rows = [];
  for (const p of allProjects) {
    if (f.project !== 'all' && p.id !== f.project) continue;
    const items = p.backlog || [];
    for (const item of items) {
      const closed = BACKLOG_CLOSED.includes(item.status);
      if (f.status === 'open' && closed) continue;
      if (f.status === 'done' && !closed) continue;
      if (f.priority !== 'all' && (item.priority || 'normal') !== f.priority) continue;
      if (!backlogItemMatchesQuery(item, f.search)) continue;
      rows.push({ p, item });
    }
  }
  const prioRank = { high: 0, normal: 1, low: 2 };
  const numCmp = backlogNumComparator(f.sort);
  rows.sort((a, b) => {
    if (numCmp) return numCmp(a.item, b.item);
    const ad = BACKLOG_CLOSED.includes(a.item.status) ? 1 : 0;
    const bd = BACKLOG_CLOSED.includes(b.item.status) ? 1 : 0;
    if (ad !== bd) return ad - bd;
    const ap = prioRank[a.item.priority || 'normal'] ?? 1;
    const bp = prioRank[b.item.priority || 'normal'] ?? 1;
    if (ap !== bp) return ap - bp;
    // A proposal waits below accepted items of the same priority.
    const pa = window.backlogProposals ? window.backlogProposals.proposedSortKey(a.item) : 0;
    const pb = window.backlogProposals ? window.backlogProposals.proposedSortKey(b.item) : 0;
    if (pa !== pb) return pa - pb;
    return (b.item.updated_at || '').localeCompare(a.item.updated_at || '');
  });
  if (countEl) countEl.textContent = `${rows.length} item${rows.length===1?'':'s'}`;
  if (!rows.length) {
    // Distinguish "still fetching" from "genuinely nothing" — items arrive per
    // project after this view opens (see _hydrateAllBacklogs).
    const msg = _allBacklogHydrating ? 'Loading backlog items…'
                                     : 'No matching backlog items.';
    container.innerHTML = `<div style="padding:40px 12px;text-align:center;color:var(--text-faint);font-size:12px">${msg}</div>`;
    return;
  }
  container.innerHTML = rows.map(({ p, item }) => {
    const isAgent = (item.source || '').startsWith('agent:');
    const isInProgress = isAgent && item.agent_status === 'in_progress';
    const cls = [
      BACKLOG_CLOSED.includes(item.status) ? 'done' : '',
      item.status === 'proposed' ? 'status-proposed' : '',
      `priority-${item.priority || 'normal'}`,
      isAgent ? 'agent-source' : '',
      isInProgress ? 'agent-in-progress' : '',
    ].filter(Boolean).join(' ');
    const notesCount = item.notes_count ?? (item.notes || []).length;
    const isProposed = !!(window.backlogProposals && window.backlogProposals.isProposed(item));
    const agentMetaHTML = window.backlogProposals ? window.backlogProposals.agentItemMetaHTML(p.id, item) : '';
    return `
      <div class="backlog-item ${esc(cls)}" style="cursor:pointer" onclick="_jumpToBacklogItem('${window.jsAttr(p.id)}','${esc(item.id)}')">
        <button class="backlog-check" onclick="event.stopPropagation();toggleDone(event,'${window.jsAttr(p.id)}','${esc(item.id)}','${window.jsAttr(item.status)}')" title="${BACKLOG_CLOSED.includes(item.status)?'Reopen':'Mark done'}">
          ${BACKLOG_CLOSED.includes(item.status) ? '&#x2713;' : ''}
        </button>
        <div style="flex:1;min-width:0">
          <div class="backlog-text" dir="auto" style="pointer-events:none">${item.key ? `<span class="backlog-num" dir="ltr">${esc(item.key)}</span>` : ''}${esc(item.text || '')}</div>
          <div style="font-size:11px;color:var(--accent);font-weight:600;margin-top:3px;letter-spacing:0.2px">${esc(p.name || p.id)}</div>
        </div>
        <div class="backlog-meta">
          ${agentMetaHTML}
          ${isAgent ? `<span class="agent-badge${isInProgress?' in-progress':''}">${isInProgress?'doing':'agent'}</span>` : ''}
          ${item.status && item.status !== 'open' && item.status !== 'done' && !isProposed
            ?`<span class="status-badge status-${esc(item.status)}">${esc(String(item.status).replace('_',' '))}</span>` : ''}
          <span class="priority-badge priority-${esc(item.priority||'normal')}">${esc(item.priority||'normal')}</span>
          ${notesCount ? `<span class="backlog-source" title="${notesCount} note${notesCount===1?'':'s'}">&#x1F4DD; ${notesCount}</span>` : ''}
        </div>
      </div>`;
  }).join('');
}

function _jumpToBacklogItem(projectId, itemId) {
  openProjectModal(projectId);
  // A modal opens on the `agent` tab, and inactive tabs are no longer built —
  // so without this switch the item simply wouldn't be in the DOM to jump to.
  if (typeof switchModalTab === 'function') switchModalTab(projectId, 'backlog');
  // Two attempts: the modal's own backlog fetch may land after the first tick.
  const tryJump = () => {
    const el = document.querySelector(`[data-modal-id="${projectId}"] .backlog-item[data-item-id="${itemId}"]`);
    if (!el) return false;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.style.transition = 'background 0.4s';
    const orig = el.style.background;
    el.style.background = 'var(--accent-dim)';
    setTimeout(() => { el.style.background = orig; }, 900);
    return true;
  };
  setTimeout(() => { if (!tryJump()) setTimeout(tryJump, 500); }, 150);
}


// ── Interop: re-expose for inline/cross-module callers. ──
//   • _allBacklogFilter — OBJECT-IDENTITY bridge: the generated oninput/onchange
//     handlers do `_allBacklogFilter.search=this.value; renderAllBacklog()` etc.
//     (bare-identifier *property* writes that resolve against window at event
//     time). The object is never wholesale-reassigned (formal scan: the only
//     write is its declaration), so exposing the same object on window routes
//     every handler property-write into the module's live object — one source
//     of truth, same pattern as mobile-pairing's _mobilePairState.
//   • openAllBacklog — sidebarNav('backlog') (runtime).
//   • renderAllBacklog — the central render() calls it, but ONLY guarded by
//     `openModals.has('__all_backlog')` (false at boot; runs only once the
//     modal is open ⇒ after this module has evaluated). Also called by
//     openAllBacklog. Runtime-only.
//   • _jumpToBacklogItem — region-generated row onclick (resolves against
//     window at click time).
window._allBacklogFilter = _allBacklogFilter;
window.openAllBacklog = openAllBacklog;
window.renderAllBacklog = renderAllBacklog;
window._jumpToBacklogItem = _jumpToBacklogItem;
