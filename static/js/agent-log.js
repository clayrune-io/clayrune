// ── Agent Log Panel ──────────────────────────────────────────────────────────

import { finishChatSource } from './project-chat-cache.js';

let continueInputOpen = {};  // entryId → true (tracks which continue input is expanded)

// The log is capped at 500 entries server-side and used to render all of them:
// measured 6,001 elements on mission_control, ~12 per row, every row carrying
// its own <textarea> + send button — 500 live text inputs in one panel. Page it
// instead, and build a row's composer only when that row's composer is open.
const AGENT_LOG_PAGE = 25;
const completedAgentLog = {}; // projectId → page visible in the Agent Log tab
const completedAgentLogRequests = {};
const deliveryStatusCache = {}; // projectId → {items,total,limit,offset,error}
const deliveryStatusRequests = {}; // projectId → monotonically increasing read token
const DELIVERY_STATUS_PAGE = 25;
function formatDeliveryBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return 'unknown';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let n = bytes;
  let unit = 'B';
  for (const next of units) { if (n < 1024) break; n /= 1024; unit = next; }
  return `${n >= 10 || Number.isInteger(n) ? Math.round(n) : n.toFixed(1)} ${unit}`;
}
function refreshDeliveryStatusProject(projectId) {
  if (typeof refreshModalById === 'function') refreshModalById(projectId);
  else if (modalActiveTab[projectId] === 'agent-log') refreshModal();
}
function showMoreAgentLog(projectId) {
  loadCompletedAgentLog(projectId, completedAgentLog[projectId].entries.length + AGENT_LOG_PAGE);
}

async function loadCompletedAgentLog(projectId, limit = completedAgentLog[projectId]?.limit || AGENT_LOG_PAGE) {
  if (completedAgentLogRequests[projectId]) return completedAgentLogRequests[projectId];
  const read = (async () => {
    try {
      const res = await fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/agent/log?view=completed&limit=${limit}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const page = await res.json();
      if (!Array.isArray(page.entries) || !Number.isInteger(page.total)) throw new Error('Invalid page');
      completedAgentLog[projectId] = { ...page, limit };
    } catch (e) {
      completedAgentLog[projectId] = { ...completedAgentLog[projectId], limit, error: true };
      console.warn(`[Clayrune] Agent Log tab read failed for ${projectId}:`, e);
    } finally {
      delete completedAgentLogRequests[projectId];
      refreshDeliveryStatusProject(projectId);
    }
  })();
  completedAgentLogRequests[projectId] = read;
  return read;
}

function renderDeliveryStatusHTML(p) {
  const data = deliveryStatusCache[p.id];
  if (!data) return '<div class="agent-log-empty">Loading delivery status…</div>';
  if (data.error) return `<div class="agent-log-empty">${esc(data.error)}
    <button class="agent-log-more" onclick="loadDeliveryStatus('${window.jsAttr(p.id)}')">Refresh read</button></div>`;
  const items = data.items || [];
  const rows = items.length ? items.map(item => `
    <div class="agent-log-entry delivery-status-${esc(item.state || 'pending')}">
      <div class="agent-log-task"><span class="agent-status-dot ${esc(item.state || 'pending')}"></span>
        ${esc(item.state || '')} · ${esc(item.table || '')} · <code>${esc(item.event_id || '')}</code></div>
      <div class="agent-log-ts">parent ${esc(item.parent_session_id || 'unknown')} · ${esc(item.attempts)} attempt${item.attempts === 1 ? '' : 's'}</div>
      ${item.reason ? `<div class="agent-log-summary">${esc(item.reason)}</div>` : ''}
    </div>`).join('') : '<div class="agent-log-empty">No pending recovery items.</div>';
  const previous = data.offset > 0
    ? `<button class="agent-log-more" onclick="loadDeliveryStatus('${window.jsAttr(p.id)}',${Math.max(0, data.offset - data.limit)})">‹ Previous</button>` : '';
  const next = data.offset + data.limit < data.total
    ? `<button class="agent-log-more" onclick="loadDeliveryStatus('${window.jsAttr(p.id)}',${data.offset + data.limit})">Next ›</button>` : '';
  const usage = data.usage;
  const usageHTML = !usage || usage.status === 'unknown'
    ? `<div class="delivery-status-usage delivery-status-usage-unknown">Logical delivery payload usage is unavailable; warning state is unknown.</div>`
    : `<div class="delivery-status-usage${usage.warning ? ' delivery-status-usage-warning' : ''}">
        ${usage.warning ? 'Advisory warning: ' : ''}Logical delivery payload usage is ${esc(formatDeliveryBytes(usage.payload_bytes))}
        across ${esc(usage.row_count)} row${usage.row_count === 1 ? '' : 's'}.
        ${usage.warning_bytes ? `Warning threshold: ${esc(formatDeliveryBytes(usage.warning_bytes))}.` : 'Advisory warning disabled.'}
        This is delivery-payload accounting only; it does not include agent logs or native transcripts and never blocks dispatch or completion.
      </div>`;
  return `<div class="card-section delivery-status-section">
    <div class="section-title">Delivery recovery <span class="section-hint">${data.total} item${data.total === 1 ? '' : 's'}</span></div>
    <div class="agent-log-summary">Submitted means the parent handoff was accepted, not that the task result was verified. Uncertain items are not retried automatically.</div>
    ${usageHTML}
    ${rows}<div class="runs-pagination">${previous}${next}</div>
  </div>`;
}

