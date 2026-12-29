import { loadProjectTabData } from './project-tab-data.js';
import { splitAgentLines } from './code-block.js';

let acExpanded = false;
// ── Agent Console (persistent bottom panel) ─────────────────────────────────

function updateHistoryStatus(sessionId, status) {
  const entry = agentHistory.find(h => h.sessionId === sessionId);
  if (entry) entry.status = status;
}

function toggleAgentConsole() {
  const el = document.getElementById('agent-console');
  acExpanded = !acExpanded;
  el.classList.toggle('collapsed', !acExpanded);
  el.classList.toggle('expanded', acExpanded);
  document.body.classList.toggle('console-open', acExpanded);
  document.body.classList.toggle('console-visible', !acExpanded && !el.classList.contains('hidden'));
}

function toggleConsoleSession(sessionId) {
  if (acOpenSessions.has(sessionId)) acOpenSessions.delete(sessionId);
  else acOpenSessions.add(sessionId);
  renderAgentConsole();
}

function renderAgentConsole() {
  const el = document.getElementById('agent-console');
  const body = document.getElementById('ac-body');
  const countEl = document.getElementById('ac-count');

  if (agentHistory.length === 0) {
    el.classList.add('hidden');
    document.body.classList.remove('console-open', 'console-visible');
    return;
  }

  el.classList.remove('hidden');
  if (!acExpanded) document.body.classList.add('console-visible');

  const runningCount = agentHistory.filter(h => h.status === 'running' || h.status === 'idle').length;
  const visibleHistory = agentHistory.filter(h => !isHivemindWorker(h));
  countEl.textContent = runningCount > 0 ? `${runningCount} running` : visibleHistory.length;
  countEl.classList.toggle('has-running', runningCount > 0);

  body.innerHTML = visibleHistory.map(h => {
    const isOpen = acOpenSessions.has(h.sessionId);
    const rawBuf = agentOutputBuffers[h.sessionId] || [];
    // Only split lines when panel is open (expensive for large buffers)
    const allLines = isOpen ? rawBuf.flatMap(splitAgentLines) : [];
    const lines = allLines.length > 200 ? allLines.slice(-200) : allLines;
    const outputHTML = (() => {
      if (!isOpen) return '';
      let result = '';
      let tableLines = [];
      function flushTable() {
        if (tableLines.length === 0) return;
        if (isPipeTable(tableLines)) {
          result += `<div class="hl-table">${buildPipeTable(tableLines)}</div>`;
        } else {
          result += `<div class="hl-table-pre">${tableLines.map(l => formatTableLine(esc(l))).join('\n')}</div>`;
        }
        tableLines = [];
      }
      for (const l of lines) {
        if (isTableLine(l)) {
          tableLines.push(l);
        } else if (tableLines.length > 0 && l.trim() === '') {
          tableLines.push(l);
        } else {
          flushTable();
          const cls = agentLineCls(l);
          // Same prompt-vs-special split as agentPanelHTML — prompts get image
          // thumbnails inlined; tool/error/etc. stay on plain esc.
          const html = cls.includes('agent-line-prompt')
            ? escPromptWithImages(l)
            : (cls.includes('agent-line-tool') || cls.includes('agent-line-error') || cls.includes('agent-line-followup') || cls.includes('agent-line-queued')
                ? esc(l) : formatAgentText(l));
          result += `<div class="${cls}" dir="auto">${html}</div>`;
        }
      }
      flushTable();
      return result;
    })();

    const stopBtn = (h.status === 'running' || h.status === 'idle')
      ? `<button class="ac-stop-btn" onclick="event.stopPropagation();stopAgent('${window.jsAttr(h.projectId)}','${esc(h.sessionId)}')" title="Stop agent">Stop</button>`
      : '';

    // Show last tool activity in console header for running sessions
    let lastTool = '';
    if (h.status === 'running') {
      for (let i = rawBuf.length - 1; i >= 0; i--) {
        if (rawBuf[i].startsWith('[tool:')) { lastTool = rawBuf[i]; break; }
      }
    }

    return `<div class="ac-session">
      <div class="ac-session-header" onclick="toggleConsoleSession('${esc(h.sessionId)}')">
        <span class="agent-status-dot ${h.status}"></span>
        <span class="ac-session-project">${esc(h.projectName)}</span>
        <span class="ac-session-task" title="${esc(h.task)}">${esc(h.task)}</span>
        ${lastTool ? `<span class="agent-activity" id="ac-activity-${esc(h.sessionId)}">${esc(lastTool)}</span>` : ''}
        ${stopBtn}
        <span class="ac-session-time">${h.startedAt ? timeAgoShort(h.startedAt) : ''}</span>
        <span class="ac-session-chevron ${isOpen ? 'open' : ''}">&#9654;</span>
      </div>
      <div class="ac-session-output ${isOpen ? 'open' : ''}" id="ac-output-${esc(h.sessionId)}">${outputHTML}</div>
    </div>`;
  }).join('');
}

