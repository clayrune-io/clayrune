import { deferChatRefresh } from './chat-selection.js';
import { clearTierFallback, restoreTierFallback } from './tier-fallback-card.js';
import { engineDispatchOverride, showLimitOffer } from './engine-offer-card.js';
import { clearRolloverHistory, hasLoadedRolloverHistory, resetRolloverLoads, restoreRolloverButton } from './rollover-history.js';
import { rememberSplitId, splitLineIds, trimSplitLines, withSplitIds } from './split-send.js';

let sseRetryCount = {};       // session_id → number of consecutive reconnect attempts
// ── Resume-conversation inline preview ───────────────────────────────────────
// Shows the selected prior conversation's chat in the dead space below the
// composer on the +New / dispatch screen. Reuses the transcript endpoint and
// the shared _transcriptCache (same data the pop-out viewer uses).
const _convPreviewLoading = new Set();   // provider-qualified ids with an in-flight fetch
const _convPreviewScrolled = new Set();  // `${projectId}|${provider}|${id}` already auto-scrolled to latest

function _convPreviewCacheKey(projectId, resumeId) {
  const provider = pendingResumeProvider[projectId] || 'claude';
  // Keep Claude's established cache key so the inline and pop-out transcript
  // viewers still share data. Qualify every other provider to prevent a
  // provider-native thread id from colliding with a Claude conversation id.
  return provider === 'claude' ? resumeId : `${provider}:${resumeId}`;
}

function _convPreviewBodyHTML(data) {
  if (!data) return '<div class="conv-preview-empty">No preview available.</div>';
  if (data.__error) return `<div class="conv-preview-empty">Couldn't load preview: ${esc(data.__error)}</div>`;
  const all = (data.messages || []).filter(m => m.role === 'user' || m.role === 'assistant');
  if (!all.length) {
    // Non-JSONL providers return raw log_lines instead of structured messages.
    if (data.log_lines && data.log_lines.length) {
      return `<pre class="cp-raw">${esc(data.log_lines.join('\n'))}</pre>`;
    }
    return '<div class="conv-preview-empty">Empty conversation.</div>';
  }
  const CAP = 40;
  const truncated = all.length > CAP;
  const msgs = truncated ? all.slice(-CAP) : all;
  const head = truncated
    ? `<div class="cp-trunc">Showing the last ${CAP} of ${all.length} messages — Open ↗ for the full transcript</div>`
    : '';
  return head + msgs.map(m => {
    const who = m.role === 'user' ? 'You' : 'Agent';
    return `<div class="cp-msg ${m.role === 'user' ? 'user' : 'assistant'}">
      <div class="cp-msg-label">${who}</div>
      <div class="cp-msg-text">${esc(m.text || '')}</div>
    </div>`;
  }).join('');
}

// Resolve a human label for a conversation from whatever cache has it.
function _convPreviewLabel(projectId, csid) {
  const provider = pendingResumeProvider[projectId] || 'claude';
  const convo = (conversationsCache[projectId] || []).find(c =>
    provider === 'claude' ? c.claude_session_id === csid : c.provider_session_id === csid);
  if (convo) {
    const l = (convo.label || convo.last_user || convo.first_user || '').trim();
    if (l) return l;
  }
  const entry = (agentLogCache[projectId] || []).find(e =>
    provider === 'claude' ? e.claude_session_id === csid : e.provider_session_id === csid);
  return entry ? (entry.task || '').trim() : '';
}

function convPreviewHTML(projectId) {
  const csid = pendingResumeId[projectId] || null;
  if (!csid) return '';  // Fresh session selected → no preview, dead space returns
  const cacheKey = _convPreviewCacheKey(projectId, csid);
  const label = _convPreviewLabel(projectId, csid);
  const cached = _transcriptCache[cacheKey];
  const bodyHTML = cached ? _convPreviewBodyHTML(cached) : '<div class="conv-preview-empty">Loading preview…</div>';
  // After paint: fetch if needed, then repaint + scroll to latest.
  setTimeout(() => loadConvPreview(projectId, csid), 0);
  // data-painted is set ONLY when the body already holds this csid's content,
  // so loadConvPreview / refreshModalById can tell a real paint from a "Loading…"
  // placeholder and avoid a redundant repaint that would reset the scroll.
  return `<div class="conv-preview">
    <div class="conv-preview-head">
      <span class="conv-preview-title">Preview</span>
      <span class="conv-preview-sub" title="${esc(label)}">${esc(label.substring(0, 100)) || '(empty conversation)'}</span>
      <button class="conv-preview-open" onclick="previewOpenFull('${window.jsAttr(projectId)}','${esc(csid)}')" title="Open full transcript">Open &#8599;</button>
    </div>
    <div class="conv-preview-body" id="conv-preview-body-${esc(projectId)}"
      data-csid="${esc(csid)}"${cached ? ` data-painted="${esc(csid)}"` : ''}>${bodyHTML}</div>
  </div>`;
}

async function loadConvPreview(projectId, csid) {
  if ((pendingResumeId[projectId] || null) !== csid) return;  // selection moved on
  const provider = pendingResumeProvider[projectId] || 'claude';
  const cacheKey = _convPreviewCacheKey(projectId, csid);
  if (!_transcriptCache[cacheKey]) {
    if (_convPreviewLoading.has(cacheKey)) return;  // a fetch is already in flight
    _convPreviewLoading.add(cacheKey);
    try {
      const mcSessionId = pendingResumeMcSessionId[projectId] || '';
      const url = provider === 'claude'
        ? `/api/project/${encodeURIComponent(projectId)}/transcript/${encodeURIComponent(csid)}`
        : `/api/project/${encodeURIComponent(projectId)}/session/${encodeURIComponent(mcSessionId)}/reconstruct`;
      const res = await fetch(API_BASE + url);
      if (res.ok) {
        _transcriptCache[cacheKey] = await res.json();
      } else {
        const err = await res.json().catch(() => ({}));
        _transcriptCache[cacheKey] = { __error: err.error || res.statusText || 'not found' };
      }
    } catch (e) {
      _transcriptCache[cacheKey] = { __error: 'load failed' };
    } finally {
      _convPreviewLoading.delete(cacheKey);
    }
  }
  if ((pendingResumeId[projectId] || null) !== csid) return;  // re-check after await
  const body = document.getElementById(`conv-preview-body-${projectId}`);
  if (!body) return;
  // Repaint only when the body isn't already showing this csid's content
  // (placeholder → loaded, or csid changed). Skipping the no-op repaint keeps
  // the user's scroll position intact across the frequent refreshModal ticks.
  if (body.dataset.painted !== csid) {
    body.innerHTML = _convPreviewBodyHTML(_transcriptCache[cacheKey]);
    body.dataset.painted = csid;
  }
  // Auto-scroll to the latest exchange once per selection — that's the
  // "where we left off" context you want when resuming.
  const sk = `${projectId}|${provider}|${csid}`;
  if (!_convPreviewScrolled.has(sk)) {
    body.scrollTop = body.scrollHeight;
    _convPreviewScrolled.add(sk);
  }
}

// "Open ↗" — hand off to the full pop-out transcript viewer.
function previewOpenFull(projectId, csid) {
  const provider = pendingResumeProvider[projectId] || 'claude';
  if (provider === 'claude') {
    openTranscriptViewer(projectId, csid, _convPreviewLabel(projectId, csid));
  } else {
    openConversation(projectId, '', pendingResumeMcSessionId[projectId] || '', false);
  }
}


function sessionPickerHTML(projectId) {
  // Prefer transcript-derived conversations (survives reboots, includes interrupted sessions).
  // Fall back to the completion log if the endpoint hasn't returned yet.
  const convos = conversationsCache[projectId] || [];
  const logEntries = agentLogCache[projectId] || [];

  // Running sessions already visible as tabs — exclude from picker
  const runningSessions = getProjectSessions(projectId);
  const runningResumeIds = new Set(
    runningSessions.filter(h => h.resumedFrom).map(h => h.resumedFrom)
  );

  // Build a provider-neutral list. Conversation rows win (richer metadata).
  const byId = new Map();
  for (const c of convos) {
    const provider = c.provider || 'claude';
    const resumeId = provider === 'claude' ? c.claude_session_id : c.provider_session_id;
    if (!resumeId || c.resumable === false || runningResumeIds.has(resumeId)) continue;
    byId.set(`${provider}:${resumeId}`, {
      csid: resumeId, provider, mcSessionId: c.mc_session_id || '',
      label: (c.label || c.last_user || c.first_user || '').trim() || '(empty conversation)',
      status: c.status || '',
      ts: c.ts_relative || '',
      turns: c.turns || 0,
      source: 'transcript',
    });
  }
  for (const e of logEntries) {
    const provider = e.provider || 'claude';
    const resumeId = provider === 'claude' ? e.claude_session_id : e.provider_session_id;
    const key = `${provider}:${resumeId}`;
    if (!resumeId || e.hivemind_ws_id || runningResumeIds.has(resumeId) || byId.has(key)) continue;
    if (!_getProviderCaps(provider).supports_session_resume) continue;
    byId.set(key, {
      csid: resumeId, provider, mcSessionId: e.session_id || '',
      label: (e.task || '').trim() || 'Session',
      status: e.status || '',
      ts: e.ts_relative || e.ts || '',
      turns: e.num_turns || 0,
      source: 'log',
    });
  }

  const available = Array.from(byId.values());
  if (available.length === 0) return '';

  // Pinned conversations (server-side, keyed on the durable claude_session_id
  // via p.pinned_conversations). That list is delivered to EVERY browser by
  // /api/projects and persisted to the project JSON, so honouring it here is
  // what makes a pin survive a different browser AND a server restart — the
  // live-session `pinned` flag only covers chats currently in agent_sessions,
  // which excludes closed conversations (the only kind shown in this picker on
  // a cold load). Flag each item and sort pinned to the FRONT *before* the
  // slice below so a pinned older chat is never truncated off the top-12.
  const _proj = (typeof allProjects !== 'undefined' ? allProjects.find(x => x.id === projectId) : null) || {};
  const _pinnedSet = new Set(_proj.pinned_conversations || []);
  for (const it of available) it.pinned = it.provider === 'claude' && _pinnedSet.has(it.csid);
  // Stable sort (WebView2/V8): equal keys keep insertion (recency) order, so
  // only the pinned items move up and everything else stays as-was.
  available.sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0));

  const selected = pendingResumeId[projectId] || null;

  const opts = available.slice(0, 12).map(item => {
    const csid = item.csid;
    const isSelected = selected === csid
      && (pendingResumeProvider[projectId] || 'claude') === item.provider;
    const label = item.label.substring(0, 80);
    const statusDot = item.status
      ? `<span class="agent-status-dot ${esc(item.status)}" title="${esc(item.status)}"></span>`
      : '';
    const pinBadge = item.pinned ? '<span class="sp-pin" title="Pinned chat">&#x1F4CC;</span> ' : '';
    const meta = [item.ts, item.turns ? `${item.turns} turn${item.turns !== 1 ? 's' : ''}` : '']
      .filter(Boolean).join(' · ');
    return `<div class="session-picker-opt ${isSelected ? 'selected' : ''} ${item.pinned ? 'pinned-conv' : ''}"
      onclick="selectResumeSession('${window.jsAttr(projectId)}','${esc(csid)}','${esc(item.provider)}','${esc(item.mcSessionId)}')"
      title="${esc(item.label)}">
      <div class="sp-radio"></div>
      <div class="sp-label">
        <div class="sp-task">${pinBadge}${statusDot}${esc(label)}</div>
        <div class="sp-meta">${esc(meta)}</div>
      </div>
    </div>`;
  }).join('');

  const freshSelected = !selected;
  return `<div class="session-picker">
    <div class="session-picker-label">Resume a prior conversation (label = user's last message)</div>
    <div class="session-picker-options">
      <div class="session-picker-opt ${freshSelected ? 'selected' : ''}"
        onclick="selectResumeSession('${window.jsAttr(projectId)}','')">
        <div class="sp-radio"></div>
        <div class="sp-label"><div class="sp-task">Fresh session (no prior context)</div></div>
      </div>
      ${opts}
    </div>
  </div>`;
}