async function loadDeliveryStatus(projectId, offset = 0) {
  const requestToken = (deliveryStatusRequests[projectId] || 0) + 1;
  deliveryStatusRequests[projectId] = requestToken;
  try {
    const res = await fetch(API_BASE + `/api/project/${projectId}/agent/delegation/status-list?limit=${DELIVERY_STATUS_PAGE}&offset=${offset}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const fresh = await res.json();
    if (deliveryStatusRequests[projectId] !== requestToken) return;
    deliveryStatusCache[projectId] = fresh;
    refreshDeliveryStatusProject(projectId);
  } catch (e) {
    if (deliveryStatusRequests[projectId] !== requestToken) return;
    deliveryStatusCache[projectId] = {items: [], total: 0, limit: DELIVERY_STATUS_PAGE,
      offset: 0, error: 'Delivery status could not be read.'};
    refreshDeliveryStatusProject(projectId);
    console.warn(`[Clayrune] delegation status refetch failed for ${projectId}:`, e);
  }
}

function agentLogPanelHTML(p) {
  if (!p.project_path) return '';
  const page = completedAgentLog[p.id];
  if (modalActiveTab[p.id] === 'agent-log' && !page) loadCompletedAgentLog(p.id);
  const entries = page?.entries || [];

  const entriesHTML = !page
    ? '<div class="agent-log-empty">Loading completed sessions…</div>'
    : entries.length === 0 && !page.error
    ? '<div class="agent-log-empty">No completed sessions yet</div>'
    : entries.map(e => {
      const csid = e.claude_session_id || '';
      const eprov = e.provider || p.provider || 'claude';
      const providerSessionId = e.provider_session_id || '';
      const resumeId = eprov === 'claude' ? csid : providerSessionId;
      const eid = e.session_id || resumeId;
      const ecaps = _getProviderCaps(eprov);
      // Usage stats: gate by provider capability
      const usageStr = (() => {
        if (!ecaps.emits_usage) return '';
        const u = e.usage || {};
        const t = (u.input_tokens||0)+(u.output_tokens||0);
        const cr = u.cache_read_input_tokens||0;
        let s = t ? ` &middot; ${formatTokens(t)} tokens` : '';
        if (cr) s += ` (${formatTokens(cr)} cached)`;
        if (ecaps.emits_num_turns && e.num_turns) s += ` &middot; ${e.num_turns} turn${e.num_turns!==1?'s':''}`;
        return s;
      })();
      const costStr = ecaps.emits_cost && e.cost_usd ? ` &middot; <span class="alu-cost">${formatCost(e.cost_usd)}</span>` : '';
      // Session ID display: provider-neutral label
      const sessionLabel = eprov === 'claude' ? 'claude -r' : `${eprov} session`;
      // Continue button: only show for providers that support session resume
      const continueBtn = (resumeId && ecaps.supports_session_resume)
        ? `<button class="agent-log-continue-btn" onclick="toggleContinueInput('${window.jsAttr(p.id)}','${esc(eid)}','${esc(resumeId)}')">Continue</button>`
        : '';
      return `
      <div class="agent-log-entry status-${e.status || 'completed'}">
        <div class="agent-log-task">
          <span class="agent-status-dot ${e.status || 'completed'}"></span>
          ${_providerBadge(eprov)}
          ${esc((e.task || '').substring(0, 100))}
          ${continueBtn}
        </div>
        <div class="agent-log-summary">${esc(e.summary || '')}</div>
        <div class="agent-log-ts">${esc(e.ts_relative || e.ts || '')} &middot; started ${esc(e.started_relative || e.started_at || '')}${usageStr}${costStr}</div>
        ${resumeId ? `<div class="agent-log-session-id">${sessionLabel} <code title="Click to copy">${esc(resumeId)}</code><span class="copy-sid" onclick="navigator.clipboard.writeText('${esc(resumeId)}');this.textContent='copied!';setTimeout(()=>this.textContent='copy',1200)" title="Copy session ID">copy</span></div>` : ''}
        ${(resumeId && ecaps.supports_session_resume && continueInputOpen[eid]) ? `<div class="agent-log-continue-input open" id="continue-input-${esc(eid)}">
          <textarea id="continue-msg-${esc(eid)}" rows="2" placeholder="What should the agent continue with?" onkeydown="handleInputEnter(event,()=>dispatchContinue('${window.jsAttr(p.id)}','${esc(eid)}','${esc(resumeId)}','${esc(eprov)}'),'${window.jsAttr(p.id)}')"></textarea>
          <button class="btn-send" onclick="dispatchContinue('${window.jsAttr(p.id)}','${esc(eid)}','${esc(resumeId)}','${esc(eprov)}')">Send</button>
        </div>` : ''}
      </div>`;
    }).join('');

  const remaining = (page?.total || 0) - entries.length;
  const moreBtn = page?.error
    ? `<div class="agent-log-empty">Completed sessions could not be loaded.
        <button class="agent-log-more" onclick="loadCompletedAgentLog('${window.jsAttr(p.id)}')">Retry</button></div>`
    : remaining > 0
    ? `<button class="agent-log-more" onclick="showMoreAgentLog('${window.jsAttr(p.id)}')"
         style="width:100%;margin-top:10px;padding:8px;background:var(--surface2);border:1px solid var(--border);border-radius:6px;color:var(--text-faint);font-size:12px;cursor:pointer">
         Show ${Math.min(remaining, AGENT_LOG_PAGE)} more &middot; ${remaining} older</button>`
    : '';

  return `<div class="card-section">
    ${renderDeliveryStatusHTML(p)}
    <div class="section-title">
      <span>Completed Sessions</span>
      <div class="modal-tab-search">
        <input type="text" id="tab-search-agent-log-${esc(p.id)}" placeholder="Filter..."
          value="${esc(modalSearchQuery[p.id] || '')}"
          oninput="modalSearchQuery['${window.jsAttr(p.id)}']=this.value;applyTabFilter('${window.jsAttr(p.id)}')"
        >${modalSearchQuery[p.id] ? `<span class="search-clear" onclick="clearTabSearch('${window.jsAttr(p.id)}')">&#x2715;</span>` : ''}
      </div>
    </div>
    ${entriesHTML}
    ${moreBtn}
  </div>`;
}

async function toggleAgentLog(projectId) {
  const body = document.getElementById(`agent-log-body-${projectId}`);
  const chevron = document.getElementById(`agent-log-chevron-${projectId}`);
  if (!body) return;

  const isOpen = body.classList.contains('open');
  agentLogOpen[projectId] = !isOpen;
  body.classList.toggle('open');
  chevron?.classList.toggle('open');

  if (!isOpen) {
    await loadCompletedAgentLog(projectId);
    await loadDeliveryStatus(projectId);
  }
}

// In-flight guards. Both loaders are called from render paths whose guard is
// `if (!cache[p.id])` — and the cache is only written AFTER the fetch resolves,
// so every render inside the request window fired another identical request.
// Each completion then calls refreshModal(), which re-renders, which re-enters
// the guard: a render→fetch→render→fetch cascade. Measured on one boot + one
// modal open: /conversations fetched 7x (22.5 KB each) and /agent/log 2x
// (1,631 KB each). Coalescing on the promise makes concurrent callers share one
// request and still await the real result.
const _agentLogInFlight = {};
const _conversationsInFlight = {};

// Per-project rail-fetch-completion tracking (MC, 2026-09-28: the rail said
// "No conversations with Dave yet." while the very first fetch was still in
// flight, right after a server restart / page refresh). Written ONLY when a
// response lands, success or failure — never optimistically — so "loaded"
// genuinely means "we heard back at least once" for BOTH sources the rail
// merges (agentLogCache supplies ~139/141 rows, conversationsCache the rest).
// conversation.js reads these across the module boundary, hence window.
// (discovery_es_module_cross_boundary_globals: top-level `const` here is
// module-scoped, not global).
const _railAgentLogStatus = {};        // projectId -> 'ok' | 'error'
const _railConversationsStatus = {};   // projectId -> 'ok' | 'error'

function _railSourcesLoaded(projectId) {
  return !!_railAgentLogStatus[projectId] && !!_railConversationsStatus[projectId];
}
window._railSourcesLoaded = _railSourcesLoaded;
// Per-source status for the rail's load triggers: upsertConversationCache
// creates conversationsCache[pid] before any fetch, so `!cache` alone would
// skip the first load and leave the rail on "Loading" for good.
window._railSourceStatus = (projectId, which) =>
  (which === 'log' ? _railAgentLogStatus : _railConversationsStatus)[projectId];

// True only when NEITHER source has EVER produced cached data and at least
// one of them just failed — i.e. the rail is empty because the fetch failed,
// not because the project genuinely has no conversations. Once either cache
// has ever been populated this is permanently false, so a later transient
// failure can't relabel a real (possibly stale) list as a load error.
function _railSourcesFailed(projectId) {
  if (agentLogCache[projectId] !== undefined || conversationsCache[projectId] !== undefined) return false;
  return _railAgentLogStatus[projectId] === 'error' || _railConversationsStatus[projectId] === 'error';
}
window._railSourcesFailed = _railSourcesFailed;

// Shared empty-slot renderer for the rail: loading text before the first
// completion, the failure text if nothing ever loaded, else the caller's own
// (already-correct) empty-state HTML. Never called for a non-empty list, so
// it can't blank a real list on a later refetch (see rail-no-empty-flash.mjs).
function railEmptyStateHTML(projectId, emptyHTML, loading = false) {
  if (loading || !_railSourcesLoaded(projectId)) return '<div class="agent-rail-empty">Loading conversations&#8230;</div>';
  if (_railSourcesFailed(projectId)) return '<div class="agent-rail-empty">Couldn&#39;t load conversations.</div>';
  return emptyHTML;
}
window.railEmptyStateHTML = railEmptyStateHTML;

async function loadAgentLog(projectId) {
  if (_agentLogInFlight[projectId]) return _agentLogInFlight[projectId];
  const run = _loadAgentLogInner(projectId);
  _agentLogInFlight[projectId] = run;
  try { return await run; } finally { delete _agentLogInFlight[projectId]; }
}

function paintChatList(projectId) {
  if ((modalActiveTab[projectId] || 'agent') === 'agent') refreshModalById(projectId);
}

async function _loadAgentLogInner(projectId) {
  try {
    const res = await fetch(API_BASE + `/api/project/${projectId}/agent/log?view=list`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    // Fetch into a local var first — only replace the cache once the parse has
    // actually succeeded, so a malformed/partial response can't stomp a good
    // cache with garbage.
    const fresh = await res.json();
    if (!Array.isArray(fresh)) throw new Error('Expected agent history rows');
    agentLogCache[projectId] = fresh;
    _railAgentLogStatus[projectId] = 'ok';
    finishChatSource(projectId, 'log', fresh);
    // Populate planFile in status cache from agent log entries
    for (const entry of agentLogCache[projectId]) {
      if (entry.plan_file && entry.session_id) {
        const cached = agentStatusCache[entry.session_id];
        if (cached && !cached.planFile) {
          cached.planFile = entry.plan_file;
        }
      }
    }
    // Auto-set default resume if not explicitly chosen yet — DESKTOP ONLY.
    // On mobile this fired after the async log load and jumped the user from the
    // conversations list / 5a picker straight into a resume preview they never
    // selected. Mobile shows the list and waits for an explicit tap.
    if (!(projectId in pendingResumeId) && window.innerWidth > 960) {
      pendingResumeId[projectId] = getDefaultResumeId(projectId);
    }
    paintChatList(projectId);
  } catch(e) {
    // Deliberately does NOT touch agentLogCache[projectId] — a failed refetch
    // must leave whatever list was already rendered standing, not blank it.
    // This used to be a fully silent catch(e){}; a transient network blip
    // here was how the rail's dominant row source (agent-log entries supply
    // ~139 of 141 rail rows) went empty and stayed empty (f_6506aeb9).
    console.warn(`[Clayrune] agent/log refetch failed for ${projectId}:`, e);
    const changed = _railAgentLogStatus[projectId] !== 'error';
    _railAgentLogStatus[projectId] = 'error';
    // Repainting an unchanged failure can start the other missing source again.
    if (finishChatSource(projectId, 'log') || changed) paintChatList(projectId);
  }
}

async function loadConversations(projectId) {
  if (_conversationsInFlight[projectId]) return _conversationsInFlight[projectId];
  const run = _loadConversationsInner(projectId);
  _conversationsInFlight[projectId] = run;
  try { return await run; } finally { delete _conversationsInFlight[projectId]; }
}

async function _loadConversationsInner(projectId) {
  try {
    // `include` the OPEN chat's claude_session_id: its row carries the
    // `rolled_from` chain behind "Load earlier conversation" (MC-978), and it
    // must be listed even when 20 fresher chats push it off the first page.
    const _openCsid = (agentStatusCache[activeAgentTab[projectId]] || {}).claudeSessionId || '';
    const _inc = _openCsid ? `&include=${encodeURIComponent(_openCsid)}` : '';
    const res = await fetch(API_BASE + `/api/project/${projectId}/conversations?limit=20${_inc}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const fresh = await res.json();
    if (!Array.isArray(fresh)) throw new Error('Expected conversation rows');
    conversationsCache[projectId] = fresh;
    _railConversationsStatus[projectId] = 'ok';
    finishChatSource(projectId, 'conv', fresh);
    paintChatList(projectId);
    // refreshModal keeps an already-mounted output node, so a chain that only
    // becomes known now (cold open raced this fetch) needs the control added.
    const _openSid = activeAgentTab[projectId];
    if (_openSid) window._restoreRolloverButton?.(_openSid);
  } catch(e) {
    // Same reasoning as _loadAgentLogInner above: leave the previous list
    // standing on failure instead of silently going blank (f_6506aeb9).
    console.warn(`[Clayrune] conversations refetch failed for ${projectId}:`, e);
    const changed = _railConversationsStatus[projectId] !== 'error';
    _railConversationsStatus[projectId] = 'error';
    if (finishChatSource(projectId, 'conv') || changed) paintChatList(projectId);
  }
}

// Optimistically upsert a conversation entry so the picker reflects the user's
// latest message without waiting for a server round-trip. Called from close /
// followup; a background loadConversations() reconciles with authoritative data.
function upsertConversationCache(projectId, claudeSessionId, lastUser, status, meta) {
  meta = meta || {};
  const mcSessionId = meta.mcSessionId || '';
  const providerSessionId = meta.providerSessionId || '';
  const provider = meta.provider || 'claude';
  const character = meta.character || null;
  const identity = meta.identity || null;
  if (!projectId || (!claudeSessionId && !mcSessionId && !providerSessionId)) return;
  const list = conversationsCache[projectId] || (conversationsCache[projectId] = []);
  const nowMs = Date.now();
  const label = (lastUser || '').trim();
  // Provider-neutral identity. MC's session id exists from dispatch response;
  // Claude's transcript id and Codex/Qwen's provider thread id arrive later.
  // Match the strongest id available so those later identifiers enrich the
  // optimistic row instead of creating a duplicate.
  const idx = list.findIndex(c =>
    (mcSessionId && c.mc_session_id === mcSessionId) ||
    (claudeSessionId && c.claude_session_id === claudeSessionId) ||
    (providerSessionId && c.provider_session_id === providerSessionId));
  if (idx >= 0) {
    const e = list[idx];
    if (label) {
      e.last_user = label;
      e.label = label;
      if (!e.first_user) e.first_user = label;
    }
    if (status) e.status = status;
    if (mcSessionId) e.mc_session_id = mcSessionId;
    if (claudeSessionId) e.claude_session_id = claudeSessionId;
    if (providerSessionId) e.provider_session_id = providerSessionId;
    e.provider = provider || e.provider || 'claude';
    // Fill persona if the row is still missing one — never overwrite a
    // present value with empty, so a later characterless poll can't clobber
    // an identity that already resolved (the Channel-rail bug: a fresh
    // placeholder row starts with neither, so it fell out of _channelRoster
    // until a hard refresh re-fetched the server's attributed row).
    if (!e.character && character) e.character = character;
    if (!e.identity && identity) e.identity = identity;
    e.live = meta.live !== undefined ? !!meta.live : e.live;
    e.turns = (e.turns || 0) + (label ? 1 : 0);
    if (meta.touch !== false) {
      e.ts_relative = 'just now';
      e.mtime = nowMs / 1000;
      list.splice(idx, 1);
      list.unshift(e);
    }
  } else {
    list.unshift({
      claude_session_id: claudeSessionId || '',
      provider_session_id: providerSessionId,
      mc_session_id: mcSessionId,
      provider,
      status: status || 'stopped',
      label: label || '(empty conversation)',
      last_user: label,
      first_user: label,
      turns: label ? 1 : 0,
      size: 0,
      mtime: nowMs / 1000,
      ts: '',
      ts_relative: 'just now',
      live: meta.live !== undefined ? !!meta.live : status === 'running',
      character,
      identity,
    });
  }
}

// Scan the output buffer backward for the most recent user prompt line (local-echo
// format: "> <text>"). Used to reconstruct last_user when closing a tab.
function _lastUserFromBuffer(sessionId) {
  const buf = agentOutputBuffers[sessionId] || [];
  for (let i = buf.length - 1; i >= 0; i--) {
    const line = buf[i] || '';
    const trimmed = line.trimStart();
    if (trimmed.startsWith('> ')) return trimmed.slice(2).trim();
  }
  return '';
}

// ── Documents tab (MC-939) ───────────────────────────────────────────────────
// Was PLANS-only (~/.claude/plans/*.md). Now a merge of that same source
// ('kind':'plan', from GET .../documents) with markdown this project's agents
// actually wrote elsewhere in the repo ('kind':'doc', derived from their
// transcripts server-side — see get_project_documents). Delete stays plan-only:
// a 'doc' row is, by construction, something living inside the project's own
// working tree — exactly what git tracks — so the server marks it
// deletable:false and this UI never offers to remove it.

let docSelections = {};  // projectId → Set of paths (mixed plan + doc)

// Open/refresh the tab. Three things matter for how fast it feels:
//  1. The tab is made visible BEFORE the fetch (the list endpoint takes
//     0.2-0.6 s warm, ~9 s on a cold server), so a click shows the panel at
//     once — with the cached list if there is one, else "Loading...".
//  2. One fetch in flight per project: a second call while one is pending
//     joins it instead of re-hitting the endpoint.
//  3. The result is painted by renderDocumentsTab alone. It used to run
//     refreshModal() (full rebuild, which itself re-renders the list from the
//     cache) and then renderDocumentsTab again — the 351-row list twice, plus
//     a whole-modal rebuild, after the wait.
const documentsInflight = {};   // projectId → pending fetch promise

function loadProjectDocuments(projectId) {
  // Only rebuild the modal when the tab's panel is not in the DOM yet; the
  // rebuild paints the cached list (index.html refreshModalById) or Loading...
  if (!document.getElementById(`documents-list-${projectId}`)) refreshModal();
  if (documentsInflight[projectId]) return documentsInflight[projectId];
  const req = (async () => {
    try {
      const res = await fetch(API_BASE + `/api/project/${projectId}/documents`);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      documentsCache[projectId] = await res.json();
    } catch(e) {
      // Keep a list we already have rather than blanking it to "No documents".
      if (!documentsCache[projectId]) documentsCache[projectId] = [];
    } finally {
      delete documentsInflight[projectId];
    }
    renderDocumentsTab(projectId);
  })();
  documentsInflight[projectId] = req;
  return req;
}

function renderDocumentsTab(projectId) {
  const container = document.getElementById(`documents-list-${projectId}`);
  const toolbar = document.getElementById(`documents-toolbar-${projectId}`);
  if (!container) return;
  const docs = documentsCache[projectId] || [];
  if (!docSelections[projectId]) docSelections[projectId] = new Set();
  const sel = docSelections[projectId];

  // documents-search.js: an active content-search query replaces the list.
  if (window.docSearchRender && window.docSearchRender(projectId, container, toolbar)) return;

  if (!docs.length) {
    if (toolbar) toolbar.style.display = 'none';
    // A plan is any markdown file an agent writes into ~/.claude/plans/; a doc
    // is any markdown file an agent writes anywhere in the project itself
    // (docs/, a spec, a report) — both are derived, never declared by the
    // agent, so this empty state can't blame a mode the agent never used.
    container.innerHTML = '<div style="color:var(--text-faint);font-style:italic">'
      + 'No documents yet. A plan is any markdown file an agent writes into '
      + '<code>~/.claude/plans/</code>; a doc is any markdown file it writes '
      + 'into this project.</div>';
    return;
  }

  // Toolbar. "Delete Selected" only counts rows the server marked deletable —
  // a doc row can be selected (for Export) without ever offering to delete it.
  if (toolbar) {
    const selCount = sel.size;
    const deletablePaths = new Set(docs.filter(d => d.deletable).map(d => d.path));
    const delSelCount = Array.from(sel).filter(p => deletablePaths.has(p)).length;
    const allChecked = selCount === docs.length && docs.length > 0;
    toolbar.style.display = 'flex';
    toolbar.className = 'plans-toolbar';
    toolbar.innerHTML = `
      <label><input type="checkbox" ${allChecked ? 'checked' : ''} onchange="toggleAllDocs('${window.jsAttr(projectId)}', this.checked)"> Select All</label>
      ${delSelCount > 0 ? `<button class="btn-plans-action btn-plans-delete" onclick="deleteSelectedDocs('${window.jsAttr(projectId)}')">Delete Selected (${delSelCount})</button>` : ''}
      ${selCount > 0 ? `<button class="btn-plans-action" onclick="exportSelectedDocs('${window.jsAttr(projectId)}')">Export (${selCount})</button>` : ''}
    `;
  }

  // Escape for an inline single-quoted JS-string arg inside an HTML attribute:
  // JS-escape (\ and ') FIRST so the apostrophe can't terminate the string
  // early, THEN HTML-escape so entities survive attribute parsing. Plain esc()
  // alone is a bug — the browser decodes &#39; back to ' before JS runs, so a
  // title like `Desktop's "…"` broke the onclick and the card wouldn't open.
  const jsAttr = s => esc(String(s == null ? '' : s).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
  container.innerHTML = docs.map(d => {
    const pathEsc = jsAttr(d.path);
    const titleEsc = jsAttr(d.title);
    const checked = sel.has(d.path) ? 'checked' : '';
    const isDoc = d.kind === 'doc';
    const kindBadge = isDoc
      ? '<span class="doc-kind-badge doc-kind-doc" title="Written into the project by an agent">DOC</span>'
      : '<span class="doc-kind-badge doc-kind-plan" title="Written into ~/.claude/plans/">PLAN</span>';
    const metaRight = isDoc
      ? `<span class="plan-history-task" title="${esc(d.location || '')}">${esc(d.location || '')}</span>`
      : `<span class="plan-history-task">${esc((d.task || '').length > 80 ? d.task.slice(0,77) + '...' : (d.task || ''))}</span>`;
    const deleteBtn = d.deletable
      ? `<button class="plan-card-delete" onclick="event.stopPropagation();deleteSingleDoc('${window.jsAttr(projectId)}','${pathEsc}','${titleEsc}')" title="Delete plan">&times;</button>`
      : `<span class="plan-card-delete plan-card-delete-disabled" title="Lives in the project's own working tree — not deleted from here">&times;</span>`;
    return `
    <div class="plan-history-card">
      <input type="checkbox" class="plan-cb" ${checked} onchange="toggleDocSelection('${window.jsAttr(projectId)}','${pathEsc}',this.checked)" onclick="event.stopPropagation()">
      <div class="plan-card-body" onclick="openDocFromHistory('${pathEsc}','${titleEsc}','${window.jsAttr(projectId)}')">
        <div class="plan-history-title">${kindBadge} ${esc(d.title)}</div>
        <div class="plan-history-meta">
          <span>${esc(d.ts_relative || '')}</span>
          ${metaRight}
        </div>
        <div class="plan-history-filename">${esc(d.filename || '')}</div>
      </div>
      ${deleteBtn}
    </div>`;
  }).join('');
}

function toggleDocSelection(projectId, docPath, checked) {
  if (!docSelections[projectId]) docSelections[projectId] = new Set();
  const decoded = docPath.replace(/\\\\/g, '\\');
  if (checked) docSelections[projectId].add(decoded);
  else docSelections[projectId].delete(decoded);
  renderDocumentsTab(projectId);
}

function toggleAllDocs(projectId, checked) {
  const docs = documentsCache[projectId] || [];
  if (!docSelections[projectId]) docSelections[projectId] = new Set();
  if (checked) docs.forEach(d => docSelections[projectId].add(d.path));
  else docSelections[projectId].clear();
  renderDocumentsTab(projectId);
}

async function deleteSingleDoc(projectId, docPath, title) {
  const decoded = docPath.replace(/\\\\/g, '\\');
  if (!confirm(`Delete plan "${title}"? This cannot be undone.`)) return;
  try {
    await fetch(API_BASE + '/api/plans/delete', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({paths: [decoded]})
    });
  } catch(e) {}
  if (docSelections[projectId]) docSelections[projectId].delete(decoded);
  loadProjectDocuments(projectId);
}

async function deleteSelectedDocs(projectId) {
  const docs = documentsCache[projectId] || [];
  const deletablePaths = new Set(docs.filter(d => d.deletable).map(d => d.path));
  const sel = docSelections[projectId];
  const toDelete = sel ? Array.from(sel).filter(p => deletablePaths.has(p)) : [];
  if (!toDelete.length) return;
  if (!confirm(`Delete ${toDelete.length} plan(s)? This cannot be undone.`)) return;
  try {
    await fetch(API_BASE + '/api/plans/delete', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({paths: toDelete})
    });
  } catch(e) {}
  toDelete.forEach(p => sel.delete(p));
  loadProjectDocuments(projectId);
}

