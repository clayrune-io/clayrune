
// ── Agent faces ──────────────────────────────────────────────────────────────
// An avatar is ONE field with two shapes: an emoji, or `fig:<name>` naming a
// figure in assets/avatars/. Rendering lives here rather than in each surface
// because three copies of this drift — the chat header once showed a generic
// mask while the Floor showed the persona's own face, for exactly that reason.
import { backlogItemDetails } from './backlog-data.js';
import { projectBrowserButtonHTML } from './project-browser-button.js';
import { COLOR_PRESETS, projectIconHTML, projectIdentityAttrs } from './project-chat-identity.js';

const AVATAR_FIG_PREFIX = 'fig:';

function avatarIsFigure(v) {
  return typeof v === 'string' && v.trim().startsWith(AVATAR_FIG_PREFIX);
}

function avatarFigureName(v) {
  return avatarIsFigure(v) ? v.trim().slice(AVATAR_FIG_PREFIX.length) : '';
}

// Mirrors `characters.clean_avatar` — not an emoji allowlist, just the one
// assertion that holds for every emoji including the keycaps: at least one
// codepoint above U+007F. Plain ASCII is a mangled face, not a face. The
// server rejects it now, but the DOM must not echo a leftover either: `??`
// (an emoji flattened by a Windows console codepage) rendered as two literal
// question marks where Fenn's head should have been.
function avatarIsRenderable(v) {
  return typeof v === 'string' && /[^\x00-\x7F]/.test(v.trim());
}

// `size` is the px box. A figure is drawn to fill it; an emoji is sized to sit
// optically level with one, which is smaller than the box because emoji glyphs
// carry their own padding.
function avatarHTML(value, size, extraClass) {
  const cls = 'av' + (extraClass ? ' ' + extraClass : '');
  const v = (value || '').trim();
  if (avatarIsFigure(v)) {
    const n = encodeURIComponent(avatarFigureName(v));
    return `<img class="${cls} av-fig" src="${API_BASE}/api/avatars/${n}" alt=""
      width="${size}" height="${size}" draggable="false">`;
  }
  if (avatarIsRenderable(v)) {
    return `<span class="${cls} av-emoji" style="font-size:${Math.round(size * 0.78)}px;
      width:${size}px;height:${size}px">${esc(v)}</span>`;
  }
  // Absence is a finding on this board — a neutral mark, never a random face.
  return `<span class="${cls} av-none" style="font-size:${Math.round(size * 0.6)}px;
    width:${size}px;height:${size}px">\u25CC</span>`;
}

// The social queue is generic — the same list renders inside any project's
// modal, and (cross-social.js) inside a view that spans every project at
// once — so a card can never assume it belongs to whichever project happens
// to be open. Always resolve identity from the RECORD's own `project_id`,
// never from an enclosing `p` the caller happened to have in scope.
function socialProjectBadgeHTML(item) {
  const proj = (typeof allProjects !== 'undefined'
    ? allProjects.find(x => x.id === item.project_id) : null) || {};
  const label = proj.name || item.project_id || 'unknown project';
  const emoji = proj.emoji ? `${esc(proj.emoji)} ` : '';
  return `<span class="status-badge social-project-badge">${emoji}${esc(label)}</span>`;
}

// ── Tile HTML (compact grid card) ───────────────────────────────────────────

// /api/projects no longer ships the `backlog` array — only a summary of it
// (`backlog_open_count` / `backlog_done_count` / `backlog_next_text`). It was
// 91% of that payload and the list surfaces read three scalars out of it.
//
// The full items still arrive per project, lazily: a project modal fetches them
// on open (modal-manager.js) and the cross-project view on open
// (cross-backlog.js), both marking the project `_backlogFull`. So prefer the
// live array whenever it is loaded — it is fresher than the last list poll and
// reflects in-place edits immediately — and fall back to the summary otherwise.
function backlogSummary(p) {
  if (p && p._backlogFull && Array.isArray(p.backlog)) {
    const open = p.backlog.filter(i => !BACKLOG_CLOSED.includes(i.status));
    return {
      open: open.length,
      done: p.backlog.filter(i => BACKLOG_CLOSED.includes(i.status)).length,
      nextText: (open[0] && open[0].text) || '',
    };
  }
  return {
    open: (p && p.backlog_open_count) || 0,
    done: (p && p.backlog_done_count) || 0,
    nextText: (p && p.backlog_next_text) || '',
  };
}

// Derives the Backlog tab's list state — search query, sort mode, and the
// resulting visible items — from the current UI state (backlogSearchQuery,
// showDoneMap, per-project localStorage sort). Shared by the initial modal
// render (modalContentHTML) and the lightweight search/sort re-render
// (refreshBacklogList) so the two never compute two different orderings.
// backlogSearchQuery is its OWN map, separate from modalSearchQuery (the
// Agent Log/Documents/Activity "Filter..." box) — they used to share one map,
// which broke ticket-key search on the next refresh (the query lived in
// .backlog-num, not the .backlog-text that the other tabs' DOM-hiding filter
// checks) and leaked an Agent Log filter into the backlog on tab switch.
function backlogViewState(p) {
  const backlogLoaded = !!(p._backlogFull && Array.isArray(p.backlog));
  const backlog = backlogLoaded ? p.backlog : [];
  const openItems = backlog.filter(i => !BACKLOG_CLOSED.includes(i.status));
  const doneItems = backlog.filter(i => BACKLOG_CLOSED.includes(i.status));
  const showDone = showDoneMap[p.id] || false;
  const query = (backlogSearchQuery[p.id] || '').trim();
  const searchActive = !!query;
  let sortMode = 'default';
  try { sortMode = localStorage.getItem(`mc_backlog_sort_${p.id}`) || 'default'; } catch (_) {}
  // Sort: in_progress agent items first, then other agent-open, then
  // user-open, then done — the 'default' ordering when no ticket-# sort is
  // selected.
  const rank = it => {
    if (BACKLOG_CLOSED.includes(it.status)) return 3;
    if (it.agent_status === 'in_progress') return 0;
    if ((it.source || '').startsWith('agent:')) return 1;
    return 2;
  };
  // While searching, done items are searchable too — an old ticket number
  // must be findable regardless of the showDone toggle.
  const candidates = searchActive ? [...openItems, ...doneItems]
    : [...openItems, ...(showDone ? doneItems : [])];
  const numCmp = backlogNumComparator(sortMode);
  const visibleItems = candidates
    .filter(it => backlogItemMatchesQuery(it, query))
    .slice()
    .sort(numCmp || ((a, b) => (rank(a) - rank(b))
      || (window.backlogProposals ? window.backlogProposals.proposedSortKey(a) - window.backlogProposals.proposedSortKey(b) : 0)));
  return { backlog, backlogLoaded, openItems, doneItems, showDone, query, searchActive, sortMode, visibleItems };
}

