// GET /api/claude-import/scan lists folders from Claude Code and Codex history.
// The ticked ones are created through POST /api/project/<id>,
// the SAME endpoint the "Create Project" form uses, so the folder-in-use check,
// the install-dir refusal and the fence install all apply unchanged.
//
// One renderer, two hosts: the first-run setup step (first-run.js mounts it into
// its card) and a standalone modal (openClaudeImport, opened from the
// dashboard, the menus and the Create Project form). State lives here, so a
// re-render of the host keeps the ticks. Search is in project-import-search.js,
// and what is missing from the list is in project-import-explain.js.
import { freshFilter, isFiltering, isShown, searchBox, sourceFilter } from './project-import-search.js';
import { explainMatches, explainPanel } from './project-import-explain.js';
import { catalogProjects, renderProjectCatalog } from './project-import-catalog.js';
import { mediaImportResult, mediaImportSkipped, startMediaImport } from './media-import.js';

const CI_DEFAULT_TICKED = 5;   // "nothing pre-ticked beyond the 5 most recent"
const CI_SOURCE_LABEL = { claude: 'Claude Code', codex: 'Codex' };

let _ci = _ciFresh();
let _ciRoot = null;       // the element currently showing the importer
let _ciVariant = 'modal'; // 'setup' (inside the first-run card) | 'modal'

function _ciFresh() {
  return { phase: 'idle', data: null, ticked: new Set(), results: [], error: '', scanErrors: {},
    filter: freshFilter(), explain: false, filterHeight: 0 };
}