function updateConsoleOutput(sessionId) {
  const el = document.getElementById(`ac-output-${sessionId}`);
  if (!el) return;
  const freshMount = !el.dataset.scrollInitialized;
  const wasPinned = freshMount || _isAgentOutputPinned(el);
  const lines = agentOutputBuffers[sessionId] || [];
  const lastEntry = lines[lines.length - 1];
  if (!lastEntry) return;

  // Split multi-line text blocks into individual lines; a code block stays whole
  const subLines = splitAgentLines(lastEntry);
  for (const lastLine of subLines) {
    // Group consecutive table lines into a single styled block
    if (isTableLine(lastLine)) {
      let block = el.lastElementChild;
      if (block && (block.classList.contains('hl-table') || block.classList.contains('hl-table-pre'))) {
        block._rawLines.push(lastLine);
      } else {
        block = document.createElement('div');
        block._rawLines = [lastLine];
        el.appendChild(block);
      }
      if (isPipeTable(block._rawLines)) {
        block.className = 'hl-table';
        block.innerHTML = buildPipeTable(block._rawLines);
      } else {
        block.className = 'hl-table-pre';
        block.innerHTML = block._rawLines.map(l => formatTableLine(esc(l))).join('\n');
      }
      continue;
    }
    if (lastLine.trim() === '') {
      const last = el.lastElementChild;
      if (last && (last.classList.contains('hl-table') || last.classList.contains('hl-table-pre'))) {
        last._rawLines.push(lastLine);
        continue;
      }
    }

    const div = document.createElement('div');
    const cls = agentLineCls(lastLine);
    div.className = cls;
    div.dir = 'auto';
    if (cls.includes('agent-line-tool') || cls.includes('agent-line-error') || cls.includes('agent-line-followup') || cls.includes('agent-line-queued') || cls.includes('agent-line-prompt')) {
      div.textContent = lastLine;
    } else {
      div.innerHTML = formatAgentText(lastLine);
    }
    el.appendChild(div);
  }
  if (wasPinned) {
    el.scrollTop = el.scrollHeight;
    if (freshMount && el.scrollHeight > 0) el.dataset.scrollInitialized = '1';
  }
}

// ── Memory tab ──────────────────────────────────────────────────────────────

const memoryCache = {};  // projectId -> { content, loaded }

function memoryTabHTML(p) {
  const cached = memoryCache[p.id];
  if (!cached) {
    return `<div class="memory-section"><div class="memory-hint">Loading...</div></div>`;
  }
  const pathHint = cached.path ? `<br><span style="font-family:'JetBrains Mono',monospace;font-size:10px;opacity:0.6">${esc(cached.path)}</span>` : '';
  return `<div class="memory-section">
    <div class="memory-hint">Claude's native MEMORY.md &mdash; read/written by agents directly, injected into every session as context.${pathHint}</div>
    <textarea class="memory-textarea" id="memory-editor-${esc(p.id)}" rows="16"
      placeholder="# Project Memory\n\n## Architecture Decisions\n- ...\n\n## Gotchas\n- ..."
    >${esc(cached.content || '')}</textarea>
    <div style="display:flex;align-items:center;gap:8px;margin-top:10px;flex-shrink:0">
      <button class="btn-save-rules" onclick="saveMemory('${window.jsAttr(p.id)}')">Save</button>
      <span class="rules-saved" id="memory-saved-${esc(p.id)}">Saved</span>
    </div>
  </div>`;
}

async function loadMemory(projectId) {
  try {
    const res = await fetch(API_BASE + '/api/project/' + projectId + '/memory');
    const data = await res.json();
    memoryCache[projectId] = { content: data.content || '', path: data.path || '', loaded: true };
  } catch(e) {
    memoryCache[projectId] = { content: '', path: '', loaded: true };
  }
  refreshModal();
}