function closeAgentTab(projectId, sessionId) {
  // Close EventSource immediately
  if (agentEventSources[sessionId]) {
    agentEventSources[sessionId].close();
    delete agentEventSources[sessionId];
  }
  if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }

  // Zero-gap picker update: snapshot csid + last user line BEFORE we nuke local
  // state, upsert into conversationsCache so the picker reflects the close
  // immediately. Then reload from server to reconcile (authoritative status / ts).
  const cached = agentStatusCache[sessionId] || {};
  const histEntry = agentHistory.find(h => h.sessionId === sessionId);
  const csid = cached.claudeSessionId || '';
  const providerSessionId = cached.providerSessionId
    || ((cached.provider || '') !== 'claude' && histEntry && histEntry.resumedFrom) || '';
  const lastUser = _lastUserFromBuffer(sessionId) || (histEntry && histEntry.task) || '';
  upsertConversationCache(projectId, csid, lastUser, 'stopped', {
    mcSessionId: sessionId,
    providerSessionId,
    provider: cached.provider || (histEntry && histEntry.provider) || 'claude',
    live: false,
  });

  // Kill process + remove session from backend
  const endSession = () => window.askServer(`/api/project/${projectId}/agent/session`,
    { method: 'DELETE', body: { session_id: sessionId } }).then(ended => {
    if (!ended.ok && ended.status !== 404) {
      window.sayNotThrough('close:' + sessionId, `The chat was closed here, but not stopped: ${ended.error}. The agent may still be running.`, endSession);
      return;
    }
    // Reconcile the optimistic cache entry with the authoritative list (real
    // ts, real turn count, real status from the transcript).
    loadConversations(projectId);
  });
  endSession();

  // Remove from frontend state
  clearTierFallback(sessionId);
  clearRolloverHistory(sessionId);
  delete agentStatusCache[sessionId];
  delete agentOutputBuffers[sessionId];
  delete agentServerLines[sessionId];
  agentHistory = agentHistory.filter(h => h.sessionId !== sessionId);
  acOpenSessions.delete(sessionId);

  // Split-view: if the closed conversation was one of the two panes, keep the
  // OTHER as the single active view instead of dropping to the list. A
  // cross-project split pane can't be promoted into activeAgentTab[projectId]
  // here — its rail/status still belong to a different project — so that
  // combination falls through to the plain drop-selection branch instead.
  const _wasActive = activeAgentTab[projectId] === sessionId;
  const _wasSplit = splitAgentTab[projectId] === sessionId;
  const _splitCrossProject = !!splitAgentTabProject[projectId];
  if (_wasSplit) {
    delete splitAgentTab[projectId];   // closed the 2nd pane → back to single (primary stays)
    delete splitAgentTabProject[projectId];
  } else if (_wasActive && splitAgentTab[projectId] && !_splitCrossProject) {
    activeAgentTab[projectId] = splitAgentTab[projectId];  // closed primary → promote the split pane
    delete splitAgentTab[projectId];
  } else {
    // Drill-down semantics: don't auto-jump into another conversation. Drop
    // the selection and let agentPanelHTML decide — back to the list if >1
    // remain, direct chat if exactly 1, dispatch screen if none.
    delete activeAgentTab[projectId];
    delete splitAgentTab[projectId];
    delete splitAgentTabProject[projectId];
  }
  delete agentConvNew[projectId];
  refreshModal();
  renderAgentConsole();
}

