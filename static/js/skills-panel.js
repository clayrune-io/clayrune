// ── Skills (global + per-project Anthropic-format skill manager) ─────────────
//
// Skills live at ~/.claude/skills/<name>/SKILL.md (global) and
// <project_path>/.claude/skills/<name>/SKILL.md (project-local).  MC's role
// is the management surface — list, create, edit, archive, search, stats.
// CC reads them natively at session start; no preamble injection needed.

let _allSkillsCache = { items: [], loaded: false, loading: false };
let _allSkillsFilter = { scope: 'all', project: 'all', search: '', includeArchived: false };
let _skillUsageCache = { stats: null, loaded: false };

function openAllSkillsForProject(projectId) {
  _allSkillsFilter.project = projectId || 'all';
  _allSkillsFilter.scope = 'all';
  openAllSkills();
}

// ── Extensions surface — Skills + MCP as one tabbed modal (desktop redesign
// step 4). Both panels' bodies are extracted into _allSkillsBodyHTML() /
// _allMcpBodyHTML() and hosted in a shared shell; each panel's render/load
// functions target their own DOM ids, so they work unchanged inside the tab.
let _extTab = 'skills';

function _extRenderBody() {
  const body = document.getElementById('ext-body');
  if (!body) return;
  document.querySelectorAll('.ext-tab').forEach(t => t.classList.toggle('active', t.dataset.tab === _extTab));
  if (_extTab === 'personas') {
    body.innerHTML = _allPersonasBodyHTML();
    renderAllPersonas();
    loadAllPersonas();
  } else if (_extTab === 'mcp') {
    body.innerHTML = (typeof _allMcpBodyHTML === 'function') ? _allMcpBodyHTML() : '';
    if (typeof renderAllMCP === 'function') renderAllMCP();
    if (typeof loadAllMCP === 'function') loadAllMCP();
  } else {
    body.innerHTML = _allSkillsBodyHTML();
    renderAllSkills();
    loadAllSkills();
    if (typeof loadSkillUsage === 'function') loadSkillUsage();
    if (typeof loadDistillerQueue === 'function') loadDistillerQueue();
  }
}
function switchExtTab(tab) {
  _extTab = tab;
  _extRenderBody();
  window.GroupedSideMenu?.updateSubmenuTab(tab);
}

function openExtensions(tab) {
  window.GroupedSideMenu?.detachSubmenuScreen('__extensions');
  _extTab = tab || _extTab || 'skills';
  const modalId = '__extensions';
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    _extRenderBody();
    return;
  }
  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 1000);
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;gap:12px;padding:14px 24px 0 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">Extensions</span>
      <div class="ext-tabs">
        <button class="ext-tab" data-tab="skills" onclick="switchExtTab('skills')"><svg class="menu-svg" style="display:inline-block;vertical-align:-3px"><use href="#ic-skills"/></svg> Skills</button>
        <button class="ext-tab" data-tab="mcp" onclick="switchExtTab('mcp')"><svg class="menu-svg" style="display:inline-block;vertical-align:-3px"><use href="#ic-mcp"/></svg> MCP</button>
        <button class="ext-tab" data-tab="personas" onclick="switchExtTab('personas')"><svg class="menu-svg" style="display:inline-block;vertical-align:-3px"><use href="#ic-personas"/></svg> Personas</button>
      </div>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px;margin-left:auto">
        <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div id="ext-body"></div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);
  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);
  _extRenderBody();
}

// Skills entry points now open the merged Extensions surface on the Skills tab.
function openAllSkills() { openExtensions('skills'); }

// ── Personas (characters) ───────────────────────────────────────────────────
// The standalone manager. Before this the ONLY persona surface was the +New
// composer's picker, which meant a persona you couldn't select somewhere — a
// global one you don't use, or a project-local one belonging to another project
// — was unreachable from the UI entirely. Backend: mc/blueprints/character_routes.py
// (full CRUD). Files: ~/.claude/agents/<name>.md, <project>/.claude/agents/<name>.md.
let _allPersonasCache = { items: [], loaded: false, loading: false };
let _allPersonasFilter = { scope: 'all', project: 'all', search: '' };

function openAllPersonas() { openExtensions('personas'); }
function openAllPersonasForProject(projectId) {
  _allPersonasFilter.project = projectId || 'all';
  _allPersonasFilter.scope = 'all';
  _allPersonasCache.loaded = false;
  openExtensions('personas');
}

function _allPersonasBodyHTML() {
  return `
    <div style="padding:4px 24px 20px 28px">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap">
        <input type="text" id="ap-search" placeholder="Search name / description..." value="${esc(_allPersonasFilter.search)}"
          style="flex:1;min-width:180px;padding:6px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          oninput="_allPersonasFilter.search=this.value;renderAllPersonas()">
        <select id="ap-scope" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allPersonasFilter.scope=this.value;renderAllPersonas()">
          <option value="all"${_allPersonasFilter.scope==='all'?' selected':''}>All scopes</option>
          <option value="global"${_allPersonasFilter.scope==='global'?' selected':''}>Global only</option>
          <option value="project"${_allPersonasFilter.scope==='project'?' selected':''}>Project only</option>
        </select>
        <select id="ap-project" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);max-width:200px"
          onchange="_allPersonasFilter.project=this.value;_allPersonasCache.loaded=false;loadAllPersonas()">
          <option value="all">All projects</option>
        </select>
        <span id="ap-count" style="font-size:11px;color:var(--text-faint)"></span>
        <div style="margin-left:auto">
          <button class="btn-add" onclick="_personasCreateNew()">&#43; New persona</button>
        </div>
      </div>
      <div id="ap-list"></div>
      <div id="ap-deleted"></div>
    </div>`;
}

// Creating still runs through Claydo's character workshop — that interview IS
// the create flow (there is no standalone create form), so the panel hands off
// rather than duplicating it.
function _personasCreateNew() {
  if (typeof window.openClaydo === 'function') {
    Promise.resolve(window.openClaydo())
      .then(() => window.setClaydoMode && window.setClaydoMode('character'))
      .catch(() => {});
  }
}

// The bin (mc/character_bin.py): deleted agents wait 30 days for a Restore.
let _deletedPersonas = { items: [], keep_days: 30 };
async function _loadDeletedPersonas() {
  try {
    const res = await fetch(API_BASE + '/api/characters/deleted');
    const data = res.ok ? await res.json() : null;
    if (data && Array.isArray(data.items)) _deletedPersonas = data;
  } catch (e) { /* keep the last list */ }
}

function _renderDeletedPersonas() {
  const host = document.getElementById('ap-deleted');
  if (!host) return;
  const f = _allPersonasFilter;
  const q = (f.search || '').trim().toLowerCase();
  const items = _deletedPersonas.items.filter(c =>
    (f.scope === 'all' || c.scope === f.scope)
    && (f.project === 'all' || c.scope !== 'project' || c.project_id === f.project)
    && (!q || `${c.name} ${c.agent_name} ${c.description}`.toLowerCase().includes(q)));
  if (!items.length) { host.innerHTML = ''; return; }
  const wasOpen = !!host.querySelector('details')?.open;
  host.innerHTML = `<details class="persona-bin"${wasOpen ? ' open' : ''} style="margin-top:16px">
    <summary style="cursor:pointer;font-size:12px;color:var(--text-dim)">Deleted (${items.length}), kept for ${Number(_deletedPersonas.keep_days) || 30} days</summary>
    ${items.map(c => {
      const where = c.scope === 'project'
        ? ((allProjects || []).find(p => p.id === c.project_id)?.name || c.project_id || 'project') : 'Global';
      const day = t => new Date(t).toLocaleDateString();
      return `<div class="persona-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600;font-size:13px;color:var(--text)">${esc(c.agent_name || c.name)}</div>
          <div style="font-size:12px;color:var(--text-dim);margin-top:3px;overflow-wrap:anywhere">${esc(where)}. Deleted ${esc(day(c.deleted_at))}, gone after ${esc(day(c.expires_at))}.</div>
        </div>
        <button class="btn-secondary" data-bin-id="${esc(c.id)}" onclick="_personaRestore(this)">Restore</button>
      </div>`;
    }).join('')}
  </details>`;
}

async function _personaRestore(btn) {
  const item = _deletedPersonas.items.find(c => c.id === btn.dataset.binId);
  if (!item) return;
  const label = item.agent_name || item.name;
  btn.disabled = true;
  try {
    const result = await humanProofFetch(
      API_BASE + `/api/characters/deleted/${encodeURIComponent(item.id)}/restore`, { method: 'POST' },
      { title: 'Restore agent', description: `Re-enter your dashboard passcode to restore "${label}".` });
    if (result === null) return;
    if (!result.ok) {
      showToast(result.body.error || `Restore failed (${result.status})`, 5000);
      return;
    }
    showToast(`Restored ${label}`);
    window.dispatchEvent(new CustomEvent('clayrune:characters-changed',
      { detail: { scope: item.scope, name: item.name, action: 'restore' } }));
    _allPersonasCache.loaded = false;
    loadAllPersonas();
  } catch (e) {
    showToast('Network error: ' + (e.message || e), 5000);
  } finally {
    btn.disabled = false;
  }
}

let _allPersonasReloadWanted = false;   // same rule as _allSkillsReloadWanted (SK6)
async function loadAllPersonas() {
  if (_allPersonasCache.loading) { _allPersonasReloadWanted = true; return; }
  _allPersonasCache.loading = true;
  try {
    const pid = _allPersonasFilter.project !== 'all' ? _allPersonasFilter.project : '';
    await _loadDeletedPersonas();
    const url = API_BASE + '/api/characters' + (pid ? '?project_id=' + encodeURIComponent(pid) : '');
    const res = await fetch(url);
    const items = await res.json();

    // /api/characters returns globals + ONE project's locals. To show "All
    // projects" we have to ask each project in turn — same fan-out loadAllSkills
    // does, and for the same reason.
    let extra = [];
    if (_allPersonasFilter.project === 'all') {
      const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path);
      await Promise.all(realProjects.map(async p => {
        try {
          const r = await fetch(API_BASE + '/api/characters?project_id=' + encodeURIComponent(p.id));
          const arr = await r.json();
          for (const c of (Array.isArray(arr) ? arr : [])) if (c.scope === 'project') extra.push(c);
        } catch (e) {}
      }));
    }
    _allPersonasCache = { items: (Array.isArray(items) ? items : []).concat(extra), loaded: true, loading: false };
  } catch (e) {
    _allPersonasCache = { items: [], loaded: true, loading: false };
  }
  renderAllPersonas();
  if (_allPersonasReloadWanted) { _allPersonasReloadWanted = false; return loadAllPersonas(); }
}

// Rows reference personas BY INDEX into this array — a persona's identity is
// (scope, name, project_id) and stuffing those into an onclick string literal
// is exactly the quoting hazard the Distiller queue hit with Windows paths.
let _personaRows = [];

