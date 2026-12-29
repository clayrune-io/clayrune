// GET /api/claude-import/scan lists folders from Claude Code and Codex history.
// The ticked ones are created through POST /api/project/<id>,
// the SAME endpoint the "Create Project" form uses, so the folder-in-use check,
// the install-dir refusal and the fence install all apply unchanged.
//
// One renderer, two hosts: the first-run setup step (first-run.js mounts it into
// its card) and a standalone modal (openClaudeImport, linked from the Create
// Project form). State lives here, so a re-render of the host keeps the ticks.

const CI_DEFAULT_TICKED = 5;   // "nothing pre-ticked beyond the 5 most recent"
const CI_SOURCE_LABEL = { claude: 'Claude Code', codex: 'Codex' };
const CI_SKIP_LABEL = {
  missing: ['folder that no longer exists', 'folders that no longer exist'],
  registered: ['already in Clayrune', 'already in Clayrune'],
  worktree: ['Clayrune agent worktree', 'Clayrune agent worktrees'],
  install_dir: ['Clayrune install folder', 'Clayrune install folders'],
  home_or_root: ['home or root folder', 'home or root folders'],
  no_cwd: ['unreadable history entry', 'unreadable history entries'],
  clayrune_data: ['Clayrune data folder', 'Clayrune data folders'],
  temp: ['temporary folder', 'temporary folders'],
  claude_working: ['Claude app working folder', 'Claude app working folders'],
  system_dir: ['Windows system folder', 'Windows system folders'],
  codex_exec: ['folder with only scripted Codex runs', 'folders with only scripted Codex runs'],
  codex_empty_chat: ['empty Codex chat folder', 'empty Codex chat folders'],
};

let _ci = _ciFresh();
let _ciRoot = null;       // the element currently showing the importer
let _ciVariant = 'modal'; // 'setup' (inside the first-run card) | 'modal'

function _ciFresh() {
  return { phase: 'idle', data: null, ticked: new Set(), results: [], error: '', scanErrors: {} };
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
  return _ci.phase === 'ready' && !(_ci.data && _ci.data.candidates.length);
}

function claudeImportMount(el, opts) {
  _ciRoot = el || null;
  _ciVariant = (opts && opts.variant) || 'modal';
  if (_ci.phase === 'idle') claudeImportPrefetch();
  else _ciRender();
}

function _ciSkippedLine() {
  const sk = (_ci.data && _ci.data.skipped) || {};
  const parts = Object.keys(CI_SKIP_LABEL).filter(k => sk[k] > 0)
    .map(k => `${sk[k]} ${CI_SKIP_LABEL[k][sk[k] === 1 ? 0 : 1]}`);
  return parts.length ? `<div class="ci-skipped">Left out: ${_ciEsc(parts.join(', '))}.</div>` : '';
}