async function saveMemory(projectId) {
  const el = document.getElementById('memory-editor-' + projectId);
  if (!el) return;
  try {
    const res = await fetch(API_BASE + '/api/project/' + projectId + '/memory', {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ content: el.value })
    });
    if (!res.ok) {
      // A refused save (over the index budget, or past what Claude loads,
      // MC-1134) used to flash "Saved" with nothing written.
      let why = '';
      try {
        const d = await res.json();
        why = d.detail || (d.overflow_bytes
          ? 'It is ' + d.overflow_bytes + ' bytes over the ' + d.budget_bytes + ' byte index budget.'
          : (d.error || ''));
      } catch(e) { /* no JSON body: the status alone is the reason */ }
      alert('Memory was not saved. ' + (why || 'The server answered ' + res.status + '.'));
      return;
    }
    memoryCache[projectId] = { content: el.value, loaded: true };
    flashSaved('memory-saved-' + projectId);
  } catch(e) { alert('Failed to save memory'); }
}

// ── Working state + standing positions (DAVE_DESIGN §3-4) ───────────────────
//
// These live in the SAME modal as MEMORY.md rather than getting their own
// sidebar entry: they are three layers of one thing, and split across three
// places nobody would ever compare them. Until now they had no surface at all
// — only agents could read them, which made "are the positions any good?" a
// question you could only answer by grepping the vault.

const daveCache = {};  // projectId -> { continuity, positions }

async function loadDave(projectId) {
  const base = API_BASE + '/api/project/' + projectId + '/memory';
  const blank = { threads: [], commitments: [], understanding: '', updated: '',
                  by_owner: {} };
  let continuity = blank, positions = [];
  try {
    const r = await fetch(base + '/continuity');
    if (r.ok) continuity = Object.assign({}, blank, await r.json());
  } catch (e) { /* leave blank; the panel says "nothing recorded yet" */ }
  try {
    const r = await fetch(base + '/positions');
    if (r.ok) { const d = await r.json(); if (Array.isArray(d)) positions = d; }
  } catch (e) { /* same */ }
  daveCache[projectId] = { continuity, positions };
  return daveCache[projectId];
}

function continuityHTML(p) {
  const c = (daveCache[p.id] || {}).continuity
    || { threads: [], commitments: [], understanding: '', updated: '', by_owner: {} };
  const id = esc(p.id);
  const when = c.updated
    ? `<div class="dave-meta">last rewritten ${esc(String(c.updated).replace('T', ' ').slice(0, 16))}</div>`
    : `<div class="dave-meta">never written &mdash; no session has checkpointed here yet</div>`;

  // One group per AGENT. The record is per-worker state: every agent on this
  // project shares its notes and its positions, but "what I was part-way
  // through" is not a project fact, and editing a merged view would write one
  // agent's threads into another's slots — the exact collision the owner
  // dimension was added to stop.
  // A response with no `by_owner` — an older server, or a fetch that failed
  // into `blank` — still has the merged slots, and the panel must show them
  // rather than go silently empty.
  let by = c.by_owner || {};
  if (!Object.keys(by).length) {
    by = { '': { threads: c.threads || [], commitments: c.commitments || [],
                 understanding: c.understanding || '', updated: c.updated || '' } };
  }
  const keys = Object.keys(by).sort((a, b) =>
    String(by[b].updated || '').localeCompare(String(by[a].updated || '')));
  const groups = keys.map(k => continuityGroupHTML(id, k, by[k] || {})).join('');

  return `<section class="dave-block">
    <div class="dave-head">Working state
      <span class="dave-sub">what each agent here is part-way through</span></div>
    <div class="memory-hint">Injected verbatim into every session, so it never
      competes for a retrieval slot. Fixed slots &mdash; 5 in flight, 5 promised,
      <b>per agent</b> &mdash; replaced whole on every write, which is why it
      never needs pruning. An agent sees its own slots in full and the others'
      named and capped. Agents rewrite these at checkpoints, so an edit here is
      a correction to the base they fold into, not a permanent note.
      <b>(project)</b> is the shared bucket: it reaches every agent, and is
      where anything you type without naming an agent goes.</div>
    ${groups}
    ${when}
  </section>`;
}