async function dispatchAgent(projectId) {
  const input = document.getElementById(`agent-task-${projectId}`);
  const mobile = window.innerWidth <= 960;
  const inputId = input.id;
  const task = input.value.trim();

  // Check if we're resuming a prior session
  const resumeId = pendingResumeId[projectId] || null;
  const resumeProvider = resumeId ? (pendingResumeProvider[projectId] || 'claude') : '';
  const resumeMcSessionId = resumeId ? (pendingResumeMcSessionId[projectId] || '') : '';
  // With files, the words stay on disk until those are through: a reload in between
  // must not lose them. Taken here, while it is still known which chat this resumes
  // and whether it is an Incognito one.
  const letGo = (agentPendingImages[projectId]?.length && window.mcDrafts?.hold(input.id, task)) || (() => {});
  // Keep the key present while dispatch is pending. A desktop log refresh
  // can otherwise arm a previous chat before a failed dispatch restores the draft.
  pendingResumeId[projectId] = null;
  delete pendingResumeProvider[projectId];
  delete pendingResumeMcSessionId[projectId];
  function restoreResumeSelection() {
    pendingResumeId[projectId] = resumeId;
    if (resumeId) {
      pendingResumeProvider[projectId] = resumeProvider;
      pendingResumeMcSessionId[projectId] = resumeMcSessionId;
    }
  }
  // Dispatching consumes the armed-resume sub-level; clear its flag so a later
  // back doesn't misfire the resume-deselect handler (the conv level still
  // returns the thread to the list).
  if (resumeId && typeof _mcResumeHistoryActive !== 'undefined') _mcResumeHistoryActive = false;

  // Require a prompt for fresh sessions; resume can go without one
  if (!task && !resumeId) { input.focus(); return; }
  const typed = window.mcTyped?.take(input);
  input.value = '';
  if (input.id) delete textareaValues[input.id];
  if (input.id) window.syncComposerAction(input.id);

  // Compute all display state synchronously before any async work so the UI
  // can switch to the chat view immediately (the dispatch POST + auto-router
  // classifier run server-side and add ~0.5s before a response arrives).
  const displayTask = task || 'Continue where we left off.';
  const pName = (allProjects.find(x => x.id === projectId) || {}).name || projectId;
  const _projForProv = allProjects.find(x => x.id === projectId);
  const _chosenProvider = resumeProvider || _composerProvider(_projForProv);

  // First-run auth gate: don't fire a doomed dispatch for whichever provider
  // this conversation resolved to. Unknown stays non-blocking; only a local,
  // confirmed missing credential is gated.
  if (typeof window.providerAuthKnownBad === 'function' &&
      window.providerAuthKnownBad(_chosenProvider || 'claude')) {
    restoreResumeSelection();
    letGo();
    window.mcSendRefusal.restoreComposer(input, task);  // restore the prompt we cleared above (FE14: also re-seeds textareaValues)
    if (typeof window.refreshAuthStatus === 'function') window.refreshAuthStatus();
    const banner = document.getElementById('auth-banner');
    if (banner) banner.classList.remove('hidden');
    const _authProv = (_agentProviders || []).find(x => x.name === _chosenProvider);
    const _authLabel = (_authProv && _authProv.display_name) || _chosenProvider || 'Claude';
    if (typeof showToast === 'function')
      showToast(`Log in to ${_authLabel} first — use the authentication banner at the top.`, 8000);
    else alert(`Log in to ${_authLabel} to get started — agents can't run until you're signed in.`);
    return;
  }

  const incognitoFlag = !!getIncognitoFor(projectId);
  // Per-chat persona — only on a FRESH chat (resume keeps the original
  // spawn's persona; claude -r can't change the system prompt). The value
  // is "scope:name"; resolve it to its meta for the optimistic pill so the
  // badge shows instantly, before the first /agent/status round-trip.
  const _chosenCharacter = resumeId ? '' : getPendingCharacter(projectId);
  const _chosenCharMeta = _chosenCharacter ? resolveCharacterMeta(projectId, _chosenCharacter) : null;
  // What the user actually PICKED this turn in the composer — '' if they left
  // it on default. Distinct from _chosenProvider (always resolved, never
  // empty); dispatch sends this so an untouched picker doesn't override a
  // character's pinned provider (mirrors _chosenModel below for model).
  const _pickedProvider = (typeof window.getPendingDispatchProvider === 'function')
    ? window.getPendingDispatchProvider(projectId) : '';
  // Optimistic-pill provider: prefer what was picked, then the character's own
  // pin, then the resolved default — so the badge doesn't flash the wrong
  // runtime before the first /agent/status round-trip.
  const _pillProvider = resumeProvider || _pickedProvider
    || (_chosenCharMeta && _chosenCharMeta.engine && _chosenCharMeta.engine.provider)
    || _chosenProvider;
  // Match the server's seeded log_lines format so the SSE/reconcile delivery
  // of the same line dedupes against this optimistic insert. The server
  // writes `> {user_label}: {task}` to log_lines on fresh dispatch (see
  // server.py:6105 / 6272); if the prefix here doesn't match, BOTH the
  // optimistic line and the server line end up in the buffer → the user
  // sees their first message echoed twice on a brand-new conversation
  // (followups don't have this — sendFollowup has no optimistic buffer
  // write; the dedup goes through the .agent-echo DOM-class path instead).
  const userLabel = (window._globalConfig && (window._globalConfig.user_name || window._globalConfig.user_display_name)) || 'User';
  const prefix = resumeId ? `> [resuming prior session] ${displayTask}` : `> ${userLabel}: ${displayTask}`;

  // Use a temp session ID to show the chat view immediately. It gets promoted
  // to the real server-assigned ID once the POST returns.
  const tempSessionId = `_pending_${Date.now()}`;
  const pendingInputId = `agent-followup-${tempSessionId}`;
  agentOutputBuffers[tempSessionId] = [prefix];
  // Treat the optimistic line as if it had already arrived from the server,
  // so connectAgentStream's `?since=` cursor skips it and reconcile's
  // `serverLines.length > have` check doesn't re-deliver it. Without this,
  // matching the format alone isn't enough — every replay would still push
  // a second copy.
  agentServerLines[tempSessionId] = 1;
  agentStatusCache[tempSessionId] = { status: 'running', task: displayTask, projectId, startedAt: new Date().toISOString(), claudeSessionId: _pillProvider === 'claude' ? (resumeId || '') : '', providerSessionId: _pillProvider === 'claude' ? '' : (resumeId || ''), incognito: incognitoFlag, provider: _pillProvider, character: _chosenCharMeta };
  agentHistory.unshift({ projectId, sessionId: tempSessionId, projectName: pName, task: displayTask, status: 'running', startedAt: new Date().toISOString(), resumedFrom: resumeId || null, incognito: incognitoFlag, provider: _pillProvider, character: _chosenCharMeta });
  activeAgentTab[projectId] = tempSessionId;
  delete agentConvNew[projectId];  // dispatched → drill into the new convo
  clearPendingCharacter(projectId);  // next new chat defaults to None (opt-in per chat)
  clearIncognito(projectId);         // incognito is one-shot per session — reset the composer default
  refreshModal(projectId, pendingInputId);
  renderAgentConsole();

  // All attached files go with the message, or nothing is sent.
  const files = window.mcUploads.take(projectId);
  const { paths, failed } = await window.mcUploads.upload(files);
  letGo();
  if (failed) {
    restoreDispatchDraft();
    window.mcUploads.notify(failed);
    return;
  }
  const fullTask = buildTaskWithImages(displayTask, paths);

  const body = { task: fullTask, source: 'ui', typed };  // dispatched from the app UI (vs agent/API)
  if (resumeId) body.resume_conversation_id = resumeId;
  if (incognitoFlag) body.incognito = true;
  // Per-conversation provider — only send it when the user actually picked one
  // this turn. An unconditional send always wins server-side over a character's
  // pinned provider (agent_routes.py: provider_override or character_provider
  // or project or global), so an untouched picker must stay empty here — mirrors
  // _chosenModel below, which already has this shape.
  if (resumeProvider) body.provider = resumeProvider;
  else if (_pickedProvider) body.provider = _pickedProvider;
  // Per-chat model from the composer's Model picker (fresh chats only; ''
  // means project/global default or the auto-router). Sticky per project.
  const _chosenModel = (!resumeId && typeof getPendingDispatchModel === 'function')
    ? getPendingDispatchModel(projectId) : '';
  if (_chosenModel) body.model = _chosenModel;
  if (_chosenCharacter) body.character = _chosenCharacter;
  _maybeTagMobileClient(body);

  function restoreDispatchDraft() {
    delete agentOutputBuffers[tempSessionId];
    delete agentServerLines[tempSessionId];
    delete agentStatusCache[tempSessionId];
    const errIdx = agentHistory.findIndex(h => h.sessionId === tempSessionId);
    if (errIdx >= 0) agentHistory.splice(errIdx, 1);
    let keepComposer = false;
    if (activeAgentTab[projectId] === tempSessionId) {
      delete activeAgentTab[projectId];
      agentConvNew[projectId] = true;
      // clearIncognito already ran: without this the words come back in an
      // ordinary box, are kept on disk, and a retry goes out on the record.
      if (incognitoFlag) incognitoToggle[projectId] = true;
      restoreResumeSelection();
      if (mobile) {
        const pending = document.getElementById(pendingInputId);
        const nextDraft = pending?.value || textareaValues[pendingInputId];
        const draft = [task, nextDraft].filter(Boolean).join('\n\n');
        keepComposer = !!pending && document.activeElement === pending;
        if (keepComposer) pending.value = draft;
        textareaValues[inputId] = draft;
      } else {
        window.mcSendRefusal.restoreComposer(input, task);
      }
    } else {
      // Another chat was opened meanwhile: keep it, and leave the words in the
      // new-chat box, before any that stand there.
      const box = document.getElementById(inputId);
      const text = [task, box ? box.value : textareaValues[inputId]].filter(Boolean).join('\n\n');
      if (incognitoFlag) incognitoToggle[projectId] = true;
      if (box) window.mcSendRefusal.restoreComposer(box, text); else if (text) textareaValues[inputId] = text;
      if (!pendingResumeId[projectId]) restoreResumeSelection();
    }
    if (_chosenCharacter && !getPendingCharacter(projectId)) window.restorePendingCharacter(projectId, _chosenCharacter);
    window.mcUploads.putBack(projectId, files);
    refreshModal(projectId, keepComposer ? inputId : undefined);
    if (mobile) delete textareaValues[pendingInputId];
  }

  async function submit(attemptBody) {
    try {
      const res = await fetch(API_BASE + `/api/project/${projectId}/agent/dispatch`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(attemptBody)
      });
      const data = await res.json();
      if (!data.ok) {
        if (showLimitOffer(document.getElementById(`agent-output-${tempSessionId}`), data, {
          retryTier: overrides => submit({ ...body, ...overrides }),
          retryEngine: offer => submit({ ...body, ...engineDispatchOverride(offer, body) }),
          wait: restoreDispatchDraft,
        })) {
          hideTypingIndicator(tempSessionId);
          return;
        }
        restoreDispatchDraft();
        alert(data.error || 'Dispatch failed');
        return;
      }
      window.mcUploads.release(files);
      const sessionId = data.session_id;
      const nextInputId = `agent-followup-${sessionId}`;
      const keepComposer = () => mobile && document.activeElement?.id === pendingInputId;
      const promoteDraft = () => {
        if (!mobile) return;
        const draft = textareaValues[pendingInputId];
        if (draft) textareaValues[nextInputId] = draft;
        delete textareaValues[pendingInputId];
      };
      if (data.reopened_lead) {
        // A resumed lead may not be in this browser's tab list yet. Load its
        // status before switching so the modal recognizes the existing tab.
        if (!agentHistory.some(h => h.sessionId === sessionId)) await window.fetchAgentStatus(projectId);
        delete agentOutputBuffers[tempSessionId];
        delete agentServerLines[tempSessionId];
        delete agentStatusCache[tempSessionId];
        const index = agentHistory.findIndex(h => h.sessionId === tempSessionId);
        if (index >= 0) agentHistory.splice(index, 1);
        promoteDraft();
        if (activeAgentTab[projectId] === tempSessionId) {
          window.switchAgentTab(projectId, sessionId, keepComposer());
        }
        renderAgentConsole();
        return;
      }

      // Promote temp → real session ID
      const savedBuf = agentOutputBuffers[tempSessionId] || [prefix];
      if (data.tier_fallback_line) {
        const shownTask = `${data.tier_fallback_line} ${displayTask}`;
        savedBuf[0] = resumeId ? `> [resuming prior session] ${shownTask}` : `> ${userLabel}: ${shownTask}`;
      }
      delete agentOutputBuffers[tempSessionId];
      delete agentServerLines[tempSessionId];
      delete agentStatusCache[tempSessionId];
      const histEntry = agentHistory.find(h => h.sessionId === tempSessionId);
      if (histEntry) histEntry.sessionId = sessionId;
      if (activeAgentTab[projectId] === tempSessionId) activeAgentTab[projectId] = sessionId;

      agentOutputBuffers[sessionId] = savedBuf;
      agentServerLines[sessionId] = 1;
      // Carries `character` like the temp-session write above (:346) — dropped
      // here previously, so a just-dispatched chat's persona (or its Channel
      // roster identity — ws_005) vanished from the cache the instant the temp
      // ID was promoted, until the next /agent/status poll refilled it.
      agentStatusCache[sessionId] = { status: 'running', task: displayTask, projectId, startedAt: new Date().toISOString(), claudeSessionId: _pillProvider === 'claude' ? (resumeId || '') : '', providerSessionId: _pillProvider === 'claude' ? '' : (resumeId || ''), incognito: incognitoFlag, provider: _pillProvider, character: _chosenCharMeta };

      // Zero-gap rail row for EVERY provider. The MC session id is available
      // immediately; provider transcript/thread ids arrive on the status poll.
      // Keying this only on claude_session_id made fresh Codex chats disappear
      // from the rail as soon as the user navigated away.
      upsertConversationCache(
        projectId, _pillProvider === 'claude' ? (resumeId || '') : '',
        task || displayTask, 'running', {
          mcSessionId: sessionId,
          providerSessionId: _pillProvider === 'claude' ? '' : (resumeId || ''),
          provider: _pillProvider,
          live: true,
          character: _chosenCharMeta,
        });

      promoteDraft();
      refreshModal(projectId, keepComposer() ? nextInputId : undefined);
      renderAgentConsole();
      connectAgentStream(projectId, sessionId);
      // Resume → the server preloaded log_lines from the prior .jsonl transcript
      // so the chat shows the full history, not just the new prompt. Pull that
      // server-side buffer in now so the user sees the prior conversation
      // immediately instead of waiting for the next status poll.
      if (resumeId) {
        try { await fetchAgentStatus(projectId); } catch (_) {}
        refreshModal();
      }
    } catch(e) {
      restoreDispatchDraft();
      alert('Failed to dispatch: ' + e.message);
    }
  }
  await submit(body);
}



// Per-session lock so concurrent reconcile triggers don't double-apply.
let _reconcileBusy = {};

// Compare server's authoritative log_lines against our SSE-received count and
// silently apply any missed lines. Mobile-network drops, page-suspension SSE
// kills, and stale `since=` cursors can all leave a hole where one or more
// `output` events never reached onmessage — most visibly, a follow-up prompt
// that never appears in the chat even though the server received and replied
// to it. This helper gives us a deterministic catch-up path that runs at the
// moments a hole is most likely to have just opened.
async function _reconcileAgentBuffer(projectId, sessionId) {
  if (!projectId || !sessionId) return;
  if (_reconcileBusy[sessionId]) return _reconcileBusy[sessionId];
  const pending = _readAgentBuffer(projectId, sessionId);
  _reconcileBusy[sessionId] = pending;
  return pending;
}