function _ciEsc(s) { return (typeof esc === 'function') ? esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

function _ciAgo(iso) {
  const t = Date.parse(iso);
  if (!isFinite(t)) return '';
  const d = Math.max(0, (Date.now() - t) / 1000);
  if (d < 3600) return Math.max(1, Math.round(d / 60)) + ' min ago';
  if (d < 86400) return Math.round(d / 3600) + ' h ago';
  if (d < 86400 * 60) return Math.round(d / 86400) + ' d ago';
  return new Date(t).toISOString().slice(0, 10);
}

// A project named by the Codex app can have a folder and no chats yet.
function _ciActivity(c) {
  const count = c.session_count ? `${c.session_count} session${c.session_count === 1 ? '' : 's'}` : 'No chats yet';
  const ago = Date.parse(c.last_activity) > 0 ? _ciAgo(c.last_activity) : '';
  return _ciEsc([count, ago].filter(Boolean).join(' \u00b7 '));
}

// Start (or restart) the scan. `force` drops what a previous run left behind —
// the first-run wizard calls it on every start so a re-run sees today's disk.
async function claudeImportPrefetch(opts) {
  if (!(opts && opts.force) && (_ci.phase === 'loading' || _ci.phase === 'ready')) return;
  const scan = _ciFresh();
  scan.phase = 'loading';
  _ci = scan;
  _ciRender();
  try {
    const res = await fetch(API_BASE + '/api/claude-import/scan');
    const data = await res.json().catch(() => ({}));
    scan.scanErrors = data.errors || {};
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    scan.data = data;
    const repeat = data.candidates.filter(c => c.session_count >= 2);
    const defaults = (repeat.length ? repeat : data.candidates).slice(0, CI_DEFAULT_TICKED);
    scan.ticked = new Set(defaults.map(c => c.path));
    scan.phase = 'ready';
  } catch (e) {
    scan.error = String((e && e.message) || e);
    scan.phase = 'error';
  }
  if (_ci === scan) _ciRender({ recenter: true });
}

// The wizard can skip an empty scan. Keep the step if a source reported a
// failure so the user can see which one and still continue.
function claudeImportKnownEmpty() {
  if (_ci.results.length || Object.keys(_ci.scanErrors).length) return false;
  if (_ci.phase === 'error') return true;
  return _ci.phase === 'ready' && !_ci.data.candidates.length && !catalogProjects(_ci.data).length;
}

function claudeImportMount(el, opts) {
  _ciRoot = el || null;
  _ciVariant = (opts && opts.variant) || 'modal';
  if (_ci.phase === 'idle') claudeImportPrefetch();
  else _ciRender();
}

function _ciResultsHTML() {
  if (!_ci.results.length) return '';
  const ok = _ci.results.filter(r => r.ok), bad = _ci.results.filter(r => !r.ok);
  let h = `<div class="ci-results" role="status">`;
  if (ok.length) h += `<div class="ci-result-ok">&#x2713; Added ${ok.length} project${ok.length === 1 ? '' : 's'}: ${_ciEsc(ok.map(r => r.name).join(', '))}.</div>`;
  for (const result of ok) {
    const message = mediaImportResult(result.media);
    if (message) h += `<div><strong>${_ciEsc(result.name)}</strong> ${_ciEsc(message)}${mediaImportSkipped(result.media)}</div>`;
  }
  bad.forEach(r => { h += `<div class="ci-result-bad">&#x2717; ${_ciEsc(r.name)} not added: ${_ciEsc(r.error)}</div>`; });
  return h + `</div>`;
}

function _ciScanWarning() {
  const sources = Object.entries(CI_SOURCE_LABEL)
    .filter(([source]) => Object.hasOwn(_ci.scanErrors, source))
    .map(([, label]) => label);
  return sources.length
    ? `<div class="ci-scan-warning ci-result-bad" role="status">Could not read ${sources.join(' or ')} history.</div>`
    : '';
}

function _ciBodyHTML() {
  if (_ci.phase === 'idle' || _ci.phase === 'loading') {
    return `<div class="ci-loading" role="status"><span class="ci-spinner" aria-hidden="true"></span>
      <span>Looking through your Claude Code and Codex history&hellip;
        <small>This can take a few seconds.</small></span></div>`;
  }
  const scanWarning = _ciScanWarning();
  if (_ci.phase === 'error') {
    return `${scanWarning || `<div class="ci-status ci-result-bad">Could not scan project history: ${_ciEsc(_ci.error)}</div>`}
      <button type="button" class="ci-btn" onclick="claudeImportRetry()">Try again</button>`;
  }
  const list = _ci.data.candidates;
  const catalog = catalogProjects(_ci.data);
  const adding = _ci.phase === 'adding';
  const empty = _ci.results.length ? 'Nothing else to bring in.'
    : scanWarning ? 'No projects found in the available history.' : 'No projects to bring in.';
  const emptyStatus = `<div class="ci-status">${empty}</div>`;
  if (!list.length && !catalog.length) {
    return scanWarning + _ciResultsHTML() + emptyStatus + explainPanel(_ci.data, _ci.filter, true);
  }
  const n = list.filter(c => _ci.ticked.has(c.path)).length;
  const { filter } = _ci;
  const shown = list.filter(c => isShown(c, filter));
  const hidden = list.filter(c => _ci.ticked.has(c.path) && !isShown(c, filter)).length;
  const rows = list.map((c, i) => !isShown(c, filter) ? '' : `
    <label class="ci-row${_ci.ticked.has(c.path) ? ' on' : ''}">
      <input type="checkbox" ${_ci.ticked.has(c.path) ? 'checked' : ''} ${adding ? 'disabled' : ''} data-ci-focus="row:${i}" onchange="claudeImportToggle(${i},this.checked)">
      <span class="ci-main">
        <span class="ci-name">${_ciEsc(c.name)}</span>
        ${c.about ? `<span class="ci-about" title="${_ciEsc(c.about)}">Latest chat: ${_ciEsc(c.about)}</span>` : ''}
        <span class="ci-path" title="${_ciEsc(c.path)}">${_ciEsc(c.path)}</span>
      </span>
      <span class="ci-meta">
        <span class="ci-sources">${c.single_chat ? 'Single chat · ' : ''}${(c.sources || ['claude']).map(source => CI_SOURCE_LABEL[source]).filter(Boolean).join(' · ')}</span>
        <span>${_ciActivity(c)}</span>
      </span>
    </label>`).join('');
  const all = isFiltering(filter) ? 'Select shown' : 'Select all';
  const none = isFiltering(filter) ? 'Clear shown' : 'Select none';
  const addCls = _ciVariant === 'setup' ? 'ci-btn' : 'btn-add ci-add';
  const listHeight = _ciVariant === 'setup' && isFiltering(filter) && _ci.filterHeight
    ? ` style="min-height:${_ci.filterHeight}px"` : '';
  const selection = `<div class="ci-bar">
      <span class="ci-count" role="status">${n} of ${list.length} selected${hidden ? ` (${hidden} hidden by the filter)` : ''}</span>
      <span class="ci-bar-links">
        <button type="button" class="ci-link" onclick="claudeImportAll(true)" ${adding ? 'disabled' : ''}>${all}</button>
        <button type="button" class="ci-link" onclick="claudeImportAll(false)" ${adding ? 'disabled' : ''}>${none}</button>
      </span>
    </div>
    <div class="ci-list" id="ci-list"${listHeight}>${shown.length ? rows : '<div class="ci-none">No folder in this list matches.</div>'}</div>`;
  return scanWarning + _ciResultsHTML() + searchBox(filter) + `
    <div class="ci-filter-row">${sourceFilter([...list, ...catalog], filter)}</div>
    ${list.length ? selection : emptyStatus}
    ${renderProjectCatalog(catalog, filter)}
    ${explainMatches(_ci.data, filter)}
    ${_ci.data.truncated ? `<div class="ci-skipped">Showing the ${list.length} most recent of ${_ci.data.total}.</div>` : ''}
    ${explainPanel(_ci.data, filter, _ci.explain)}
    ${list.length ? `<div class="ci-actions">
      <button type="button" class="${addCls}" onclick="claudeImportAdd()" ${(n === 0 || adding) ? 'disabled' : ''}>${adding ? '<span class="ci-spinner" aria-hidden="true"></span> Adding&hellip;' : `Add ${n} project${n === 1 ? '' : 's'}`}</button>
    </div>` : ''}`;
}

// Replace everything except a search box the user may be typing in. Swapping that
// one would drop the caret, close the phone keyboard and break composed input.
function _ciPaint(html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  const typing = _ciRoot.querySelector('.ci-search');
  const next = template.content.querySelector('.ci-search');
  if (!typing || !next || !typing.contains(document.activeElement)) {
    _ciRoot.replaceChildren(template.content);
    return;
  }
  const before = [], after = [];
  let side = before;
  for (const node of [...next.parentNode.childNodes]) node === next ? side = after : side.push(node);
  while (typing.previousSibling) typing.previousSibling.remove();
  while (typing.nextSibling) typing.nextSibling.remove();
  typing.before(...before);
  typing.after(...after);
}

function _ciRender({ recenter = false } = {}) {
  if (!_ciRoot || !_ciRoot.isConnected) return;
  const dialog = recenter ? _ciRoot.closest('.ci-dialog') : null;
  const previousHeight = dialog?.offsetHeight;
  const lists = ['#ci-list', '.ci-catalog-list'];
  const scrollPositions = lists.map(selector => _ciRoot.querySelector(selector)?.scrollTop || 0);
  const focusKey = document.activeElement?.dataset?.ciFocus;
  _ciPaint(`<div class="ci-root ci-${_ciVariant}">${_ciBodyHTML()}
    <div class="ci-note">Clayrune reads project history in <code>~/.claude</code> and <code>~/.codex</code> without changing it.</div></div>`);
  const folderList = _ciRoot.querySelector('#ci-list');
  if (folderList && _ciVariant === 'modal' && isFiltering(_ci.filter) && _ci.filterHeight) {
    const catalogHeight = _ciRoot.querySelector('.ci-catalog')?.offsetHeight || 0;
    folderList.style.flexBasis = `${Math.max(0, _ci.filterHeight - catalogHeight)}px`;
  }
  if (focusKey) _ciRoot.querySelector(`[data-ci-focus="${focusKey}"]`)?.focus({ preventScroll: true });
  lists.forEach((selector, index) => {
    const list = _ciRoot.querySelector(selector);
    if (list && scrollPositions[index]) list.scrollTop = scrollPositions[index];
  });
  if (dialog && !dialog.style.height && dialog.offsetHeight && dialog.offsetHeight !== previousHeight) {
    centerModalElement(dialog.parentElement);
  }
}

function claudeImportToggle(i, on) {
  const c = _ci.data && _ci.data.candidates[i];
  if (!c) return;
  if (on) _ci.ticked.add(c.path); else _ci.ticked.delete(c.path);
  _ciRender();
}

function claudeImportAll(on) {
  if (!_ci.data) return;
  for (const c of _ci.data.candidates) {
    if (!isShown(c, _ci.filter)) continue;
    if (on) _ci.ticked.add(c.path); else _ci.ticked.delete(c.path);
  }
  _ciRender();
}

function _ciFilter(change) {
  // Give the folder list any room freed by the catalog while filtering.
  if (!isFiltering(_ci.filter)) {
    _ci.filterHeight = _ciRoot?.querySelector('#ci-list')?.offsetHeight || 0;
    if (_ciVariant === 'modal') _ci.filterHeight += _ciRoot?.querySelector('.ci-catalog')?.offsetHeight || 0;
  }
  Object.assign(_ci.filter, change);
  _ciRender();
}

const claudeImportSearch = (text) => _ciFilter({ text });
const claudeImportSource = (source) => _ciFilter({ source });
// Remembered so that ticking a row does not close the explanation.
function claudeImportExplain(open) { _ci.explain = open; }

function claudeImportRetry() { claudeImportPrefetch({ force: true }); }

// Creates each ticked project one at a time through the normal add-project
// endpoint. A project that fails (folder already used, install dir, ...) is
// reported by name with the server's own reason and left in the list.
async function claudeImportAdd() {
  const scan = _ci;
  if (scan.phase !== 'ready' || !scan.data) return;
  const picks = scan.data.candidates.filter(c => scan.ticked.has(c.path));
  if (!picks.length) return;
  scan.phase = 'adding';
  _ciRender();
  const results = [];
  const added = new Set();
  const used = new Set((typeof allProjects !== 'undefined' && Array.isArray(allProjects) ? allProjects : []).map(p => p.id));
  for (const c of picks) {
    let id = c.id, n = 2;
    // POST /api/project/<id> on an id that exists UPDATES that project, so an id
    // taken since the scan (or by an earlier pick) must never be reused.
    while (used.has(id)) id = `${c.id}_${n++}`;
    try {
      const res = await fetch(API_BASE + `/api/project/${encodeURIComponent(id)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: c.name, domain: 'general', status: 'active', project_path: c.path }),
      });
      const data = await res.json();
      if (res.ok && data.ok) {
        used.add(id);
        added.add(c.path);
        const result = { ok: true, name: c.name, id, media: { state: 'running' } };
        results.push(result);
        startMediaImport(id).then(state => {
          result.media = state;
          if (_ci === scan && scan.phase === 'ready') _ciRender();
        });
      }
      else results.push({ ok: false, name: c.name, error: data.error || `HTTP ${res.status}` });
    } catch (e) {
      results.push({ ok: false, name: c.name, error: String((e && e.message) || e) });
    }
  }
  scan.data.candidates = scan.data.candidates.filter(c => !added.has(c.path));
  scan.ticked = new Set([...scan.ticked].filter(p => !added.has(p)));
  scan.results = results;
  scan.phase = 'ready';
  if (_ci === scan) _ciRender();
  try { if (typeof refreshSilent === 'function') await refreshSilent(); } catch (_) { /* grid refresh is cosmetic */ }
}

// Standalone surface, reachable any time (dashboard, menus, Create Project form).
function openClaudeImport() {
  const modalId = '__claude_import';
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    return;
  }
  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content ci-dialog';
  content.innerHTML = `
    <div class="modal-header" style="padding:16px 24px 12px 28px;border-radius:6px 6px 0 0">
      <div class="modal-window-controls">
        <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
      <h2 style="margin:0;font-size:18px;font-weight:700;color:var(--text)">Bring in your existing projects</h2>
    </div>
    <div class="ci-modal-body">
      <div class="ci-lead">Select the folders from Claude Code and Codex that you want on your dashboard. Adding one does not move or change it.</div>
      <div id="claude-import-root"></div>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);
  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  if (typeof mcPushSurfaceHistory === 'function') mcPushSurfaceHistory();
  focusModal(modalId);
  // Always rescan: what is on disk, and what is registered, may have changed.
  _ciRoot = win.querySelector('#claude-import-root');
  _ciVariant = 'modal';
  claudeImportPrefetch({ force: true });
  centerModalElement(win);
}

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.claudeImportPrefetch = claudeImportPrefetch;   // interop: first-run.js startFirstRun
window.claudeImportKnownEmpty = claudeImportKnownEmpty; // interop: first-run.js step skip()
window.claudeImportMount = claudeImportMount;         // interop: first-run.js step onEnter
window.openClaudeImport = openClaudeImport;           // interop: dashboard button, menus, Create Project form
window.claudeImportToggle = claudeImportToggle;       // interop: generated onchange
window.claudeImportAll = claudeImportAll;             // interop: generated onclick
window.claudeImportAdd = claudeImportAdd;             // interop: generated onclick
window.claudeImportRetry = claudeImportRetry;         // interop: generated onclick
window.claudeImportSearch = claudeImportSearch;       // interop: generated oninput
window.claudeImportSource = claudeImportSource;       // interop: generated onclick
window.claudeImportExplain = claudeImportExplain;     // interop: generated ontoggle