function continuityGroupHTML(id, owner, rec) {
  const k = esc(owner);
  const slug = owner ? owner.replace(/[^A-Za-z0-9_-]/g, '_') : '_shared';
  const label = owner ? esc(owner) : '(project)';
  return `<div class="dave-cont-owner" data-owner="${k}">
    <label class="dave-label">${label}</label>
    <textarea class="memory-textarea dave-ta" id="cont-und-${slug}-${id}" rows="2"
      placeholder="Where things stand — one or two sentences.">${esc(rec.understanding || '')}</textarea>
    <label class="dave-label">In flight &mdash; one per line, max 5</label>
    <textarea class="memory-textarea dave-ta" id="cont-thr-${slug}-${id}" rows="5"
      placeholder="Work started and not finished.">${esc((rec.threads || []).join('\n'))}</textarea>
    <label class="dave-label">Promised &mdash; one per line, max 5</label>
    <textarea class="memory-textarea dave-ta" id="cont-com-${slug}-${id}" rows="4"
      placeholder="Things this agent said it would do and has not done.">${esc((rec.commitments || []).join('\n'))}</textarea>
    <div class="dave-actions">
      <button class="btn-save-rules"
        onclick="saveContinuity('${id}', ${JSON.stringify(owner)})">Save ${label}</button>
      <span class="rules-saved" id="cont-saved-${slug}-${id}">Saved</span>
    </div>
  </div>`;
}

function positionCardHTML(pid, r) {
  const f = esc(r.file || '');
  const v = esc((r.verdict || 'declined').toLowerCase());
  return `<div class="dave-pos" data-file="${f}">
    <div class="dave-pos-top">
      <span class="dave-verdict dave-v-${v.replace(/[^a-z]/g, '') || 'other'}">${v}</span>
      <span class="dave-pos-subject">${esc(r.subject || '')}</span>
      <span class="dave-pos-date">${esc(r.decided || '')}</span>
    </div>
    <label class="dave-label">Reason &mdash; required; it is what lets this be re-opened</label>
    <textarea class="memory-textarea dave-ta" data-k="reason" rows="2">${esc(r.reason || '')}</textarea>
    <label class="dave-label">What would change our mind</label>
    <input class="dave-input" data-k="expires_when" value="${esc(r.expires_when || '')}"
      placeholder="the condition that reopens this">
    <label class="dave-label">Triggers &mdash; comma-separated terms that make it fire</label>
    <input class="dave-input" data-k="triggers" value="${esc(r.triggers || '')}"
      placeholder="left blank, it fires on words from the subject">
    <div class="dave-actions">
      <button class="btn-save-rules" onclick="savePosition('${window.jsAttr(pid)}','${f}')">Save</button>
      <button class="dave-forget" onclick="forgetPosition('${window.jsAttr(pid)}','${f}')">Forget</button>
    </div>
  </div>`;
}

function positionsHTML(p) {
  const list = (daveCache[p.id] || {}).positions || [];
  const body = list.length
    ? list.map(r => positionCardHTML(p.id, r)).join('')
    : `<div class="dave-empty">Nothing recorded yet. Agents write one when a
       question gets settled &mdash; you declined something proposed, or an agent
       evaluated something and recommended against it.</div>`;
  return `<section class="dave-block">
    <div class="dave-head">Standing positions
      <span class="dave-sub">what we decided, and why</span></div>
    <div class="memory-hint">A position outranks ordinary notes when its subject
      comes up, and renders in its own prompt block &mdash; so a wrong one is not
      dead weight, it actively misdirects. <b>Save</b> supersedes in place and
      keeps the old reasoning; <b>Forget</b> removes it for good. Reversing a
      call is a Save with a new reason, not a Forget.</div>
    ${body}
  </section>`;
}

async function saveContinuity(projectId, owner) {
  // Scoped to ONE agent's slots. Saving without an owner writes the shared
  // bucket, which every agent reads — it never overwrites anyone's own.
  const slug = owner ? String(owner).replace(/[^A-Za-z0-9_-]/g, '_') : '_shared';
  const g = k => (document.getElementById(k + slug + '-' + projectId) || {}).value || '';
  const lines = s => s.split('\n').map(x => x.trim()).filter(Boolean);
  try {
    const res = await fetch(API_BASE + '/api/project/' + projectId + '/memory/continuity', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        owner: owner || '',
        understanding: g('cont-und-'),
        threads: lines(g('cont-thr-')),
        commitments: lines(g('cont-com-'))
      })
    });
    if (!res.ok) throw new Error(await res.text());
    // Re-read rather than trust the form: the server caps the lists and trims
    // each line, so what was typed and what is stored can differ. The PUT
    // returns only the edited owner's slots, so refetch the whole record.
    await res.json();
    await loadDave(projectId);
    flashSaved('cont-saved-' + slug + '-' + projectId);
    refreshDavePanels(projectId);
  } catch (e) { alert('Failed to save working state: ' + e.message); }
}