async function _readAgentBuffer(projectId, sessionId) {
  try {
    const r = await fetchFailFast(API_BASE + `/api/project/${projectId}/agent/status`);
    if (!r.ok) return;
    const data = await r.json();
    const sess = (data.sessions || []).find(s => s.session_id === sessionId);
    if (!sess) return;
    // Status reconciliation. SSE can silently buffer on mobile WebView / CF
    // Tunnel — turn_start / status events never reach the client and the
    // pill stays frozen on the prior (often "Completed") state. Sync from
    // the authoritative /agent/status here so the UI catches up regardless.
    const serverStatus = sess.status;
    const cached = agentStatusCache[sessionId];
    if (serverStatus && cached && cached.status !== serverStatus) {
      cached.status = serverStatus;
      if (sess.usage) cached.usage = sess.usage;
      if (sess.cost_usd !== undefined) cached.cost_usd = sess.cost_usd;
      if (sess.num_turns !== undefined) cached.num_turns = sess.num_turns;
      updateHistoryStatus(sessionId, serverStatus);
      updateAgentStatusUI(sessionId, serverStatus);
      window.updateRailRowStatus?.(sessionId);  // MC-940: rail row too, in place
    }
    // Nested subagent reconciliation (MC-937 Phase 4). This function already
    // has `sess` — the raw server session object carrying `active_subagents`
    // — in hand for the status/question checks above, but used to drop the
    // field on the floor: a subagent that started while this session's SSE
    // was zombied/unhealthy (the only condition under which the freshness
    // reconciler calls this at all) was never discovered by this path either.
    // Same field-name mirror fetchAgentStatus does (active_subagents →
    // activeSubagents), then the same in-place patches.
    if (cached) {
      cached.activeSubagents = sess.active_subagents || [];
      window._renderSubagentCards?.(sessionId);
      window.updateRailRowStatus?.(sessionId);
    }
    // Question-form reconciliation. A `type: question` SSE event can be
    // silently dropped the same way — agent ends up waiting with no form
    // visible while the chat shows "Completed". Server now mirrors
    // pending_questions on /agent/status; replay them through
    // renderAgentQuestion which dedupes by question_id, so re-delivery is
    // safe even if the SSE eventually arrives.
    if (sess.waiting_for_question && cached) {
      cached.waitingForQuestion = true;
      const _hQ = agentHistory.find(h => h.sessionId === sessionId);
      if (_hQ) _hQ.waitingForQuestion = true;
      // Cache the question payloads so a panel rebuild (tab switch / reopen) can
      // re-render the form immediately instead of waiting for the next poll.
      cached.pendingQuestions = (sess.pending_questions || []).map(pq => ({
        questions: pq.questions || [], question_id: pq.question_id || ''
      }));
      for (const pq of (sess.pending_questions || [])) {
        try { renderAgentQuestion(sessionId, projectId, pq.questions || [], pq.question_id || ''); }
        catch (_) {}
      }
    }
    const serverLines = withSplitIds(sess.log_lines || [], sess.split_message_ids);
    const serverSplitIds = splitLineIds(serverLines);
    const serverTs = sess.log_line_ts || [];
    const have = agentServerLines[sessionId] || 0;
    // MC backlog 7aeb4922: a revive-from-log rebuild replaces log_lines under
    // this same session_id with history + revive markers + the new turn,
    // which is often LONGER than `have` — so it never trips the shrink check
    // below, and the slice-from-`have` "missing tail" logic then assumes
    // serverLines[0..have-1] still matches what's on screen when the rebuild
    // actually changed content at some of those positions. Treat an epoch
    // change the same as a shrink: never trust the tail slice, always adopt
    // (or merge-guard) the full array.
    const _epoch = sess.log_epoch || 0;
    const _epochChanged = (sessionId in agentLogEpoch) && agentLogEpoch[sessionId] !== _epoch;
    agentLogEpoch[sessionId] = _epoch;
    if (serverLines.length < have || _epochChanged) {
      // Server buffer shrank under our cursor (log_lines rebuilt by a
      // revive after restart/purge, capped server-side, or a forked copy).
      // Re-anchor the cursor so the slice recovery below can fire again, but
      // keep the rendered history when it is longer (_mergeShorterHistory).
      if (!_mergeShorterHistory(sessionId, serverLines, 'reconcile', serverTs)) {
        resetRolloverLoads(sessionId);
        agentOutputBuffers[sessionId] = withSplitIds(serverLines.slice(), serverSplitIds);
        agentOutputTimestamps[sessionId] = serverTs.slice();
        _repaintAgentOutput(sessionId);
      }
      _advanceAgentServerCursor(sessionId, serverLines.length);
      return sess;
    }
    if (serverLines.length === have) return sess;  // buffer in sync — nothing more to recover
    const missing = serverLines.slice(have);
    const missingTs = serverTs.slice(have);
    for (let _mi = 0; _mi < missing.length; _mi++) {
      // By index, never missing.indexOf(text): that finds the FIRST copy of a
      // repeated line, so later copies were skipped as already-delivered and
      // read the wrong timestamp (MC-1179 FE1).
      const text = missing[_mi];
      // Race guard: SSE may have delivered the same line between fetch start
      // and now. Re-check our cursor against the index this iteration targets.
      if ((agentServerLines[sessionId] || 0) >= have + _mi + 1) continue;
      if (!agentOutputBuffers[sessionId]) agentOutputBuffers[sessionId] = [];
      if (!agentOutputTimestamps[sessionId]) agentOutputTimestamps[sessionId] = [];
      const buffer = agentOutputBuffers[sessionId];
      const splitId = serverSplitIds[have + _mi];
      rememberSplitId(buffer, buffer.length, splitId);
      agentOutputBuffers[sessionId].push(text);
      agentOutputTimestamps[sessionId].push(missingTs[_mi] || null);
      agentServerLines[sessionId] = (agentServerLines[sessionId] || 0) + 1;
      // Mirror the SSE onmessage echo-dedup so a recovered `> Ron:` line
      // wipes the local echo that sendFollowup left in the DOM.
      if (text && text.trimStart().startsWith('> ')) {
        const el = document.getElementById(`agent-output-${sessionId}`);
        if (el) {
          const echo = el.querySelector('.agent-echo');
          if (echo) echo.remove();
        }
      }
      // null/undefined ts → `false` (no date known — never guess "now" for
      // a reconciled historical line).
      appendAgentLine(sessionId, text, missingTs[_mi] || false, missingTs[_mi] || false, splitId);
    }
    return sess;
  } catch (e) {
    console.warn('[agent-reconcile] Status recovery failed:', e);
  } finally {
    _reconcileBusy[sessionId] = false;
  }
}

// History guard (2026-09-14): the chat view never replaces already-rendered
// history with a shorter copy. A forked conversation, a revive that rebuilt
// log_lines from the transcript, or a server-side cap can all hand back fewer
// lines than are on screen, and adopting that made a reply vanish until the
// next message. Keep what is shown, append whatever the incoming copy has past
// the last line both share, and log the mismatch. Returns true when it kept the
// rendered history (caller must NOT adopt `incoming`), false to adopt normally.
// `incomingTs`: optional parallel per-line timestamp array (MC-954), same
// index as `incoming` — the appended tail's dates ride along with it so a
// day divider can still land correctly after a shrink-guard recovery.
const _historyShrinkWarned = {};
window._historyShrinkLog = window._historyShrinkLog || [];
function _mergeShorterHistory(sessionId, incoming, source, incomingTs) {
  const shown = agentOutputBuffers[sessionId] || [];
  if (!Array.isArray(incoming) || incoming.length >= shown.length) return false;
  const shownIds = splitLineIds(shown);
  const incomingIds = splitLineIds(incoming);
  let anchor = -1;
  for (let k = shown.length - 1; k >= 0; k--) {
    const t = (shown[k] || '').trim();
    if (!t) continue;
    for (let j = incoming.length - 1; j >= 0; j--) {
      const same = shownIds[k] || incomingIds[j] ? shownIds[k] === incomingIds[j] : (incoming[j] || '').trim() === t;
      if (same) { anchor = j; break; }
    }
    break;
  }
  // No anchor normally means `incoming` is an OLDER, shorter copy of what is
  // shown (fork / cap) and there is nothing new in it. But a copy that shares
  // NOT ONE line with the screen cannot be a copy of it: it is a different
  // segment, new content. A cold-resumed Codex/Qwen/Gemini chat is exactly
  // that: the server's log_lines hold only the new turn (the prior turns live
  // in the provider's own transcript, not in log_lines), while the screen
  // holds the read-only reconstruct plus its "send a message to resume"
  // banner. The reset replay of that turn's first lines (`> Ron: ...`) was
  // dropped here, so the user's own message never rendered. Take it all.
  let disjoint = false;
  if (anchor < 0) {
    const onScreen = new Set();
    for (const s of shown) { const t = (s || '').trim(); if (t) onScreen.add(t); }
    const fresh = incoming.filter(l => (l || '').trim());
    disjoint = fresh.length > 0 && !fresh.some(l => onScreen.has(l.trim()));
  }
  const start = anchor >= 0 ? anchor + 1 : (disjoint ? 0 : incoming.length);
  const tail = incoming.slice(start);
  const tailTs = Array.isArray(incomingTs)
    ? incomingTs.slice(start) : [];
  const key = `${source}:${shown.length}:${incoming.length}`;
  if (_historyShrinkWarned[sessionId] !== key) {
    _historyShrinkWarned[sessionId] = key;
    window._historyShrinkLog.push({ sessionId, source, shown: shown.length,
      incoming: incoming.length, appended: tail.length, at: Date.now() });
    if (window._historyShrinkLog.length > 50) window._historyShrinkLog.shift();
    console.warn(`[history-guard] ${source}: server sent ${incoming.length} lines for ${String(sessionId).slice(0, 8)} but ${shown.length} are on screen; keeping the rendered history` + (tail.length ? `, appending ${tail.length} new` : ''));
  }
  if (!agentOutputTimestamps[sessionId]) agentOutputTimestamps[sessionId] = [];
  tail.forEach((line, i) => {
    const splitId = incomingIds[start + i];
    rememberSplitId(shown, shown.length, splitId);
    shown.push(line);
    agentOutputTimestamps[sessionId].push(tailTs[i] || null);
    // Same echo-dedup as the SSE and reconcile append paths: the real
    // `> Ron:` line replaces sendFollowup's DOM-only echo, never sits beside it.
    if (line && line.trimStart().startsWith('> ')) {
      const echo = document.getElementById(`agent-output-${sessionId}`)?.querySelector('.agent-echo');
      if (echo) echo.remove();
    }
    // null/undefined ts → `false` ("no date known", never guess "now" for a
    // reconciled historical line — see _maybeInsertDateDivider's contract).
    appendAgentLine(sessionId, line, tailTs[i] || false, tailTs[i] || false, splitId);
  });
  agentOutputBuffers[sessionId] = shown;
  return true;
}

// SSE `reset` replay hold. The replay that follows a reset is collected here
// instead of wiping the screen first, then settled once it stops arriving.
const _historyReplay = {};
function _scheduleReplaySettle(sessionId) {
  const rp = _historyReplay[sessionId];
  if (!rp) return;
  clearTimeout(rp.timer);
  rp.timer = setTimeout(() => _settleHistoryReplay(sessionId), 400);
}
function _settleHistoryReplay(sessionId) {
  const rp = _historyReplay[sessionId];
  if (!rp) return;
  delete _historyReplay[sessionId];
  if (_mergeShorterHistory(sessionId, rp.lines, 'stream-reset', rp.ts)) return;
  resetRolloverLoads(sessionId);
  agentOutputBuffers[sessionId] = rp.lines;
  agentOutputTimestamps[sessionId] = rp.ts;
  _repaintAgentOutput(sessionId);
}