function renderAllPersonas() {
  _renderDeletedPersonas();
  const container = document.getElementById('ap-list');
  const countEl = document.getElementById('ap-count');
  const projectSel = document.getElementById('ap-project');
  if (!container) return;

  if (projectSel) {
    const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p));
    const cur = _allPersonasFilter.project;
    const opts = ['<option value="all">All projects</option>',
      ...realProjects.map(p => `<option value="${esc(p.id)}"${cur===p.id?' selected':''}>${esc(p.name||p.id)}</option>`)];
    if (projectSel.innerHTML !== opts.join('')) {
      projectSel.innerHTML = opts.join('');
      projectSel.value = cur;
    }
  }

  if (!_allPersonasCache.loaded) {
    container.innerHTML = '<div style="padding:40px 12px;text-align:center;color:var(--text-faint);font-size:12px">Loading personas...</div>';
    if (countEl) countEl.textContent = '';
    return;
  }

  const f = _allPersonasFilter;
  const q = (f.search || '').trim().toLowerCase();
  let rows = _allPersonasCache.items.filter(c => {
    if (f.scope !== 'all' && (c.scope || 'global') !== f.scope) return false;
    if (f.project !== 'all' && c.scope === 'project' && c.project_id !== f.project) return false;
    if (q && !((c.name || '') + ' ' + (c.description || '')).toLowerCase().includes(q)) return false;
    return true;
  });
  const seen = new Set();
  rows = rows.filter(c => {
    const key = (c.scope || 'global') + ':' + c.name + ':' + (c.project_id || '');
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  rows.sort((a, b) => (a.name || '').localeCompare(b.name || ''));
  _personaRows = rows;

  if (countEl) countEl.textContent = rows.length ? `${rows.length} persona${rows.length === 1 ? '' : 's'}` : '';

  if (!rows.length) {
    container.innerHTML = `<div style="padding:36px 12px;text-align:center;color:var(--text-faint);font-size:12px">
      ${_allPersonasCache.items.length ? 'No personas match that filter.'
        : 'No personas yet. A persona is a reusable system prompt you can attach to a new chat.'}
    </div>`;
    return;
  }

  container.innerHTML = rows.map((c, i) => {
    const isGlobal = (c.scope || 'global') === 'global';
    const proj = !isGlobal
      ? ((allProjects || []).find(p => p.id === c.project_id)?.name || c.project_id || 'project')
      : '';
    const scopeBadge = isGlobal
      ? `<span style="font-size:10px;font-weight:700;color:var(--accent);border:1px solid var(--accent);border-radius:3px;padding:1px 5px;white-space:nowrap">GLOBAL</span>`
      : `<span style="font-size:10px;font-weight:700;color:var(--text-dim);border:1px solid var(--border2);border-radius:3px;padding:1px 5px;white-space:nowrap">${esc(proj)}</span>`;
    // A project persona with the same name as a global one wins for that
    // project — the server flags it, and a user staring at two same-named rows
    // deserves to know which one actually loads.
    const shadow = c.shadowed_by_project
      ? `<span title="A project persona with this name overrides this global one" style="font-size:10px;color:#d0a24c">&#9888; shadowed</span>` : '';
    return `<div class="persona-row">
      <div style="min-width:0;flex:1">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span style="font-weight:600;font-size:13px;color:var(--text)">${esc(c.display_name || c.name)}</span>
          ${scopeBadge}${shadow}
        </div>
        <div style="font-size:12px;color:var(--text-dim);margin-top:3px;overflow-wrap:anywhere">${esc(c.description || 'No description')}</div>
      </div>
      <button class="btn-secondary" onclick="_personaEditRow(${i})">Edit</button>
    </div>`;
  }).join('');
}

function _personaEditRow(i) {
  const c = _personaRows[i];
  if (!c || typeof window.openPersonaEditor !== 'function') return;
  // Delete lives inside the editor, so the panel needs no separate delete path.
  window.openPersonaEditor(c.project_id || null, c.scope || 'global', c.name, () => {
    _allPersonasCache.loaded = false;
    loadAllPersonas();
  });
}

// The Skills panel body (extracted so the Extensions shell can host it).
function _allSkillsBodyHTML() {
  return `
    <div style="padding:4px 24px 20px 28px">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap">
        <input type="text" id="as-search" placeholder="Search name / description..." value="${esc(_allSkillsFilter.search)}"
          style="flex:1;min-width:180px;padding:6px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          oninput="_allSkillsFilter.search=this.value;renderAllSkills()">
        <select id="as-scope" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text)"
          onchange="_allSkillsFilter.scope=this.value;renderAllSkills()">
          <option value="all"${_allSkillsFilter.scope==='all'?' selected':''}>All scopes</option>
          <option value="global"${_allSkillsFilter.scope==='global'?' selected':''}>Global only</option>
          <option value="project"${_allSkillsFilter.scope==='project'?' selected':''}>Project only</option>
          <option value="archive"${_allSkillsFilter.scope==='archive'?' selected':''}>Archived</option>
        </select>
        <select id="as-project" style="padding:6px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);max-width:200px"
          onchange="_allSkillsFilter.project=this.value;loadAllSkills()">
          <option value="all">All projects</option>
        </select>
        <label style="display:flex;align-items:center;gap:4px;font-size:11px;color:var(--text-faint);cursor:pointer">
          <input type="checkbox" id="as-archived" ${_allSkillsFilter.includeArchived?'checked':''}
            onchange="_allSkillsFilter.includeArchived=this.checked;loadAllSkills()">
          Include archived
        </label>
        <span id="as-count" style="font-size:11px;color:var(--text-faint)"></span>
        <div style="margin-left:auto;display:flex;gap:6px;position:relative" id="skills-import-wrapper">
          <button class="btn-secondary" onclick="_toggleSkillsImportMenu(event)">Import &#x25BE;</button>
          <button class="btn-add" onclick="openSkillEditor('global', '', null, true)">+ New Skill</button>
          <div id="skills-import-menu" style="display:none;position:absolute;top:100%;left:0;margin-top:4px;background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:4px 0;z-index:10;min-width:220px;box-shadow:0 8px 24px rgba(0,0,0,.3)">
            <button class="modal-menu-item" onclick="openSkillImportPaste()" style="width:100%;text-align:left">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-paste"/></svg></span> Paste SKILL.md
            </button>
            <button class="modal-menu-item" onclick="openSkillImportFolder()" style="width:100%;text-align:left">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-folder"/></svg></span> From a folder
            </button>
            <button class="modal-menu-item" onclick="openSkillImportGit()" style="width:100%;text-align:left">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-globe"/></svg></span> From a Git URL
            </button>
            <button class="modal-menu-item" onclick="openSkillImportBrowse()" style="width:100%;text-align:left">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-search"/></svg></span> Browse other projects
            </button>
          </div>
        </div>
      </div>
      <div id="as-queue"></div>
      <div id="as-list" style="max-height:65vh;overflow-y:auto"></div>
    </div>`;
}

// A call that arrives while a load is in flight is not dropped (SK6): the
// filter is read once at the start of a load, so the change that prompted the
// call would be lost and the list would not match its own controls. It is
// remembered and the load runs once more when the current one ends.
let _allSkillsReloadWanted = false;
async function loadAllSkills() {
  if (_allSkillsCache.loading) { _allSkillsReloadWanted = true; return; }
  _allSkillsCache.loading = true;
  try {
    // If a specific project is selected, we pass project_id so project-local skills + shadow flags appear
    const pid = _allSkillsFilter.project !== 'all' ? _allSkillsFilter.project : '';
    const params = new URLSearchParams();
    if (pid) params.set('project_id', pid);
    if (_allSkillsFilter.includeArchived || _allSkillsFilter.scope === 'archive') {
      params.set('include_archived', 'true');
    }
    const url = API_BASE + '/api/skills' + (params.toString() ? '?' + params.toString() : '');
    const res = await fetch(url);
    const items = await res.json();

    // If the user has projects, eagerly fetch project-local skills for each so the
    // "All projects" view actually shows them. Cheap (one call per project) and only
    // runs when scope=all/project and no specific project filter.
    let extra = [];
    if ((_allSkillsFilter.project === 'all') && (_allSkillsFilter.scope === 'all' || _allSkillsFilter.scope === 'project')) {
      const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path);
      await Promise.all(realProjects.map(async p => {
        try {
          const r = await fetch(API_BASE + '/api/skills?project_id=' + encodeURIComponent(p.id));
          const arr = await r.json();
          // Filter to scope==='project' only (we already have globals from the first call)
          for (const s of arr) if (s.scope === 'project') extra.push(s);
        } catch(e) {}
      }));
    }

    _allSkillsCache = { items: items.concat(extra), loaded: true, loading: false };
    renderAllSkills();
  } catch(e) {
    _allSkillsCache = { items: [], loaded: true, loading: false };
    renderAllSkills();
  }
  if (_allSkillsReloadWanted) { _allSkillsReloadWanted = false; return loadAllSkills(); }
}

async function loadSkillUsage() {
  if (_skillUsageCache.loaded) return;
  try {
    const res = await fetch(API_BASE + '/api/skills/usage?days=30');
    _skillUsageCache = { stats: await res.json(), loaded: true };
    renderAllSkills();
  } catch(e) {
    _skillUsageCache = { stats: {}, loaded: true };
  }
}

// ── Learning queue (Distiller _proposed/ artifacts + loop-health) ────────────
// The human-promotes leg: surface the cross-session Distiller's proposals so
// the operator can promote a good one into a real skill or reject it. Also
// renders the loop-health self-detection alerts so a degraded leg is visible.
let _distillerQueueOpen = true;

async function loadDistillerQueue() {
  const el = document.getElementById('as-queue');
  if (!el) return;
  try {
    const [qRes, hRes] = await Promise.all([
      fetch(API_BASE + '/api/distiller/_proposed'),
      fetch(API_BASE + '/api/distiller/loop-health')
    ]);
    const items = await qRes.json().catch(() => []);
    const health = await hRes.json().catch(() => ({}));
    renderDistillerQueue(el, Array.isArray(items) ? items : [], health || {});
  } catch (e) {
    el.innerHTML = '';
  }
}

function _distillerKindBadge(kind) {
  const map = {
    skill:       ['&#x1F9E9;', 'var(--accent)'],
    exploration: ['&#x1F50D;', '#5b8def'],
    preference:  ['&#x2699;',  '#b07cd0'],
    update:      ['&#x270E;',  '#d0a24c'],
  };
  const [icon, color] = map[kind] || ['&#x2022;', 'var(--text-faint)'];
  return `<span style="font-size:10px;font-weight:700;color:${color};border:1px solid ${color};border-radius:3px;padding:1px 5px;white-space:nowrap">${icon} ${esc((kind||'?').toUpperCase())}</span>`;
}

let _distillerDiagOpen = false;
// Explorations are reference notes the readback already uses silently; they
// have no Promote action (only Reject), so they're collapsed by default — the
// queue stays a list of real promote/reject DECISIONS, not a wall of notes.
let _distillerExplorationsOpen = false;
// Cache the proposals so click handlers reference them BY INDEX. Embedding the
// artifact directory (a Windows path with backslashes) into an onclick JS
// string literal eats the backslashes (\U -> U), corrupting the path — so we
// never serialize it into HTML; we look it up from this array at click time.
let _distillerQueueItems = [];