function computeLiveStatus(projectId) {
  let currentTask = 'Idle', currentTaskClass = 'idle';
  let nextAction = '\u2014', nextActionClass = '';

  // --- Current Task ---
  // Check hivemind first
  const hmData = hivemindCache[projectId];
  if (hmData && hmData.hiveminds) {
    const activeHm = hmData.hiveminds.find(h => h.status === 'running' || h.status === 'active');
    if (activeHm) {
      const ws = activeHm._workstreams || [];
      const done = ws.filter(w => w.status === 'completed').length;
      const active = ws.filter(w => w.status === 'active').length;
      const goal = activeHm.goal || activeHm.title || '';
      const goalSnip = goal.length > 40 ? goal.slice(0, 37) + '...' : goal;
      currentTask = `Hivemind: ${done}/${ws.length} done, ${active} active \u2014 ${goalSnip}`;
      currentTaskClass = 'running';
    }
  }

  // Check running/idle agents (don't override hivemind).
  //
  // CONSOLIDATED SOURCE: p.live_agent is server-authoritative — derived
  // from the in-memory agent_sessions map every /api/projects poll, fresh
  // for ALL projects. agentHistory is only refreshed by fetchAgentStatus()
  // for projects whose modal THIS client has open, so for a closed project
  // it's frozen at cold-start (a stale errored/idle session) and used to
  // mislabel an actively-running project as "Error/stuck". So when the
  // server reports a live agent it WINS here, at the single resolver — not
  // patched per-consumer downstream. agentHistory is only a supplementary
  // detail source (the richer client-side task string / plan-vs-question
  // sub-state) and the sole source for completed/error history, which the
  // server's live map (running/idle only) does not retain.
  const sessions = agentHistory.filter(h => h.projectId === projectId && !isHivemindWorker(h));
  const runningSess = sessions.find(h => h.status === 'running' || h.status === 'idle');
  const _p = allProjects.find(x => x.id === projectId);
  const la = _p && _p.live_agent;  // {state, reason, task} | null | undefined
  if (la) {
    // SERVER TRUTH — authoritative regardless of whether this client has
    // refreshed agentHistory for the project.
    const cache = runningSess ? (agentStatusCache[runningSess.sessionId] || {}) : {};
    const isPlan = la.reason === 'plan' || cache.waitingForPlanApproval;
    const isQuestion = la.reason === 'question' || cache.waitingForQuestion;
    if (isPlan) {
      currentTask = 'Awaiting plan approval';
      currentTaskClass = 'plan-approval';
    } else if (isQuestion) {
      currentTask = 'Awaiting your answer';
      currentTaskClass = 'question';
    } else if (currentTaskClass !== 'running') {
      // Prefer the client's own (fresher when modal-open) task string,
      // fall back to the server-provided task so closed projects still
      // get a meaningful line instead of a generic placeholder.
      let task = (runningSess && runningSess.task) || la.task || 'Working...';
      // la.state is the /api/projects poll (coarse, lags a live turn). The
      // client SSE is the freshest per-moment signal: turn_start sets the
      // session cache/history status to 'running', turn_complete to 'idle'
      // (see the SSE handler). When that fresher signal says the agent is
      // actively mid-turn, it WINS over a lagging server 'idle' — otherwise
      // the tile reads "Awaiting input" while the console (which reads the
      // SSE status directly) correctly reads "In progress": the exact
      // tile-stuck-while-running gap the user hit. We only ever promote
      // idle→running on the fresher signal, never demote, so a closed
      // project with no SSE still falls back to the server's authority.
      const clientRunning = cache.status === 'running'
        || (runningSess && runningSess.status === 'running');
      currentTaskClass = (la.state === 'idle' && !clientRunning) ? 'idle-agent' : 'running';
      if (la.job && !clientRunning) task = la.job;   // MC-1236: no turn, a server job
      currentTask = task.length > 60 ? task.slice(0, 57) + '...' : task;
    }
  } else if (runningSess) {
    // No server signal (old backend, or genuinely no live agent) but this
    // client's history — fresh because its modal is open — shows one.
    const cache = agentStatusCache[runningSess.sessionId] || {};
    if (cache.waitingForPlanApproval) {
      currentTask = 'Awaiting plan approval';
      currentTaskClass = 'plan-approval';
    } else if (cache.waitingForQuestion) {
      currentTask = 'Awaiting your answer';
      currentTaskClass = 'question';
    } else if (currentTaskClass !== 'running') {
      const task = runningSess.task || 'Working...';
      currentTask = task.length > 60 ? task.slice(0, 57) + '...' : task;
      currentTaskClass = runningSess.status === 'idle' ? 'idle-agent' : 'running';
    }
  } else if (currentTaskClass === 'idle') {
    // No live agent on the server AND none in (fresh) client history — a
    // stale errored session can no longer mask a running project because
    // we only reach here when la is falsy. Surface error/completed history.
    const errored = sessions.find(h => h.status === 'error');
    if (errored) {
      const task = errored.task || 'Unknown task';
      currentTask = task.length > 55 ? task.slice(0, 52) + '...' : task;
      currentTaskClass = 'error';
    } else {
      // Check last completed
      const completed = sessions.find(h => h.status === 'completed');
      if (completed) {
        const task = completed.task || 'Task';
        currentTask = 'Done: ' + (task.length > 55 ? task.slice(0, 52) + '...' : task);
        currentTaskClass = 'completed';
      }
    }
  }

  // --- Next Action ---
  // Hivemind pending workstreams
  if (hmData && hmData.hiveminds) {
    const activeHm = hmData.hiveminds.find(h => h.status === 'running' || h.status === 'active');
    if (activeHm) {
      const ws = activeHm._workstreams || [];
      const pending = ws.find(w => w.status === 'pending');
      if (pending) {
        const title = pending.title || pending.id || 'workstream';
        nextAction = 'Next: ' + (title.length > 50 ? title.slice(0, 47) + '...' : title);
        nextActionClass = 'next-text';
      }
    }
  }
  // Backlog fallback
  if (!nextActionClass) {
    const p = allProjects.find(x => x.id === projectId);
    const bl = backlogSummary(p);
    if (bl.open) {
      const text = bl.nextText || '';
      nextAction = text.length > 55 ? text.slice(0, 52) + '...' : text;
      nextActionClass = 'next-text';
    }
  }

  return { currentTask, currentTaskClass, nextAction, nextActionClass,
    // §1: surface the live session id (already resolved above) so the "Needs
    // you" feed can deep-link straight to the waiting chat, not just the project.
    sessionId: runningSess ? runningSess.sessionId : null };
}

// Collapse internal project status + live agent state into one of the 5
// user-facing states from the design handoff: working/asking/stuck/done/idle.
function friendlyStatus(p) {
  if (!p) return 'idle';
  // Single resolver: computeLiveStatus() already reconciles the
  // server-authoritative p.live_agent against the lazily-refreshed client
  // agentHistory (server wins), so a stale errored session can no longer
  // surface as c==='error' while an agent is live. No live_agent
  // special-casing here — that divergence is what full consolidation removed.
  const live = computeLiveStatus(p.id) || {};
  const c = live.currentTaskClass;
  if (c === 'running')        return 'working';
  if (c === 'plan-approval')  return 'asking';
  if (c === 'question')       return 'asking';
  if (c === 'error')          return 'stuck';
  if (p.blocked)              return 'stuck';
  switch (p.status) {
    // NOTE: 'active' is a project-LIFECYCLE state ("in play", not
    // parked/completed) — it is NOT "an agent is running right now".
    // Almost every project sits at 'active' permanently, so mapping it to
    // 'working' made every tile show a permanent, never-updated
    // "IN PROGRESS" badge. Real activity is already caught above via the
    // server-authoritative live_agent (c === 'running'/'plan'/'question').
    // So 'active' falls through to the live-evidence tail below: 'done' if
    // there's completed history, else 'idle' (resting, ready) — truthful.
    case 'waiting':   return 'asking';
    case 'blocked':   return 'stuck';
    case 'completed': return 'done';
    case 'parked':    return 'idle';
  }
  if (c === 'completed')  return 'done';
  // 'idle-agent' = a live agent SESSION alive but momentarily between turns
  // (Mode-B persistent process; server live_agent.state 'idle'), with
  // NOTHING pending. "Awaiting input" is reserved for the cases we actually
  // DETECT the agent is blocked on the user — a plan or a question — and
  // those are already caught above (c==='plan-approval'/'question', from
  // server-authoritative la.reason). Labelling plain turn-finished idle
  // "Awaiting input" was a fabricated claim: the agent is not necessarily
  // waiting for anyone, it simply completed its turn. The truthful state is
  // 'done' ("All done" / "Completed" — i.e. done with this turn, ready for
  // more), not a false "needs you". This pill is the one authoritative
  // indicator; the console label mirrors it (see consoleStatusLabel).
  if (c === 'idle-agent') return 'done';
  return 'idle';
}

const FRIENDLY_TO_VOICE = {
  working: 'status_active',
  asking:  'status_waiting',
  stuck:   'status_blocked',
  done:    'status_completed',
  idle:    'status_parked',
};

// Build a one-sentence plain-English status line for a project tile, driven
// by friendlyStatus(). Falls back to p.summary (profile-generated) for idle
// projects with no recent activity, so the tile still reads as meaningful.
function friendlySummary(p) {
  if (!p) return '';
  const fs = friendlyStatus(p);
  const live = computeLiveStatus(p.id) || {};
  const isCasual = currentVoice === 'casual';
  const clip = (s, n) => { s = String(s || '').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };

  const sessions = agentHistory.filter(h => h.projectId === p.id && !isHivemindWorker(h));
  const runningSess = sessions.find(h => h.status === 'running' || h.status === 'idle');
  const erroredSess = sessions.find(h => h.status === 'error');
  const completedSess = sessions.find(h => h.status === 'completed');
  const taskOf = s => clip((s && s.task) || '', 60);

  const hmData = hivemindCache[p.id];
  const activeHm = hmData && hmData.hiveminds && hmData.hiveminds.find(h => h.status === 'running' || h.status === 'active');

  if (fs === 'working') {
    // MC-1236: say it is a background job, not that an agent is working on a task.
    const job = !(runningSess && runningSess.status === 'running') && p.live_agent && p.live_agent.job;
    if (job && !activeHm) return `${job}.`;
    if (activeHm) {
      const ws = activeHm._workstreams || [];
      const done = ws.filter(w => w.status === 'completed').length;
      const goal = clip(activeHm.goal || activeHm.title || 'the plan', 50);
      return isCasual
        ? `Making progress on ${goal} — ${done} of ${ws.length} done.`
        : `In progress on ${goal} (${done}/${ws.length} complete).`;
    }
    // Prefer the client's own session task; fall back to the server-provided
    // live_agent task so closed projects (no runningSess client-side) still
    // get a meaningful subtitle instead of the generic placeholder.
    const task = taskOf(runningSess) || clip((p.live_agent && p.live_agent.task) || '', 60) || 'the current task';
    return isCasual ? `Working on ${task}. I'll let you know when it's ready.` : `In progress: ${task}.`;
  }

  if (fs === 'asking') {
    const cache = runningSess ? (agentStatusCache[runningSess.sessionId] || {}) : {};
    if (cache.waitingForPlanApproval) {
      return isCasual
        ? `I have a plan ready — take a look and tell me to go ahead.`
        : `Awaiting plan approval. Review and approve to proceed.`;
    }
    return isCasual
      ? `I need a quick answer from you before I can keep going.`
      : `Awaiting input to proceed.`;
  }

  if (fs === 'stuck') {
    if (p.blocked) {
      const reason = clip(p.blocked_reason, 60);
      return isCasual ? `Stuck — ${reason || 'something is blocking me'}.` : `Blocked: ${reason || 'unresolved dependency'}.`;
    }
    const task = taskOf(erroredSess) || 'the last task';
    return isCasual ? `Hit a snag with ${task}. Could use your help.` : `Error on ${task}. Intervention required.`;
  }

  if (fs === 'done') {
    const task = taskOf(completedSess);
    if (task) {
      return isCasual ? `All done with ${task}. Take a look when you can.` : `Completed: ${task}.`;
    }
    return isCasual ? `All caught up for now.` : `All tasks completed.`;
  }

  // idle — prefer generated profile summary, else generic rest line
  if (p.summary) return clip(p.summary, 140);
  if (p.description) return clip(p.description, 140);
  return isCasual ? `Resting — ready whenever you are.` : `Idle. No active tasks.`;
}