// Claude's safeguard declined an answer and the CLI took its first part back
// (mc/model_refusal.py). The server blanked those lines; do the same here. By
// text, last copy first: a prepended prompt or a loaded earlier part shifts our
// positions against the server's.
function blankTakenBackLines(sessionId, texts) {
  const buf = agentOutputBuffers[sessionId] || [];
  let hit = false;
  for (const text of (texts || [])) {
    const i = text ? buf.lastIndexOf(text) : -1;
    if (i >= 0) { buf[i] = ''; hit = true; }
  }
  if (hit) _repaintAgentOutput(sessionId);
}

// Repaint a session's agent-output element from its full buffer. Fixes a render
// gap: when lines are recovered into the buffer wholesale (a /agent/status sync)
// while refreshModal has PRESERVED the existing agent-output node for scroll/perf,
// the node is never rebuilt from the grown buffer and the recovered lines stay
// invisible ("agent text didn't appear even though there was progress"). A
// clear-and-reappend brings the DOM back in sync with the buffer. Call only on
// buffer growth for a non-streaming session — never on the hot incremental path.
//
// The reader keeps their place: unless the thread is at the bottom (which stays
// at the bottom), the line being read is put back where it was. `grewAbove`
// holds it even at the bottom, for "Load earlier conversation". It must happen
// here, in the same task, with scrollInitialized set again: a cleared flag means
// "just opened", and sizeAgentChat answers that with its own delayed pin.
function _repaintAgentOutput(sessionId, grewAbove = false) {
  const el = document.getElementById(`agent-output-${sessionId}`);
  if (!el) return false;
  const buf = agentOutputBuffers[sessionId] || [];
  if (deferChatRefresh(el, `output:${sessionId}`, () => _repaintAgentOutput(sessionId, grewAbove))) return true;
  const putBack = (grewAbove || !window._isAgentOutputPinned?.(el, sessionId))
    ? window.holdReaderPlace?.(el, grewAbove) : null;
  el.innerHTML = '';
  delete el.dataset.scrollInitialized;   // also spares the replay a layout read per line
  // Full replay from scratch — re-arm speaker attribution (MC-937 Phase 2a) so
  // the header lands on the first narration bubble again, same as a cold open.
  // See the _msgAttrPending state-machine comment in conversation.js.
  if (window._msgAttrResetPending) window._msgAttrResetPending(sessionId);
  // Date dividers for the replayed history (MC-954): real per-line server
  // timestamps ride in agentOutputTimestamps[sessionId], same index as buf —
  // populated from the SSE `ts` field and from every reconstruct/status
  // response's `log_line_ts`. `null`/missing → `false` (no date known, never
  // guess "now" for a historical line). Falls back to the session's own
  // start time for line 0 only when no per-line ts array exists at all (an
  // older server, or a path that hasn't been backfilled) — better than
  // stamping nothing on a conversation that's otherwise entirely undated.
  const _ts = agentOutputTimestamps[sessionId];
  const ids = splitLineIds(buf);
  const _replayAnchor = (agentStatusCache[sessionId] || {}).startedAt || false;
  buf.forEach((line, i) => {
    const hint = Array.isArray(_ts) ? (_ts[i] || false) : (i === 0 ? _replayAnchor : false);
    // The session anchor dates the divider only, never an undated prompt.
    appendAgentLine(sessionId, line, hint, (_ts || [])[i] || false, ids[i]);
  });
  window.mountSplitOutput?.(sessionId, el);
  if (putBack) el.dataset.scrollInitialized = '1';
  // An unanswered mc:question form is a DOM element, not a buffered log line, so
  // the clear above destroys it and the append loop cannot bring it back — the
  // agent then sits parked with no form on screen until some later event forces a
  // rebuild. That is the "question card is missing after switching conversations"
  // report: switchAgentTab renders the card from server truth and then repaints
  // over it a moment later. Restored HERE rather than at the five call sites, so a
  // sixth caller can't reintroduce it. Unlike the typing indicator — conditional on
  // run state, so it stays with each caller — this is unconditional and self-
  // gating: _rerenderPendingQuestions no-ops unless the session is actually waiting
  // on a question, and renderAgentQuestion dedupes against the DOM and skips qids
  // already answered this turn.
  const qpid = (agentStatusCache[sessionId] || {}).projectId
    || (agentHistory.find(h => h.sessionId === sessionId) || {}).projectId;
  if (qpid && window._rerenderPendingQuestions) {
    try { window._rerenderPendingQuestions(qpid, sessionId); } catch (_) {}
  }
  // Nested subagent cards (MC-937 Phase 4) aren't buffered log lines either —
  // same gap as the question form above, same fix: restore from the cached
  // agentStatusCache[sessionId].activeSubagents right after the replay.
  if (window._renderSubagentCards) {
    try { window._renderSubagentCards(sessionId); } catch (_) {}
  }
  // "Load earlier conversation" (MC-978) is not a buffered line either; same fix.
  window._restoreRolloverButton?.(sessionId);
  restoreTierFallback(sessionId, el);
  if (putBack) { putBack(); window._dropAgentPinScroll?.(sessionId); }
  // In-chat search (chat-search.js) highlights by wrapping rendered text nodes
  // in <mark>; the clear-and-rebuild above just wiped every one of those without
  // going through a template re-render (chatSearchBarHTML never ran), so its own
  // self-healing setTimeout hook wouldn't fire. Softly reapply if a search is open.
  window._csOnRepaint?.(sessionId);
  return true;
}

// Atomically claim an authoritative SSE output position before rendering it.
// Reconciliation and EventSource deliver the same server log through different
// paths, so a delayed indexed event at/before our cursor is a duplicate.  A
// forward gap is withheld until reconciliation recovers the ordered slice.
// Unindexed events retain compatibility with older servers during upgrades.
function _advanceAgentServerCursor(sessionId, lineCount) {
  if (!Number.isInteger(lineCount) || lineCount < 0) return;
  agentServerLines[sessionId] = Math.max(agentServerLines[sessionId] || 0, lineCount);
}

function _claimAgentOutputEvent(sessionId, msg) {
  const current = agentServerLines[sessionId] || 0;
  const lineIndex = Number.isInteger(msg?.line_index) && msg.line_index > 0
    ? msg.line_index : null;
  if (lineIndex === null) {
    agentServerLines[sessionId] = current + 1;
    return { accepted: true, gap: false };
  }
  if (lineIndex <= current) return { accepted: false, gap: false };
  if (lineIndex !== current + 1) return { accepted: false, gap: true };
  agentServerLines[sessionId] = lineIndex;
  return { accepted: true, gap: false };
}