function renderDistillerQueue(el, items, health) {
  const alerts = (health && Array.isArray(health.alerts)) ? health.alerts : [];
  if (!items.length && !alerts.length) { el.innerHTML = ''; return; }
  _distillerQueueItems = items;

  // Diagnostics (the loop-health alerts) are developer-facing — tuck them
  // behind a disclosure so they don't crowd out the actual proposals.
  const diagHtml = alerts.length ? `
    <div style="margin:8px 0 4px">
      <div style="font-size:11px;color:var(--text-faint);cursor:pointer" onclick="_distillerDiagOpen=!_distillerDiagOpen;loadDistillerQueue()">
        ${_distillerDiagOpen ? '&#x25BE;' : '&#x25B8;'} Health diagnostics (${alerts.length})
      </div>
      ${_distillerDiagOpen ? `<div style="margin-top:6px;display:flex;flex-direction:column;gap:5px">
        ${alerts.map(a => `<div style="font-size:11px;color:#b8893a;background:#d0a24c14;border:1px solid #d0a24c33;border-radius:4px;padding:6px 9px">${esc(a)}</div>`).join('')}
      </div>` : ''}
    </div>` : '';

  const rowData = items.map((it, i) => {
    const dir = it.directory || '';
    const scope = it.scope || 'uncategorized';
    const isCross = scope === 'cross-project';
    const recur = it.recurrence_count_exact || it.recurrence_count_coarse || '';
    const where = isCross ? 'seen across projects' : ('in ' + esc(scope));
    const title = esc(it.title || it.name || '(unnamed)');
    const snippet = it.snippet ? esc(it.snippet) : '';
    // Kind-aware actions: explorations are reference notes the readback surfaces
    // on demand (their question-shaped triggers were noise as always-loaded
    // skills), so the queue only curates them — Reject noise, keep the rest in
    // _proposed/ where readback uses them. Only SKILL / PREFERENCE — the kinds
    // meant to be always-loaded — can Promote. Promote: project-scoped go to
    // their project or global; cross-project go global only (project promote
    // needs a project_id). Handlers read the (un-serialized) path from cache.
    const isExploration = it.kind === 'exploration';
    // Explorations are readback-only by default (their question-shaped triggers
    // were noise as always-loaded skills — 2026-06-06). But a procedural one can
    // be REFRAMED into a TRIGGER+procedure skill (FIX 2a): the server inverts the
    // past-tense Q&A via an LLM and REFUSEs if there's no reusable procedure, so
    // this is NOT the rejected promote-as-is path.
    const reframeBtns = isCross
      ? `<button class="btn-secondary" style="font-size:11px;padding:3px 8px" title="Reframe this exploration into a TRIGGER+procedure skill available in every project" onclick="reframeProposedByIdx(${i},'global')">Reframe &#x2192; Skill (Global)</button>`
      : `<button class="btn-secondary" style="font-size:11px;padding:3px 8px" title="Reframe this exploration into a TRIGGER+procedure skill in this project" onclick="reframeProposedByIdx(${i},'project')">Reframe &#x2192; Skill</button>`;
    const promoteBtns = isExploration
      ? `<span style="font-size:10px;color:var(--text-faint);align-self:center;margin-right:auto" title="Surfaced on demand by the readback when a task matches — no install needed">&#x1F50D; auto-surfaced on demand</span>${reframeBtns}`
      : (isCross
        ? `<button class="btn-secondary" style="font-size:11px;padding:3px 8px" title="Install as a skill available in every project" onclick="promoteProposedByIdx(${i},'global')">Promote &#x2192; Global</button>`
        : `<button class="btn-secondary" style="font-size:11px;padding:3px 8px" title="Install as a skill in this project only" onclick="promoteProposedByIdx(${i},'project')">Promote &#x2192; Project</button>
           <button class="btn-secondary" style="font-size:11px;padding:3px 8px" title="Install as a skill available in every project" onclick="promoteProposedByIdx(${i},'global')">Global</button>`);
    const html = `
      <div style="padding:10px 4px;border-bottom:1px solid var(--border)">
        <div style="display:flex;align-items:flex-start;gap:10px">
          <div style="flex-shrink:0;padding-top:1px">${_distillerKindBadge(it.kind)}</div>
          <div style="flex:1;min-width:0">
            <div style="font-size:12px;font-weight:600;color:var(--text);word-break:break-word">${title}</div>
            ${snippet ? `<div style="font-size:11px;color:var(--text-muted, var(--text-faint));margin-top:3px;line-height:1.4">${snippet}</div>` : ''}
            <div style="font-size:10px;color:var(--text-faint);margin-top:4px">${where}${recur ? ' &#x2022; seen &#xD7;' + esc(String(recur)) : ''}
              &#x2022; <span style="cursor:pointer;text-decoration:underline" onclick="toggleProposedReadByIdx(${i}, 'pa-${i}')">read full</span></div>
            <div id="pa-${i}" style="display:none;margin-top:8px;padding:10px;background:var(--surface);border:1px solid var(--border);border-radius:6px;font-size:11px;color:var(--text);white-space:pre-wrap;max-height:300px;overflow:auto;line-height:1.5"></div>
          </div>
        </div>
        <div style="display:flex;gap:5px;flex-wrap:wrap;justify-content:flex-end;margin-top:7px">
          ${promoteBtns}
          <button class="btn-secondary" style="font-size:11px;padding:3px 8px;color:#c0556b;border-color:#c0556b55" title="Discard and stop suggesting this" onclick="rejectProposedByIdx(${i})">Reject</button>
        </div>
      </div>`;
    return { isExploration, html };
  });

  // Split: promotable proposals (PREFERENCE/SKILL/UPDATE) are real decisions and
  // lead the queue; explorations are reference notes the readback already uses
  // silently, so they collapse into a prune-only drawer (the user's call —
  // 2026-06-10: "why present them if all I can do is reject them?").
  const promotableRows = rowData.filter(r => !r.isExploration).map(r => r.html).join('');
  const explorationRows = rowData.filter(r => r.isExploration).map(r => r.html).join('');
  const explCount = rowData.filter(r => r.isExploration).length;
  const promotableCount = rowData.length - explCount;
  const hitRate = (health && health.readback && typeof health.readback.hit_rate === 'number')
    ? Math.round(health.readback.hit_rate * 100) : null;
  const explDrawer = explCount ? `
    <div style="margin-top:10px;border-top:1px dashed var(--border);padding-top:8px">
      <div style="font-size:11px;color:var(--text-faint);cursor:pointer" onclick="_distillerExplorationsOpen=!_distillerExplorationsOpen;loadDistillerQueue()">
        ${_distillerExplorationsOpen ? '&#x25BE;' : '&#x25B8;'} &#x1F50D; ${explCount} reference note${explCount>1?'s':''} &#x2014; auto-used by agents${hitRate!=null?', '+hitRate+'% hit rate':''} &#x2022; expand to prune noise
      </div>
      ${_distillerExplorationsOpen ? `<div style="margin-top:6px">${explorationRows}</div>` : ''}
    </div>` : '';

  const bodyHtml = _distillerQueueOpen ? `
    <div style="font-size:11px;color:var(--text-faint);margin:6px 0 2px;line-height:1.45">
      What agents worked out across sessions. <b>&#x1F50D; Explorations</b> are reference notes surfaced on demand when a task matches &#x2014; <b>Reject</b> the noise, or <b>Reframe</b> a procedural one into an always-loaded skill. <b>Skills &amp; preferences</b> can be <b>Promoted</b> into artifacts the agent always loads.
    </div>
    ${diagHtml}
    <div style="max-height:300px;overflow-y:auto;margin-top:6px">${promotableRows || '<div style="font-size:11px;color:var(--text-faint);padding:8px 4px">No proposals to review.</div>'}</div>
    ${explDrawer}
  ` : '';

  el.innerHTML = `
    <div style="border:1px solid var(--border);border-radius:8px;padding:12px 14px;margin-bottom:14px;background:var(--surface2)">
      <div style="display:flex;align-items:center;gap:8px;cursor:pointer" onclick="_distillerQueueOpen=!_distillerQueueOpen;loadDistillerQueue()">
        <span style="font-size:13px;font-weight:700;color:var(--text)">&#x1F9E0; Learning queue</span>
        <span style="font-size:11px;color:var(--text-faint)">${promotableCount} pending${alerts.length ? ' &#x2022; ' + alerts.length + ' alert' + (alerts.length>1?'s':'') : ''}</span>
        <span style="margin-left:auto;font-size:11px;color:var(--text-faint)">${_distillerQueueOpen ? '&#x25BE;' : '&#x25B8;'}</span>
      </div>
      ${bodyHtml}
    </div>`;
}

async function toggleProposedRead(directory, rowId) {
  const box = document.getElementById(rowId);
  if (!box) return;
  if (box.style.display !== 'none') { box.style.display = 'none'; return; }
  box.style.display = 'block';
  box.textContent = 'Loading…';
  try {
    const res = await fetch(API_BASE + '/api/distiller/proposed-artifact?directory=' + encodeURIComponent(directory));
    const art = await res.json();
    if (!res.ok || !art || art.error) { box.textContent = (art && art.error) || 'Could not load.'; return; }
    box.textContent = art.body || '(empty)';
  } catch (e) {
    box.textContent = 'Could not load.';
  }
}

async function _distillerPost(url, payload) {
  try {
    const res = await fetch(API_BASE + url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      showToast((data && data.error) ? data.error : 'Action failed');
      return false;
    }
    return true;
  } catch (e) {
    showToast('Network error');
    return false;
  }
}

// Index-based handlers — read the artifact path from the cached item so the
// (backslash-laden, Windows) directory never passes through an HTML/JS string.
function promoteProposedByIdx(i, scope) {
  const it = _distillerQueueItems[i];
  if (!it) return;
  promoteProposed(it.directory, scope, scope === 'project' ? it.scope : null);
}
function rejectProposedByIdx(i) {
  const it = _distillerQueueItems[i];
  if (it) rejectProposed(it.directory);
}
function reframeProposedByIdx(i, scope) {
  const it = _distillerQueueItems[i];
  if (!it) return;
  reframeProposed(it.directory, scope, scope === 'project' ? it.scope : null);
}
function toggleProposedReadByIdx(i, rowId) {
  const it = _distillerQueueItems[i];
  if (it) toggleProposedRead(it.directory, rowId);
}

async function promoteProposed(directory, scope, projectId) {
  const payload = { directory, scope };
  if (scope === 'project' && projectId) payload.project_id = projectId;
  // MC-995: promoting a learning artifact into a live skill is human-only-
  // gated server-side (this is the literal self-install path the authority
  // guard exists to block) — not routed through _distillerPost, which
  // /api/distiller/reject also shares and must stay ungated.
  // ML33: a 409 (another skill already has this name) asks before replacing
  // it; see promote-replace-confirm.js.
  const result = await window.promoteWithReplaceConfirm(payload, {
    title: 'Promote skill',
    description: 'Re-enter your dashboard passcode to promote this into a live skill.',
  });
  if (result === null) return;
  const data = result.body;
  if (!result.ok || data.ok === false) {
    showToast((data && data.error) ? data.error : 'Action failed');
    return;
  }
  showToast('Promoted to ' + (scope === 'global' ? 'global' : 'project') + ' skills');
  _allSkillsCache.loaded = false;
  loadAllSkills();
  loadDistillerQueue();
}

async function reframeProposed(directory, scope, projectId) {
  // Dedicated fetch (not _distillerPost) so the REFUSE case (422) gets its own
  // message instead of a generic failure toast. Reframe runs an LLM call
  // server-side, so it's slower than a plain promote — signal that.
  //
  // MC-995: same route as promoteProposed above — human-only-gated
  // server-side via the shared humanProofFetch modal. Note: a 422 "refused"
  // response (no reusable procedure — a legitimate business outcome, not a
  // bad passcode) surfaces as an error line inside the passcode-retry modal
  // rather than as the dedicated toast this function used to give it, same
  // as every other non-2xx case in this shared modal (see workflow-builder.js
  // saveWorkflow for the identical, already-shipped tradeoff).
  const payload = { directory, scope, reframe: true };
  if (scope === 'project' && projectId) payload.project_id = projectId;
  try {
    const result = await window.promoteWithReplaceConfirm(payload, {
      title: 'Reframe into skill',
      description: 'Re-enter your dashboard passcode to reframe this into a skill.',
    });
    if (result === null) return;
    showToast('Reframing exploration into a skill…');
    if (!result.ok) throw new Error(result.body.error || ('HTTP ' + result.status));
    const data = result.body;
    if (data.ok === false) {
      showToast((data && data.error) ? data.error : 'Reframe failed');
      return;
    }
    showToast('Reframed into a ' + (scope === 'global' ? 'global' : 'project') + ' skill');
    _allSkillsCache.loaded = false;
    loadAllSkills();
    loadDistillerQueue();
  } catch (e) {
    showToast('Network error');
  }
}

async function rejectProposed(directory) {
  if (!confirm('Reject this proposal? It will be suppressed (not re-proposed) and moved to _rejected/.')) return;
  const ok = await _distillerPost('/api/distiller/reject', { directory });
  if (ok) { showToast('Rejected'); loadDistillerQueue(); }
}