async function exportSelectedDocs(projectId) {
  const sel = docSelections[projectId];
  if (!sel || !sel.size) return;
  for (const docPath of sel) {
    try {
      const res = await fetch(API_BASE + `/api/document-file?path=${encodeURIComponent(docPath)}&project_id=${encodeURIComponent(projectId)}`);
      if (!res.ok) continue;
      const data = await res.json();
      const blob = new Blob([data.content || ''], {type: 'text/markdown'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = data.filename || 'document.md';
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch(e) {}
  }
}

async function openDocFromHistory(docPath, title, projectId) {
  const modalId = '__planhistory_' + docPath.replace(/[^a-zA-Z0-9]/g, '_').slice(-30);
  if (openModals.has(modalId)) { focusModal(modalId); return openModals.get(modalId).element; }

  let content;
  try {
    const qs = `path=${encodeURIComponent(docPath)}` + (projectId ? `&project_id=${encodeURIComponent(projectId)}` : '');
    const res = await fetch(API_BASE + `/api/document-file?${qs}`);
    if (!res.ok) throw new Error('Failed to load');
    const data = await res.json();
    content = data.content || '';
  } catch(e) {
    content = 'Failed to load document.';
  }

  // Render with rich formatting (same as openPlanFileViewer)
  const lines = content.split('\n');
  let bodyHTML = '';
  let tableLines = [], tableAt = 0;
  function flushTable() {
    if (tableLines.length === 0) return;
    if (isPipeTable(tableLines)) {
      bodyHTML += `<div class="hl-table" data-line="${tableAt}">${buildPipeTable(tableLines)}</div>`;
    } else {
      bodyHTML += `<div class="hl-table-pre" data-line="${tableAt}">${tableLines.map(l => formatTableLine(esc(l))).join('\n')}</div>`;
    }
    tableLines = [];
  }
  // data-line (1-based source line) lets documents-search.js scroll to a hit.
  for (const [i, line] of lines.entries()) {
    if (isTableLine(line)) {
      if (!tableLines.length) tableAt = i + 1;
      tableLines.push(line);
    } else if (tableLines.length > 0 && line.trim() === '') {
      tableLines.push(line);
    } else {
      flushTable();
      bodyHTML += `<div class="agent-line" data-line="${i + 1}">${formatAgentText(line)}</div>`;
    }
  }
  flushTable();

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const contentEl = document.createElement('div');
  contentEl.className = 'modal-content plan-viewer-content';
  contentEl.innerHTML = `
    <div class="modal-window-controls">
      <button class="modal-minimize" onclick="minimizeModal('${esc(modalId)}')" title="Minimize">&#x2015;</button>
      <button class="modal-close" onclick="closeModalById('${esc(modalId)}')" title="Close">&#10005;</button>
    </div>
    <div class="plan-viewer-header modal-header">
      <h3 style="color:#c4b5fd;margin:0;font-size:15px">&#128196; ${esc(title)}</h3>
      <div style="color:var(--text-faint);font-size:12px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(docPath.split(/[/\\]/).pop())}</div>
    </div>
    <div class="plan-viewer-body">${bodyHTML}</div>`;
  win.appendChild(contentEl);
  document.getElementById('modal-layer').appendChild(win);
  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);
  return win;
}

// ── Agent Log continue ───────────────────────────────────────────────────────

// A row's composer is now BUILT on open rather than pre-rendered hidden for
// every row, so this toggles state and re-renders instead of flipping a class
// on an element that may not exist yet. Still one open composer at a time.
function toggleContinueInput(projectId, entryId, claudeSessionId) {
  const wasOpen = !!continueInputOpen[entryId];
  continueInputOpen = {};
  if (!wasOpen) continueInputOpen[entryId] = true;
  if (typeof refreshModalById === 'function') refreshModalById(projectId);
  else refreshModal();
  if (!wasOpen) {
    setTimeout(() => document.getElementById(`continue-msg-${entryId}`)?.focus(), 60);
  }
}

async function dispatchContinue(projectId, entryId, resumeSessionId, provider) {
  const input = document.getElementById(`continue-msg-${entryId}`);
  const task = input.value.trim();
  if (!task) { input.focus(); return; }
  const typed = window.mcTyped?.take(input);
  input.value = '';
  if (input.id) delete textareaValues[input.id];
  continueInputOpen = {};

  try {
    const res = await fetch(API_BASE + `/api/project/${projectId}/agent/dispatch`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(_maybeTagMobileClient({
        task,
        typed,
        resume_conversation_id: resumeSessionId,
        provider: provider || 'claude',
      }))
    });
    const data = await res.json();
    if (!data.ok) { alert(data.error || 'Continue failed'); return; }
    const sessionId = data.session_id;
    const pName = (allProjects.find(x => x.id === projectId) || {}).name || projectId;

    agentOutputBuffers[sessionId] = [`> [continuing conversation] ${task}`];
    agentStatusCache[sessionId] = { status: 'running', task, projectId, startedAt: new Date().toISOString() };
    agentHistory.unshift({ projectId, sessionId, projectName: pName, task, status: 'running', startedAt: new Date().toISOString() });
    activeAgentTab[projectId] = sessionId;
    delete agentConvNew[projectId];  // continued → drill into this conversation

    modalActiveTab[projectId] = 'agent';
    refreshModal();
    renderAgentConsole();
    connectAgentStream(projectId, sessionId);
  } catch(e) {
    alert('Failed to continue: ' + e.message);
  }
}

// ── Agent image paste ────────────────────────────────────────────────────────

function handleAgentPaste(e, key) {
  const items = Array.from(e.clipboardData?.items || []);
  const files = Array.from(e.clipboardData?.files || []);
  // Try items first (screenshots, image blobs)
  const imageItems = items.filter(i => i.type.startsWith('image/'));
  // Also accept files pasted from Explorer (Ctrl+C a file, then Ctrl+V)
  const allFiles = imageItems.length > 0
    ? imageItems.map(i => i.getAsFile()).filter(Boolean)
    : files.length > 0 ? files : [];
  if (allFiles.length === 0) return;
  e.preventDefault();
  const list = agentPendingImages[key] || [];
  for (const file of allFiles) {
    const isImage = file.type.startsWith('image/');
    list.push({
      file,
      objectUrl: isImage ? URL.createObjectURL(file) : null,
      serverPath: null,
      isDocument: !isImage,
      fileName: file.name
    });
  }
  agentPendingImages[key] = list;
  refreshModal();
}

function handleAgentDragOver(e, el) {
  e.preventDefault();
  e.stopPropagation();
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
  el.classList.add('drag-over');
}

function handleAgentDragLeave(e, el) {
  // Only remove highlight if we actually left the container (not entering a child)
  if (el.contains(e.relatedTarget)) return;
  e.preventDefault();
  e.stopPropagation();
  el.classList.remove('drag-over');
}

function handleAgentDrop(e, key) {
  e.preventDefault();
  e.stopPropagation();
  // Find the drop-zone container and remove highlight
  const zone = e.target.closest('.agent-drop-zone');
  if (zone) zone.classList.remove('drag-over');
  const files = Array.from(e.dataTransfer.files);
  if (files.length === 0) return;
  const list = agentPendingImages[key] || [];
  for (const file of files) {
    const isImage = file.type.startsWith('image/');
    list.push({
      file,
      objectUrl: isImage ? URL.createObjectURL(file) : null,
      serverPath: null,
      isDocument: !isImage,
      fileName: file.name
    });
  }
  agentPendingImages[key] = list;
  refreshModal();
}

// Mobile attachment picker — paperclip button next to Send. Drag-and-drop
// isn't a thing on touch keyboards, so on mobile the user needs an explicit
// affordance to attach a file or take a photo. We funnel the picked files
// through the SAME `agentPendingImages[key]` array that handleAgentDrop /
// handleAgentPaste use, so the existing dispatch + send pipelines pick them
// up unchanged. No `accept` / no `capture` attribute on the input → on
// Android/iOS the native picker shows Camera + Photos + Files as separate
// sources, which is what Ron asked for.
function triggerAgentAttach(key) {
  const input = document.getElementById(`agent-attach-input-${key}`);
  if (input) input.click();
}


// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.agentLogPanelHTML = agentLogPanelHTML;
window.loadAgentLog = loadAgentLog;
window.loadCompletedAgentLog = loadCompletedAgentLog;
window.loadDeliveryStatus = loadDeliveryStatus;
window.toggleAgentLog = toggleAgentLog;
window.loadConversations = loadConversations;
window.upsertConversationCache = upsertConversationCache;
window._lastUserFromBuffer = _lastUserFromBuffer;
window.loadProjectDocuments = loadProjectDocuments;
window.renderDocumentsTab = renderDocumentsTab;
window.handleAgentPaste = handleAgentPaste;
window.handleAgentDragOver = handleAgentDragOver;
window.handleAgentDragLeave = handleAgentDragLeave;
window.handleAgentDrop = handleAgentDrop;
window.triggerAgentAttach = triggerAgentAttach;
window.deleteSelectedDocs = deleteSelectedDocs;
window.deleteSingleDoc = deleteSingleDoc;
window.dispatchContinue = dispatchContinue;
window.showMoreAgentLog = showMoreAgentLog;
window.exportSelectedDocs = exportSelectedDocs;
window.openDocFromHistory = openDocFromHistory;
window.toggleAllDocs = toggleAllDocs;
window.toggleContinueInput = toggleContinueInput;
window.toggleDocSelection = toggleDocSelection;