function connectAgentStream(projectId, sessionId) {
  if (window.deferAgentStream?.(projectId)) return;
  // A popped-out chat window (index.html `window.__mcPopout`) holds ONE live
  // stream — its own conversation. The 15s running-session poll and other
  // paths call this for every running session in agentHistory; letting them
  // through would give each popped window N streams and starve the origin's
  // 6-connection cap (docs: memory arch_sse_slot_management).
  if (window.__mcPopout && sessionId !== window.__mcPopout.sid) return;
  // At most four live connections for all windows (live-connections.js); a refused
  // chat is kept current by the status polls.
  if (window.admitAgentStream?.(sessionId, projectId) === false) return;
  if (agentEventSources[sessionId]) {
    agentEventSources[sessionId].close();
  }
  if (agentSSEWatchdogs[sessionId]) {
    clearInterval(agentSSEWatchdogs[sessionId]);
    delete agentSSEWatchdogs[sessionId];
  }

  // Tell server how many lines we already have, so it doesn't replay them.
  // Use agentServerLines (actual server-received count) not agentOutputBuffers.length
  // which includes local echo lines the server doesn't know about.
  const since = agentServerLines[sessionId] || 0;
  const es = new EventSource(API_BASE + `/api/project/${projectId}/agent/stream?session=${sessionId}&since=${since}`);
  agentEventSources[sessionId] = es;

  // Heartbeat watchdog: if no SSE event (data or heartbeat) arrives within 30s,
  // the connection has silently died. Force reconnect.
  let lastEventTime = Date.now();
  agentLastEventAt[sessionId] = lastEventTime;  // mirror for the freshness reconciler
  agentSSEWatchdogs[sessionId] = setInterval(() => {
    if (Date.now() - lastEventTime > 30000) {
      console.warn(`SSE watchdog: no event for 30s on session ${sessionId.slice(0,8)}, reconnecting`);
      clearInterval(agentSSEWatchdogs[sessionId]);
      delete agentSSEWatchdogs[sessionId];
      es.close();
      delete agentEventSources[sessionId];
      const cached = agentStatusCache[sessionId];
      if (cached && (cached.status === 'running' || cached.status === 'idle')) {
        connectAgentStream(projectId, sessionId);
        // A silent SSE death often means we missed lines while the connection
        // was zombie. Reconcile after the new stream has had a moment to flow.
        setTimeout(() => _reconcileAgentBuffer(projectId, sessionId), 1500);
      }
    }
  }, 10000);

  es.onmessage = (event) => {
    lastEventTime = Date.now();
    agentLastEventAt[sessionId] = lastEventTime;  // mirror for the freshness reconciler
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === 'output') {
        sseRetryCount[sessionId] = 0;  // successful data — reset retry counter
        if (followupTimeouts[sessionId]) { clearTimeout(followupTimeouts[sessionId].timerId); delete followupTimeouts[sessionId]; }
        const outputClaim = _claimAgentOutputEvent(sessionId, msg);
        if (!outputClaim.accepted) {
          if (outputClaim.gap) setTimeout(() => _reconcileAgentBuffer(projectId, sessionId), 0);
          return;
        }
        if (_historyReplay[sessionId]) {
          // Replay after a `reset`: hold it, decide once it settles (see reset).
          const { lines } = _historyReplay[sessionId];
          rememberSplitId(lines, lines.length, msg.split_message_id);
          _historyReplay[sessionId].lines.push(msg.text);
          _historyReplay[sessionId].ts.push(msg.ts || null);
          _scheduleReplaySettle(sessionId);
          return;
        }
        if (!agentOutputBuffers[sessionId]) agentOutputBuffers[sessionId] = [];
        if (!agentOutputTimestamps[sessionId]) agentOutputTimestamps[sessionId] = [];
        const buffer = agentOutputBuffers[sessionId];
        rememberSplitId(buffer, buffer.length, msg.split_message_id);
        agentOutputBuffers[sessionId].push(msg.text);
        agentOutputTimestamps[sessionId].push(msg.ts || null);
        // Keep previous parts the reader explicitly opened.
        if (agentOutputBuffers[sessionId].length > 2000 && !hasLoadedRolloverHistory(sessionId)) {
          [agentOutputBuffers[sessionId], agentOutputTimestamps[sessionId]] =
            trimSplitLines(buffer, agentOutputTimestamps[sessionId], 1500);
          restoreRolloverButton(sessionId);
        }
        // Detect terminal launch marker from agent
        const termMatch = msg.text && msg.text.match(/^\[terminal:([^:]+):(.+)\]$/);
        if (termMatch) {
          const [, termSessionId, termCommand] = termMatch;
          if (!terminalDismissed.has(termSessionId) && !openModals.has(`__terminal_${termSessionId}`)) {
            // Verify session still exists on server before opening pop-out
            fetch(API_BASE + `/api/project/${projectId}/terminal/status`)
              .then(r => r.json())
              .then(data => {
                // is_pty comes from the server's record of the session: opening a
                // real-PTY session as a pipe terminal leaves xterm read-only.
                const sess = (data.sessions || []).find(s => s.session_id === termSessionId);
                if (sess) openTerminalPopout(projectId, termSessionId, termCommand, !!sess.is_pty);
                else terminalDismissed.add(termSessionId);
              }).catch(() => terminalDismissed.add(termSessionId));
          }
          return; // don't render this line in agent chat
        }
        // Show toast for auto-fresh session notification
        if (msg.text && msg.text.startsWith('[Session transcript too large')) {
          const pName = (allProjects.find(p => p.id === projectId) || {}).name || projectId;
          showToast(`Session restarted fresh for "${pName}" — previous transcript was too large`);
        }
        // Remove local echo if server sends the real user prompt
        if (msg.text && msg.text.trimStart().startsWith('> ')) {
          const el = document.getElementById(`agent-output-${sessionId}`);
          if (el) {
            const echo = el.querySelector('.agent-echo');
            if (echo) echo.remove();
          }
        }
        // Real server ts (SSE `ts` field, MC-954) drives the day divider —
        // never Date.now(): a reconnect can deliver a line seconds-to-minutes
        // after the server actually produced it, close enough to matter right
        // at a midnight boundary.
        appendAgentLine(sessionId, msg.text, msg.ts || undefined, msg.ts || undefined, msg.split_message_id);
        // §4 fix: appendAgentLine removed the typing indicator above. While the
        // turn is still running (e.g. after an interrupt ack like "[Got your
        // message]", or between streamed lines), re-add it so it trails the
        // latest line and "thinking" stays visible — not only at turn_start.
        // Guarded like the cold-render so it never shows during a plan/question wait.
        // _isGenerating (not a raw status check): the status cache can be stale
        // or absent mid-turn, and skipping the re-add here used to lose the
        // indicator for the rest of the turn — the server only re-emits
        // `activity` on change, so nothing brought it back.
        if (_isGenerating(sessionId)) showTypingIndicator(sessionId);
        updateConsoleOutput(sessionId);
        // Update live activity ticker for tool lines
        if (msg.text && msg.text.startsWith('[tool:')) {
          for (const id of [`agent-activity-${sessionId}`, `ac-activity-${sessionId}`]) {
            const el = document.getElementById(id);
            if (el) el.textContent = msg.text;
          }
        } else if (msg.text && !msg.text.startsWith('[') && !msg.text.startsWith('\n---')) {
          // Text output — clear activity (agent is now responding)
          for (const id of [`agent-activity-${sessionId}`, `ac-activity-${sessionId}`]) {
            const el = document.getElementById(id);
            if (el) el.textContent = '';
          }
        }
        // Agent wrote a TodoWrite → server synced into backlog → refresh that project's backlog live
        if (msg.text && msg.text.startsWith('[backlog: synced')) {
          refreshProjectBacklog(projectId);
        }
      } else if (msg.type === 'activity') {
        // Live activity state (thinking / writing / tool). Only emitted when the
        // server has `activity_states_enabled` on; otherwise never fires and the
        // indicator stays the plain dots.
        setAgentActivity(sessionId, msg.state || '');
      } else if (msg.type === 'test_run') {
        // MC-1148 phase 9: optional {run_id, seq} hint. It only pulls the shared
        // poller forward (static/js/test-run-data.js); it never carries run data.
        window.TestRunData?.hint(projectId, msg);
      } else if (msg.type === 'question' && msg.questions) {
        if (agentStatusCache[sessionId]) agentStatusCache[sessionId].waitingForQuestion = true;
        const _hQ = agentHistory.find(h => h.sessionId === sessionId);
        if (_hQ) _hQ.waitingForQuestion = true;
        // A `question` event only ever fires when an agent actually emitted a
        // structured AskUserQuestion. Providers that lack the tool (Gemini etc.)
        // have the instruction stripped from their prompt and never reach here,
        // so the event itself proves the question is renderable. Gating on the
        // *project's* configured provider was wrong — a Claude session running
        // in a Gemini-configured project would wrongly fall back to plain text.
        // The form's answer round-trips as a normal follow-up message, which is
        // provider-agnostic. Render it directly; renderAgentQuestion dedupes by
        // question_id so SSE reconnects don't stack duplicate cards.
        renderAgentQuestion(sessionId, projectId, msg.questions, msg.question_id || '');
        _cachePendingQuestion(sessionId, msg.questions, msg.question_id || '');
        refreshModal();
      } else if (msg.type === 'reset') {
        // Server log_lines was rebuilt SHORTER than our cursor (session
        // revived after a restart/purge, or the server-side line cap
        // slammed) — the server reset its cursor to 0 and is about to
        // replay. Drop the local buffer + DOM so the replay repaints from
        // scratch instead of starving under a cursor that never advances.
        //
        // History guard (2026-09-14): never wipe what is on screen first. Hold
        // the replay; once it settles, adopt it only if it is at least as long
        // as what is shown, otherwise keep the rendered history.
        agentServerLines[sessionId] = 0;
        if ((agentOutputBuffers[sessionId] || []).length) {
          _historyReplay[sessionId] = { lines: [], ts: [], timer: null };
          _scheduleReplaySettle(sessionId);
        } else {
          resetRolloverLoads(sessionId);
          agentOutputBuffers[sessionId] = [];
          agentOutputTimestamps[sessionId] = [];
          _repaintAgentOutput(sessionId);
        }
      } else if (msg.type === 'taken_back') {
        blankTakenBackLines(sessionId, msg.texts);
        if (_isGenerating(sessionId)) showTypingIndicator(sessionId);
      } else if (msg.type === 'turn_start') {
        // Phase 2 (2026-04-27): server tells us a new turn started so we can
        // flip the status UI without optimistic cache writes in sendFollowup.
        // turn_start is what we're waiting for in _sendInFlight — clear it
        // here so subsequent terminal events can flow normally.
        delete _sendInFlight[sessionId];
        delete _preSendStatus[sessionId];
        _turnStartAcked[sessionId] = true;
        if (agentStatusCache[sessionId]) {
          agentStatusCache[sessionId].status = 'running';
          agentStatusCache[sessionId].waitingForPlanApproval = false;
          agentStatusCache[sessionId].waitingForQuestion = false;
          agentStatusCache[sessionId].pendingQuestions = [];
        }
        delete _answeredQuestionIds[sessionId];  // new turn → answered-set is moot
        window.mcAnswerDrafts?.dropChat(sessionId);
        updateHistoryStatus(sessionId, 'running');
        updateAgentStatusUI(sessionId, 'running');
        window.updateRailRowStatus?.(sessionId);  // MC-940: rail row too, in place
        // A subagent typically gets dispatched early in a turn, but the SSE
        // stream carries no active_subagents field at all (server-side that
        // lives only on /agent/status) — the only way to discover one is a
        // poll, and _subagentPollStart's own self-sustain logic only re-arms
        // itself from INSIDE fetchAgentStatus's tail, so nothing ever took the
        // first tick for a session the user is passively watching over a
        // healthy stream. Bootstrap it here, right as the turn we'd expect a
        // subagent from begins. Guarded on the panel actually being visible
        // (agent-output node present) so a background/unopened session's
        // turn_start doesn't start a poll nobody can see the result of —
        // fetchAgentStatus's own visibility+running gate then self-stops it
        // within one tick if there's nothing to show.
        if (document.getElementById(`agent-output-${sessionId}`)) {
          window._subagentPollStart?.(projectId);
        }
        // §4: turn_start is the reliable hot-path show point (it skips
        // refreshModal, so the declarative cold-render won't fire here).
        hideTypingIndicator(sessionId);  // clear any stale node first
        showTypingIndicator(sessionId);
        // NOTE: deliberately NO refreshModal() here. It does
        // content.innerHTML = modalContentHTML(p), which detaches/recreates
        // the chat textarea on EVERY turn — measured root cause of the mobile
        // IME death (dead autocorrect/predictive, multi-press backspace),
        // text-size reset, and ~205ms/keystroke paint. updateAgentStatusUI +
        // updateHistoryStatus already update the status dot/label/tab in
        // place. The only thing lost is the input placeholder text flipping
        // ("Interrupt…" vs "Send follow-up…") — cosmetic, worth it.
        renderAgentConsole();
      } else if (msg.type === 'turn_complete') {
        // MC-985: turn_complete always implies status 'idle'. Only treat it as
        // a stale echo of the PRIOR state (ignore, keep SSE open, wait for the
        // real turn_start) when that prior state actually WAS 'idle' — i.e.
        // this event reports nothing this send doesn't already know. A revive
        // of a STOPPED (or running-interrupted) session can complete fast
        // enough that this reconnect never observes the 'running' window —
        // turn_start never fires — but the event is still genuine, and must
        // not be swallowed or the chat hangs on "Thinking" forever (MC-985).
        if (_sendInFlight[sessionId] && !_turnStartAcked[sessionId] && _preSendStatus[sessionId] === 'idle') {
          return;
        }
        // Blocked-on-user guard: if this session is waiting on an
        // AskUserQuestion / plan approval, the turn is NOT complete — the agent
        // is parked waiting for input. Ignore turn_complete so we keep the SSE
        // open (the `question` event is delivered/re-delivered on it) and don't
        // clear the asking-state. The server now suppresses turn_complete in
        // this state too; this guards event-ordering and old-server races that
        // would otherwise drop the question form (chat shows "Completed" with
        // no form until a resync). See server SSE loop `waiting_on_user`.
        {
          const _qc = agentStatusCache[sessionId];
          if (_qc && (_qc.waitingForQuestion || _qc.waitingForPlanApproval)) return;
        }
        // A real completion reached this point despite _sendInFlight still
        // being set (turn_start raced past us — MC-985) — clear the gate so
        // it doesn't linger and suppress a later, unrelated event.
        delete _sendInFlight[sessionId];
        delete _preSendStatus[sessionId];
        // §4: after the blocked-on-user guard so a turn_complete masking a
        // pending question doesn't wrongly hide (that path hides via
        // renderAgentQuestion). Genuine completion → dots gone.
        // Clear the activity state too: _isGenerating treats a non-empty state
        // as proof of running, so a leftover value could resurrect the
        // indicator on a trailing output line after the turn ended.
        setAgentActivity(sessionId, '');
        hideTypingIndicator(sessionId);
        if (followupTimeouts[sessionId]) { clearTimeout(followupTimeouts[sessionId].timerId); delete followupTimeouts[sessionId]; }
        // Mode B: turn finished, process still alive. We close the SSE here to free
        // a browser per-origin connection slot (Chromium caps at 6 over HTTP/1.1).
        // sendFollowup() reconnects on the next message; agent process is unaffected.
        if (agentStatusCache[sessionId]) {
          agentStatusCache[sessionId].status = 'idle';
          agentStatusCache[sessionId].waitingForPlanApproval = false;
          agentStatusCache[sessionId].waitingForQuestion = false;
          if (msg.usage) agentStatusCache[sessionId].usage = msg.usage;
          if (msg.cost_usd !== undefined) agentStatusCache[sessionId].cost_usd = msg.cost_usd;
          if (msg.num_turns !== undefined) agentStatusCache[sessionId].num_turns = msg.num_turns;
          // context_tokens/context_window always ride on this payload now
          // (docs/CONTEXT_ECONOMY_SPEC.md §5) — typeof-checked so a null
          // (genuinely unknown) doesn't get coerced into the cache as 0.
          if (typeof msg.context_tokens === 'number') agentStatusCache[sessionId].contextTokens = msg.context_tokens;
          if (typeof msg.context_window === 'number') agentStatusCache[sessionId].contextWindow = msg.context_window;
        }
        updateHistoryStatus(sessionId, 'idle');
        updateAgentStatusUI(sessionId, 'idle');
        window.updateRailRowStatus?.(sessionId);  // MC-940: clears a stale Working…
        es.close();
        delete agentEventSources[sessionId];
        delete sseRetryCount[sessionId];
        if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }
        // No refreshModal() — same reason as turn_start. Session is idle but
        // alive; the input must stay put so the IME survives. Status dot
        // already updated in place above.
        renderAgentConsole();
      } else if (msg.type === 'status') {
        // MC-985: a `status` event during an in-flight send is stale — an
        // echo of whatever this session already was BEFORE we sent — only
        // when it reports that SAME status and no turn_start has arrived
        // yet. The old rule ("'stopped' is always authoritative even
        // mid-send") was itself the bug: the eager SSE that sendFollowup
        // opens before its POST resolves can connect while the server still
        // reports the OLD 'stopped' state (revival hasn't run yet) — that
        // stale 'stopped' was let through unconditionally, closing the
        // eager stream and repainting the STOPPED pill while _sendInFlight
        // stayed set with nothing left to clear it. Comparing against the
        // pre-send status catches that case (msg.status === _preSendStatus)
        // while still passing through a genuinely NEW terminal state — e.g.
        // a fast revive-from-stopped that completes before this reconnect
        // ever observes 'running', so turn_start never fires but the status
        // (idle/completed/error/a fresh stop) differs from what we started
        // with and must not be swallowed.
        if (_sendInFlight[sessionId] && !_turnStartAcked[sessionId] && msg.status === _preSendStatus[sessionId]) {
          return;
        }
        if (_sendInFlight[sessionId]) {
          // Real event reached us despite the gate still being up (turn_start
          // raced past us) — clear it so it doesn't linger.
          delete _sendInFlight[sessionId];
          delete _preSendStatus[sessionId];
        }
        // A non-terminal 'idle' must not tear down a session that's blocked on
        // a question / plan approval (would close SSE + clear asking-state and
        // drop the form). Ignore it; the waiting state is resolved by
        // turn_start (answer sent) or a real terminal status.
        if (msg.status === 'idle') {
          const _qc = agentStatusCache[sessionId];
          if (_qc && (_qc.waitingForQuestion || _qc.waitingForPlanApproval)) return;
        }
        if (followupTimeouts[sessionId]) { clearTimeout(followupTimeouts[sessionId].timerId); delete followupTimeouts[sessionId]; }
        hideTypingIndicator(sessionId);  // §4 backstop: remote-stop / natural completion
        // Terminal status — close SSE
        if (agentStatusCache[sessionId]) {
          agentStatusCache[sessionId].status = msg.status;
          agentStatusCache[sessionId].waitingForPlanApproval = false;
          agentStatusCache[sessionId].waitingForQuestion = false;
          if (msg.usage) agentStatusCache[sessionId].usage = msg.usage;
          if (msg.cost_usd !== undefined) agentStatusCache[sessionId].cost_usd = msg.cost_usd;
          if (msg.num_turns !== undefined) agentStatusCache[sessionId].num_turns = msg.num_turns;
          if (typeof msg.context_tokens === 'number') agentStatusCache[sessionId].contextTokens = msg.context_tokens;
          if (typeof msg.context_window === 'number') agentStatusCache[sessionId].contextWindow = msg.context_window;
        }
        updateHistoryStatus(sessionId, msg.status);
        // Surface a fresh auth banner if the session ended in error (claude's
        // not-logged-in path exits with rc!=0, which the server emits here as
        // status='error' — NOT as msg.type='error').
        if (msg.status === 'error') {
          refreshAuthStatus();
        }
        es.close();
        delete agentEventSources[sessionId];
        delete sseRetryCount[sessionId];
        if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }
        if (msg.status === 'idle') {
          // This is Mode A's equivalent of turn_complete (non-Claude agents
          // close the SSE after every turn — see server generate() Mode A
          // branch, agent_routes.py — the process is still alive and
          // sendFollowup() reconnects). Treat it exactly like turn_complete:
          // NO cache invalidation, NO refreshModal(). The old code here
          // deleted agentLogCache/conversationsCache and then called
          // refreshModal() synchronously, one line before either cache had
          // been refetched — every rail row (~139 of 141 come from
          // agentLogCache) briefly rendered off an undefined cache and
          // vanished, recovering only once the agent/log refetch
          // landed (hivemind f_6506aeb9, 141->0 measured live). refreshModal
          // also does content.innerHTML = modalContentHTML(p), recreating the
          // chat textarea on every turn — the mobile IME-death root cause
          // documented at the turn_start handler above. In-place update only,
          // same as turn_complete.
          window.updateRailRowStatus?.(sessionId);
        } else {
          // Genuinely terminal (stopped/error/other) — refresh the rail data,
          // but refresh INTO the cache and swap; never delete-then-render.
          // loadAgentLog/loadConversations (agent-log.js) already fetch
          // unconditionally and only replace the cache once the response
          // lands, calling refreshModal() themselves at that point — so
          // there's no window where the rail renders off an emptied cache,
          // and a failed fetch (still swallowed there, now logged) leaves the
          // previous list standing instead of blanking it.
          if (agentLogOpen[projectId]) loadAgentLog(projectId);
          if (agentLogOpen[projectId] || modalActiveTab[projectId] === 'agent-log') {
            window.loadCompletedAgentLog?.(projectId);
          }
          loadConversations(projectId);
        }
        renderAgentConsole();
        refreshSilent();
      } else if (msg.type === 'error') {
        if (_sendInFlight[sessionId]) {
          // SSE opened before POST resolved or session is being revived —
          // close this stale stream silently so the POST-completion reconnect
          // can attach to the live session. Never set status = 'error' here:
          // that would show a spurious BLOCKED pill before the send finishes.
          es.close();
          delete agentEventSources[sessionId];
          if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }
          return;
        }
        if (followupTimeouts[sessionId]) { clearTimeout(followupTimeouts[sessionId].timerId); delete followupTimeouts[sessionId]; }
        hideTypingIndicator(sessionId);  // §4 backstop: guardian crash / error exit
        if (agentStatusCache[sessionId]) agentStatusCache[sessionId].status = 'error';
        updateHistoryStatus(sessionId, 'error');
        es.close();
        delete agentEventSources[sessionId];
        delete sseRetryCount[sessionId];
        if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }
        // Refresh INTO the cache and swap, not delete-then-render — see the
        // matching comment in the 'status' handler above (f_6506aeb9). A
        // stream error is rare next to a turn completing, but the same
        // delete+sync-refreshModal here produced the identical 0-row flash.
        if (agentLogOpen[projectId]) loadAgentLog(projectId);
        if (agentLogOpen[projectId] || modalActiveTab[projectId] === 'agent-log') {
          window.loadCompletedAgentLog?.(projectId);
        }
        loadConversations(projectId);
        renderAgentConsole();
        // Surface a fresh auth banner if the failure was caused by a 401.
        refreshAuthStatus();
      } else if (msg.type === 'context') {
        // Live context-size counter (docs/CONTEXT_ECONOMY_SPEC.md \u00a75) \u2014 pushed
        // on the SAME 0.3s poll cadence as `activity`, so this lands MID-TURN
        // after every model call, not only at turn_complete/status. Patch the
        // cache + repaint the badge in place \u2014 no refreshModal/renderAgentConsole,
        // same reasoning as `activity`/`turn_start`: this fires often enough
        // during a busy turn that rebuilding the chat DOM on every tick would
        // cost real paint time and risk the mobile IME-death class of bug.
        const cached = agentStatusCache[sessionId];
        if (cached) {
          cached.contextTokens = (typeof msg.context_tokens === 'number') ? msg.context_tokens : null;
          if (typeof msg.context_window === 'number') cached.contextWindow = msg.context_window;
          const el = document.getElementById(`session-metrics-${sessionId}`);
          if (el) el.innerHTML = sessionMetricsHTML(cached, _getProviderCaps(cached.provider || 'claude'));
        }
      } else if (msg.type === 'guardian') {
        const cached = agentStatusCache[sessionId];
        if (cached) {
          cached.guardianState = msg.state;
          cached.circuitBreakerTripped = msg.circuit_breaker || false;
        }
        if (msg.state === 'recovering') {
          showToast('Session Guardian is recovering the agent...', 5000);
        } else if (msg.state === 'needs_attention') {
          showToast('Agent session needs attention \u2014 auto-recovery exhausted', 10000);
        }
        refreshModal();
        renderAgentConsole();
      }
    } catch(e) {}
  };

  es.onerror = () => {
    es.close();
    delete agentEventSources[sessionId];
    if (agentSSEWatchdogs[sessionId]) { clearInterval(agentSSEWatchdogs[sessionId]); delete agentSSEWatchdogs[sessionId]; }
    const cached = agentStatusCache[sessionId];
    if (cached && (cached.status === 'running' || cached.status === 'idle')) {
      // Before the retry/error cascade, check whether the server has been
      // restarted. If so, this dashboard's in-memory state is stale and the
      // right move is to reload — not to mark the session as errored. This
      // catches the case where the user restarted MC from another device
      // (mobile) and this device was just observing.
      _checkServerRestart().then(restarted => {
        if (restarted) return; // _handleServerRestart already triggered the reload overlay
        const retries = (sseRetryCount[sessionId] || 0) + 1;
        sseRetryCount[sessionId] = retries;
        if (retries <= 3) {
          // Retry with increasing delay
          setTimeout(() => connectAgentStream(projectId, sessionId), retries * 2000);
        } else {
          // Too many retries — the server lost the live session (process died
          // or was purged). That's not an error, it's a dropped/resumable
          // session: mark it 'stopped' (resumable, no reconnect) to match the
          // detach path, instead of 'error' which renders as a "Blocked" pill on
          // the way to STOPPED. If the session is actually still alive
          // server-side, the next status poll restores its real running/idle.
          cached.status = 'stopped';
          const hist = agentHistory.find(h => h.sessionId === sessionId);
          if (hist) hist.status = 'stopped';
          delete sseRetryCount[sessionId];
          refreshModal();
          renderAgentConsole();
          refreshSilent();
        }
      });
    }
  };
}