function renderAllSkills() {
  const container = document.getElementById('as-list');
  const countEl = document.getElementById('as-count');
  const projectSel = document.getElementById('as-project');
  if (!container) return;

  // Populate project dropdown from currently loaded projects
  if (projectSel) {
    const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p));
    const cur = _allSkillsFilter.project;
    const opts = ['<option value="all">All projects</option>',
      ...realProjects.map(p =>
        `<option value="${esc(p.id)}"${cur===p.id?' selected':''}>${esc(p.name||p.id)}</option>`
      )];
    if (projectSel.innerHTML !== opts.join('')) {
      projectSel.innerHTML = opts.join('');
      projectSel.value = cur;
    }
  }

  if (!_allSkillsCache.loaded) {
    container.innerHTML = '<div style="padding:40px 12px;text-align:center;color:var(--text-faint);font-size:12px">Loading skills...</div>';
    if (countEl) countEl.textContent = '';
    return;
  }

  const f = _allSkillsFilter;
  const q = (f.search || '').trim().toLowerCase();
  let rows = _allSkillsCache.items.filter(s => {
    if (f.scope !== 'all' && s.scope !== f.scope) return false;
    if (f.project !== 'all') {
      if (s.scope === 'project' && s.project_id !== f.project) return false;
      // Global skills are visible across all projects, so don't filter them out
    }
    if (q) {
      const hay = ((s.name || '') + ' ' + (s.description || '')).toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  // De-dup (a global+project might appear twice if shadowed)
  const seen = new Set();
  rows = rows.filter(s => {
    const key = s.scope + ':' + s.name + ':' + (s.project_id || '');
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });

  // Sort: scope (project first, then global, then archive), name asc
  const scopeOrder = { project: 0, global: 1, archive: 2 };
  rows.sort((a, b) => {
    const oa = scopeOrder[a.scope] ?? 9;
    const ob = scopeOrder[b.scope] ?? 9;
    if (oa !== ob) return oa - ob;
    return (a.name || '').localeCompare(b.name || '');
  });

  if (countEl) countEl.textContent = `${rows.length} skill${rows.length===1?'':'s'}`;

  if (!rows.length) {
    container.innerHTML = `<div style="padding:40px 12px;text-align:center;color:var(--text-faint);font-size:12px">No skills match the current filters.<br><span style="font-size:11px">Click "+ New Skill" to author one.</span></div>`;
    return;
  }

  container.innerHTML = rows.map(s => _renderSkillRow(s)).join('');
}

function _renderSkillRow(s) {
  const usage = (_skillUsageCache.stats && _skillUsageCache.stats[s.name]) || null;
  const usageStr = usage ? `<span title="Invocations in last 30 days" style="font-size:10px;color:var(--text-faint);margin-left:6px">${usage.invocations}× last 30d</span>` : '';
  const scopeBadge = (() => {
    if (s.scope === 'global') return '<span style="font-size:10px;background:var(--surface2);color:var(--text-faint);padding:1px 6px;border-radius:3px">global</span>';
    if (s.scope === 'project') {
      const pname = (allProjects || []).find(p => p.id === s.project_id);
      const label = pname ? (pname.name || pname.id) : (s.project_id || 'project');
      return `<span style="font-size:10px;background:var(--accent-dim);color:var(--accent);padding:1px 6px;border-radius:3px" title="Project-scoped">project: ${esc(label)}</span>`;
    }
    if (s.scope === 'archive') return '<span style="font-size:10px;background:var(--surface2);color:var(--text-faint);padding:1px 6px;border-radius:3px;opacity:0.7">archived</span>';
    return '';
  })();
  const shadowBadge = s.shadowed_by_project
    ? '<span style="font-size:10px;background:transparent;color:var(--amber);padding:1px 6px;border:1px solid var(--amber);border-radius:3px;margin-left:4px" title="A project skill of the same name shadows this global">shadowed</span>'
    : '';
  const editArgs = `'${window.jsAttr(s.scope)}', '${window.jsAttr(s.name)}', ${s.project_id ? `'${window.jsAttr(s.project_id)}'` : 'null'}, false`;
  const archiveArgs = `'${window.jsAttr(s.scope)}', '${window.jsAttr(s.name)}', ${s.project_id ? `'${window.jsAttr(s.project_id)}'` : 'null'}`;
  const actionsHTML = (() => {
    if (s.scope === 'archive') {
      return `<button class="btn-tiny" onclick="restoreSkillAction('${window.jsAttr(s.name)}')">Restore</button>
              <button class="btn-tiny danger" onclick="deleteSkillAction('archive', '${window.jsAttr(s.name)}', null, true)">Delete</button>`;
    }
    return `<button class="btn-tiny" onclick="openSkillEditor(${editArgs})">Edit</button>
            <button class="btn-tiny" onclick="archiveSkillAction(${archiveArgs})">${s.scope==='global'?'Archive':'Delete'}</button>`;
  })();

  const mtime = s.mtime_iso ? new Date(s.mtime_iso).toLocaleString() : '';

  return `<div class="skill-row" style="padding:10px 12px;border-bottom:1px solid var(--border);display:flex;flex-direction:column;gap:4px">
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <span style="font-weight:600;color:var(--text);font-size:13px">${esc(s.name)}</span>
      ${scopeBadge}
      ${shadowBadge}
      ${usageStr}
      <div style="margin-left:auto;display:flex;gap:6px">${actionsHTML}</div>
    </div>
    <div style="font-size:12px;color:var(--text-mute);line-height:1.4">${esc(s.description || '(no description)')}</div>
    <div style="font-size:10px;color:var(--text-faint);font-family:var(--mono)">${esc(s.path || '')} &middot; ${esc(mtime)}</div>
  </div>`;
}

function lintSkillDescription(text) {
  const out = [];
  const t = (text || '').trim();
  if (!t) return out;
  if (t.length < 40) out.push('Description is short — aim for at least 40 characters so the model can pick the skill from the catalog.');
  if (!/\btrigger\b/i.test(t)) out.push('No TRIGGER section detected. Include explicit phrases like "TRIGGER when user says X" so the model knows when to apply this skill.');
  if (/\bwhen needed\b|\bif relevant\b|\bas appropriate\b/i.test(t)) out.push('Trigger language is vague ("when needed" / "if relevant"). Be specific about user phrasings or task shapes.');
  return out;
}

function openSkillEditor(scope, name, projectId, isNew) {
  const modalId = isNew ? '__skill_new' : `__skill_${scope}_${name}`;
  if (openModals.has(modalId)) { focusModal(modalId); return; }

  // Async fetch when editing an existing skill — open shell first, populate on load
  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 820);

  const title = isNew ? 'New skill' : `Edit: ${name}`;
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">&#x1F9E9; ${esc(title)}</span>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
        <button class="modal-close" onclick="closeModalById('${window.jsAttr(modalId)}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div style="padding:4px 24px 20px 28px;display:flex;flex-direction:column;gap:12px">
      <div>
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Name (kebab-case, lowercase, hyphens)</label>
        <input type="text" id="se-name" value="${esc(name || '')}" ${isNew?'':'readonly'}
          placeholder="my-skill-name"
          style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono);${isNew?'':'opacity:0.6'}">
      </div>
      <div>
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Scope</label>
        <div style="display:flex;gap:12px;align-items:center">
          <label style="font-size:12px;color:var(--text);display:flex;gap:4px;align-items:center;cursor:${isNew?'pointer':'not-allowed'}">
            <input type="radio" name="se-scope-${esc(modalId)}" value="global" ${scope==='global'?'checked':''} ${isNew?'':'disabled'} onchange="_seToggleProjectPicker('${window.jsAttr(modalId)}')"> Global
          </label>
          <label style="font-size:12px;color:var(--text);display:flex;gap:4px;align-items:center;cursor:${isNew?'pointer':'not-allowed'}">
            <input type="radio" name="se-scope-${esc(modalId)}" value="project" ${scope==='project'?'checked':''} ${isNew?'':'disabled'} onchange="_seToggleProjectPicker('${window.jsAttr(modalId)}')"> Project
          </label>
          <select id="se-project" style="padding:5px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);${scope==='project'?'':'display:none'}" ${isNew?'':'disabled'}>
            <option value="">— pick a project —</option>
            ${(allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path).map(p =>
              `<option value="${esc(p.id)}"${projectId===p.id?' selected':''}>${esc(p.name||p.id)}</option>`
            ).join('')}
          </select>
        </div>
      </div>
      <div>
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Description (used by the model to decide when to invoke this skill — include TRIGGER conditions)</label>
        <textarea id="se-description" rows="3" placeholder="Use when... TRIGGER on user phrases like..."
          oninput="_seLintDescription('${window.jsAttr(modalId)}')"
          style="width:100%;padding:8px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);resize:vertical;font-family:inherit"></textarea>
        <div id="se-lint" style="margin-top:6px;font-size:11px;color:var(--amber);min-height:14px"></div>
      </div>
      <div>
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Body (markdown — full playbook loaded into context only when the skill is invoked)</label>
        <textarea id="se-body" rows="18" placeholder="# Skill name&#10;&#10;## Steps&#10;&#10;1. ..."
          style="width:100%;padding:8px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);resize:vertical;font-family:var(--mono);line-height:1.5"></textarea>
      </div>
      <div style="display:flex;gap:8px;align-items:center;justify-content:flex-end">
        <span id="se-status" style="font-size:11px;color:var(--text-faint);margin-right:auto"></span>
        <button class="btn-secondary" onclick="closeModalById('${window.jsAttr(modalId)}')">Cancel</button>
        <button class="btn-add" id="se-save" ${isNew?'':'disabled title="Loading the skill…"'} onclick="saveSkillFromEditor('${window.jsAttr(modalId)}', ${isNew?'true':'false'}, '${window.jsAttr(scope)}', '${window.jsAttr(name)}', ${projectId?`'${window.jsAttr(projectId)}'`:'null'})">${isNew?'Create':'Save'}</button>
      </div>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: projectId || null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);

  if (!isNew) {
    // Fetch existing skill content
    const params = new URLSearchParams({ include_body: 'true' });
    if (projectId) params.set('project_id', projectId);
    // Save stays disabled until this succeeds: an editor that shows an existing skill
    // as blank (the load failed) and saves would replace its playbook with nothing.
    const loadFailed = (why) => {
      const st = win.querySelector('#se-status');
      if (st) { st.textContent = `Could not load this skill (${why}). Close and reopen it; nothing was changed.`; st.style.color = 'var(--red)'; }
      const sv = win.querySelector('#se-save');
      if (sv) sv.title = 'The skill did not load, so there is nothing safe to save';
    };
    fetch(API_BASE + `/api/skills/${encodeURIComponent(scope)}/${encodeURIComponent(name)}?` + params.toString())
      .then(async r => {
        let data = null;
        try { data = await r.json(); } catch (_) { /* not JSON */ }
        return { ok: r.ok, status: r.status, data };
      })
      .then(({ ok, status, data }) => {
        if (!ok || !data || data.error) { loadFailed((data && data.error) || ('HTTP ' + status)); return; }
        const descEl = win.querySelector('#se-description');
        const bodyEl = win.querySelector('#se-body');
        if (descEl) descEl.value = data.description || '';
        if (bodyEl) bodyEl.value = data.body || '';
        win.dataset.seLoaded = '1';
        const sv = win.querySelector('#se-save');
        if (sv) { sv.disabled = false; sv.removeAttribute('title'); }
        _seLintDescription(modalId);
      })
      .catch(e => loadFailed(e && e.message ? e.message : 'network error'));
  }
}

function _seToggleProjectPicker(modalId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const scopeRadio = win.querySelector(`input[name="${CSS.escape('se-scope-' + modalId)}"]:checked`);
  const sel = win.querySelector('#se-project');
  if (sel) sel.style.display = (scopeRadio?.value === 'project') ? '' : 'none';
}

function _seLintDescription(modalId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const descEl = win.querySelector('#se-description');
  const lintEl = win.querySelector('#se-lint');
  if (!descEl || !lintEl) return;
  const warnings = lintSkillDescription(descEl.value);
  lintEl.innerHTML = warnings.length
    ? warnings.map(w => `&#x26A0; ${esc(w)}`).join('<br>')
    : '';
}