function _ciResultsHTML() {
  if (!_ci.results.length) return '';
  const ok = _ci.results.filter(r => r.ok), bad = _ci.results.filter(r => !r.ok);
  let h = `<div class="ci-results" role="status">`;
  if (ok.length) h += `<div class="ci-result-ok">&#x2713; Added ${ok.length} project${ok.length === 1 ? '' : 's'}: ${_ciEsc(ok.map(r => r.name).join(', '))}.</div>`;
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
    return `<div class="ci-status">Looking through your Claude Code and Codex history&hellip;</div>`;
  }
  const scanWarning = _ciScanWarning();
  if (_ci.phase === 'error') {
    return `${scanWarning || `<div class="ci-status ci-result-bad">Could not scan project history: ${_ciEsc(_ci.error)}</div>`}
      <button type="button" class="ci-btn" onclick="claudeImportRetry()">Try again</button>`;
  }
  const list = _ci.data.candidates;
  const adding = _ci.phase === 'adding';
  if (!list.length) {
    const empty = _ci.results.length ? 'Nothing else to bring in.'
      : scanWarning ? 'No projects found in the available history.' : 'No projects to bring in.';
    return scanWarning + _ciResultsHTML() + `<div class="ci-status">${empty}</div>` + _ciSkippedLine();
  }
  const n = list.filter(c => _ci.ticked.has(c.path)).length;
  const rows = list.map((c, i) => `
    <label class="ci-row${_ci.ticked.has(c.path) ? ' on' : ''}">
      <input type="checkbox" ${_ci.ticked.has(c.path) ? 'checked' : ''} ${adding ? 'disabled' : ''} onchange="claudeImportToggle(${i},this.checked)">
      <span class="ci-main">
        <span class="ci-name">${_ciEsc(c.name)}</span>
        <span class="ci-path" title="${_ciEsc(c.path)}">${_ciEsc(c.path)}</span>
      </span>
      <span class="ci-meta">
        <span class="ci-sources">${(c.sources || ['claude']).map(source => CI_SOURCE_LABEL[source]).filter(Boolean).join(' · ')}</span>
        <span>${c.session_count} session${c.session_count === 1 ? '' : 's'} &middot; ${_ciEsc(_ciAgo(c.last_activity))}</span>
      </span>
    </label>`).join('');
  const addCls = _ciVariant === 'setup' ? 'ci-btn' : 'btn-add ci-add';
  return scanWarning + _ciResultsHTML() + `
    <div class="ci-bar">
      <span class="ci-count">${n} of ${list.length} selected</span>
      <span class="ci-bar-links">
        <button type="button" class="ci-link" onclick="claudeImportAll(true)" ${adding ? 'disabled' : ''}>Select all</button>
        <button type="button" class="ci-link" onclick="claudeImportAll(false)" ${adding ? 'disabled' : ''}>Select none</button>
      </span>
    </div>
    <div class="ci-list" id="ci-list">${rows}</div>
    ${_ci.data.truncated ? `<div class="ci-skipped">Showing the ${list.length} most recent of ${_ci.data.total}.</div>` : ''}
    ${_ciSkippedLine()}
    <div class="ci-actions">
      <button type="button" class="${addCls}" onclick="claudeImportAdd()" ${(n === 0 || adding) ? 'disabled' : ''}>${adding ? 'Adding&hellip;' : `Add ${n} project${n === 1 ? '' : 's'}`}</button>
    </div>`;
}

function _ciRender({ recenter = false } = {}) {
  if (!_ciRoot || !_ciRoot.isConnected) return;
  const dialog = recenter ? _ciRoot.closest('.ci-dialog') : null;
  const previousHeight = dialog?.offsetHeight;
  const list = _ciRoot.querySelector('#ci-list');
  const keep = list ? list.scrollTop : 0;
  _ciRoot.innerHTML = `<div class="ci-root ci-${_ciVariant}">${_ciBodyHTML()}
    <div class="ci-note">Clayrune reads project history in <code>~/.claude</code> and <code>~/.codex</code> without changing it.</div></div>`;
  const again = _ciRoot.querySelector('#ci-list');
  if (again && keep) again.scrollTop = keep;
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
  _ci.ticked = on ? new Set(_ci.data.candidates.map(c => c.path)) : new Set();
  _ciRender();
}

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
      if (res.ok && data.ok) { used.add(id); added.add(c.path); results.push({ ok: true, name: c.name, id }); }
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

// Standalone surface, reachable any time (Create Project form links here).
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
      <div class="ci-lead">Select the folders from Claude Code and Codex that you want on your dashboard.</div>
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
window.openClaudeImport = openClaudeImport;           // interop: Create Project form link
window.claudeImportToggle = claudeImportToggle;       // interop: generated onchange
window.claudeImportAll = claudeImportAll;             // interop: generated onclick
window.claudeImportAdd = claudeImportAdd;             // interop: generated onclick
window.claudeImportRetry = claudeImportRetry;         // interop: generated onclick