// Escape user-prompt text but inline any absolute image paths as the SAME
// thumbnail+lightbox markup that formatAgentText produces for agent output.
// Used for `agent-line-prompt` bubbles so a "[Screenshot: C:\path\file.jpg]"
// prompt renders the image instead of just the path string. We intentionally
// skip the rest of formatAgentText (markdown headers, bullets, code, etc.)
// for prompts — those would re-render the user's own markup in surprising
// ways. Image rendering only.
// The system continuation/compaction preamble MC prepends to a resumed or
// auto-freshed message — e.g. "[Resuming a previous conversation that grew too
// large to resume directly (6 MB). Start fresh but continue the user's request
// below.]" or "[Continuing from a previous conversation … Start fresh …]". It's
// an agent-facing directive, NOT something the user typed, so it's hidden from
// the chat view (the full text is still what's sent to the agent). Matches a
// leading-or-inline bracketed block that opens with Resuming/Continuing and
// carries one of the known system phrases; eats the trailing blank line too.
const _SYS_PREAMBLE_RE = /\[(?:Resuming|Continuing)\b[^\][]*?(?:Start fresh|grew too large|could not be resumed|process exited|starting fresh)[^\][]*?\]\s*/gi;
// The per-turn brevity directive MC prepends to a user message when
// sticky_agent_settings is OFF (_BRIEF_REPLY_DIRECTIVE_ALWAYS, agent_routes.py).
// It's agent-facing ("hidden from the user") but lands at the START of the stored
// conversation label — making a genuine chat display the directive AND get
// misfiltered as a "[binding…" system chat by _AGENT_LABEL_RE. Strip it so the
// real user message drives both the label and the user-conversation filter.
const _BRIEF_DIRECTIVE_RE = /\[BINDING for this reply\b[\s\S]*?hidden from the user\.\]\s*/gi;
// The mobile "Telegram style" nudge (_BRIEF_REPLY_DIRECTIVE, agent_routes.py):
// silently prepended to messages POSTed with client="mobile". Like the two
// above it is agent-facing and "hidden from the user", but a RESUMED / recovered
// turn comes back from the transcript with the directive still attached, so the
// chat bubble showed it verbatim. Mirrors agent_runtime.py's _INJECTED_PREAMBLE_RE
// (the phone directive has no internal ']', so [^\]]* is exact and safe).
const _PHONE_DIRECTIVE_RE = /\[the user is messaging you from a phone\b[^\]]*\]\s*/gi;
function stripSysPreamble(s) {
  return window.stripPromptClock(s || '')
    .replace(_SYS_PREAMBLE_RE, '')
    .replace(_BRIEF_DIRECTIVE_RE, '')
    .replace(_PHONE_DIRECTIVE_RE, '');
}
window.stripSysPreamble = stripSysPreamble;