async function saveSkillFromEditor(modalId, isNew, origScope, origName, origProjectId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const statusEl = win.querySelector('#se-status');
  if (!isNew && win.dataset.seLoaded !== '1') return;   // never save over a skill that did not load
  const name = isNew ? (win.querySelector('#se-name')?.value || '').trim() : origName;
  const description = (win.querySelector('#se-description')?.value || '').trim();
  const body = win.querySelector('#se-body')?.value || '';
  const scopeRadio = win.querySelector(`input[name="${CSS.escape('se-scope-' + modalId)}"]:checked`);
  const scope = isNew ? (scopeRadio?.value || 'global') : origScope;
  const projectId = isNew
    ? (scope === 'project' ? (win.querySelector('#se-project')?.value || '') : '')
    : (origProjectId || '');

  if (!name) { statusEl.textContent = 'Name is required'; statusEl.style.color = 'var(--red)'; return; }
  if (!description) { statusEl.textContent = 'Description is required'; statusEl.style.color = 'var(--red)'; return; }
  if (scope === 'project' && !projectId) { statusEl.textContent = 'Pick a project for project-scoped skills'; statusEl.style.color = 'var(--red)'; return; }

  statusEl.textContent = 'Saving...';
  statusEl.style.color = 'var(--text-faint)';

  try {
    const url = isNew
      ? (API_BASE + '/api/skills')
      : (API_BASE + `/api/skills/${encodeURIComponent(scope)}/${encodeURIComponent(name)}`);
    const method = isNew ? 'POST' : 'PUT';
    const payload = isNew
      ? { name, description, body, scope, project_id: projectId || undefined }
      : { description, body, project_id: projectId || undefined };
    const res = await humanProofFetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (res === null) return;
    const data = res.body;
    if (!res.ok || data.error) {
      statusEl.textContent = data.error || ('HTTP ' + res.status);
      statusEl.style.color = 'var(--red)';
      return;
    }
    statusEl.textContent = 'Saved';
    statusEl.style.color = 'var(--green)';
    // Refresh list + close after a beat
    _allSkillsCache.loaded = false;
    loadAllSkills();
    setTimeout(() => closeModalById(modalId), 400);
  } catch(e) {
    statusEl.textContent = 'Save failed: ' + e.message;
    statusEl.style.color = 'var(--red)';
  }
}

async function archiveSkillAction(scope, name, projectId) {
  const verb = (scope === 'global') ? 'Archive' : 'Delete';
  if (!confirm(`${verb} skill "${name}"?`)) return;
  try {
    const params = new URLSearchParams();
    if (projectId) params.set('project_id', projectId);
    if (scope !== 'global') params.set('archive', 'false');
    const res = await humanProofFetch(API_BASE + `/api/skills/${encodeURIComponent(scope)}/${encodeURIComponent(name)}?` + params.toString(), { method: 'DELETE' });
    if (res === null) return;
    const data = res.body;
    if (!res.ok || data.error) { showToast(data.error || 'Failed', 4000); return; }
    showToast(data.action === 'archived' ? 'Archived' : 'Deleted');
    _allSkillsCache.loaded = false;
    loadAllSkills();
  } catch(e) { showToast('Action failed: ' + e.message, 4000); }
}

async function deleteSkillAction(scope, name, projectId, hard) {
  if (!confirm(`Permanently delete archived skill "${name}"? This cannot be undone.`)) return;
  try {
    // For archive scope, we use a different delete endpoint pattern — currently
    // archived skills delete via filesystem path; expose this through DELETE on
    // archive scope. (Backend handles archive as a scope.)
    const res = await humanProofFetch(API_BASE + `/api/skills/archive/${encodeURIComponent(name)}?archive=false`, { method: 'DELETE' });
    if (res === null) return;
    if (!res.ok) {
      // Fallback: archive scope delete may not be exposed; just hide locally
      showToast('Could not delete archived skill (manual cleanup required)', 4000);
    } else {
      showToast('Deleted');
    }
    _allSkillsCache.loaded = false;
    loadAllSkills();
  } catch(e) { showToast('Delete failed: ' + e.message, 4000); }
}

async function restoreSkillAction(name) {
  try {
    const res = await humanProofFetch(API_BASE + `/api/skills/archive/${encodeURIComponent(name)}/restore`, { method: 'POST' });
    if (res === null) return;
    const data = res.body;
    if (!res.ok || data.error) { showToast(data.error || 'Failed', 4000); return; }
    showToast('Restored to global skills');
    _allSkillsCache.loaded = false;
    loadAllSkills();
  } catch(e) { showToast('Restore failed: ' + e.message, 4000); }
}

// ── Skills import (paste / folder / Git URL / cross-project) ─────────────────

let win_gitStaging = {}; // modalId -> staging_id (set when multi-skill picker is shown)
let win_importPluginSource = {}; // modalId -> { source: 'git'|'folder', staging_id?, path? }

function _renderPluginBanner(plugin) {
  if (!plugin) return '';
  const stats = [];
  if (plugin.skill_count) stats.push(`${plugin.skill_count} skill${plugin.skill_count===1?'':'s'}`);
  if (plugin.command_count) stats.push(`${plugin.command_count} command${plugin.command_count===1?'':'s'}`);
  if (plugin.agent_count) stats.push(`${plugin.agent_count} sub-agent${plugin.agent_count===1?'':'s'}`);
  if (plugin.hook_count) stats.push(`${plugin.hook_count} hook${plugin.hook_count===1?'':'s'}`);
  const statsLine = stats.length ? stats.join(' · ') : 'no managed components';
  const readme = (plugin.readme_excerpt || '').trim();
  const readmeHTML = readme
    ? `<div style="font-size:11px;color:var(--text-mute);margin-top:6px;line-height:1.5;max-height:80px;overflow-y:auto;white-space:pre-wrap;font-family:inherit">${esc(readme.slice(0, 360))}${readme.length>360?'…':''}</div>`
    : '';
  const hookNote = plugin.has_hooks
    ? `<div style="font-size:11px;color:var(--amber);margin-top:6px">&#x26A0; Hooks won't be installed by Clayrune (they run arbitrary shell code). To enable them, install the whole plugin via CC's <code>/plugin</code> command.</div>`
    : '';
  return `<div style="padding:10px 12px;border:1px solid var(--accent-dim);background:var(--accent-dim);border-radius:6px;margin-bottom:10px">
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <span style="font-size:11px;background:var(--accent);color:#fff;padding:2px 8px;border-radius:3px;font-weight:600">PLUGIN</span>
      <span style="font-size:13px;font-weight:600;color:var(--text)">${esc(plugin.name)}</span>
      <span style="font-size:11px;color:var(--text-faint)">${esc(statsLine)}</span>
    </div>
    ${readmeHTML}
    ${hookNote}
  </div>`;
}

function _renderFullPluginButton(modalId) {
  return `<button class="btn-add" style="margin-bottom:10px;width:100%" onclick="_doSkillImportFullPlugin('${modalId}')">
    Install full plugin (skills + commands + sub-agents)
  </button>`;
}

// ── Import security scanner — quarantine banner (MC-912) ───────────────────
//
// A blocked import returns {quarantined: true, tier, findings, quarantine_id,
// message, scan_crashed} instead of installing. This is NOT a silent backend
// refusal: findings render with the offending file/line/snippet, and (unless
// the scan itself crashed — fail-closed, not forceable) a "force install
// anyway" button re-submits the SAME request with force:true.

function _severityColor(sev) {
  if (sev === 'critical') return 'var(--red)';
  if (sev === 'warning') return 'var(--amber)';
  return 'var(--text-faint)';
}

function _scanFindingRows(findings) {
  return (findings || []).map(f => `
    <div style="padding:6px 8px;border-left:3px solid ${_severityColor(f.severity)};margin-bottom:4px;background:var(--surface2)">
      <div style="font-size:11px;font-weight:600;color:var(--text)">${esc(f.category)}
        <span style="font-weight:400;color:var(--text-faint)">(${esc(f.severity)}) — ${esc(f.file)}${f.line ? ':' + f.line : ''}</span></div>
      <div style="font-size:11px;color:var(--text-mute);margin-top:2px">${esc(f.detail)}</div>
      ${f.snippet ? `<div style="font-family:var(--mono);font-size:11px;color:var(--text-faint);margin-top:2px;white-space:pre-wrap;overflow-wrap:anywhere">${esc(f.snippet)}</div>` : ''}
    </div>`).join('');
}

function _quarantineBannerHTML(verdict, retryOnclick) {
  const rows = _scanFindingRows(verdict.findings);
  const crashNote = verdict.scan_crashed
    ? `<div style="font-size:11px;color:var(--red);margin-top:6px">Scanner crashed during this scan — quarantined regardless of trust tier. This cannot be forced past; the scan itself failed, not just a finding.</div>`
    : '';
  const forceBtn = verdict.scan_crashed ? '' : `<button class="btn-secondary" style="margin-top:8px" onclick="${esc(retryOnclick)}">Force install anyway</button>`;
  return `<div id="si-quarantine-banner" style="padding:10px 12px;border:1px solid var(--red);background:var(--surface2);border-radius:6px;margin-bottom:10px">
    <div style="font-size:12px;font-weight:600;color:var(--red)">&#x26D4; Import blocked by security scan (trust tier: ${esc(verdict.tier || 'community')})</div>
    <div style="font-size:11px;color:var(--text-faint);margin-top:4px">Quarantined at skills.quarantine/${esc(verdict.quarantine_id || '')} — content preserved, nothing was installed.</div>
    <div style="margin-top:8px">${rows}</div>
    ${crashNote}
    ${forceBtn}
  </div>`;
}

function _siShowQuarantine(modalId, verdict, retryOnclick) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const old = win.querySelector('#si-quarantine-banner');
  if (old) old.remove();
  const wrapper = win.querySelector(`#si-status-${modalId}`)?.closest('div[style*="flex-direction:column"]');
  if (wrapper) wrapper.insertAdjacentHTML('afterbegin', _quarantineBannerHTML(verdict, retryOnclick));
}

// The end of a successful import. A trusted source may install with cautions,
// and any source with a note about a file the scan did not read
// (skill_import_guard.evaluate); then the window stays open and shows them.
// A forced install has already shown its findings in the banner it replaces.
function _siImported(modalId, rec, message, forced) {
  const win = openModals.get(modalId)?.element;
  const cautions = forced ? [] : ((rec && rec.scan_findings) || []);
  if (!cautions.length || !win) {
    _siStatus(modalId, message, 'var(--green)');
    setTimeout(() => closeModalById(modalId), 600);
    return;
  }
  win.querySelector('#si-quarantine-banner')?.remove();
  _siStatus(modalId, message + ', with cautions. Read them above.', 'var(--amber)');
  const wrapper = win.querySelector(`#si-status-${modalId}`)?.closest('div[style*="flex-direction:column"]');
  if (wrapper) wrapper.insertAdjacentHTML('afterbegin', `<div id="si-quarantine-banner" style="padding:10px 12px;border:1px solid var(--amber);background:var(--surface2);border-radius:6px;margin-bottom:10px">
    <div style="font-size:12px;font-weight:600;color:var(--text)">Imported, with cautions from the scan</div>
    <div style="margin-top:8px">${_scanFindingRows(cautions)}</div>
  </div>`);
}