function tileHTML(p, slotIndex) {
  const sc = `status-${p.status||'unknown'}`;
  const fs = friendlyStatus(p);
  const domCfg = getDomainConfig(p.domain||'general');
  const bl = backlogSummary(p);
  const backlogBadge = bl.open
    ? `<span class="backlog-badge">${bl.open} open</span>` : '';
  // No separate "AGENT RUNNING" badge: the single status pill below is the
  // sole, authoritative indicator of the agent's immediate state (user
  // directive — two contradicting badges is exactly the bug being fixed).
  const live = computeLiveStatus(p.id);
  const summaryText = esc(friendlySummary(p));
  const techLine = p.blocked
    ? `<div class="tile-task blocked-text">${esc(p.blocked_reason||'Blocked')}</div>`
    : (live.currentTask && live.currentTask !== 'Idle' && `${esc(live.currentTask)}.` !== summaryText
        ? `<div class="tile-task ${live.currentTaskClass}">${esc(live.currentTask)}</div>`
        : '');

  const cardBgStyle = p.modal_color ? ` style="border-color:${esc(p.modal_color.color)}"` : '';

  return `
  <div class="card ${sc} friendly-${fs}" data-id="${esc(p.id)}" data-slot="${slotIndex !== undefined ? slotIndex : ''}"${cardBgStyle}>
    <div class="card-header">
      <div class="card-title-row">
        ${(p.pinned_conversations || []).length ? `<span class="pin-indicator" title="Has pinned chat(s)">&#x1F4CC;</span>` : ''}
        ${p.emoji ? `<span class="card-avatar">${esc(p.emoji)}</span>` : ''}
        <span class="project-name">${esc(p.name||p.id)}</span>
        <span class="domain-tag" style="background:${esc(domCfg.bg)};color:${esc(domCfg.color)}">${esc(domCfg.label||p.domain||'general')}</span>
      </div>
      <div style="display:flex;align-items:center;gap:6px">
        <span class="status-pill friendly-${fs}"><span class="status-dot"></span>${esc(vl(FRIENDLY_TO_VOICE[fs]))}</span>
      </div>
    </div>
    <div class="tile-body">
      ${summaryText ? `<div class="tile-summary">${summaryText}</div>` : ''}
      ${techLine}
      ${window.backgroundJobTileSlot?.(p.id) || ''}
      ${live.nextAction !== '\u2014' ? `<div class="tile-next ${live.nextActionClass}">${esc(live.nextAction)}</div>` : ''}
    </div>
    <div class="tile-footer">
      ${backlogBadge}
      ${_providerBadge(p.provider)}
      <span class="time-ago">${esc(p.last_updated_relative||'')}</span>
    </div>
  </div>`;
}

// Renders the Backlog tab's item list HTML for an already-computed, already-
// sorted `items` array. Factored out of modalContentHTML so a search
// keystroke or sort change can refresh just `.backlog-list`
// (refreshBacklogList, below) instead of rebuilding the whole modal.
function backlogItemsListHTML(p, items, backlog, backlogLoaded) {
  return items.map(item => {
    const isAgent = (item.source || '').startsWith('agent:');
    const isInProgress = item.agent_status === 'in_progress';
    const detail = backlogItemDetails(item);
    const notesN = item.notes_count ?? (item.notes || []).length;
    const attsN = item.attachments_count ?? (item.attachments || []).length;
    // Links: outgoing are stored on this item; incoming are derived from every
    // other item's `links`, never persisted, so the two directions cannot drift.
    const outLinks = item.links || [];
    const inLinks = backlog.reduce((acc, other) => {
      if (other.id === item.id) return acc;
      for (const l of (other.links || [])) {
        if (l.target === item.id) acc.push({ type: l.type, from: other });
      }
      return acc;
    }, []);
    const linksN = outLinks.length + inLinks.length;
    const extraClasses = [
      BACKLOG_CLOSED.includes(item.status) ? 'done' : '',
      item.status && item.status !== 'open' ? `status-${item.status}` : '',
      `priority-${esc(item.priority||'normal')}`,
      isAgent ? 'agent-source' : '',
      isInProgress ? 'agent-in-progress' : '',
    ].filter(Boolean).join(' ');
    const isProposed = !!(window.backlogProposals && window.backlogProposals.isProposed(item));
    const agentMetaHTML = window.backlogProposals ? window.backlogProposals.agentItemMetaHTML(p.id, item) : '';
    const agentBadgeHTML = isAgent
      ? `<span class="agent-badge${isInProgress ? ' in-progress' : ''}" title="Added by agent (${esc(item.source)})">${isInProgress ? 'doing' : 'agent'}</span>`
      : '';
    const activityLine = (isInProgress && item.agent_activity)
      ? `<div class="agent-activity-line">${esc(item.agent_activity)}</div>`
      : '';
    return `
    <div class="backlog-item ${esc(extraClasses)}" data-item-id="${esc(item.id)}">
      <button class="backlog-check" onclick="toggleDone(event,'${window.jsAttr(p.id)}','${esc(item.id)}','${window.jsAttr(item.status)}')" title="${BACKLOG_CLOSED.includes(item.status)?'Reopen':'Mark done'}">
        ${BACKLOG_CLOSED.includes(item.status) ? '✓' : ''}
      </button>
      <div style="flex:1;min-width:0">
        ${item.key ? `<span class="backlog-num" title="Click to copy ${esc(item.key)}"
          onclick="copyBacklogKey(event,'${esc(item.key)}')">${esc(item.key)}</span>` : ''}
        <span class="backlog-text" contenteditable="true" spellcheck="true" dir="auto"
          onblur="saveBacklogText(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
          onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur()}"
        >${esc(item.text)}</span>
        ${activityLine}
      </div>
      <div class="backlog-meta">
        ${agentMetaHTML}
        ${agentBadgeHTML}
        ${item.status && item.status !== 'open' && item.status !== 'done' && !isProposed
          ?`<span class="status-badge status-${esc(item.status)}">${esc(String(item.status).replace('_',' '))}</span>` : ''}
        <span class="priority-badge priority-${esc(item.priority||'normal')}"
          onclick="cyclePriority(event,'${window.jsAttr(p.id)}','${esc(item.id)}','${window.jsAttr(item.priority||'normal')}')"
          title="Click to change priority">${esc(item.priority||'normal')}</span>
        ${item.github_issue_number ? `<a class="gh-issue-link" href="https://github.com/${esc(p.github_repo||'')}/issues/${esc(item.github_issue_number)}" target="_blank" rel="noopener" title="View on GitHub">#${esc(item.github_issue_number)}</a>` : ''}
        ${item.source && item.source !== 'dashboard' && !isAgent && !agentMetaHTML ? `<span class="backlog-source">${esc(item.source)}</span>` : ''}
        ${p.project_path && !BACKLOG_CLOSED.includes(item.status) && !isProposed ? `<button class="backlog-dispatch" onclick="dispatchBacklogItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Send to agent">▶</button>` : ''}
        <button class="links-btn ${linksN > 0 ? 'has-links' : ''}"
          onclick="toggleLinksPanel(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
          title="Links to other items">🔗${linksN > 0 ? ' '+linksN : ''}</button>
        <button class="att-btn ${attsN > 0 ? 'has-atts' : ''}"
          onclick="toggleAttPanel(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
          title="Attachments">📎${attsN > 0 ? ' '+attsN : ''}</button>
        <button class="notes-btn ${notesN > 0 ? 'has-notes' : ''}"
          onclick="toggleNotesPanel(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
          title="Notes">📝${notesN > 0 ? ' '+notesN : ''}</button>
        <button class="backlog-del" onclick="deleteBacklogItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Delete">✕</button>
      </div>
      <div class="att-panel${openAttPanels.has(item.id) ? ' open' : ''}" id="att-${esc(item.id)}">
        <div class="att-drop-zone" id="drop-${esc(item.id)}"
          ondragover="attDragOver(event,'${esc(item.id)}')"
          ondragleave="attDragLeave('${esc(item.id)}')"
          ondrop="attDrop(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
          onclick="document.getElementById('file-${esc(item.id)}').click()">
          <input type="file" id="file-${esc(item.id)}" multiple
            onchange="attFileSelected(event,'${window.jsAttr(p.id)}','${esc(item.id)}')">
          Drop files here or click to browse
        </div>
        <div class="att-list" id="attlist-${esc(item.id)}">
          ${(detail?.attachments || []).map(a => attHTML(a, p.id, item.id)).join('')}
        </div>
      </div>
      <div class="links-panel${openLinkPanels.has(item.id) ? ' open' : ''}" id="links-${esc(item.id)}">
        <div class="links-list">
          ${outLinks.map(l => linkRowHTML(l, item, backlog, p.id)).join('')}
          ${inLinks.map(l => inverseLinkRowHTML(l)).join('')}
          ${linksN === 0 ? '<div class="links-empty">No links yet.</div>' : ''}
        </div>
        <div class="link-input-row">
          <select id="linktype-${esc(item.id)}">
            ${BACKLOG_LINK_TYPES.map(t => `<option value="${t[0]}">${esc(t[1])}</option>`).join('')}
          </select>
          <input type="text" id="linktarget-${esc(item.id)}" placeholder="${esc(_linkPlaceholder(p, backlog))}"
            onkeydown="if(event.key==='Enter'){event.preventDefault();submitBacklogLink('${window.jsAttr(p.id)}','${esc(item.id)}')}">
          <button onclick="submitBacklogLink('${window.jsAttr(p.id)}','${esc(item.id)}')">Link</button>
        </div>
      </div>
      <div class="notes-panel${openNotesPanels.has(item.id) ? ' open' : ''}" id="notes-${esc(item.id)}">
        <div class="notes-list" id="noteslist-${esc(item.id)}">
          ${(detail?.notes || []).map(n => noteHTML(n)).join('')}
        </div>
        <div class="note-input-row">
          <input type="text" id="noteinput-${esc(item.id)}" placeholder="Add a note (date + user/agent code auto-prefixed)"
            onkeydown="if(event.key==='Enter'){event.preventDefault();submitNote('${window.jsAttr(p.id)}','${esc(item.id)}')}">
          <button onclick="submitNote('${window.jsAttr(p.id)}','${esc(item.id)}')">Add</button>
        </div>
      </div>
    </div>`;
  }).join('') || (backlogLoaded ? '' :
    // Pre-hydration: an empty list here would read as "no backlog" on a
    // project that has one. Only say that when the fetch has actually landed.
    `<div class="backlog-loading" style="padding:18px 12px;text-align:center;`
    + `color:var(--text-faint);font-size:12px">Loading backlog…</div>`);
}