function _posCardValues(projectId, file) {
  const card = document.querySelector(
    `[data-modal-id="__memory_${projectId}"] .dave-pos[data-file="${CSS.escape(file)}"]`);
  if (!card) return null;
  const out = {};
  card.querySelectorAll('[data-k]').forEach(el => { out[el.dataset.k] = el.value; });
  return out;
}

async function savePosition(projectId, file) {
  const rec = ((daveCache[projectId] || {}).positions || [])
    .find(r => r.file === file);
  const edited = _posCardValues(projectId, file);
  if (!rec || !edited) return;
  if (!(edited.reason || '').trim()) {
    alert('A reason is required. A verdict without one cannot be re-evaluated — '
          + 'use Forget if the position should go away entirely.');
    return;
  }
  try {
    const res = await fetch(API_BASE + '/api/project/' + projectId + '/memory/positions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      // Same subject and slug => the server supersedes in place rather than
      // adding a second, contradictory ruling on one question.
      body: JSON.stringify({
        subject: rec.subject, position: rec.verdict, reason: edited.reason,
        expires_when: edited.expires_when || '', triggers: edited.triggers || '',
        slug: file.replace(/^position_/, '').replace(/\.md$/, '')
      })
    });
    if (!res.ok) throw new Error(await res.text());
    await loadDave(projectId);
    refreshDavePanels(projectId);
  } catch (e) { alert('Failed to save position: ' + e.message); }
}

async function forgetPosition(projectId, file) {
  const rec = ((daveCache[projectId] || {}).positions || [])
    .find(r => r.file === file);
  if (!confirm('Forget this position?\n\n' + (rec ? rec.subject : file)
      + '\n\nIt stops steering every future turn on this subject. To reverse the '
      + 'call but keep the history, edit the reason and Save instead.')) return;
  try {
    const res = await fetch(API_BASE + '/api/project/' + projectId
      + '/memory/positions/' + encodeURIComponent(file), { method: 'DELETE' });
    if (!res.ok) throw new Error(await res.text());
    await loadDave(projectId);
    refreshDavePanels(projectId);
  } catch (e) { alert('Failed to forget position: ' + e.message); }
}

function refreshDavePanels(projectId) {
  const win = document.querySelector(`[data-modal-id="__memory_${projectId}"]`);
  if (!win) return;
  const p = allProjects.find(x => x.id === projectId) || { id: projectId };
  const c = win.querySelector('.dave-continuity');
  const s = win.querySelector('.dave-positions');
  if (c) c.innerHTML = continuityHTML(p);
  if (s) s.innerHTML = positionsHTML(p);
}