async function _doSkillImportFullPlugin(modalId, force) {
  const src = win_importPluginSource[modalId];
  if (!src) { _siStatus(modalId, 'no plugin source for this modal', 'var(--red)'); return; }
  _siStatus(modalId, force ? 'Forcing install...' : 'Installing full plugin...');
  try {
    const body = src.source === 'git'
      ? { staging_id: src.staging_id, force: !!force }
      : { path: src.path, force: !!force };
    const res = await humanProofFetch(API_BASE + '/api/skills/import/plugin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (res === null) return;
    const data = res.body;
    if (data.quarantined) {
      _siShowQuarantine(modalId, data, `_doSkillImportFullPlugin('${modalId}', true)`);
      _siStatus(modalId, data.message || 'Blocked by security scan', 'var(--red)');
      return;
    }
    if (!res.ok || data.error) { _siStatus(modalId, data.error || 'HTTP ' + res.status, 'var(--red)'); return; }
    _siStatus(modalId, data.message || 'Installed', 'var(--green)');
    showToast(data.message || ('Installed ' + (data.plugin_name || 'plugin')), 6000);
    win_importPluginSource[modalId] = null;
    win_gitStaging[modalId] = null;
    _allSkillsCache.loaded = false;
    loadAllSkills();
    setTimeout(() => closeModalById(modalId), 800);
  } catch(e) {
    _siStatus(modalId, 'Install failed: ' + e.message, 'var(--red)');
  }
}

function _toggleSkillsImportMenu(event) {
  event.stopPropagation();
  const menu = document.getElementById('skills-import-menu');
  if (!menu) return;
  const willOpen = menu.style.display === 'none';
  menu.style.display = willOpen ? 'block' : 'none';
  if (willOpen) {
    setTimeout(() => {
      const closeOnce = (e) => {
        if (!document.getElementById('skills-import-wrapper')?.contains(e.target)) {
          menu.style.display = 'none';
          document.removeEventListener('click', closeOnce);
        }
      };
      document.addEventListener('click', closeOnce);
    }, 0);
  }
}

function _hideSkillsImportMenu() {
  const menu = document.getElementById('skills-import-menu');
  if (menu) menu.style.display = 'none';
}

function _defaultImportContext() {
  // If the user is viewing a specific project's skills, default the import there.
  const pid = (_allSkillsFilter.project && _allSkillsFilter.project !== 'all') ? _allSkillsFilter.project : '';
  return {
    scope: pid ? 'project' : 'global',
    projectId: pid || null,
  };
}

function _importContextHTML(modalId, ctx) {
  const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path);
  return `
    <div style="display:flex;gap:12px;align-items:center">
      <label style="font-size:12px;color:var(--text);display:flex;gap:4px;align-items:center;cursor:pointer">
        <input type="radio" name="si-scope-${modalId}" value="global" ${ctx.scope==='global'?'checked':''}
          onchange="_siToggleProject('${modalId}')"> Global
      </label>
      <label style="font-size:12px;color:var(--text);display:flex;gap:4px;align-items:center;cursor:pointer">
        <input type="radio" name="si-scope-${modalId}" value="project" ${ctx.scope==='project'?'checked':''}
          onchange="_siToggleProject('${modalId}')"> Project
      </label>
      <select id="si-project-${modalId}" style="padding:5px 8px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);${ctx.scope==='project'?'':'display:none'}">
        <option value="">— pick a project —</option>
        ${realProjects.map(p =>
          `<option value="${esc(p.id)}"${ctx.projectId===p.id?' selected':''}>${esc(p.name||p.id)}</option>`
        ).join('')}
      </select>
    </div>`;
}

function _siToggleProject(modalId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const radio = win.querySelector(`input[name="si-scope-${modalId}"]:checked`);
  const sel = win.querySelector(`#si-project-${modalId}`);
  if (sel) sel.style.display = (radio?.value === 'project') ? '' : 'none';
}

function _siReadContext(modalId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return null;
  const radio = win.querySelector(`input[name="si-scope-${modalId}"]:checked`);
  const scope = radio?.value || 'global';
  const projectId = scope === 'project' ? (win.querySelector(`#si-project-${modalId}`)?.value || '') : '';
  if (scope === 'project' && !projectId) return { error: 'Pick a project for project-scoped import' };
  return { scope, projectId: projectId || null };
}

function _siModalShell(modalId, title, bodyHTML, footerHTML) {
  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 720);
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">&#x1F9E9; ${esc(title)}</span>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div style="padding:4px 24px 20px 28px;display:flex;flex-direction:column;gap:12px">
      ${bodyHTML}
      <div style="display:flex;gap:8px;align-items:center;justify-content:flex-end">
        <span id="si-status-${modalId}" style="font-size:11px;color:var(--text-faint);margin-right:auto"></span>
        ${footerHTML}
      </div>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);
  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);
  return win;
}

function _siStatus(modalId, msg, color) {
  const el = document.querySelector(`#si-status-${modalId}`);
  if (el) {
    el.textContent = msg || '';
    el.style.color = color || 'var(--text-faint)';
  }
}

// ── Paste SKILL.md ───────────────────────────────────────────────────────────

function openSkillImportPaste() {
  _hideSkillsImportMenu();
  const modalId = '__skill_import_paste';
  if (openModals.has(modalId)) { focusModal(modalId); return; }
  const ctx = _defaultImportContext();
  const body = `
    <div style="font-size:11px;color:var(--text-faint)">Paste the full SKILL.md content (frontmatter + body). The skill name comes from the <code>name:</code> field, or you can override it below.</div>
    ${_importContextHTML(modalId, ctx)}
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Override name (optional)</label>
      <input type="text" id="sip-name" placeholder="leave blank to use frontmatter name"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">SKILL.md content</label>
      <textarea id="sip-content" rows="18" placeholder="---&#10;name: my-skill&#10;description: ...&#10;---&#10;&#10;# body markdown"
        style="width:100%;padding:8px 10px;font-size:12px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);resize:vertical;font-family:var(--mono);line-height:1.5"></textarea>
    </div>`;
  const footer = `
    <button class="btn-secondary" onclick="closeModalById('${modalId}')">Cancel</button>
    <button class="btn-add" onclick="_doSkillImportPaste('${modalId}')">Import</button>`;
  _siModalShell(modalId, 'Paste SKILL.md', body, footer);
}

async function _doSkillImportPaste(modalId, force) {
  const ctx = _siReadContext(modalId);
  if (!ctx || ctx.error) { _siStatus(modalId, ctx?.error || 'invalid context', 'var(--red)'); return; }
  const win = openModals.get(modalId).element;
  const content = win.querySelector('#sip-content')?.value || '';
  const name = (win.querySelector('#sip-name')?.value || '').trim();
  if (!content.trim()) { _siStatus(modalId, 'paste content is empty', 'var(--red)'); return; }
  _siStatus(modalId, force ? 'Forcing install...' : 'Importing...');
  try {
    const res = await humanProofFetch(API_BASE + '/api/skills/import/paste', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, scope: ctx.scope, project_id: ctx.projectId, name: name || undefined, force: !!force }),
    });
    if (res === null) return;
    const data = res.body;
    if (data.quarantined) {
      _siShowQuarantine(modalId, data, `_doSkillImportPaste('${modalId}', true)`);
      _siStatus(modalId, data.message || 'Blocked by security scan', 'var(--red)');
      return;
    }
    if (!res.ok || data.error) { _siStatus(modalId, data.error || 'HTTP ' + res.status, 'var(--red)'); return; }
    _siStatus(modalId, 'Imported', 'var(--green)');
    _allSkillsCache.loaded = false;
    loadAllSkills();
    setTimeout(() => closeModalById(modalId), 500);
  } catch(e) {
    _siStatus(modalId, 'Import failed: ' + e.message, 'var(--red)');
  }
}

// ── Import from folder ───────────────────────────────────────────────────────

function openSkillImportFolder() {
  _hideSkillsImportMenu();
  const modalId = '__skill_import_folder';
  if (openModals.has(modalId)) { focusModal(modalId); return; }
  const ctx = _defaultImportContext();
  const body = `
    <div style="font-size:11px;color:var(--text-faint)">Path to a folder containing <code>SKILL.md</code>, or a parent folder with skill subfolders. If multiple skills are found you'll pick one.</div>
    ${_importContextHTML(modalId, ctx)}
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Folder path</label>
      <input type="text" id="sif-path" placeholder="/path/to/skill or C:\\path\\to\\skill"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Override name (optional)</label>
      <input type="text" id="sif-name" placeholder="leave blank to use folder name / frontmatter"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div id="sif-candidates" style="display:none"></div>`;
  const footer = `
    <button class="btn-secondary" onclick="closeModalById('${modalId}')">Cancel</button>
    <button class="btn-add" onclick="_doSkillImportFolder('${modalId}')">Import</button>`;
  _siModalShell(modalId, 'Import from folder', body, footer);
}

async function _doSkillImportFolder(modalId, selectedRelDir, force) {
  const ctx = _siReadContext(modalId);
  if (!ctx || ctx.error) { _siStatus(modalId, ctx?.error || 'invalid context', 'var(--red)'); return; }
  const win = openModals.get(modalId).element;
  const path = (win.querySelector('#sif-path')?.value || '').trim();
  const name = (win.querySelector('#sif-name')?.value || '').trim();
  if (!path) { _siStatus(modalId, 'path is required', 'var(--red)'); return; }
  _siStatus(modalId, force ? 'Forcing install...' : 'Importing...');
  try {
    const res = await humanProofFetch(API_BASE + '/api/skills/import/folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path, scope: ctx.scope, project_id: ctx.projectId,
        name: name || undefined, selected_rel_dir: selectedRelDir, force: !!force,
      }),
    });
    if (res === null) return;
    const data = res.body;
    if (data.quarantined) {
      _siShowQuarantine(modalId, data, `_doSkillImportFolder('${modalId}', ${JSON.stringify(selectedRelDir || null)}, true)`);
      _siStatus(modalId, data.message || 'Blocked by security scan', 'var(--red)');
      return;
    }
    if (!res.ok || data.error) { _siStatus(modalId, data.error || 'HTTP ' + res.status, 'var(--red)'); return; }
    if (data.multiple) {
      // Show candidate picker (+ optional plugin banner)
      win_importPluginSource[modalId] = data.plugin
        ? { source: 'folder', path: path }
        : null;
      const wrap = win.querySelector('#sif-candidates');
      wrap.style.display = '';
      const pluginBanner = _renderPluginBanner(data.plugin);
      const fullPluginBtn = data.plugin ? _renderFullPluginButton(modalId) : '';
      const skillLabel = data.plugin
        ? `Or install just one of the ${data.candidates.length} skill${data.candidates.length===1?'':'s'} the plugin contains:`
        : 'Multiple skills found — pick one to install:';
      wrap.innerHTML = `
        ${pluginBanner}
        ${fullPluginBtn}
        <div style="font-size:12px;color:var(--text);margin-bottom:6px">${skillLabel}</div>
        ${(data.candidates || []).map(c => `
          <div style="display:flex;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--border);border-radius:4px;margin-bottom:4px">
            <div style="flex:1">
              <div style="font-size:13px;font-weight:600">${esc(c.name)}</div>
              <div style="font-size:11px;color:var(--text-faint);font-family:var(--mono)">${esc(c.rel_dir || '(root)')}</div>
              <div style="font-size:11px;color:var(--text-mute);margin-top:2px">${esc(c.description || '')}</div>
            </div>
            <button class="btn-tiny" onclick="_doSkillImportFolder('${window.jsAttr(modalId)}', '${window.jsAttr(c.rel_dir)}')">Install this</button>
          </div>
        `).join('')}`;
      _siStatus(modalId, data.plugin ? 'Plugin detected. Choose what to install.' : 'Pick one of the candidates above', 'var(--text-faint)');
      return;
    }
    _siStatus(modalId, 'Imported', 'var(--green)');
    _allSkillsCache.loaded = false;
    loadAllSkills();
    setTimeout(() => closeModalById(modalId), 500);
  } catch(e) {
    _siStatus(modalId, 'Import failed: ' + e.message, 'var(--red)');
  }
}

// ── Import from Git URL ──────────────────────────────────────────────────────

function openSkillImportGit() {
  _hideSkillsImportMenu();
  const modalId = '__skill_import_git';
  if (openModals.has(modalId)) { focusModal(modalId); return; }
  const ctx = _defaultImportContext();
  const body = `
    <div style="font-size:11px;color:var(--text-faint)">Public Git URL. Accepts bare repo URLs <em>and</em> GitHub web URLs pointing at a subfolder (<code>github.com/owner/repo/tree/main/path/to/skill</code>) — Clayrune extracts the repo + ref + path. HTTPS recommended; private repos require system-git auth.</div>
    ${_importContextHTML(modalId, ctx)}
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Git URL</label>
      <input type="text" id="sig-url" placeholder="https://github.com/owner/repo.git"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Branch / tag (optional)</label>
      <input type="text" id="sig-ref" placeholder="main"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div>
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Override name (optional, single-skill repos only)</label>
      <input type="text" id="sig-name" placeholder="leave blank to use frontmatter name"
        style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:var(--mono)">
    </div>
    <div id="sig-candidates" style="display:none"></div>`;
  const footer = `
    <button class="btn-secondary" id="sig-cancel-${modalId}" onclick="_doSkillImportGitCancel('${modalId}')">Cancel</button>
    <button class="btn-add" id="sig-import-${modalId}" onclick="_doSkillImportGit('${modalId}')">Clone &amp; import</button>`;
  _siModalShell(modalId, 'Import from Git URL', body, footer);
  win_gitStaging[modalId] = null;
}