// ── Modal HTML (full detail view) ───────────────────────────────────────────

function modalContentHTML(p) {
  // NOTE: the header no longer carries a status pill / time-ago row. Live
  // status is already shown by the conversation panel itself (COMPLETED /
  // Stop / token counts), so the second header line was a duplicate that
  // only cost vertical space. The tile / mobile row / list row still use
  // friendlyStatus(p) — this is a modal-only removal.
  // Items render only once the modal's own /backlog fetch has landed — the list
  // payload carries counts, not bodies. `bl` is the count source either way, so
  // the badges are correct during the brief pre-hydration window instead of
  // flashing "0 open" and then filling in.
  // "Open" means NOT CLOSED. Filtering on status==='open' hid every item moved
  // to in_progress or blocked — both documented, both settable via PATCH — so
  // the work list dropped exactly the items being worked on, silently. Mirrors
  // _BACKLOG_CLOSED in mc/blueprints/project_routes.py; keep the two in step.
  const bvs = backlogViewState(p);
  const { showDone, backlogLoaded, backlog, doneItems } = bvs;
  const bl = backlogSummary(p);

  const backlogBadge = bl.open
    ? `<span class="backlog-badge">${bl.open} open</span>` : '';

  // Same lazy-load shape as the backlog above: /api/projects only ships a
  // pending count. GET .../social/queue supplies the rows when Social opens.
  const socialQueueLoaded = !!(p._socialQueueFull && Array.isArray(p.social_queue));
  const socialQueue = socialQueueLoaded ? p.social_queue : [];
  const socialPendingCount = socialQueueLoaded
    ? socialQueue.filter(i => i.status === 'pending').length
    : (p.social_pending_count || 0);
  const socialBadge = socialPendingCount
    ? `<span class="backlog-badge">${socialPendingCount} pending</span>` : '';

  const modalLive = computeLiveStatus(p.id);
  const currentTaskHTML = p.blocked
    ? `<span class="summary-value blocked-text">${esc(p.blocked_reason||'Blocked')}</span>`
    : `<span class="summary-value ${modalLive.currentTaskClass}">${esc(modalLive.currentTask)}</span>`;

  // Migrate stale tab selections (memory/rules moved to three-dot menu;
  // hivemind moved to global sidebar Hivemind view)
  const validTabs = ['agent','backlog','social','agent-log','documents','activity','workflows'];
  if (window.ProjectTestRuns?.available(p.id)) validTabs.push('test-runs');
  let activeTab = modalActiveTab[p.id] || 'agent';
  if (!validTabs.includes(activeTab)) { activeTab = 'agent'; modalActiveTab[p.id] = 'agent'; }

  // ⋮ menu "Advanced" group open-state (persisted, like the sidebar's Advanced).
  const _advOpen = (() => { try { return localStorage.getItem('mc_modal_menu_advanced_open') === '1'; } catch (_) { return false; } })();

  // ── Inactive tabs are not built ──────────────────────────────────────────
  // Measured on mission_control (2026-08-06): the modal was 8,270 elements, of
  // which 6,001 were the Agent Log tab and 630 the Backlog tab — ~84% behind a
  // tab nobody was looking at. refreshModalById() rebuilds ALL of it via
  // innerHTML on every SSE turn event and every poll tick (41–46 ms of blocked
  // main thread, repeatedly). Every tab switch already re-renders the modal
  // (switchModalTab → refreshModal), so building only the visible panel costs
  // nothing and is invisible to the user.
  //
  // The `agent` panel is the exception: it is built unconditionally because it
  // owns the LIVE streaming output nodes that refreshModalById works hard to
  // carry across the innerHTML wipe. Dropping it while the user reads another
  // tab would throw away in-flight stream state.
  const tabOn = t => activeTab === t;

  const logHTML = !tabOn('activity') ? '' : (p.activity_log||[]).slice(0,20).map(e => `
    <div class="log-entry">
      <span class="log-ts">${esc(e.ts_relative||e.ts||'')}</span>
      <span class="log-msg">${esc(e.msg||'')}</span>
    </div>`).join('');

  const visibleItems = !tabOn('backlog') ? [] : bvs.visibleItems;
  const backlogItemsHTML = backlogItemsListHTML(p, visibleItems, backlog, backlogLoaded);

  // ── Social approvals queue — visual language borrowed straight from the
  // Backlog list above (same .backlog-item/.backlog-text/.status-badge
  // classes). The queue splits Pending / Decided / All instead of Open / Done
  // because nothing here is ever "closed" the way a backlog item is — a
  // rejected draft still wants to be reviewable from All.
  const socialFilter = socialFilterMap[p.id] || 'pending';
  const socialFiltered = !tabOn('social') ? [] : socialQueue.filter(i => {
    if (socialFilter === 'pending') return i.status === 'pending';
    if (socialFilter === 'decided') return SOCIAL_DECIDED.includes(i.status);
    return true;
  });
  const socialItemsHTML = socialFiltered.map(item => {
    const missingAttribution = item.originated && !(item.body || '').includes(SOCIAL_ATTRIBUTION_LINE);
    const needsChanges = item.status === 'needs_changes';
    return `
    <div class="backlog-item social-item status-${esc(item.status)}" data-item-id="${esc(item.id)}">
      <div style="flex:1;min-width:0">
        <div class="social-item-head">
          ${socialProjectBadgeHTML(item)}
          <span class="status-badge social-platform-badge">${esc(item.platform || 'unspecified')}</span>
          <span class="status-badge status-${esc(item.status)}">${esc(String(item.status).replace('_',' '))}</span>
          ${!item.originated ? '<span class="backlog-source">reply</span>' : ''}
        </div>
        <div class="backlog-text" id="social-body-${esc(item.id)}" contenteditable="true" spellcheck="true"
          onblur="saveSocialBody(event,'${window.jsAttr(p.id)}','${esc(item.id)}')"
        >${esc(item.body)}</div>
        ${window.socialReleaseExtrasHTML(item)}
        ${item.teaching ? `<div class="social-teaching">${esc(item.teaching)}</div>` : ''}
        ${missingAttribution ? `<div class="social-attr-warn">Missing the line "${esc(SOCIAL_ATTRIBUTION_LINE)}" — Release will be refused until it's added.</div>` : ''}
        ${needsChanges
          ? `<div class="social-pushback-note"><strong>Note to the writer:</strong> ${esc(item.note || '')}</div>`
          : ''}
      </div>
      <div class="backlog-meta social-item-actions">
        <button class="btn-social-edit" onclick="editSocialItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Edit the draft">Edit</button>
        ${needsChanges
          ? `<button class="btn-social-restore" onclick="restoreSocialItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Put this back to pending">Restore to pending</button>`
          : `<button class="btn-social-release" data-release-digest="${esc(item.release_digest || '')}" onclick="releaseSocialItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Approve and hand off the copy">Release</button>
        ${item.status === 'approved'
          ? `<button class="btn-social-posted" onclick="markSocialItemPosted(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Record that this actually went out, with its link">Mark posted</button>`
          : ''}
        <button class="btn-social-pushback" onclick="pushBackSocialItem(event,'${window.jsAttr(p.id)}','${esc(item.id)}')" title="Send back with a note">Push back</button>`}
      </div>
    </div>`;
  }).join('') || (socialQueueLoaded
    ? `<div class="backlog-loading" style="padding:18px 12px;text-align:center;color:var(--text-faint);font-size:12px">Nothing ${socialFilter === 'all' ? 'in the queue' : socialFilter} yet.</div>`
    : `<div class="backlog-loading" style="padding:18px 12px;text-align:center;color:var(--text-faint);font-size:12px">Loading queue…</div>`);

  const undoBtn = undoStack.length && undoStack[undoStack.length-1].projectId === p.id
    ? `<button class="btn-undo" onclick="performUndo(event)" title="Undo ${undoStack[undoStack.length-1].label}">↩ Undo</button>`
    : '';
  const doneToggle = doneItems.length
    ? `<button class="toggle-done" onclick="toggleShowDone(event,'${window.jsAttr(p.id)}')">${showDone ? `Hide ${doneItems.length} done` : `Show ${doneItems.length} done`}</button>`
    : '';

  return `
    <div class="modal-header" ${projectIdentityAttrs(p)}>
      <button class="modal-dashboard-btn" onclick="closeModalById('${window.jsAttr(p.id)}')" title="Back to the dashboard">
        <span class="mdb-arrow" aria-hidden="true">&#8592;</span> Dashboard
      </button>
      <div class="modal-window-controls">
        ${projectBrowserButtonHTML(p.id)}
        <button class="modal-menu-btn" onclick="toggleModalMenu(event,'${window.jsAttr(p.id)}')" title="Menu">&#x22EE;</button>
        <button class="modal-minimize" onclick="minimizeModal('${window.jsAttr(p.id)}')" title="Minimize">&#x2015;</button>
        ${(() => {
          // Maximize / restore — rides the snap system's 'full' zone, so the
          // button and drag-to-top-edge are the same state. Desktop only
          // (snapping is disabled on mobile / ≤960px).
          const _e = openModals.get(p.id);
          const _full = !!(_e && _e.snap === 'full');
          const _inner = (typeof _maxBtnInner === 'function')
            ? _maxBtnInner(_full)
            : '<svg width="12" height="12" viewBox="0 0 14 14" fill="none"><rect x="2" y="2" width="10" height="10" rx="1.5" stroke="currentColor" stroke-width="1.3"/></svg>';
          const _t = _full ? 'Restore down' : 'Maximize';
          return `<button class="modal-maximize" onclick="toggleModalMaximize('${window.jsAttr(p.id)}')" title="${_t}" aria-label="${_t}">${_inner}</button>`;
        })()}
        <button class="modal-close" onclick="closeModalById('${window.jsAttr(p.id)}')" title="Close">&#10005;</button>
        <div class="modal-menu-dropdown" id="modal-menu-${esc(p.id)}">
          <div class="mc-tabs-in-menu">
            <button class="modal-menu-item${activeTab==='agent'?' active':''}" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','agent')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-agent"/></svg></span> Agent
            </button>
            <button class="modal-menu-item${activeTab==='backlog'?' active':''}" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','backlog')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-backlog"/></svg></span> Backlog${bl.open ? `<span class="tab-badge" style="margin-left:auto">${bl.open}</span>` : ''}
            </button>
            <button class="modal-menu-item${activeTab==='social'?' active':''}" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','social')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-globe"/></svg></span> Social${socialPendingCount ? `<span class="tab-badge" style="margin-left:auto">${socialPendingCount}</span>` : ''}
            </button>
            <button class="modal-menu-item${activeTab==='agent-log'?' active':''}" data-tab-name="agent-log" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','agent-log')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-log"/></svg></span> Agent Log
            </button>
            <button class="modal-menu-item${activeTab==='documents'?' active':''}" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','documents')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-plan"/></svg></span> Documents
            </button>
            <button class="modal-menu-item" onclick="_mcMenuClose();openMediaSurface('${window.jsAttr(p.id)}')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-media"/></svg></span> Media
            </button>
            <button class="modal-menu-item${activeTab==='activity'?' active':''}" data-tab-name="activity" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','activity')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-activity"/></svg></span> Activity
            </button>
            ${window.ProjectTestRuns?.navigationHTML(p.id, activeTab, true) || ''}<button class="modal-menu-item${activeTab==='workflows'?' active':''}" data-tab-name="workflows" onclick="_mcMenuSwitchTab('${window.jsAttr(p.id)}','workflows')">
              <span class="menu-icon"><svg class="menu-svg"><use href="#ic-workflow"/></svg></span> Workflows
            </button>
            <div class="modal-menu-sep"></div>
          </div>
          <button class="modal-menu-item" onclick="toggleModalMenuSub(event,'status-sub-${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-status"/></svg></span> Change Status <span style="margin-left:auto;color:var(--text-faint);font-size:11px">&#x25B8;</span>
          </button>
          <div class="modal-menu-sub" id="status-sub-${esc(p.id)}">
            <button class="modal-menu-sub-item${(p.status||'')==='active'?' active':''}" onclick="setProjectStatus('${window.jsAttr(p.id)}','active')">
              <span class="modal-menu-sub-dot" style="background:var(--green)"></span> Active</button>
            <button class="modal-menu-sub-item${(p.status||'')==='waiting'?' active':''}" onclick="setProjectStatus('${window.jsAttr(p.id)}','waiting')">
              <span class="modal-menu-sub-dot" style="background:var(--amber)"></span> Waiting</button>
            <button class="modal-menu-sub-item${(p.status||'')==='blocked'?' active':''}" onclick="setProjectStatus('${window.jsAttr(p.id)}','blocked')">
              <span class="modal-menu-sub-dot" style="background:var(--red)"></span> Blocked</button>
            <button class="modal-menu-sub-item${(p.status||'')==='parked'?' active':''}" onclick="setProjectStatus('${window.jsAttr(p.id)}','parked')">
              <span class="modal-menu-sub-dot" style="background:var(--text-faint)"></span> Parked</button>
          </div>
          <button class="modal-menu-item" onclick="toggleModalMenuSub(event,'appearance-sub-${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-appearance"/></svg></span> Appearance <span style="margin-left:auto;color:var(--text-faint);font-size:11px">&#x25B8;</span>
          </button>
          <div class="modal-menu-sub" id="appearance-sub-${esc(p.id)}" style="min-width:230px">
            <div style="padding:4px 8px 6px">
              <div style="font-size:9px;color:var(--text-faint);text-transform:uppercase;letter-spacing:0.5px;margin-bottom:4px">Accent color</div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${COLOR_PRESETS.map(c => {
                  const isCurrent = p.modal_color ? (p.modal_color.color === c.color) : (c.label === 'Blue');
                  return `<button style="width:24px;height:24px;border-radius:4px;border:${isCurrent ? '2px solid var(--text)' : '1px solid var(--border)'};background:${c.bg};cursor:pointer;padding:0;display:flex;align-items:center;justify-content:center"
                    title="${c.label}"
                    onclick="setProjectColor('${window.jsAttr(p.id)}','${c.color}','${c.bg}')"><span style="width:10px;height:10px;border-radius:2px;background:${c.color}"></span></button>`;
                }).join('')}
              </div>
            </div>
            <div style="border-top:1px solid var(--border);padding-top:4px">
              <div style="font-size:9px;color:var(--text-faint);text-transform:uppercase;letter-spacing:0.5px;padding:2px 8px">Domain</div>
              ${domainsList.map(d => {
                const cfg = getDomainConfig(d.id);
                return `<button class="modal-menu-sub-item${(p.domain||'general')===d.id?' active':''}" onclick="saveDomainFromMenu(event,'${window.jsAttr(p.id)}','${d.id}')">
                <span class="modal-menu-sub-dot" style="background:${esc(cfg.color)}"></span> ${esc(d.label||d.id)}</button>`;
              }).join('')}
            </div>
            <div style="border-top:1px solid var(--border);padding:6px 8px">
              <div style="font-size:9px;color:var(--text-faint);text-transform:uppercase;letter-spacing:0.5px;margin-bottom:4px">Domain color</div>
              <div style="display:flex;gap:4px;flex-wrap:wrap">
                ${COLOR_PRESETS.map(c =>
                  `<button style="width:18px;height:18px;border-radius:4px;border:1px solid var(--border);background:${c.bg};cursor:pointer;padding:0;display:flex;align-items:center;justify-content:center"
                    title="${c.label}"
                    onclick="setDomainColorFromMenu(event,'${window.jsAttr(p.id)}','${esc(p.domain||'general')}','${c.color}','${c.bg}')"><span style="width:8px;height:8px;border-radius:2px;background:${c.color}"></span></button>`
                ).join('')}
              </div>
            </div>
            <div style="border-top:1px solid var(--border);padding:4px">
              <input type="text" placeholder="New domain..." style="width:100%;background:var(--bg);border:1px solid var(--border);color:var(--text);font-size:11px;padding:4px 8px;border-radius:4px;outline:none;box-sizing:border-box"
                onclick="event.stopPropagation()"
                onkeydown="if(event.key==='Enter'){event.stopPropagation();addDomainFromMenu(event,'${window.jsAttr(p.id)}',this.value)}">
            </div>
          </div>
          <button class="modal-menu-item" data-pm-action="profile" onclick="_mcMenuClose();openProjectProfileDialog('${window.jsAttr(p.id)}')">
            <span class="menu-icon">${p.emoji ? esc(p.emoji) : '<svg class="menu-svg"><use href="#ic-edit"/></svg>'}</span> Edit Profile&#8230;
          </button>
          <button class="modal-menu-item" onclick="_mcMenuClose();openAgentSettingsDialog('${window.jsAttr(p.id)}')" title="Provider-specific project defaults for new work">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-settings"/></svg></span> Providers
          </button>
          <button class="modal-menu-item" data-pm-action="safety" onclick="_mcMenuClose();openProjectSafetyDialog('${window.jsAttr(p.id)}')" title="Merge review, verify command and worktree controls (human-only)">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-secrets"/></svg></span> Safety&#8230;
          </button>
          <button class="modal-menu-item" data-pm-action="engineering" onclick="_mcMenuClose();openDevHarnessPanel('${window.jsAttr(p.id)}')" title="Check what agents change against practices you pick (off until you turn it on)">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-settings"/></svg></span> Engineering practices&#8230;
          </button>
          <button class="modal-menu-item" onclick="_mcMenuClose();openQuickRepliesDialog('${window.jsAttr(p.id)}')" title="This project's quick replies, and which global ones it shows"><span class="menu-icon"><svg class="menu-svg"><use href="#ic-feed"/></svg></span> Quick replies&#8230;</button>
          ${(() => {
            // Providers not fetched yet — kick a load and refresh this modal
            // when it lands. The composer's provider picker renders in this
            // same pass and has no race handling of its own, so without this
            // it stays hidden after losing the first-open race (common on
            // mobile). The Agent Settings dialog awaits providers itself.
            if (_agentProviders === null) {
              _ensureAgentProviders().then(pl => { if ((pl || []).length > 1) refreshModal(); });
            }
            return '';
          })()}
          <div class="modal-menu-sep"></div>
          <button class="modal-menu-item modal-menu-adv-toggle${_advOpen ? ' expanded' : ''}" onclick="toggleModalMenuAdvanced(event,'${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-advanced"/></svg></span> Advanced <span class="mmadv-chev" style="margin-left:auto;color:var(--text-faint);font-size:11px">&#x25B8;</span>
          </button>
          <div class="modal-menu-advanced-group${_advOpen ? ' expanded' : ''}" id="modal-menu-adv-group-${esc(p.id)}">
          <button class="modal-menu-item" onclick="toggleModalMenuSub(event,'gh-sub-${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-github"/></svg></span> GitHub Sync${p.github_sync_enabled ? `<span style="margin-left:4px;color:var(--green);font-size:11px">&#x2713; ${esc(p.github_repo)}</span>` : '<span style="margin-left:4px;color:var(--text-faint);font-size:11px">not connected</span>'} <span style="margin-left:auto;color:var(--text-faint);font-size:11px">&#x25B8;</span>
          </button>
          <div class="modal-menu-sub" id="gh-sub-${esc(p.id)}" style="min-width:220px">
            ${p.github_sync_enabled ? `
              <div style="padding:6px 10px;font-size:11px;color:var(--text-dim)">
                Syncing with <strong style="color:var(--accent)">${esc(p.github_repo)}</strong>
                ${p.github_last_sync ? `<br><span style="font-size:10px">Last sync: ${esc(timeAgoJS(p.github_last_sync))}</span>` : ''}
              </div>
              <button class="modal-menu-sub-item" onclick="githubSyncNow('${window.jsAttr(p.id)}')">
                &#x21BB; Sync Now</button>
              <button class="modal-menu-sub-item" style="color:var(--red-text)" onclick="githubDisconnect('${window.jsAttr(p.id)}')">
                &#x2715; Disconnect</button>
            ` : `
              <div style="padding:6px 10px">
                <input type="text" id="gh-repo-${esc(p.id)}" placeholder="owner/repo" style="width:100%;background:var(--bg);border:1px solid var(--border);color:var(--text);font-size:11px;padding:4px 8px;border-radius:4px;outline:none;box-sizing:border-box"
                  onclick="event.stopPropagation()"
                  onkeydown="if(event.key==='Enter'){event.stopPropagation();githubConnect('${window.jsAttr(p.id)}')}">
              </div>
              <button class="modal-menu-sub-item" onclick="githubConnect('${window.jsAttr(p.id)}')">
                &#x2713; Connect</button>
            `}
          </div>
          <button class="modal-menu-item" onclick="toggleModalMenuSub(event,'code-sync-sub-${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-sync"/></svg></span> Code Sync${p.code_sync_enabled ? `<span style="margin-left:4px;color:var(--green);font-size:11px">&#x2713; enabled</span>` : '<span style="margin-left:4px;color:var(--text-faint);font-size:11px">not enabled</span>'} <span style="margin-left:auto;color:var(--text-faint);font-size:11px">&#x25B8;</span>
          </button>
          <div class="modal-menu-sub" id="code-sync-sub-${esc(p.id)}" style="min-width:240px">
            ${p.code_sync_enabled ? `
              <div style="padding:6px 10px;font-size:11px;color:var(--text-dim)">
                ${p.code_sync_status ? `
                  Ahead <strong>${p.code_sync_status.ahead||0}</strong> ·
                  Behind <strong>${p.code_sync_status.behind||0}</strong> ·
                  Incoming <strong>${p.code_sync_status.incoming_count||0}</strong>
                  ${p.code_sync_status.dirty ? '<br><span style="color:var(--accent)">&#9888; working tree dirty</span>' : ''}
                ` : '<em>no status yet — run Sync Now</em>'}
                ${p.code_sync_last_fetch ? `<br><span style="font-size:10px">Last fetch: ${esc(timeAgoJS(p.code_sync_last_fetch))}</span>` : ''}
                ${p.code_sync_last_error ? `<br><span style="color:var(--red-text);font-size:10px">${esc(p.code_sync_last_error)}</span>` : ''}
              </div>
              <button class="modal-menu-sub-item" onclick="codeSyncNow('${window.jsAttr(p.id)}')">
                &#x21BB; Sync Now</button>
              <button class="modal-menu-sub-item" onclick="codeSyncShowIncoming('${window.jsAttr(p.id)}')">
                &#x1F4E5; View Incoming${(p.code_sync_status && p.code_sync_status.incoming_count) ? ` (${p.code_sync_status.incoming_count})` : ''}</button>
              <button class="modal-menu-sub-item" style="color:var(--red-text)" onclick="codeSyncDisable('${window.jsAttr(p.id)}')">
                &#x2715; Disable</button>
            ` : `
              <div style="padding:6px 10px;font-size:11px;color:var(--text-dim)">
                Enables bidirectional code sync via a per-machine sync branch.
                Read-only spike — no auto-commit yet.
              </div>
              <button class="modal-menu-sub-item" onclick="codeSyncEnable('${window.jsAttr(p.id)}')">
                &#x2713; Enable</button>
            `}
          </div>
          <div class="modal-menu-sep"></div>
          <button class="modal-menu-item mc-adv-memory" onclick="openMemoryModal('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-memory"/></svg></span> Memory
          </button>
          <button class="modal-menu-item mc-adv-memory" onclick="openRulesModal('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-rules"/></svg></span> Rules
          </button>
          <button class="modal-menu-item" onclick="openAllSkillsForProject('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-skills"/></svg></span> Skills
          </button>
          <button class="modal-menu-item" onclick="openProjectExport('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-backup"/></svg></span> Export
          </button>
          <button class="modal-menu-item" onclick="openAllMCPForProject('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-mcp"/></svg></span> MCP servers
          </button>
          <button class="modal-menu-item" onclick="openAllPersonasForProject('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-personas"/></svg></span> Personas
          </button>
          <button class="modal-menu-item" onclick="_mcMenuClose();openAllHivemindsForProject('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-hivemind"/></svg></span> Hiveminds
          </button>
          </div>
          <div class="modal-menu-sep"></div>
          <button class="modal-menu-item danger" onclick="deleteProject('${window.jsAttr(p.id)}')">
            <span class="menu-icon"><svg class="menu-svg"><use href="#ic-trash"/></svg></span> Delete Project
          </button>
        </div>
      </div>
      <div class="card-title-row">
        ${projectIconHTML(p)}
        <input class="name-edit" type="text" value="${esc(p.name||p.id)}"
          onblur="saveProjectName('${window.jsAttr(p.id)}',this)"
          onkeydown="if(event.key==='Enter'){this.blur()}"
          oninput="autoSizeNameInput(this)"
        >
        ${(() => { const cfg = getDomainConfig(p.domain||'general'); return `<span class="domain-tag" style="background:${esc(cfg.bg)};color:${esc(cfg.color)}">${esc(cfg.label||p.domain||'general')}</span>`; })()}
      </div>
      <div class="path-row">
        <span class="path-label">Path</span>
        <input class="path-input" type="text" value="${esc(p.project_path||'')}"
          placeholder="No folder selected — click Browse, or type a path"
          onblur="saveProjectPath('${window.jsAttr(p.id)}',this)"
          onkeydown="if(event.key==='Enter'){this.blur()}"
        >
        <button class="btn-browse" onclick="openFolderPicker('${window.jsAttr(p.id)}')" title="Browse for folder">Browse...</button>
        ${p.project_path ? `<button class="btn-import" onclick="importFromProject('${window.jsAttr(p.id)}')" title="Import from CHANGELOG.md">Import</button>` : ''}
      </div>
      ${p.summary ? `<div class="project-summary" style="margin-top:8px">${esc(p.summary)}</div>` : ''}
      ${p.description ? `<div class="description" style="margin-top:8px">${esc(p.description)}</div>` : ''}
    </div>
    <div class="card-summary">
      <div class="summary-item">
        <div class="summary-label">${p.blocked ? 'Blocked — last task' : 'Current task'}</div>
        ${currentTaskHTML}
      </div>
      <div class="summary-item">
        <div class="summary-label">Next up</div>
        <span class="summary-value ${modalLive.nextActionClass}">${esc(modalLive.nextAction)}</span>
      </div>
    </div>
    <div class="modal-tab-bar">
      <div class="modal-tab ${activeTab==='agent'?'active':''}" onclick="switchModalTab('${window.jsAttr(p.id)}','agent')">Agent</div>
      <div class="modal-tab ${activeTab==='backlog'?'active':''}" onclick="switchModalTab('${window.jsAttr(p.id)}','backlog')">Backlog${bl.open ? `<span class="tab-badge">${bl.open}</span>` : ''}</div>
      <div class="modal-tab ${activeTab==='social'?'active':''}" onclick="switchModalTab('${window.jsAttr(p.id)}','social')">Social${socialPendingCount ? `<span class="tab-badge">${socialPendingCount}</span>` : ''}</div>
      <div class="modal-tab ${activeTab==='agent-log'?'active':''}" data-tab-name="agent-log" onclick="switchModalTab('${window.jsAttr(p.id)}','agent-log')">Agent Log</div>
      <div class="modal-tab ${activeTab==='documents'?'active':''}" onclick="switchModalTab('${window.jsAttr(p.id)}','documents')">Documents</div>
      <div class="modal-tab ${activeTab==='activity'?'active':''}" onclick="switchModalTab('${window.jsAttr(p.id)}','activity')">Activity</div>
      ${window.ProjectTestRuns?.navigationHTML(p.id, activeTab) || ''}<div class="modal-tab ${activeTab==='workflows'?'active':''}" data-tab-name="workflows" onclick="switchModalTab('${window.jsAttr(p.id)}','workflows')">Workflows</div>
      ${(activeTab === 'workflows') ? `<div class="modal-tab-search">
        <input type="text" id="tab-search-${esc(p.id)}" placeholder="Filter..."
          value="${esc(modalSearchQuery[p.id] || '')}"
          oninput="modalSearchQuery['${window.jsAttr(p.id)}']=this.value;applyTabFilter('${window.jsAttr(p.id)}')"
        >${modalSearchQuery[p.id] ? `<span class="search-clear" onclick="clearTabSearch('${window.jsAttr(p.id)}')">&#x2715;</span>` : ''}
      </div>` : ''}
    </div>
    <div class="modal-scroll-body${activeTab==='agent'?' agent-active':''}${activeTab==='workflows'?' wf-tab-active':''}">
      <button type="button" class="modal-back-to-chat" onclick="switchModalTab('${window.jsAttr(p.id)}','agent')" title="Back to the conversation">&#8592; Back to conversation</button>
      ${window.ProjectTestRuns?.panelHTML(p.id, activeTab) || ''}<div class="modal-tab-content ${activeTab==='backlog'?'active':''}" data-tab="backlog">
        ${!tabOn('backlog') ? '' : `
        <div class="card-section">
          <div class="section-title">
            <span>Backlog ${backlogBadge}</span>
            ${p.github_sync_enabled && p.github_repo ? `<button class="gh-sync-badge" id="gh-badge-${esc(p.id)}" onclick="githubSyncNow('${window.jsAttr(p.id)}')" title="Sync with GitHub">&#x21BB; ${esc(p.github_repo)}</button>` : ''}
            ${undoBtn}${doneToggle}
          </div>
          <!-- Search matches key/num/text (backlogItemMatchesQuery, shared with
               the All Backlog Items modal) and, while a query is typed, reaches
               past showDone into closed items too — an old ticket number must
               stay findable. Sort persists per project in localStorage. Both
               controls drive refreshBacklogList(), which swaps only
               .backlog-list rather than the whole modal, so the search input's
               own focus/caret is never touched by a keystroke's own re-render;
               the generic input-preserving pass in refreshModalById covers the
               SSE/poll-driven full rebuilds. -->
          <div class="backlog-toolbar">
            <div class="backlog-search">
              <input type="text" id="backlog-search-${esc(p.id)}" placeholder="Search # or text..."
                value="${esc(bvs.query)}"
                oninput="backlogSearchQuery['${window.jsAttr(p.id)}']=this.value;refreshBacklogList('${window.jsAttr(p.id)}')"
              >${bvs.query ? `<span class="search-clear" onclick="clearBacklogSearch('${window.jsAttr(p.id)}')">&#x2715;</span>` : ''}
            </div>
            <select class="backlog-sort-select" onchange="setBacklogSort('${window.jsAttr(p.id)}',this.value)">
              <option value="default"${bvs.sortMode==='default'?' selected':''}>Default</option>
              <option value="num_desc"${bvs.sortMode==='num_desc'?' selected':''}>Ticket # (newest first)</option>
              <option value="num_asc"${bvs.sortMode==='num_asc'?' selected':''}>Ticket # (oldest first)</option>
            </select>
            <span class="backlog-match-count">${bvs.searchActive ? `${visibleItems.length} matching` : ''}</span>
          </div>
          <!-- Compose sits ABOVE the list. At the bottom it was unreachable
               without scrolling past every item, and that scroll pushed the
               "Back to conversation" bar (rendered at the top of the scroll
               body, desktop-only) out of view — leaving the sidebar Dashboard
               button as the only visible exit, which means something else
               entirely. Adding an item no longer costs a round trip. -->
          <div class="backlog-add">
            <textarea spellcheck="true" class="backlog-input" id="backlog-input-${esc(p.id)}" rows="2"
              placeholder="Add action item... (paste/drop images here)"
              onkeydown="handleInputEnter(event,()=>addBacklogItem('${window.jsAttr(p.id)}'),'${window.jsAttr(p.id)}')"
              onpaste="handleCreatePaste(event,'${window.jsAttr(p.id)}')"
              ondragover="createDragOver(event,'${window.jsAttr(p.id)}')"
              ondragleave="createDragLeave('${window.jsAttr(p.id)}')"
              ondrop="createDrop(event,'${window.jsAttr(p.id)}')"></textarea>
            <div class="create-previews" id="create-previews-${esc(p.id)}"></div>
            <div style="display:flex;gap:6px;align-items:center">
              <select class="priority-select" id="backlog-pri-${esc(p.id)}">
                <option value="normal">Normal</option>
                <option value="high">High</option>
                <option value="low">Low</option>
              </select>
              <button class="btn-add" onclick="addBacklogItem('${window.jsAttr(p.id)}')">+ Add</button>
            </div>
          </div>
          <div class="backlog-list">${backlogItemsHTML}</div>
        </div>`}
      </div>
      <div class="modal-tab-content ${activeTab==='social'?'active':''}" data-tab="social">
        ${!tabOn('social') ? '' : `
        <div class="card-section">
          <div class="section-title">
            <span>Social ${socialBadge}</span>
            <!-- This tab is ONE PROJECT'S SLICE of the Desk's Queue, and nothing
                 else: no campaigns, no feed, no ledger, and no way to ask for a
                 draft. Ron went looking for "Read the projects" here and it was
                 never going to be here, so the tab now says where the rest is
                 instead of leaving the reader to infer it. -->
            <button class="btn-open-desk" onclick="openDesk()"
              title="Campaigns, the signal feed, the calendar and the ledger live on the Desk">
              Open the Desk →
            </button>
          </div>
          <div class="social-filter-bar">
            <button class="social-filter-btn${socialFilter==='pending'?' active':''}" onclick="setSocialFilter('${window.jsAttr(p.id)}','pending')">Pending</button>
            <button class="social-filter-btn${socialFilter==='decided'?' active':''}" onclick="setSocialFilter('${window.jsAttr(p.id)}','decided')">Decided</button>
            <button class="social-filter-btn${socialFilter==='all'?' active':''}" onclick="setSocialFilter('${window.jsAttr(p.id)}','all')">All</button>
          </div>
          <div class="backlog-list">${socialItemsHTML}</div>
        </div>`}
      </div>
      <div class="modal-tab-content ${activeTab==='agent'?'active':''}" data-tab="agent">
        ${agentPanelHTML(p)}
      </div>
      <div class="modal-tab-content ${activeTab==='agent-log'?'active':''}" data-tab="agent-log">
        ${!tabOn('agent-log') ? '' : agentLogPanelHTML(p)}
      </div>
      <div class="modal-tab-content ${activeTab==='documents'?'active':''}" data-tab="documents">
        ${!tabOn('documents') ? '' : `
        <div class="card-section">
          <div class="section-title">
            <span>Documents</span>
            <div class="modal-tab-search">
              <input type="text" id="tab-search-documents-${esc(p.id)}" placeholder="Filter..."
                value="${esc(modalSearchQuery[p.id] || '')}"
                oninput="modalSearchQuery['${window.jsAttr(p.id)}']=this.value;applyTabFilter('${window.jsAttr(p.id)}')"
              >${modalSearchQuery[p.id] ? `<span class="search-clear" onclick="clearTabSearch('${window.jsAttr(p.id)}')">&#x2715;</span>` : ''}
            </div>
          </div>
          ${typeof window.docSearchBoxHTML === 'function' ? window.docSearchBoxHTML(p.id) : ''}
          ${typeof window.documentsViewSwitchHTML === 'function' ? window.documentsViewSwitchHTML(p.id) : ''}
          <div id="documents-toolbar-${esc(p.id)}" style="display:none"></div>
          <div id="documents-list-${esc(p.id)}"><div style="color:var(--text-faint);font-style:italic">Loading...</div></div>
        </div>`}
      </div>
      <div class="modal-tab-content ${activeTab==='activity'?'active':''}" data-tab="activity">
        ${!tabOn('activity') ? '' : `
        <div class="card-section">
          <div class="section-title">
            <span>Activity Log</span>
            <div class="modal-tab-search">
              <input type="text" id="tab-search-activity-${esc(p.id)}" placeholder="Filter..."
                value="${esc(modalSearchQuery[p.id] || '')}"
                oninput="modalSearchQuery['${window.jsAttr(p.id)}']=this.value;applyTabFilter('${window.jsAttr(p.id)}')"
              >${modalSearchQuery[p.id] ? `<span class="search-clear" onclick="clearTabSearch('${window.jsAttr(p.id)}')">&#x2715;</span>` : ''}
            </div>
          </div>
          <div class="log-entries">${logHTML || '<div style="color:var(--text-faint);font-style:italic">No activity yet</div>'}</div>
        </div>`}
      </div>
      <div class="modal-tab-content ${activeTab==='workflows'?'active':''}" data-tab="workflows">
        ${!tabOn('workflows') ? '' : `
        <div class="card-section wfb-fill-col">
          <div class="section-title" style="flex-shrink:0">Workflows</div>
          <div id="workflows-body-${esc(p.id)}" class="wfb-fill-col"><div style="color:var(--text-faint);font-style:italic">Loading...</div></div>
        </div>`}
      </div>
    </div>`;
}

// ── List View Rendering ─────────────────────────────────────────────────────
function renderListView() {
  const listEl = document.getElementById('list-view');
  if (!listEl) return;
  const filtered = filterProjects();
  if (!filtered.length) { listEl.innerHTML = '<div class="loading">No projects match filter</div>'; return; }

  const header = `<div class="list-header">
    <span></span><span>Project</span><span>Status</span><span>Current Task</span><span>Next Up</span><span>Agent</span><span style="text-align:right">Updated</span>
  </div>`;

  const rows = filtered.map(p => listRowHTML(p)).join('');
  listEl.innerHTML = header + rows;

  listEl.querySelectorAll('.list-row').forEach(row => {
    row.addEventListener('click', () => openProjectModal(row.dataset.id));
  });
}

function listRowHTML(p) {
  const live = computeLiveStatus(p.id);
  const fs = friendlyStatus(p);
  const friendlyColors = { working: 'var(--green)', asking: 'var(--amber)', stuck: 'var(--red)', done: 'var(--green)', idle: 'var(--text-faint)' };
  const friendlyBgs    = { working: 'var(--green-dim)', asking: 'var(--amber-dim)', stuck: 'var(--red-dim)', done: 'var(--green-dim)', idle: 'var(--surface3)' };
  const friendlyTexts  = { working: 'var(--green-text)', asking: 'var(--amber-text)', stuck: 'var(--red-text)', done: 'var(--green-text)', idle: 'var(--text-faint)' };
  // "Running" here means actually mid-turn (live.currentTaskClass==='running'),
  // NOT merely "a process is alive": an idle-between-turns session must not
  // read as Running, or this column contradicts the consolidated status.
  const isRunning = live.currentTaskClass === 'running';
  const errSess = agentHistory.find(h => h.projectId === p.id && h.status === 'error');
  let agentLabel = '\u2014', agentClass = '';
  if (isRunning) { agentLabel = 'Running'; agentClass = 'running'; }
  else if (errSess) { agentLabel = 'Error'; agentClass = 'error'; }

  return `<div class="list-row" data-id="${esc(p.id)}">
    <div class="lr-indicator" style="background:${friendlyColors[fs]}"></div>
    <div class="lr-name">${esc(p.name || p.id)}</div>
    <div class="lr-status" style="background:${friendlyBgs[fs]};color:${friendlyTexts[fs]}">${esc(vl(FRIENDLY_TO_VOICE[fs]))}</div>
    <div class="lr-task ${live.currentTaskClass}">${esc(live.currentTask)}</div>
    <div class="lr-next">${esc(live.nextAction)}</div>
    <div class="lr-agent ${agentClass}">${agentLabel}</div>
    <div class="lr-updated">${esc(p.last_updated_relative || '')}</div>
  </div>`;
}


// ── Backlog tab search / sort (MC-955) ──────────────────────────────────────

// Finds the open modal window element for a project, or null. Deliberately
// not shared with agent-console.js's own findModalIdForProject — that
// function is module-private there and cross-module bare calls in this
// codebase go through explicit window.* re-exposure (see the interop block
// below), which isn't worth it for a 4-line lookup used in only three places.
function _backlogModalEl(projectId) {
  for (const [modalId, entry] of openModals) {
    if (entry.projectId === projectId && !modalId.startsWith('__')) return entry.element;
  }
  return null;
}

// Live-typing / sort-change refresh for the Backlog tab. Swaps only
// `.backlog-list` and the match count — never the whole modal, so a search
// keystroke doesn't blur the compose textarea, close the three-dot menu, or
// repaint everything else for nothing. Because the search input itself is
// never touched here, its focus/caret survive for free; the SSE/poll-driven
// full rebuild (refreshModalById) still restores focus on it afterwards via
// that function's own generic input-preservation pass, keyed by the input's
// stable id.
function refreshBacklogList(projectId) {
  const el = _backlogModalEl(projectId);
  if (!el) return;
  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;
  const bvs = backlogViewState(p);
  const listEl = el.querySelector('.backlog-list');
  if (listEl) listEl.innerHTML = backlogItemsListHTML(p, bvs.visibleItems, bvs.backlog, bvs.backlogLoaded);
  const countEl = el.querySelector('.backlog-match-count');
  if (countEl) countEl.textContent = bvs.searchActive ? `${bvs.visibleItems.length} matching` : '';
  const searchDiv = el.querySelector('.backlog-search');
  if (searchDiv) {
    let clearBtn = searchDiv.querySelector('.search-clear');
    if (bvs.query && !clearBtn) {
      clearBtn = document.createElement('span');
      clearBtn.className = 'search-clear';
      clearBtn.innerHTML = '&#x2715;';
      clearBtn.onclick = () => clearBacklogSearch(projectId);
      searchDiv.appendChild(clearBtn);
    } else if (!bvs.query && clearBtn) {
      clearBtn.remove();
    }
  }
}

function setBacklogSort(projectId, mode) {
  try { localStorage.setItem(`mc_backlog_sort_${projectId}`, mode); } catch (_) {}
  refreshBacklogList(projectId);
}

function clearBacklogSearch(projectId) {
  backlogSearchQuery[projectId] = '';
  refreshBacklogList(projectId);
  const el = _backlogModalEl(projectId);
  const input = el && el.querySelector('.backlog-search input');
  if (input) { input.value = ''; input.focus(); }
}

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.avatarHTML = avatarHTML;
window.avatarIsFigure = avatarIsFigure;
// Exposed for the same reason as its two siblings: a surface that needs to ask
// "is this a face at all?" before falling back must use THIS predicate, not a
// second copy of the non-ASCII rule that can drift from what avatarHTML draws.
window.avatarIsRenderable = avatarIsRenderable;
window.avatarFigureName = avatarFigureName;
window.backlogSummary = backlogSummary;
window.refreshBacklogList = refreshBacklogList;
window.setBacklogSort = setBacklogSort;
window.clearBacklogSearch = clearBacklogSearch;
window.socialProjectBadgeHTML = socialProjectBadgeHTML;
window.computeLiveStatus = computeLiveStatus;
window.friendlyStatus = friendlyStatus;
window.friendlySummary = friendlySummary;
window.tileHTML = tileHTML;
window.modalContentHTML = modalContentHTML;
window.renderListView = renderListView;