// `ts` (optional) is the line's own timestamp for a triggered row's time (same
// contract as appendAgentLine's dateHint: undefined = now, falsy/other = unknown).
function escPromptWithImages(raw, ts) {
  raw = stripSysPreamble(raw);   // hide the resume/compaction system preamble
  // Strip the `[Screenshot: <path>]` / `[Attachment: <path>]` wrapper that
  // `buildTaskWithImages` adds when the user attaches an image — once we
  // render a thumbnail the wrapper text is redundant clutter. Non-image
  // attachments (PDFs, .txt, etc.) keep the wrapper since they don't render.
  const stripped = raw.replace(
    /\[(?:Screenshot|Attachment):\s+((?:[A-Za-z]:[\\\/]|\/)[^\s"'`<>|\[\]]+?\.(?:png|jpe?g|gif|webp|bmp|svg|ico|tiff?|avif))\s*\]/gi,
    '$1');

  // RTL: a multi-line prompt (e.g. "Q: <Hebrew>?\nA: <English>") used to be
  // ONE dir="auto" block, so a single strong character anywhere in the whole
  // message decided direction for every line — a Hebrew line's own "?"
  // could land on the wrong side, and an English line in the same bubble
  // couldn't independently stay ltr. Each line now gets its own dir="auto"
  // block, exactly like agent narration lines (rich-text.js). MC-1000 round 2.
  const _imgTokens = [];
  const lineHtml = stripped.split('\n').map((rawLine) => {
    let t = esc(rawLine);
    // A short fixed Latin label at line-start ("&gt; Name: ", "Q: ", "A: ")
    // is the FIRST strong-directional text a bare dir="auto" would read —
    // isolate it in its own dir="ltr" span so detection runs against the
    // actual line content instead (per spec, "auto" skips a descendant that
    // carries its own dir). Generalizes the old "> Name:"-only prefix regex
    // to the "Q: "/"A: " prefixes renderAgentQuestion's answer message uses.
    // The char class is Latin-only, so a Hebrew/Arabic word before a colon
    // never matches — this only ever isolates genuine fixed English labels.
    // Only the label is isolated, not its ": " -- a colon inside the ltr
    // isolate sits on the far edge of an rtl line ("Q:" reads as ":Q" to a
    // Hebrew reader); left outside, it resolves to the line's direction and
    // lands between label and content. MC-1000 round 3.
    // The "> " quote marker stays OUTSIDE the isolate too: inside it, an rtl
    // line showed "> Ron" as one ltr unit, so the marker sat left of the name
    // pointing the wrong way. Outside, it takes the line's direction -- right
    // edge of an rtl line, mirrored to "<" -- and ltr lines are unchanged.
    // Ron, 2026-09-30. MC-1000 round 4.
    t = t.replace(/^(?:(&gt;\s?)([^:\n]{1,60})|([A-Za-z]{1,12}))(:\s)/,
      (m, gt, name, label, colon) => gt !== undefined
        ? `${gt}<span dir="ltr">${name}</span>${colon}`
        : `<span dir="ltr">${label}</span>${colon}`);
    // Same path detection regex as formatAgentText — keep the two in sync.
    t = t.replace(
      /(?<![\w:/%])((?:[A-Za-z]:(?!\/\/)[\\/]|\/)[^\s"'`<>|]+?\.(?:png|jpe?g|gif|webp|bmp|svg|ico|tiff?|avif))(?![A-Za-z0-9])/gi,
      (m, p) => {
        const rawPath = p.replace(/&amp;/g, '&').replace(/&lt;/g, '<')
          .replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
        const src = API_BASE + '/api/serve-image?path=' + encodeURIComponent(rawPath);
        const tok = '@@CLImg' + _imgTokens.length + '@@';
        _imgTokens.push(
          `<span class="agent-img-wrap">` +
          `<a class="agent-img-path" href="${src}" target="_blank" rel="noopener">${p}</a>` +
          `<img class="agent-img" src="${src}" alt="" ` +
          `onload="this.classList.add('agent-img-ok')" ` +
          `onerror="this.closest('.agent-img-wrap').classList.add('agent-img-failed');this.remove()" ` +
          `onclick="_openImageViewer(this.src, {source: this})"></span>`);
        return tok;
      });
    // Isolate embedded Hebrew/Arabic runs so an English-base line doesn't
    // let neutrals (quotes, commas) at the RTL boundary resolve against the
    // outer paragraph. Only when the LINE's own base direction is ltr — see
    // the matching comment in rich-text.js's formatAgentText for why a
    // Hebrew-first line must never be wrapped this way, and why the gate
    // must run against the built HTML (skipping already-isolated content:
    // the label-prefix span above, and image tokens once restored) rather
    // than the raw line — "> Ron: <Hebrew>" has 'R' (Latin) as its raw first
    // strong char, which would wrongly read as an ltr-base line, bdi-wrap
    // the Hebrew, and then have BOTH the prefix span and the bdi excluded
    // from the outer dir="auto" scan, flipping the whole line to ltr. Found
    // live: "> Ron: <Hebrew> `npm run build`" computed direction=ltr.
    // MC-1000 round 2.
    const _dirProbeHtml = _imgTokens.length ? t.replace(/@@CLImg(\d+)@@/g, (_, i) => _imgTokens[+i] || '') : t;
    if (window._isolateRtlRuns && window._baseDirIgnoringIsolated && window._baseDirIgnoringIsolated(_dirProbeHtml) === 'ltr') {
      t = window._isolateRtlRuns(t);
    }
    return `<div dir="auto">${t.trim() === '' ? '&nbsp;' : t}</div>`;
  });
  let html = lineHtml.join('');
  // Swap tokens back in.
  for (let i = 0; i < _imgTokens.length; i++) {
    html = html.replace('@@CLImg' + i + '@@', _imgTokens[i]);
  }
  html += window.promptTimeTagHTML(ts);
  // A turn Ron did not type collapses to a one-line row; a typed one is
  // returned unchanged (static/js/triggered-collapse.js).
  return window.wrapTriggeredPrompt ? window.wrapTriggeredPrompt(raw, html, ts) : html;
}


// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.convPreviewHTML = convPreviewHTML;
window.loadConvPreview = loadConvPreview;
window.sessionPickerHTML = sessionPickerHTML;
window.closeAgentTab = closeAgentTab;
window.dispatchAgent = dispatchAgent;
window._reconcileAgentBuffer = _reconcileAgentBuffer;
window._advanceAgentServerCursor = _advanceAgentServerCursor;
window._claimAgentOutputEvent = _claimAgentOutputEvent;
window._repaintAgentOutput = _repaintAgentOutput;
window._mergeShorterHistory = _mergeShorterHistory;
window._settleHistoryReplay = _settleHistoryReplay;
window.connectAgentStream = connectAgentStream;
window.escPromptWithImages = escPromptWithImages;
window.previewOpenFull = previewOpenFull;