async function _doSkillImportGit(modalId) {
  const ctx = _siReadContext(modalId);
  if (!ctx || ctx.error) { _siStatus(modalId, ctx?.error || 'invalid context', 'var(--red)'); return; }
  const win = openModals.get(modalId).element;
  const url = (win.querySelector('#sig-url')?.value || '').trim();
  const ref = (win.querySelector('#sig-ref')?.value || '').trim();
  const name = (win.querySelector('#sig-name')?.value || '').trim();
  if (!url) { _siStatus(modalId, 'URL is required', 'var(--red)'); return; }
  _siStatus(modalId, 'Cloning...');
  try {
    const res = await humanProofFetch(API_BASE + '/api/skills/import/git', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url, ref: ref || undefined, scope: ctx.scope, project_id: ctx.projectId,
        name: name || undefined,
      }),
    });
    if (res === null) return;
    const data = res.body;
    if (data.quarantined) {
      // Auto-install path found exactly one candidate before it was blocked —
      // retry it directly (install-one against the preserved staging dir)
      // rather than re-cloning the whole repo.
      const candidate = (data.candidates || [])[0];
      win_gitStaging[modalId] = data.staging_id || null;
      _siShowQuarantine(modalId, data, `_doSkillImportGitInstallOne('${modalId}', ${JSON.stringify(candidate?.rel_dir || '')}, ${JSON.stringify(candidate?.name || '')}, true)`);
      _siStatus(modalId, data.message || 'Blocked by security scan', 'var(--red)');
      return;
    }
    if (!res.ok && !data.candidates) {
      _siStatus(modalId, data.error || 'HTTP ' + res.status, 'var(--red)');
      return;
    }
    if (data.installed) {
      _allSkillsCache.loaded = false;
      loadAllSkills();
      _siImported(modalId, data.installed, 'Imported ' + (data.installed.name || ''), false);
      return;
    }
    // Multi-skill repo OR plugin detected: show picker (+ optional plugin banner)
    win_gitStaging[modalId] = data.staging_id;
    win_importPluginSource[modalId] = data.plugin
      ? { source: 'git', staging_id: data.staging_id }
      : null;
    const wrap = win.querySelector('#sig-candidates');
    wrap.style.display = '';
    const pluginBanner = _renderPluginBanner(data.plugin);
    const fullPluginBtn = data.plugin ? _renderFullPluginButton(modalId) : '';
    const skillLabel = data.plugin
      ? `Or install just one of the ${data.candidates.length} skill${data.candidates.length===1?'':'s'} the plugin contains:`
      : `${(data.candidates || []).length} skills found in the repo — pick one:`;
    wrap.innerHTML = `
      ${pluginBanner}
      ${fullPluginBtn}
      <div style="font-size:12px;color:var(--text);margin-bottom:6px">${skillLabel}</div>
      ${(data.candidates || []).map(c => `
        <div style="display:flex;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--border);border-radius:4px;margin-bottom:4px">
          <div style="flex:1">
            <div style="font-size:13px;font-weight:600">${esc(c.name)}</div>
            <div style="font-size:11px;color:var(--text-faint);font-family:var(--mono)">${esc(c.rel_dir || '(root)')}</div>
            <div style="font-size:11px;color:var(--text-mute);margin-top:2px">${esc(c.description || '')}</div>
          </div>
          <button class="btn-tiny" onclick="_doSkillImportGitInstallOne('${window.jsAttr(modalId)}', '${window.jsAttr(c.rel_dir)}', '${window.jsAttr(c.name)}')">Install this</button>
        </div>
      `).join('')}`;
    _siStatus(modalId, data.plugin ? 'Plugin cloned. Choose what to install.' : 'Repo cloned. Pick a skill to install.', 'var(--text-faint)');
  } catch(e) {
    _siStatus(modalId, 'Import failed: ' + e.message, 'var(--red)');
  }
}

async function _doSkillImportGitInstallOne(modalId, relDir, defaultName, force) {
  const ctx = _siReadContext(modalId);
  if (!ctx || ctx.error) { _siStatus(modalId, ctx?.error || 'invalid context', 'var(--red)'); return; }
  const stagingId = win_gitStaging[modalId];
  if (!stagingId) { _siStatus(modalId, 'staging session expired — re-clone', 'var(--red)'); return; }
  _siStatus(modalId, force ? 'Forcing install...' : 'Installing...');
  try {
    const res = await humanProofFetch(API_BASE + '/api/skills/import/git/install', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        staging_id: stagingId,
        rel_dir: relDir,
        scope: ctx.scope, project_id: ctx.projectId,
        cleanup: true, force: !!force,
      }),
    });
    if (res === null) return;
    const data = res.body;
    if (data.quarantined) {
      _siShowQuarantine(modalId, data, `_doSkillImportGitInstallOne('${modalId}', ${JSON.stringify(relDir)}, ${JSON.stringify(defaultName)}, true)`);
      _siStatus(modalId, data.message || 'Blocked by security scan', 'var(--red)');
      return;
    }
    if (!res.ok || data.error) { _siStatus(modalId, data.error || 'HTTP ' + res.status, 'var(--red)'); return; }
    win_gitStaging[modalId] = null;
    _allSkillsCache.loaded = false;
    loadAllSkills();
    _siImported(modalId, data, 'Imported ' + (data.name || defaultName), force);
  } catch(e) {
    _siStatus(modalId, 'Install failed: ' + e.message, 'var(--red)');
  }
}

async function _doSkillImportGitCancel(modalId) {
  const stagingId = win_gitStaging[modalId];
  if (stagingId) {
    try {
      const result = await humanProofFetch(API_BASE + '/api/skills/import/git/cancel', {
        method: 'POST',
        body: JSON.stringify({ staging_id: stagingId }),
      });
      if (result === null) return;
      if (!result.ok) { _siStatus(modalId, result.body.error || 'Cancel failed', 'var(--red)'); return; }
    } catch(e) { _siStatus(modalId, 'Cancel failed: ' + e.message, 'var(--red)'); return; }
    win_gitStaging[modalId] = null;
  }
  closeModalById(modalId);
}

// ── Browse skills from other projects (cross-project copy) ───────────────────

function openSkillImportBrowse() {
  _hideSkillsImportMenu();
  const modalId = '__skill_import_browse';
  if (openModals.has(modalId)) { focusModal(modalId); return; }
  const ctx = _defaultImportContext();
  const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path);
  // If the active skills filter is on a specific project, default the SOURCE to that project too.
  const defaultSource = (_allSkillsFilter.project && _allSkillsFilter.project !== 'all')
    ? `project:${_allSkillsFilter.project}` : 'all';
  const body = `
    <div style="font-size:11px;color:var(--text-faint)">Pick a source to browse, pick a destination to install into, then click <strong>Install →</strong> on any row.</div>

    <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;padding:10px;background:var(--surface2);border:1px solid var(--border);border-radius:4px">
      <div style="flex:1;min-width:200px">
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px;font-weight:600">1. Browse from (source)</label>
        <select id="sib-source" onchange="_doSkillImportBrowseSearch('${modalId}')"
          style="width:100%;padding:5px 8px;font-size:12px;background:var(--surface1);border:1px solid var(--border);border-radius:4px;color:var(--text)">
          <option value="all"${defaultSource==='all'?' selected':''}>All sources (search required)</option>
          <option value="global"${defaultSource==='global'?' selected':''}>Global only</option>
          ${realProjects.map(p => {
            const v = `project:${esc(p.id)}`;
            return `<option value="${v}"${defaultSource===v?' selected':''}>${esc(p.name||p.id)} (project)</option>`;
          }).join('')}
        </select>
      </div>
      <div style="flex:2;min-width:240px">
        <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px;font-weight:600">2. Filter / search</label>
        <input type="text" id="sib-query" placeholder="leave empty to list all skills in source"
          oninput="clearTimeout(window._sibTimer); window._sibTimer = setTimeout(() => _doSkillImportBrowseSearch('${modalId}'), 250);"
          style="width:100%;padding:6px 10px;font-size:13px;background:var(--surface1);border:1px solid var(--border);border-radius:4px;color:var(--text)">
      </div>
    </div>

    <div style="padding:10px;background:var(--surface2);border:1px solid var(--border);border-radius:4px">
      <label style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:6px;font-weight:600">3. Install into (destination)</label>
      ${_importContextHTML(modalId, ctx)}
    </div>

    <div style="font-size:11px;color:var(--text);font-weight:600">4. Click <span style="color:var(--accent)">Install →</span> on the skill you want</div>
    <div id="sib-results" style="max-height:46vh;overflow-y:auto"></div>`;
  const footer = `
    <button class="btn-secondary" onclick="closeModalById('${modalId}')">Close</button>`;
  _siModalShell(modalId, 'Browse skills', body, footer);
  // Auto-load if a specific source is preselected (e.g. user was viewing a project filter).
  if (defaultSource !== 'all') _doSkillImportBrowseSearch(modalId);
}