async function openMemoryModal(projectId) {
  const modalId = '__memory_' + projectId;
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    return;
  }

  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;

  if (!memoryCache[projectId]) {
    try {
      const res = await fetch(API_BASE + '/api/project/' + projectId + '/memory');
      const data = await res.json();
      memoryCache[projectId] = { content: data.content || '', path: data.path || '', loaded: true };
    } catch(e) {
      memoryCache[projectId] = { content: '', path: '', loaded: true };
    }
  }
  // Always re-read: working state changes every checkpoint, so a cached copy
  // would show yesterday's threads the one time it matters.
  await loadDave(projectId);

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  content.style.height = '78vh';
  content.innerHTML = `
    <div class="modal-header" style="padding:16px 24px 12px 28px">
      <div class="modal-window-controls">
        <button class="modal-minimize" onclick="minimizeModal('${esc(modalId)}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${esc(modalId)}')" title="Close">&#10005;</button>
      </div>
      <h2 style="margin:0;font-size:18px;font-weight:700;color:var(--text)">Memory &mdash; ${esc(p.name || p.id)}</h2>
    </div>
    <div class="memory-stack">
      <div class="dave-continuity">${continuityHTML(p)}</div>
      <div class="dave-positions">${positionsHTML(p)}</div>
      <section class="dave-block">
        <div class="dave-head">Memory index
          <span class="dave-sub">MEMORY.md &mdash; auto-loaded into every prompt</span></div>
        ${memoryTabHTML(p)}
      </section>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);
}

// ── Tab switch ──────────────────────────────────────────────────────────────

// Mobile: invoked from the modal three-dot menu to switch tabs and close the menu
function _mcMenuClose() {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  document.querySelectorAll('.modal-menu-sub.open').forEach(d => d.classList.remove('open'));
}
function _mcMenuSwitchTab(projectId, tab) {
  _mcMenuClose();
  switchModalTab(projectId, tab);
}

function switchModalTab(projectId, tab) {
  // MC-871 Change 3 — REVERSED the previous behaviour here (which prompted
  // "Discard unsaved changes?" on every tab switch, INCLUDING "← Back to
  // conversation" — the bug Ron actually hit). Leaving the Workflows tab
  // never loses the edit: `_wfState` is an in-memory singleton independent
  // of this DOM, and `_wfSyncTabsForProject` -> `_wfRemountDom` re-mounts
  // the SAME state when the tab is reopened (workflow-builder.js header).
  // What genuinely needs guarding is the one gap that claim depends on: a
  // field just typed into but never yet synced into `def` (this file's own
  // FIELD SYNC discipline only syncs at the next STRUCTURAL action) would be
  // silently dropped when the tab body's DOM is torn down below by
  // `refreshModal()`/`loadAgentLog()`/etc. `_wfSyncBeforeLeave` flushes that
  // in-flight text into the model first, so there is nothing left to lose —
  // no confirm needed BECAUSE nothing is discarded, not despite it.
  if (tab !== 'workflows' && modalActiveTab[projectId] === 'workflows'
      && typeof window._wfSyncBeforeLeave === 'function') {
    window._wfSyncBeforeLeave(projectId);
  }
  modalActiveTab[projectId] = tab;
  if (tab === 'agent-log') {
    window.loadCompletedAgentLog(projectId);
    // Agent Log is opened through this cross-module tab switch, not the old
    // collapsible toggle. Fetch recovery state once for this explicit read.
    window.loadDeliveryStatus?.(projectId);
    return;
  }
  if (tab === 'documents') {
    loadProjectDocuments(projectId);
    return;
  }
  if (tab === 'workflows') {
    refreshModal();          // make the panel (+ Loading placeholder) visible
    loadWorkflows(projectId); // then populate it from the journal scan
    return;
  }
  refreshModal();
  loadProjectTabData(projectId, tab);
}

// ── Workflow progress (ASCII tree reconstructed from on-disk CC journals) ─────
// CC's Workflow tool never streams per-agent progress to MC's agent channel
// (only the launch tool_use + final task-notification arrive), so the live tree
// is read from ~/.claude/projects/<enc>/<csid>/subagents/workflows/<id>/journal.jsonl
// server-side and rendered here as a monospace <pre>. Best-effort, read-only.
const _wfPollTimers = {};
function _wfStopPolling(projectId) {
  if (_wfPollTimers[projectId]) {
    clearInterval(_wfPollTimers[projectId]);
    delete _wfPollTimers[projectId];
  }
}
function _wfStartPolling(projectId) {
  if (_wfPollTimers[projectId]) return;  // already polling this project
  _wfPollTimers[projectId] = setInterval(() => {
    // Self-cancel once the tab is no longer active or the panel is gone.
    if ((modalActiveTab[projectId] || 'agent') !== 'workflows'
        || !document.getElementById('workflows-body-' + projectId)) {
      _wfStopPolling(projectId);
      return;
    }
    loadWorkflows(projectId);
  }, 3000);
}
// ── Clayrune workflows (MC-871 Q7 reversed — Ron, on seeing the tab: "can we
// open the canvas on the same page we use for the overall workflow menu?
// ... present the selection tabs at the top"). "any workflow with a node in
// this project" per spec — the CRUD list isn't project-scoped (workflows are
// global objects), so this filters client-side by walking each definition's
// flat `nodes` array for a matching project_id.
//
// FIXED BUG while doing this: this filter previously walked `w.steps` /
// `node.type === 'paths'` / `node.branches` — the pre-R2 nested-tree spine
// shape. Every real workflow in the store has been `format: 2` (flat `nodes`
// + `edges`, node types `agent`/`approval`/`action` — see
// static/js/workflow-builder.js's own header) since that rewrite landed;
// `mc/workflows.py::_migrate_v1_doc` rewrites any older record to that shape
// the moment it's read. So `w.steps` was always undefined on every payload
// this ever saw, and `_wfClayruneWorkflowsFor` always returned `[]` — the
// "Workflows" section could never have shown a real workflow. Rewritten below
// against the actual R2 shape: an `agent` node's project lives at
// `node.project_id`; an `action` node's lives at `node.config.project_id`
// (backlog_create/backlog_patch/desk_harvest all key it that way — see
// `_wfActionFieldsHTML`); `approval` nodes carry no project at all.
function _wfNodeHasProject(node, projectId) {
  if (!node) return false;
  if (node.type === 'agent') return node.project_id === projectId;
  if (node.type === 'action') return (node.config || {}).project_id === projectId;
  return false;
}
function _wfClayruneWorkflowsFor(projectId, list) {
  return (list || []).filter(w => (w.nodes || []).some(n => _wfNodeHasProject(n, projectId)));
}
// Re-fetched after a save in the builder modal so a newly created/edited
// workflow shows up here without a manual tab switch. workflow-builder.js
// owns whether that actually touches the mounted canvas (window._wfSyncTabsForProject
// no-ops when the workflow id set hasn't changed, so an in-progress edit is
// never clobbered by this).
async function refreshWorkflowsList() {
  document.querySelectorAll('[id^="workflows-body-"]').forEach(el => {
    const pid = el.id.slice('workflows-body-'.length);
    if ((modalActiveTab[pid] || 'agent') === 'workflows') loadWorkflows(pid);
  });
}
window.refreshWorkflowsList = refreshWorkflowsList;

// Skeleton built ONCE per tab-open: a tabs+canvas section workflow-builder.js
// owns (`#wfb-clayrune-section-<pid>`) and a separate CC fan-out section this
// file owns (`#wfb-fanout-section-<pid>`). Kept as two siblings, never one
// innerHTML blob, because `_wfStartPolling` re-runs this every 3s while a CC
// fan-out is live — a single blob would remount (and reset the pan/zoom/dirty
// state of) the live canvas every 3 seconds for a completely unrelated
// feature. The canvas section is rebuilt only when the set of workflows
// touching this project actually changes (window._wfSyncTabsForProject's own
// signature check); the fan-out section is cheap and stateless, so it is
// simply replaced every poll as before.
async function loadWorkflows(projectId) {
  const el = document.getElementById('workflows-body-' + projectId);
  if (!el) return;
  if (!document.getElementById('wfb-clayrune-section-' + projectId)) {
    // wfb-fill-col (MC-871 Change 1 amendment, desktop only — app.css): part
    // of the flex-column chain that lets the canvas grow to fill the tab
    // instead of sitting in a fixed-height stub under a scrolling page. A
    // no-op class at mobile widths, where this section keeps its plain block
    // layout.
    el.innerHTML = `<div id="wfb-clayrune-section-${esc(projectId)}" class="wfb-fill-col" style="margin-bottom:6px"></div>`
      + `<div id="wfb-fanout-section-${esc(projectId)}"></div>`;
  }

  try {
    const wfRes = await fetch(API_BASE + '/api/workflows');
    const mine = wfRes.ok ? _wfClayruneWorkflowsFor(projectId, await wfRes.json()) : [];
    // An error reply is not "this project has no workflows": synced as an empty
    // list over a built section it replaced the canvas being edited with the
    // empty state. Only a section that never loaded still takes the empty list.
    const built = document.getElementById('wfb-clayrune-section-' + projectId)?.dataset.wfBuilt === '1';
    if ((wfRes.ok || !built) && typeof window._wfSyncTabsForProject === 'function') window._wfSyncTabsForProject(projectId, mine);
  } catch (e) { /* the CC fan-out section below still renders on its own */ }

  const fanoutEl = document.getElementById('wfb-fanout-section-' + projectId);
  if (!fanoutEl) return;
  try {
    const res = await fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/workflows`);
    if (!res.ok) {
      fanoutEl.innerHTML = '<div style="color:var(--text-faint);font-style:italic">Could not load Claude Code fan-outs.</div>';
      _wfStopPolling(projectId);
      return;
    }
    const data = await res.json();
    const wfs = data.workflows || [];
    // Q6: the CC fan-out section is a transient 24h reconstruction — "when
    // none exist the section is absent, not empty."
    if (!wfs.length) {
      fanoutEl.innerHTML = '';
      _wfStopPolling(projectId);
      return;
    }
    const fanoutRows = wfs.map(w => {
      const badge = w.running
        ? '<span style="color:var(--amber,#d98a00);font-weight:600">● running</span>'
        : '<span style="color:var(--green,#2e7d32);font-weight:600">✓ complete</span>';
      return `<div class="card-section" style="margin-bottom:10px">
        <div class="section-title" style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <span style="font-family:var(--mono,monospace);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(w.wf_id)}</span>${badge}
        </div>
        <pre style="white-space:pre;overflow-x:auto;font-size:12px;line-height:1.45;font-family:var(--mono,monospace);margin:6px 0 0">${esc(w.ascii || '')}</pre>
      </div>`;
    }).join('');
    fanoutEl.innerHTML = '<div class="section-title" style="margin-bottom:4px">Claude Code fan-outs (live)</div>' + fanoutRows;
    if (wfs.some(w => w.running)) _wfStartPolling(projectId);
    else _wfStopPolling(projectId);
  } catch (e) {
    fanoutEl.innerHTML = '<div style="color:var(--text-faint);font-style:italic">Failed to load Claude Code fan-outs.</div>';
    _wfStopPolling(projectId);
  }
}
window.loadWorkflows = loadWorkflows;

// ── Tab search / filter ─────────────────────────────────────────────────────

function findModalIdForProject(projectId) {
  for (const [modalId, entry] of openModals) {
    if (entry.projectId === projectId && !modalId.startsWith('__')) return modalId;
  }
  return null;
}

function applyTabFilter(projectId) {
  const query = (modalSearchQuery[projectId] || '').toLowerCase().trim();
  const modalId = findModalIdForProject(projectId);
  if (!modalId) return;
  const el = openModals.get(modalId).element;
  const activeTab = modalActiveTab[projectId] || 'agent';

  // Backlog is NOT handled here — it has its own query map (backlogSearchQuery)
  // and filters in the render itself (backlogViewState), not by hiding
  // .backlog-item nodes after the fact. See render-core.js backlogViewState.
  if (activeTab === 'agent-log') {
    el.querySelectorAll('.agent-log-entry').forEach(item => {
      const task = (item.querySelector('.agent-log-task')?.textContent || '').toLowerCase();
      const summary = (item.querySelector('.agent-log-summary')?.textContent || '').toLowerCase();
      item.style.display = (!query || task.includes(query) || summary.includes(query)) ? '' : 'none';
    });
  } else if (activeTab === 'activity') {
    el.querySelectorAll('.log-entry').forEach(item => {
      const text = item.textContent.toLowerCase();
      item.style.display = (!query || text.includes(query)) ? '' : 'none';
    });
  } else if (activeTab === 'documents') {
    el.querySelectorAll('.plan-history-card').forEach(item => {
      const text = item.textContent.toLowerCase();
      item.style.display = (!query || text.includes(query)) ? '' : 'none';
    });
  }

  // Each of the three tabs above renders its OWN .modal-tab-search (own
  // toolbar, own input id) instead of the one shared bar the tab switcher used
  // to have — .modal-tab-content elements for inactive tabs stay in the DOM
  // (just display:none), so an unscoped lookup here would silently grab
  // whichever tab happens to render first rather than the one on screen.
  const searchDiv = el.querySelector('.modal-tab-content.active .modal-tab-search');
  if (searchDiv) {
    let clearBtn = searchDiv.querySelector('.search-clear');
    if (query && !clearBtn) {
      clearBtn = document.createElement('span');
      clearBtn.className = 'search-clear';
      clearBtn.innerHTML = '&#x2715;';
      clearBtn.onclick = () => clearTabSearch(projectId);
      searchDiv.appendChild(clearBtn);
    } else if (!query && clearBtn) {
      clearBtn.remove();
    }
  }
}

function clearTabSearch(projectId) {
  modalSearchQuery[projectId] = '';
  const modalId = findModalIdForProject(projectId);
  if (!modalId) return;
  const el = openModals.get(modalId).element;
  const input = el.querySelector('.modal-tab-content.active .modal-tab-search input');
  if (input) { input.value = ''; input.focus(); }
  applyTabFilter(projectId);
}


// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.updateHistoryStatus = updateHistoryStatus;
window.toggleAgentConsole = toggleAgentConsole;
window.renderAgentConsole = renderAgentConsole;
window.updateConsoleOutput = updateConsoleOutput;
window.openMemoryModal = openMemoryModal;
window._mcMenuClose = _mcMenuClose;
window._mcMenuSwitchTab = _mcMenuSwitchTab;
window.switchModalTab = switchModalTab;

window.applyTabFilter = applyTabFilter;
window.clearTabSearch = clearTabSearch;
window.saveMemory = saveMemory;
window.saveContinuity = saveContinuity;
window.savePosition = savePosition;
window.forgetPosition = forgetPosition;
window.refreshDavePanels = refreshDavePanels;
window.toggleConsoleSession = toggleConsoleSession;