// Newest search wins (SK6): there is no in-flight guard here on purpose (each
// keystroke pause starts a search), so a slow one that finishes after a later,
// faster one must not paint its older results over the newer ones.
let _sibSearchSeq = 0;
async function _doSkillImportBrowseSearch(modalId) {
  const win = openModals.get(modalId)?.element;
  if (!win) return;
  const seq = ++_sibSearchSeq;
  const q = (win.querySelector('#sib-query')?.value || '').trim();
  const source = win.querySelector('#sib-source')?.value || 'all';
  const resultsEl = win.querySelector('#sib-results');

  // "All sources" still requires a query (otherwise too noisy); specific sources can browse-all.
  if (source === 'all' && !q) {
    resultsEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text-faint);font-size:12px">Type to search, or pick a specific source above to browse it.</div>';
    return;
  }
  resultsEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text-faint);font-size:12px">Loading...</div>';

  const qLower = q.toLowerCase();
  let all = [];
  try {
    if (source === 'global') {
      const r = await fetch(API_BASE + '/api/skills');
      const arr = await r.json();
      all = arr.filter(s => s.scope === 'global');
      if (q) all = all.filter(s => ((s.name||'') + ' ' + (s.description||'')).toLowerCase().includes(qLower));
    } else if (source.startsWith('project:')) {
      const pid = source.slice('project:'.length);
      const r = await fetch(API_BASE + '/api/skills?project_id=' + encodeURIComponent(pid));
      const arr = await r.json();
      // Show this project's own skills first; globals appear underneath so the user knows what's also available here.
      all = arr.filter(s => s.scope === 'project' || s.scope === 'global');
      if (q) all = all.filter(s => ((s.name||'') + ' ' + (s.description||'')).toLowerCase().includes(qLower));
      all.sort((a, b) => (a.scope === 'project' ? 0 : 1) - (b.scope === 'project' ? 0 : 1)
        || (a.name||'').localeCompare(b.name||''));
    } else {
      // "All sources" search: keyword-rank across global + every project pool
      const realProjects = (allProjects || []).filter(p => !isIncognitoProject(p) && p.project_path);
      const seen = new Set();
      const r0 = await fetch(API_BASE + '/api/skills/search?q=' + encodeURIComponent(q) + '&limit=20');
      const arr0 = await r0.json();
      for (const s of arr0) {
        const k = s.scope + ':' + s.name + ':' + (s.project_id || '');
        if (!seen.has(k)) { seen.add(k); all.push(s); }
      }
      await Promise.all(realProjects.map(async p => {
        try {
          const r = await fetch(API_BASE + '/api/skills/search?q=' + encodeURIComponent(q) + '&project_id=' + encodeURIComponent(p.id) + '&limit=10');
          const arr = await r.json();
          for (const s of arr) {
            const k = s.scope + ':' + s.name + ':' + (s.project_id || '');
            if (!seen.has(k)) { seen.add(k); all.push(s); }
          }
        } catch(e) {}
      }));
      all.sort((a, b) => (b.score || 0) - (a.score || 0));
    }
  } catch(e) {
    if (seq !== _sibSearchSeq) return;
    resultsEl.innerHTML = `<div style="padding:24px;text-align:center;color:var(--red);font-size:12px">Search failed: ${esc(e.message)}</div>`;
    return;
  }
  if (seq !== _sibSearchSeq) return;

  if (!all.length) {
    resultsEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text-faint);font-size:12px">No skills found.</div>';
    return;
  }

  resultsEl.innerHTML = all.map((s, i) => {
    const projLabel = s.scope === 'project'
      ? ((allProjects || []).find(p => p.id === s.project_id)?.name || s.project_id || 'project')
      : (s.scope === 'archive' ? 'archive' : 'global');
    const pidArg = s.project_id ? `'${window.jsAttr(s.project_id)}'` : 'null';
    const idAttr = `sib-row-${i}`;
    const scoreLabel = (typeof s.score === 'number' && s.score > 0) ? `score ${s.score}` : '';
    return `<div id="${idAttr}" style="padding:8px 10px;border:1px solid var(--border);border-radius:4px;margin-bottom:6px">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <span style="font-size:13px;font-weight:600">${esc(s.name)}</span>
        <span style="font-size:10px;background:var(--surface2);color:var(--text-faint);padding:1px 6px;border-radius:3px">${esc(projLabel)}</span>
        ${scoreLabel ? `<span style="font-size:10px;color:var(--text-faint);margin-left:auto">${esc(scoreLabel)}</span>` : ''}
      </div>
      <div style="font-size:12px;color:var(--text-mute);margin-top:4px;line-height:1.4">${esc(s.description || '')}</div>
      <div style="display:flex;gap:6px;margin-top:6px;align-items:center">
        <button class="btn-tiny" onclick="_sibReadBody('${window.jsAttr(s.scope)}', '${window.jsAttr(s.name)}', ${pidArg}, '${idAttr}')">Read body</button>
        <button class="btn-add" style="padding:4px 10px;font-size:11px" onclick="_sibInstallHere('${modalId}', '${window.jsAttr(s.scope)}', '${window.jsAttr(s.name)}', ${pidArg})">Install &rarr;</button>
      </div>
      <div id="${idAttr}-body" style="display:none;margin-top:8px;padding:8px;background:var(--surface2);border-radius:4px;font-family:var(--mono);font-size:11px;white-space:pre-wrap;max-height:240px;overflow-y:auto"></div>
    </div>`;
  }).join('');
}

async function _sibReadBody(scope, name, projectId, rowId) {
  const bodyEl = document.getElementById(rowId + '-body');
  if (!bodyEl) return;
  if (bodyEl.style.display !== 'none') { bodyEl.style.display = 'none'; return; }
  bodyEl.style.display = '';
  bodyEl.textContent = 'Loading...';
  try {
    const params = new URLSearchParams({ include_body: 'true' });
    if (projectId) params.set('project_id', projectId);
    const r = await fetch(API_BASE + `/api/skills/${encodeURIComponent(scope)}/${encodeURIComponent(name)}?` + params.toString());
    const data = await r.json();
    if (!r.ok || data.error) { bodyEl.textContent = data.error || 'Failed'; return; }
    bodyEl.textContent = data.body || '(empty body)';
  } catch(e) { bodyEl.textContent = 'Load failed: ' + e.message; }
}

async function _sibInstallHere(modalId, srcScope, srcName, srcProjectId) {
  const ctx = _siReadContext(modalId);
  if (!ctx || ctx.error) { _siStatus(modalId, ctx?.error || 'invalid context', 'var(--red)'); return; }
  // Read full source skill
  _siStatus(modalId, 'Fetching source...');
  try {
    const params = new URLSearchParams({ include_body: 'true' });
    if (srcProjectId) params.set('project_id', srcProjectId);
    const rGet = await fetch(API_BASE + `/api/skills/${encodeURIComponent(srcScope)}/${encodeURIComponent(srcName)}?` + params.toString());
    const src = await rGet.json();
    if (!rGet.ok || src.error) { _siStatus(modalId, src.error || 'fetch failed', 'var(--red)'); return; }

    // POST as new skill in destination
    _siStatus(modalId, 'Installing...');
    const rPost = await humanProofFetch(API_BASE + '/api/skills', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: src.name,
        description: src.description,
        body: src.body || '',
        scope: ctx.scope,
        project_id: ctx.projectId,
      }),
    });
    if (rPost === null) return;
    const data = rPost.body;
    if (!rPost.ok || data.error) { _siStatus(modalId, data.error || 'install failed', 'var(--red)'); return; }
    _siStatus(modalId, 'Installed', 'var(--green)');
    _allSkillsCache.loaded = false;
    loadAllSkills();
  } catch(e) {
    _siStatus(modalId, 'Install failed: ' + e.message, 'var(--red)');
  }
}


// ── interop: page-called surface ─────────────────────────────────────────────
// Everything below is invoked from OUTSIDE this module — the inline script
// (sidebarNav) and static/generated inline event attributes, all of which
// resolve against the global object, never module scope.
window.openAllSkills = openAllSkills;                       // interop: sidebarNav('skills') in the inline script
window.openExtensions = openExtensions;                     // interop: Skills & MCP sidebar entry (inline onclick)
window.switchExtTab = switchExtTab;                         // interop: generated tab onclick
window.openAllSkillsForProject = openAllSkillsForProject;   // interop: project-modal three-dot menu (generated onclick)
window.loadAllSkills = loadAllSkills;                       // interop: generated onchange (project filter select, include-archived checkbox)
window.renderAllSkills = renderAllSkills;                   // interop: generated oninput/onchange (search box, scope select)
window.loadDistillerQueue = loadDistillerQueue;             // interop: generated onclick (Learning-queue + Health-diagnostics disclosure toggles)
window.promoteProposedByIdx = promoteProposedByIdx;         // interop: queue-row generated onclick (Promote → Project / Global)
window.reframeProposedByIdx = reframeProposedByIdx;         // interop: queue-row generated onclick (Reframe → Skill)
window.rejectProposedByIdx = rejectProposedByIdx;           // interop: queue-row generated onclick (Reject)
window.toggleProposedReadByIdx = toggleProposedReadByIdx;   // interop: queue-row generated onclick (read full)
window.openSkillEditor = openSkillEditor;                   // interop: generated onclick (+ New Skill, per-row Edit)
window._seToggleProjectPicker = _seToggleProjectPicker;     // interop: editor scope radios (generated onchange)
window._seLintDescription = _seLintDescription;             // interop: editor description textarea (generated oninput)
window.saveSkillFromEditor = saveSkillFromEditor;           // interop: editor Create/Save (generated onclick)
window.archiveSkillAction = archiveSkillAction;             // interop: row Archive/Delete (generated onclick)
window.deleteSkillAction = deleteSkillAction;               // interop: archived-row Delete (generated onclick)
window.restoreSkillAction = restoreSkillAction;             // interop: archived-row Restore (generated onclick)
window._toggleSkillsImportMenu = _toggleSkillsImportMenu;   // interop: Import ▾ button (generated onclick)
window.openSkillImportPaste = openSkillImportPaste;         // interop: import menu item (generated onclick)
window.openSkillImportFolder = openSkillImportFolder;       // interop: import menu item (generated onclick)
window.openSkillImportGit = openSkillImportGit;             // interop: import menu item (generated onclick)
window.openSkillImportBrowse = openSkillImportBrowse;       // interop: import menu item (generated onclick)
window._doSkillImportPaste = _doSkillImportPaste;           // interop: paste-modal Import (generated onclick)
window._doSkillImportFolder = _doSkillImportFolder;         // interop: folder-modal Import + candidate "Install this" (generated onclick)
window._doSkillImportGit = _doSkillImportGit;               // interop: git-modal "Clone & import" (generated onclick)
window._doSkillImportGitInstallOne = _doSkillImportGitInstallOne; // interop: git candidate "Install this" (generated onclick)
window._doSkillImportGitCancel = _doSkillImportGitCancel;   // interop: git-modal Cancel (generated onclick)
window._doSkillImportFullPlugin = _doSkillImportFullPlugin; // interop: "Install full plugin" (generated onclick)
window._siToggleProject = _siToggleProject;                 // interop: import-context scope radios (generated onchange)
window._doSkillImportBrowseSearch = _doSkillImportBrowseSearch; // interop: browse source select (onchange) + debounced query (oninput)
window._sibReadBody = _sibReadBody;                         // interop: browse-row "Read body" (generated onclick)
window._sibInstallHere = _sibInstallHere;                   // interop: browse-row "Install →" (generated onclick)
// Personas tab — every one of these is reached from a generated onclick/oninput
// or from sidebarNav()/the project menu in the inline script, so they must be
// bridged across the ES-module boundary or the handlers throw ReferenceError.
window.openAllPersonas = openAllPersonas;
window.openAllPersonasForProject = openAllPersonasForProject;
window.loadAllPersonas = loadAllPersonas;
window._personaRestore = _personaRestore;
window.renderAllPersonas = renderAllPersonas;
window._personaEditRow = _personaEditRow;
window._personasCreateNew = _personasCreateNew;
// ACCESSORS, not copies — same reason as _allSkillsFilter below: the filter
// bar's generated handlers property-write through the binding
// (`_allPersonasFilter.search=this.value`, `_allPersonasCache.loaded=false`),
// and loadAllPersonas REASSIGNS the cache object. A plain `window.x = x` would
// pin the stale object and the "reload me" flag would write into the void.
Object.defineProperty(window, '_allPersonasFilter', {
  get() { return _allPersonasFilter; },
  set(v) { _allPersonasFilter = v; },
});
Object.defineProperty(window, '_allPersonasCache', {
  get() { return _allPersonasCache; },
  set(v) { _allPersonasCache = v; },
});
// interop: the Learning-queue and Health-diagnostics disclosure headers write
// `_distillerQueueOpen=!_distillerQueueOpen` / `_distillerDiagOpen=!_distillerDiagOpen`
// from generated onclick attributes. Inline handlers resolve against the global
// object and can't see module-scoped `let` bindings — a plain tail assignment
// would copy the value once and silently diverge. The accessors route
// window-property reads/writes to the module bindings (one source of truth;
// the moved code itself stays byte-verbatim).
Object.defineProperty(window, '_distillerQueueOpen', {
  get() { return _distillerQueueOpen; },
  set(v) { _distillerQueueOpen = v; },
});
Object.defineProperty(window, '_distillerDiagOpen', {
  get() { return _distillerDiagOpen; },
  set(v) { _distillerDiagOpen = v; },
});
// Same bridge for the explorations "expand to prune noise" drawer toggle —
// without it the inline onclick wrote a disconnected global, the render kept
// reading the module-scoped `let` (always false), the drawer never opened, and
// the per-row Reject buttons stayed hidden (reported 2026-06-24).
Object.defineProperty(window, '_distillerExplorationsOpen', {
  get() { return _distillerExplorationsOpen; },
  set(v) { _distillerExplorationsOpen = v; },
});
// interop: the filter bar's generated oninput/onchange handlers property-write
// through the binding (`_allSkillsFilter.search=this.value` etc.), so the
// identifier must resolve on the global object. Accessor (not a copy) so the
// window property always reflects the live module binding.
Object.defineProperty(window, '_allSkillsFilter', {
  get() { return _allSkillsFilter; },
  set(v) { _allSkillsFilter = v; },
});
