// ── Multi-modal window manager ──────────────────────────────────────────────
import { bindCheckinSettings, checkinChanges, checkinSettingsMarkup } from './lead-checkin-settings.js';
import { characterPickerOptions } from './character-picker-options.js';
import { PROJECT_EMOJI_GROUPS } from './emoji-sets.js';
import { beginChatList } from './project-chat-cache.js';
import { loadProjectTabData } from './project-tab-data.js';
import { applyProjectColor } from './project-chat-identity.js';


// ── Persistent modal prefs (per-project size+zoom) and open-list snapshot ───
// mc_modal_prefs: { [projectId]: { width, height, zoom } } — survives reboot,
//   applied every time a project modal is opened.
// mc_open_modals: [ { projectId, left, top, minimized } ] — snapshot of which
//   project modals are open and where, restored once on page load.
function _loadModalPrefs() {
  try { return JSON.parse(localStorage.getItem('mc_modal_prefs') || '{}'); }
  catch { return {}; }
}
function _saveModalPrefs(prefs) {
  try { localStorage.setItem('mc_modal_prefs', JSON.stringify(prefs)); } catch {}
}
function _getModalPref(projectId) {
  const all = _modalPrefPending || _loadModalPrefs();
  return all[projectId] || null;
}
// Text zoom is persisted SEPARATELY from geometry so it survives on mobile too.
// Geometry prefs (_get/_setModalPref) are desktop-only — the modal is
// full-screen on mobile — but a pinch-to-zoom text size should stick across
// reopen/reload on every device. Keyed by projectId in its own localStorage map.
function _getModalZoom(projectId) {
  try { return (JSON.parse(localStorage.getItem('mc_modal_zoom') || '{}') || {})[projectId] || 0; }
  catch { return 0; }
}
function _setModalZoom(projectId, size) {
  if (!projectId || projectId.startsWith('__') || !size) return;
  try {
    const all = JSON.parse(localStorage.getItem('mc_modal_zoom') || '{}') || {};
    all[projectId] = size;
    localStorage.setItem('mc_modal_zoom', JSON.stringify(all));
  } catch {}
}
let _modalPrefSaveTimer = null;
let _modalPrefPending = null; // latest in-memory prefs object awaiting flush
function _flushModalPrefs() {
  if (_modalPrefSaveTimer) { clearTimeout(_modalPrefSaveTimer); _modalPrefSaveTimer = null; }
  if (_modalPrefPending) { _saveModalPrefs(_modalPrefPending); _modalPrefPending = null; }
}
function _setModalPref(projectId, patch) {
  if (!projectId || projectId.startsWith('__')) return;
  if (window.__mcPopout) return; // a popped-out window must not overwrite the main window's geometry prefs
  if (_isMobileDevice || window.innerWidth <= 960) return; // mobile is full-screen, skip
  if (!_modalPrefPending) _modalPrefPending = _loadModalPrefs();
  _modalPrefPending[projectId] = Object.assign({}, _modalPrefPending[projectId] || {}, patch);
  // Debounce writes during continuous resize/scroll-zoom
  clearTimeout(_modalPrefSaveTimer);
  _modalPrefSaveTimer = setTimeout(_flushModalPrefs, 250);
}

function _saveOpenModalsSnapshot() {
  if (_isMobileDevice || window.innerWidth <= 960) return; // mobile: don't persist
  // A popped-out chat window has one modal and shares localStorage with the main
  // dashboard: persisting here would replace the main window's open-modal list.
  if (window.__mcPopout) return;
  const list = [];
  for (const [modalId, entry] of openModals) {
    // Only persist project modals (synthetic IDs like __terminal_*, __hivemind_* are transient)
    if (!entry.projectId || modalId.startsWith('__')) continue;
    const r = entry.element.getBoundingClientRect();
    list.push({
      projectId: entry.projectId,
      left: Math.round(r.left),
      top: Math.round(r.top),
      minimized: !!entry.minimized,
      snap: entry.snap || null,
      preSnap: entry.preSnap || null,
    });
  }
  try { localStorage.setItem('mc_open_modals', JSON.stringify(list)); } catch {}
}
function _loadOpenModalsSnapshot() {
  try { return JSON.parse(localStorage.getItem('mc_open_modals') || '[]'); }
  catch { return []; }
}

function getStatusColor(status) {
  const map = { active: 'var(--green)', blocked: 'var(--red)', waiting: 'var(--amber)', parked: 'var(--text-faint)' };
  return map[status] || 'var(--text-faint)';
}

function centerModalElement(win) {
  if (_isMobileDevice || window.innerWidth <= 960) {
    win.style.left = '0px';
    win.style.top = '0px';
    return;
  }
  const w = win.offsetWidth, h = win.offsetHeight;
  const offset = Math.max(0, openModals.size - 1) * 30;
  // In Pages the sidebar paints above windows, and the grouped one is wide.
  const edge = window.GroupedSideMenu?.pagesEdge() || 0;
  const left = (window.innerWidth + edge - w) / 2 + offset;
  win.style.left = Math.max(edge, edge ? Math.min(left, window.innerWidth - w) : left) + 'px';
  win.style.top = Math.max(0, (window.innerHeight - h) / 2 + offset) + 'px';
}

// Anchor the Settings panel beside the sidebar "Settings" item it launched
// from (rather than dead-center). Uses the item's live rect, so it works
// whether the sidebar is hover-expanded (click) or collapsed (command palette).
// Clamped to stay fully on-screen. Mobile keeps the full-screen 0,0 layout.
function _positionSettingsModal(win) {
  if (_isMobileDevice || window.innerWidth <= 960) {
    win.style.left = '0px';
    win.style.top = '0px';
    return;
  }
  const item = window.GroupedSideMenu?.enabled()
    ? window.GroupedSideMenu.target('settings') : document.querySelector('.sidebar-item[data-nav="settings"]');
  if (!item) { centerModalElement(win); return; }   // fallback: shouldn't happen on desktop
  const rect = item.getBoundingClientRect();
  const margin = 12;
  const w = win.offsetWidth || 480;
  const h = win.offsetHeight || Math.round(window.innerHeight * 0.6);
  // Just to the right of the item, aligned with its top…
  let left = rect.right + margin;
  let top = rect.top;
  // …then clamped so the whole panel stays on-screen (against its current
  // height — re-run after the async render when the real height is known).
  left = Math.max(margin, Math.min(left, window.innerWidth - w - margin));
  top = Math.max(margin, Math.min(top, window.innerHeight - h - margin));
  win.style.left = left + 'px';
  win.style.top = top + 'px';
}

function focusModal(modalId) {
  const entry = openModals.get(modalId);
  if (!entry || entry.minimized) return;
  if (focusedModalId && openModals.has(focusedModalId)) {
    openModals.get(focusedModalId).element.classList.remove('focused');
  }
  const z = nextModalZ++;
  entry.zIndex = z;
  entry.element.style.zIndex = z;
  entry.element.classList.add('focused');
  focusedModalId = modalId;
  window.GroupedSideMenu?.syncActive();
}
// ── Deep link: ?project=X&session=Y opens the project modal + session tab ───
// Called from three places:
//   1) Boot, after fetchProjects() resolves (URL-based, PWA cold-start).
//   2) Service worker `mc-deeplink` postMessage (PWA warm-tap).
//   3) Capacitor `pushNotificationActionPerformed` (native APK tap).
// On native, the tap can fire before allProjects is populated — in that case
// we cache the URL on window._mcPendingDeepLink and replay it from
// fetchProjects().then(...) below.
// §1: open a project modal AND select a specific session, with the same
// authoritative load + reconstruct-from-transcript fallback the URL deep-link
// path uses. Shared by _handleDeepLinkFromUrl (push/URL) and the "Needs you"
// feed so neither duplicates the race-prone logic. sid may be empty (opens the
// project at its list, like a bare openProjectModal).
async function openProjectAtSession(pid, sid) {
  try { openProjectModal(pid); } catch (e) { console.warn('openProjectModal', e); }
  if (!sid) return;
  // openProjectModal kicks off fetchAgentStatus async (and skips it entirely on
  // a warm tap where the modal is already open). Await an authoritative load
  // before selecting the tab so the chat doesn't render before the agent's
  // reply loads from server log_lines. If sid is stale (server restarted →
  // session revived under a new id) fall back to the project's real active
  // session so the conversation still shows.
  try { await fetchAgentStatus(pid); } catch (_) {}
  // If the target session isn't live (server bounced, not yet revived) it won't
  // be in the status response — reconstruct a read-only buffer from its
  // transcript so the tap shows the full conversation, not an empty tab.
  if (!agentStatusCache[sid] && !activeAgentTab[pid]) {
    try {
      const rr = await fetch(API_BASE + `/api/project/${pid}/session/${encodeURIComponent(sid)}/reconstruct`);
      if (rr.ok) {
        const rd = await rr.json();
        agentStatusCache[sid] = { status: 'completed', task: rd.task || '', projectId: pid,
          startedAt: rd.started_at || '', claudeSessionId: rd.claude_session_id || '',
          _readOnlyRevived: true };
        agentOutputBuffers[sid] = rd.log_lines || [];
        agentServerLines[sid] = (rd.log_lines || []).length;
        if (!agentHistory.find(h => h.sessionId === sid)) {
          const pName = (allProjects.find(x => x.id === pid) || {}).name || pid;
          agentHistory.unshift({ projectId: pid, sessionId: sid, projectName: pName,
            task: rd.task || '', status: 'completed', startedAt: rd.started_at || '' });
        }
      }
    } catch (_) {}
  }
  const targetSid = agentStatusCache[sid] ? sid : (activeAgentTab[pid] || sid);
  if (window.openSessionTimeline?.(pid, targetSid)) return;
  try { switchAgentTab(pid, targetSid); } catch (e) { console.warn('switchAgentTab', e); }
  try { refreshModalById(pid); } catch (_) {}
}

async function _handleDeepLinkFromUrl(rawUrl) {
  let url;
  try { url = new URL(rawUrl || window.location.href, window.location.origin); }
  catch (_) { return; }
  const params = url.searchParams;
  // A Desk post's notice (desk-post-link.js). Not awaited: the first open loads the whole Desk.
  if (params.get('desk_post')) {
    if (window.DeskPostLink) window.DeskPostLink.open(url.toString()).catch(e => console.warn('desk post link', e));
    else window._mcPendingDeepLink = url.toString();
    return;
  }
  const pid = params.get('project');
  if (!pid) return;
  const sid = params.get('session') || '';
  if (!Array.isArray(allProjects) || allProjects.length === 0) {
    // Projects haven't loaded yet — stash and let the boot path retry.
    window._mcPendingDeepLink = rawUrl || url.toString();
    return;
  }
  const known = new Set(allProjects.map(p => p.id));
  if (!known.has(pid)) return;
  await openProjectAtSession(pid, sid);
  // Clean the URL so a manual refresh doesn't keep re-firing the deep link.
  try {
    const cleaned = new URL(window.location.href);
    cleaned.searchParams.delete('project');
    cleaned.searchParams.delete('session');
    history.replaceState({}, '', cleaned.pathname + (cleaned.search || '') + (cleaned.hash || ''));
  } catch (_) {}
}
function openProjectModal(projectId, restoreState) {
  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;
  window.GroupedSideMenu?.leaveSubmenu();

  // Opening a project = reading it (WhatsApp semantics): clear its unread
  // badge and drop the bold. Re-render so the change shows on return.
  markProjectSeen(projectId);
  if (isMobileChatList()) renderProjects();

  // If already open, focus/restore it
  if (openModals.has(projectId)) {
    const entry = openModals.get(projectId);
    if (entry.minimized) restoreModal(projectId);
    focusModal(projectId);
    return;
  }

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = projectId;

  // MOBILE ONLY: land on the conversation LIST (not a previously drilled-in
  // chat) every time a multi-conversation modal is FRESHLY opened — the list
  // is the home view; drilling in is an explicit tap. Single conversation
  // still auto-opens its chat (agentPanelHTML), 0 → dispatch. Runs only on a
  // true fresh open; refreshModal() during the session does NOT reset it, so
  // a drilled-in chat stays put while you read it. On DESKTOP the classic tab
  // strip persists the active tab across opens (pre-drill-down behavior).
  const mobileChats = !!p.project_path && isMobileChatList() && (modalActiveTab[projectId] || 'agent') === 'agent';
  if (isMobileChatList()) {
    delete activeAgentTab[projectId];
    delete agentConvNew[projectId];
  }
  if (mobileChats) beginChatList(projectId);
  // Same "fresh open resets the view" rule for the Channel rail's accordion:
  // land with nothing expanded (Ron, mobile, 2026-09-10). Past this point we
  // are on the FRESH-open path only — an already-open modal returned above —
  // so a refreshModal() during the session still leaves an expanded row alone.
  // _channelExpanded lives in conversation.js's module scope; window accessor
  // per the ES-module cross-boundary rule.
  if (typeof window.collapseChannelRows === 'function') window.collapseChannelRows(projectId);

  const content = document.createElement('div');
  content.className = 'modal-content';
  content.innerHTML = modalContentHTML(p);
  window.mcDrafts?.settle(content);
  win.appendChild(content);

  document.getElementById('modal-layer').appendChild(win);
  const nameInput = content.querySelector('.name-edit');
  if (nameInput) autoSizeNameInput(nameInput);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(projectId, { projectId, element: win, minimized: false, zIndex: z });
  if (!isMobileChatList()) window.ProjectTestRuns?.attach(projectId);
  mcPushModalHistory(projectId);

  // Apply persistent per-project prefs (size + zoom) before positioning
  const pref = (!_isMobileDevice && window.innerWidth > 960) ? _getModalPref(projectId) : null;
  if (pref && pref.width)  content.style.width  = Math.min(pref.width,  window.innerWidth)  + 'px';
  if (pref && pref.height) content.style.height = Math.min(pref.height, window.innerHeight) + 'px';
  // Zoom re-applies on EVERY device (mobile included) from its own store, with a
  // fallback to the legacy per-project geometry pref for existing desktop users.
  const savedZoom = _getModalZoom(projectId) || (pref && pref.zoom) || 0;
  if (savedZoom) {
    modalZoomLevels[projectId] = savedZoom;
    applyModalZoom(win, savedZoom);
  }
  // (No pin state to restore — the header is permanently compact. Stale
  // `unpinned` keys in mc_modal_prefs / mc_open_modals are simply ignored.)

  // Restore snap state. Snap geometry from `_zoneRect` wins over both the
  // saved width/height (used as "free" size) and any restoreState left/top.
  // The snapshot (mc_open_modals) carries the per-instance snap; the pref
  // (mc_modal_prefs) carries the cross-reload default. Snapshot wins so
  // closing-then-reopening keeps your last snap.
  const snapToRestore = (restoreState && restoreState.snap) || (pref && pref.snap) || null;
  const preSnapToRestore = (restoreState && restoreState.preSnap) || (pref && pref.preSnap) || null;
  if (snapToRestore && _snapEnabled() && _zoneRect(snapToRestore)) {
    const entry = openModals.get(projectId);
    if (entry) {
      entry.snap = snapToRestore;
      entry.preSnap = preSnapToRestore;
    }
    win.classList.add('is-snapped');
    const r = _zoneRect(snapToRestore);
    win.style.left = r.left + 'px';
    win.style.top = r.top + 'px';
    content.style.width = r.width + 'px';
    content.style.height = r.height + 'px';
  } else if (restoreState && typeof restoreState.left === 'number' && !_isMobileDevice && window.innerWidth > 960) {
    // Position: restoreState (refresh/restore-on-load) wins; else center
    const w = win.offsetWidth, h = win.offsetHeight;
    win.style.left = Math.max(0, Math.min(window.innerWidth  - 100, restoreState.left)) + 'px';
    win.style.top  = Math.max(0, Math.min(window.innerHeight - 50,  restoreState.top))  + 'px';
  } else {
    centerModalElement(win);
  }

  if (restoreState && restoreState.minimized) {
    minimizeModal(projectId);
  } else {
    focusModal(projectId);
  }
  _saveOpenModalsSnapshot();
  // §1c: immediately switch the mobile bottom bar to this project's context.
  if (typeof _syncBottomBarContext === 'function') _syncBottomBarContext();
  const readStatus = () => {
    if (openModals.get(projectId)?.element !== win) return;
    Promise.all([fetchAgentStatus(projectId), fetchTerminalStatus(projectId)])
      .then(() => refreshModalById(projectId));
  };
  if (mobileChats) Promise.race([loadAgentLog(projectId), loadConversations(projectId)]).then(readStatus);
  else readStatus();
  loadProjectTabData(projectId, modalActiveTab[projectId]);

  // Re-size agent chat when modal is resized + persist size pref. Skip the
  // size-persist while snapped — snap-driven resizes shouldn't clobber the
  // user's saved "free" size (which we want back when they unsnap).
  const _sizeObserver = new ResizeObserver(() => {
    const entry = openModals.get(projectId);
    if (!entry || entry.minimized) return;
    const sid = activeAgentTab[projectId];
    if (sid && (modalActiveTab[projectId] || 'agent') === 'agent') {
      sizeAgentChat(entry.element, sid);
    }
    if (!entry.snap) {
      _setModalPref(projectId, { width: content.offsetWidth, height: content.offsetHeight });
    }
  });
  _sizeObserver.observe(content);
  // Kept on the entry so closeModalById can disconnect it.
  const _opened = openModals.get(projectId);
  if (_opened) _opened._sizeObserver = _sizeObserver;
}

function closeModalById(modalId) {
  const entry = openModals.get(modalId);
  if (!entry) return;
  // The Desk may hold agent text nobody has saved: it asks before it closes.
  if (modalId === '__desk' && window.DeskV1PostTextLeave?.hold(null, () => closeModalById(modalId))) return;
  // Clean up hivemind SSE connections
  if (modalId.startsWith('__hivemind_')) {
    const hmId = modalId.replace('__hivemind_', '');
    if (hivemindSSE[hmId]) { hivemindSSE[hmId].close(); delete hivemindSSE[hmId]; }
    clearTimeout(_hmDashDebounce[hmId]);
    delete _hmDashDebounce[hmId];
    delete _hmDashInFlight[hmId];
  }
  // Beacon report: stop its digest SSE on any close path (X / Esc / Home).
  if (modalId === '__beacon' && typeof window._beaconTeardown === 'function') {
    window._beaconTeardown();
  }
  // The Floor: stop its 30s /api/floor poll on any close path. Needed here
  // (not just closeFloor's own X handler) now that mobile back/hardware-back
  // route __-surfaces through this function directly (popstate's
  // _mcSurfaceOpen branch) — without this, a poll interval outlived the modal.
  if (modalId === '__floor' && typeof window._floorTeardown === 'function') {
    window._floorTeardown();
  }
  // Human-proof passcode prompt (MC-995 follow-up, Fenn R2): Escape and other
  // generic close paths land here directly, not through _hpCancel — resolve
  // its pending promise as a cancel so the caller isn't stranded waiting.
  if (modalId.startsWith('__human-proof-') && typeof window._hpTeardown === 'function') {
    window._hpTeardown(modalId);
  }
  if (modalId === '__secrets') window.BrowserAccounts?.clear();
  // Clean up terminal pop-out resources
  cleanupTerminalModal(modalId);
  if (entry._statusBarObserver) { entry._statusBarObserver.disconnect(); delete entry._statusBarObserver; }
  if (entry._sizeObserver) { entry._sizeObserver.disconnect(); delete entry._sizeObserver; }
  window.ProjectTestRuns?.detach(modalId);
  entry.element.remove();
  const chip = document.getElementById('chip-' + modalId);
  if (chip) chip.remove();
  openModals.delete(modalId);
  window.GroupedSideMenu?.submenuScreenClosed(modalId);
  window._syncMaximizedBodyClass && window._syncMaximizedBodyClass();

  if (entry.projectId && !modalId.startsWith('__')) {
    const p = allProjects.find(x => x.id === entry.projectId);
    if (p && p.backlog) p.backlog.forEach(item => { openAttPanels.delete(item.id); openNotesPanels.delete(item.id); openLinkPanels.delete(item.id); });
    // Closing a project forgets which tab it was on, so reopening the tile lands
    // on the default (Agent) instead of dropping the user back into Backlog/Plans
    // with no memory of how they got there. This is module-level state that used
    // to outlive the window it belonged to.
    //
    // Clear on CLOSE only, never on open: deep-links (schedule-banner.js,
    // openAgentSession) deliberately set modalActiveTab *before* calling
    // openProjectModal, and clearing at open time would discard the target tab.
    delete modalActiveTab[entry.projectId];
  }

  if (focusedModalId === modalId) {
    focusedModalId = null;
    let topId = null, topZ = 0;
    for (const [id, e] of openModals) {
      if (!e.minimized && e.zIndex > topZ) { topZ = e.zIndex; topId = id; }
    }
    if (topId) focusModal(topId);
  }
  window.GroupedSideMenu?.closePhoneChild(modalId);
  window.GroupedSideMenu?.syncActive();
  _saveOpenModalsSnapshot();
  // §1c: revert/refresh the mobile bottom bar immediately so it doesn't linger
  // in project-context (with buttons pointing at a closed modal) until the next
  // poll tick. Guarded + idempotent (no-op on desktop / when context unchanged).
  if (typeof _syncBottomBarContext === 'function') _syncBottomBarContext();
  // A __-surface (Claydo / Skills / MCP / …) closed via its X while a PROJECT
  // modal is still open never reaches the size===0 unwind below, so its
  // sentinel would leak and swallow the NEXT back press. Unwind it here once no
  // other surface remains. On the hardware-back path popstate already cleared
  // the flag, so this is a no-op — no double-unwind.
  if (modalId.startsWith('__') && modalId !== '__settings'
      && openModals.size > 0
      && typeof _mcSurfaceOpen !== 'undefined' && _mcSurfaceOpen) {
    const anotherSurfaceOpen = Array.from(openModals.keys())
      .some(id => String(id).startsWith('__') && id !== '__settings');
    if (!anotherSurfaceOpen) {
      _mcSurfaceOpen = false;
      _mcUnwindHistory(1 + (window.DeskV1PhoneBack?.drain() || 0));
    }
  }
  // Closed via UI (X / Esc / Home), not via hardware back: unwind every MC
  // sentinel we pushed (L1 + L2 if drilled in) so a later back press isn't
  // swallowed by now-dead entries. On the hardware-back path the relevant
  // flag is already false (popstate cleared it), so n=0 and this is a no-op
  // — no double-close.
  if (openModals.size === 0) {
    // A still-true _mcModalHistoryActive means this is a UI close (X/Esc/Home);
    // on the hardware-back path popstate already cleared it. Only on a UI close
    // do we also drop a parked inbox sentinel (a chat opened FROM the inbox) —
    // the hardware-back path keeps it so popstate can reveal the inbox.
    const _uiClose = _mcModalHistoryActive;
    const _dropInbox = _uiClose && (typeof _mcConvFromInbox !== 'undefined')
      && _mcConvFromInbox && _mcInboxOpen;
    // A surface closed via its X (not hardware-back): its sentinel is still set
    // (the popstate path clears it before calling here), so unwind it too.
    const _dropSurface = (typeof _mcSurfaceOpen !== 'undefined') && _mcSurfaceOpen;
    const n = (_mcConvHistoryActive ? 1 : 0) + (_mcModalHistoryActive ? 1 : 0)
            + _mcSettingsNavDepth + (_mcSettingsHistoryActive ? 1 : 0)
            + (_dropInbox ? 1 : 0) + (_dropSurface ? 1 : 0)
            + (history.state?.hybrid?.depth || 0)
            + (window.DeskV1PhoneBack?.drain() || 0);   // the Desk's page entries
    _mcConvHistoryActive = false;
    _mcModalHistoryActive = false;
    _mcSettingsNavDepth = 0;
    _mcSettingsHistoryActive = false;
    if (_dropInbox) { _mcConvFromInbox = false; _mcInboxOpen = false; }
    if (_dropSurface) _mcSurfaceOpen = false;
    _mcUnwindHistory(n);
    // Returning to the dashboard on mobile (hardware-back OR the in-app
    // "← Dashboard"/X affordance both funnel here) never explicitly
    // repainted #projects-col — the WhatsApp-style list sat there un-rebuilt,
    // relying entirely on the ambient 30s fetchProjects() poll or a window
    // 'resize' event to ever refresh it. Any transient bad state picked up
    // while the modal covered it (a stale/partial render, a filter/view flag
    // left in an inconsistent spot) could sit wrong for up to 30s with no
    // visible trigger to self-heal — exactly the "looks fine after a hard
    // reload, breaks again after exiting a chat" shape of report. Cheap and
    // idempotent (same call the periodic poll already makes); desktop is
    // unaffected — isMobileChatList() gates it exactly like renderProjects()
    // itself does internally.
    if (typeof isMobileChatList === 'function' && isMobileChatList()
        && typeof renderProjects === 'function') {
      renderProjects();
    }
  }
}

function closeModal() {
  if (focusedModalId) closeModalById(focusedModalId);
}

// ── Three-dot Modal Menu ──────────────────────────────────────────────────────

function toggleModalMenu(e, projectId) {
  e.stopPropagation();
  const dd = document.getElementById(`modal-menu-${projectId}`);
  if (!dd) return;
  const isOpen = dd.classList.contains('open');
  // Close all open modal menus first
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  document.querySelectorAll('.modal-menu-sub.open').forEach(d => d.classList.remove('open'));
  if (!isOpen) {
    dd.classList.add('open');
    window.ProjectTestRuns?.attach(projectId);
    _fitModalMenu(dd);
    const close = (ev) => {
      if (!dd.contains(ev.target) && !ev.target.closest('.modal-menu-btn')) {
        dd.classList.remove('open');
        dd.querySelectorAll('.modal-menu-sub.open').forEach(s => s.classList.remove('open'));
        document.removeEventListener('mousedown', close);
      }
    };
    setTimeout(() => document.addEventListener('mousedown', close), 0);
  }
}

// Cap the ⋮ menu to the room its OWN window has below the button, not to the
// viewport. `.modal-content` is `overflow: hidden`, so a windowed (restored)
// modal shorter than the viewport clips the menu at the window edge while the
// CSS `100vh - 96px` cap never bites — the bottom rows (Export, MCP, …) were
// cut off and there was nothing to scroll (Ron 2026-10-06, regression of
// df0ba75a, which only covered the full-screen case). Measured when the menu
// opens and again whenever the window or modal is resized; the inline value
// beats the stylesheet caps (desktop and the ≤960px one) in every mode.
function _fitModalMenu(dd) {
  if (!dd || !dd.classList.contains('open')) return;
  const box = dd.closest('.modal-content');
  const ddTop = dd.getBoundingClientRect().top;
  const bottom = Math.min(
    box ? box.getBoundingClientRect().bottom : Infinity,
    window.innerHeight
  );
  // 8px of air above the window edge; never collapse below ~3 rows.
  dd.style.maxHeight = Math.max(120, Math.floor(bottom - ddTop - 8)) + 'px';
  if (box && !dd._fitRO && typeof ResizeObserver === 'function') {
    // The dropdown is rebuilt with the modal; an observer whose dropdown has
    // left the document lets go of it on its next fire.
    dd._fitRO = new ResizeObserver(() => { if (!dd.isConnected) { dd._fitRO.disconnect(); return; } _fitModalMenu(dd); });
    dd._fitRO.observe(box);
  }
}
window.addEventListener('resize', () => {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(_fitModalMenu);
});

function toggleModalMenuSub(e, subId) {
  e.stopPropagation();
  const sub = document.getElementById(subId);
  if (!sub) return;
  sub.classList.toggle('open');
}

// Collapsible "Advanced" group in the ⋮ menu — mirrors the sidebar's Advanced
// section (persisted, chevron rotates). Keeps the menu short by default.
function toggleModalMenuAdvanced(e, projectId) {
  e.stopPropagation();
  const grp = document.getElementById(`modal-menu-adv-group-${projectId}`);
  if (!grp) return;
  const open = !grp.classList.contains('expanded');
  grp.classList.toggle('expanded', open);
  const btn = e.currentTarget;
  if (btn && btn.classList) btn.classList.toggle('expanded', open);
  try { localStorage.setItem('mc_modal_menu_advanced_open', open ? '1' : '0'); } catch (_) {}
}

// A refused project-record write (a human-only setting, a role guard, a 500):
// toast the server's reason, or `fallback`, and return true so the caller
// skips its success path. These writes used to discard the reply.
async function _projectWriteRefused(r, fallback) {
  if (r.ok) return false;
  let why = '';
  try { why = ((await r.json()) || {}).error || ''; } catch (e) {}
  showToast(why || fallback);
  return true;
}

async function setProjectStatus(projectId, status) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ status })
    });
    if (await _projectWriteRefused(r, 'Failed to set status')) return;
    await refreshSilent();
  } catch(e) { console.warn('[project] status write failed:', e); }
}

async function setProjectColor(projectId, color, bg) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ modal_color: { color, bg } })
    });
    if (await _projectWriteRefused(r, 'Failed to set colour')) return;
    applyProjectColor(projectId, color, bg);
    await refreshSilent();
    // A project's accent is its identity across the whole app, not just its
    // tile — the Floor room, its runs on the calendar and its rows in the
    // scheduler all draw from it. refreshSilent() repaints the grid and the
    // open project modal; these surfaces live in their OWN modals and would
    // otherwise keep the old colour until reopened, which reads as "the setting
    // didn't take".
    if (typeof window.renderScheduleCalendar === 'function') window.renderScheduleCalendar();
    if (typeof window.refreshScheduleList === 'function') window.refreshScheduleList();
    if (typeof window.refreshFloor === 'function') window.refreshFloor();
  } catch(e) { console.warn('[project] colour write failed:', e); }
}

// Durable per-CONVERSATION pin toggle (chat-level — pins THIS chat, not the
// whole project). Resolves the tab's stable claude_session_id and hits
// /conversation-pin (which never bumps last_updated) so the pin is server-side,
// cross-interface and restart-proof — not per-browser localStorage.
// refreshSilent() re-renders the grid + open modal (refreshModalById preserves
// the live agent output DOM), flipping the tab marker and re-sorting tabs + the
// chat list. A chat with no claude_session_id yet (no first reply) can't be
// durably pinned, so we explain instead of writing a non-persisting pin.
async function togglePinConversationSession(projectId, sessionId) {
  const cache = (typeof agentStatusCache !== 'undefined') ? (agentStatusCache[sessionId] || {}) : {};
  const isPinned = !!cache.pinned;
  try {
    // Send session_id so the server resolves the authoritative claude_session_id
    // itself (the client's cached copy can be stale, esp. Mode B); conversation_id
    // is the fallback for a closed chat no longer in the live session map.
    const res = await fetch(API_BASE + `/api/project/${projectId}/conversation-pin`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ session_id: sessionId, conversation_id: cache.claudeSessionId || '', pinned: !isPinned })
    });
    if (res.status === 400) {
      if (typeof showToast === 'function') showToast('You can pin this chat once it has had its first reply.', 4000);
      return;
    }
    if (res.ok) {
      // Apply the server's authoritative result immediately so the marker +
      // re-sort flip without waiting on a fresh agent-status poll (refreshSilent
      // re-fetches /api/projects but NOT agent status).
      const data = await res.json().catch(() => ({}));
      if (agentStatusCache[sessionId]) agentStatusCache[sessionId].pinned = !!data.pinned;
      const p = (typeof allProjects !== 'undefined') ? allProjects.find(x => x.id === projectId) : null;
      if (p && Array.isArray(data.pinned_conversations)) p.pinned_conversations = data.pinned_conversations;
    }
    await refreshSilent();
  } catch(e) {}
}

async function setProjectModel(projectId, model) {
  const project = allProjects.find(p => p.id === projectId);
  const provider = project?.provider || _globalConfig.default_provider;
  return EnginePreferences.saveField(projectId, provider, 'model', model || null);
}

async function setProjectEffort(projectId, effort) {
  const project = allProjects.find(p => p.id === projectId);
  const provider = project?.provider || _globalConfig.default_provider;
  return EnginePreferences.saveField(projectId, provider, 'effort', effort || null);
}

async function setProjectProvider(projectId, provider) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  document.querySelectorAll('.modal-menu-sub.open').forEach(d => d.classList.remove('open'));
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ provider: provider })
    });
    if (r.ok) {
      showToast('Provider set to ' + provider);
    } else {
      showToast('Failed to set provider');
    }
    await refreshSilent();
  } catch(e) { showToast('Error: ' + e); }
}

async function setProjectStreamingMode(projectId, mode) {
  // '' clears the override (inherit global); 'a'/'b' pin an explicit mode.
  const value = mode === '' ? null : (mode === 'b');
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ use_streaming_agent: value })
    });
    if (await _projectWriteRefused(r, 'Failed to set process mode')) return;
    if (value === null) showToast('Process mode follows the global default');
    else showToast(value ? 'Mode B (persistent process) for new sessions' : 'Mode A (spawn per turn) for new sessions');
    await refreshSilent();
  } catch(e) { console.warn('[project] process-mode write failed:', e); }
}

let _emojiPickerProjectId = null;

function editProjectEmoji(projectId) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;
  _emojiPickerProjectId = projectId;
  const grid = document.getElementById('epk-grid');
  grid.innerHTML = PROJECT_EMOJI_GROUPS.map(([label, list]) => `
    <div class="epk-label">${label}</div>
    ${list.map(e => `<button type="button" class="epk-cell" onclick="pickEmoji('${e}')">${e}</button>`).join('')}`
  ).join('');
  grid.scrollTop = 0;
  document.getElementById('epk-clear-btn').onclick = () => pickEmoji('');
  document.getElementById('emoji-picker-overlay').classList.add('visible');
}

function closeEmojiPicker() {
  document.getElementById('emoji-picker-overlay').classList.remove('visible');
  _emojiPickerProjectId = null;
}

async function pickEmoji(emoji) {
  const projectId = _emojiPickerProjectId;
  closeEmojiPicker();
  if (!projectId) return;
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ emoji })
    });
    if (await _projectWriteRefused(r, 'Failed to set emoji')) return;
    await refreshSilent();
    // The picker may have been opened from the profile dialog — sync its emoji button.
    // The dialog stayed open underneath and the rebuild is from the saved
    // record, so what was typed in its fields is carried across it.
    if (_profileDialogProjectId === projectId) {
      const ids = ['pfd-path', 'pfd-character', 'pfd-key', 'pfd-desc'];
      const typed = ids.map(id => document.getElementById(id)?.value);
      _renderProfileDialog();
      ids.forEach((id, i) => { const el = document.getElementById(id); if (el && typed[i] != null) el.value = typed[i]; });
    }
  } catch(e) { console.warn('[project] emoji write failed:', e); }
}

async function generateProjectProfile(projectId, opts) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;
  const overwrite = !!(opts && opts.overwriteEmoji);
  showToast('Generating project profile...', 3000);
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}/generate_summary`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ overwrite_emoji: overwrite })
    });
    const data = await r.json();
    if (!r.ok || !data.ok) {
      showToast('Profile generation failed: ' + (data.error || r.status), 6000);
      return;
    }
    showToast(`Profile updated ${data.emoji || ''}`, 3000);
    await refreshSilent();
  } catch(e) {
    showToast('Profile generation failed: ' + e.message, 6000);
  }
}

// ── Edit Profile dialog (emoji + description + auto-generate in one place) ──
let _profileDialogProjectId = null;

function openProjectProfileDialog(projectId) {
  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;
  _profileDialogProjectId = projectId;
  _renderProfileDialog();
  document.getElementById('profile-dialog-overlay').classList.add('visible');
}

function closeProfileDialog() {
  document.getElementById('profile-dialog-overlay').classList.remove('visible');
  _profileDialogProjectId = null;
}

// Options for the project-default persona picker. Reuses the composer's
// character cache; kicking the lazy load here means opening this dialog on a
// project whose chat tab was never visited still lists the personas.
function _pfdCharacterOptions(p) {
  if (typeof window._ensureCharacters === 'function') window._ensureCharacters(p.id);
  const list = (window.characterCacheFor && window.characterCacheFor(p.id)) || [];
  return characterPickerOptions(list, p.default_character || '');
}

function _renderProfileDialog() {
  const p = allProjects.find(x => x.id === _profileDialogProjectId);
  const box = document.getElementById('profile-dialog-box');
  if (!p || !box) return;
  box.innerHTML = `
    <div class="mc-dialog-header">
      <span>Project profile</span>
      <button class="mc-dialog-close" onclick="closeProfileDialog()" title="Close">&#10005;</button>
    </div>
    <div class="settings-row">
      <div><div class="settings-label">Emoji</div><div class="settings-hint">Shown on the tile and modal</div></div>
      <button class="btn-dispatch" style="background:var(--surface3);border-color:var(--border2);color:var(--text);font-size:16px;min-width:48px" onclick="editProjectEmoji('${window.jsAttr(p.id)}')">${p.emoji ? esc(p.emoji) : 'Pick…'}</button>
    </div>
    <div class="settings-row" style="align-items:flex-start;flex-direction:column;gap:6px">
      <div><div class="settings-label">Folder</div><div class="settings-hint">Working directory the agent runs in — enables dispatch, skills, MCP</div></div>
      <div style="display:flex;width:100%;gap:6px;align-items:center">
        <input id="pfd-path" class="path-input" type="text" value="${esc(p.project_path || '')}"
          placeholder="No folder selected — click Browse, or type a path"
          onblur="saveProjectPath('${window.jsAttr(p.id)}',this)"
          onkeydown="if(event.key==='Enter'){this.blur()}"
          style="flex:1;box-sizing:border-box">
        <button class="btn-browse" onclick="openFolderPicker('${window.jsAttr(p.id)}')" title="Browse for folder">Browse…</button>
      </div>
    </div>
    <div class="settings-row">
      <div><div class="settings-label">Default agent type</div><div class="settings-hint">New chats start as this persona unless you pick another. Its pinned model/provider wins over the project's.</div></div>
      <select id="pfd-character" style="max-width:220px;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:6px 8px;font-size:12px">
        ${_pfdCharacterOptions(p)}
      </select>
    </div>
    ${checkinSettingsMarkup(p)}
    <div class="settings-row">
      <div><div class="settings-label">Backlog key</div><div class="settings-hint">Prefix for item handles &mdash; ${esc(p.backlog_key || 'MC')}-01, ${esc(p.backlog_key || 'MC')}-02. Must be unique across projects; blank re-derives it from the name.</div></div>
      <input id="pfd-key" type="text" maxlength="8" value="${esc(p.backlog_key || '')}"
        placeholder="auto" spellcheck="false"
        oninput="this.value=this.value.replace(/[^A-Za-z0-9]/g,'').toUpperCase()"
        style="width:88px;text-align:center;letter-spacing:1px;font-family:'JetBrains Mono',monospace;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:6px 8px;font-size:12px">
    </div>
    <div class="settings-row" style="align-items:flex-start;flex-direction:column;gap:6px">
      <div><div class="settings-label">Description</div><div class="settings-hint">What this project is — agents see this as context</div></div>
      <textarea id="pfd-desc" rows="4" style="width:100%;box-sizing:border-box;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:8px;font-size:12px;font-family:inherit;resize:vertical">${esc(p.description || '')}</textarea>
    </div>
    <div class="settings-row">
      <div><div class="settings-label">Auto-generate</div><div class="settings-hint">Agent writes the summary + emoji from the project files</div></div>
      <button class="btn-dispatch" style="background:var(--surface3);border-color:var(--border2);color:var(--text);display:inline-flex;align-items:center;gap:6px;justify-content:center" onclick="closeProfileDialog();generateProjectProfile('${window.jsAttr(p.id)}')"><svg class="menu-svg"><use href="#ic-sparkle"/></svg> ${p.summary ? 'Regenerate' : 'Generate'}</button>
    </div>
    <div class="mc-dialog-footer">
      <button class="btn-dispatch" style="background:var(--surface3);border-color:var(--border2);color:var(--text)" onclick="closeProfileDialog()">Cancel</button>
      <button class="btn-add" data-pfd-action="save" onclick="saveProfileDialog()">Save</button>
    </div>`;
  bindCheckinSettings(p, box);
}

async function saveProfileDialog() {
  const projectId = _profileDialogProjectId;
  const ta = document.getElementById('pfd-desc');
  const keyEl = document.getElementById('pfd-key');
  const description = ta ? ta.value : null;
  const p = allProjects.find(x => x.id === projectId);
  // Only send the key when it actually changed. Re-sending the current value
  // would trip the uniqueness check against the project's own key on any
  // future tightening, and an unchanged field shouldn't be a write at all.
  const key = keyEl ? keyEl.value.trim().toUpperCase() : null;
  const keyChanged = key !== null && key !== ((p && p.backlog_key) || '');
  const charEl = document.getElementById('pfd-character');
  const character = charEl ? charEl.value : null;
  const charChanged = character !== null && character !== ((p && p.default_character) || '');
  const checkin = checkinChanges(p || {});
  if (checkin === null) return;
  closeProfileDialog();
  if (!projectId || description === null) return;
  const body = { description, ...checkin };
  if (keyChanged) body.backlog_key = key;
  if (charChanged) body.default_character = character;
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    if (!r.ok) {
      // A rejected key is the whole reason this can fail — say which, rather
      // than closing the dialog on a silently unsaved change.
      const d = await r.json().catch(() => ({}));
      showToast(d.error || `Save failed (${r.status})`, 6000);
    }
    await refreshSilent();
    // Item keys are re-stamped by the backlog route, so pull the fresh list.
    if (keyChanged && typeof refreshProjectBacklog === 'function') {
      try { await refreshProjectBacklog(projectId); } catch (e) {}
    }
  } catch(e) {}
}

// ── Agent Settings dialog (per-project overrides of the global agent config) ──
const MC_MODEL_CHOICES = [
  ['', 'Default (global)'],
  ['claude-fable-5-2', 'Fable 5.2'],
  ['claude-fable-5-1', 'Fable 5.1'],
  ['claude-fable-5', 'Fable 5'],
  ['claude-sonnet-5-6', 'Sonnet 5.6'],
  ['claude-sonnet-5-5', 'Sonnet 5.5'],
  ['claude-sonnet-5', 'Sonnet 5'],
  ['claude-opus-5-6', 'Opus 5.6'],
  ['claude-opus-5-5', 'Opus 5.5'],
  ['claude-opus-5', 'Opus 5'],
  ['claude-haiku-5-5', 'Haiku 5.5'],
  ['claude-haiku-4-5-20251001', 'Haiku 4.5'],
];
const MC_EFFORT_CHOICES = [
  ['', 'Default (global)'], ['low', 'Low'], ['medium', 'Medium'],
  ['high', 'High'], ['xhigh', 'Extra high'], ['max', 'Max'],
];

// Retired model ids: no longer offered in any picker, but still need a friendly
// label — an existing project/conversation may be pinned to one, and showing the
// raw `claude-opus-4-8` id in the badge reads like a bug. Lookup-only.
const MC_LEGACY_MODEL_LABELS = {
  'claude-opus-4-8': 'Opus 4.8',
  'claude-opus-4-6': 'Opus 4.6',
  'claude-sonnet-4-6': 'Sonnet 4.6',
  'claude-sonnet-4-5-20250929': 'Sonnet 4.5',
};

function _modelShortLabel(id) {
  const m = MC_MODEL_CHOICES.find(c => c[0] === id);
  if (m) return m[1];
  // The server's list also holds models Claude Code learned about after this
  // page was written.
  for (const rec of window._agentProvidersList?.() || []) {
    const hit = (rec.models || []).find(x => x.id === id);
    if (hit) return hit.label || id;
  }
  return MC_LEGACY_MODEL_LABELS[id] || id;
}
// Cross-module: the composer's Model picker (conversation.js) reuses this list —
// single source of truth for the model ids/labels.
window.MC_MODEL_CHOICES = MC_MODEL_CHOICES;
// Same reason, for the retired ids: the workflow builder needs to tell a
// still-valid legacy pin apart from a genuinely unknown one before it
// warns that a provider "no longer lists" a model (workflow-builder.js
// _wfModelUnknown). Modules don't share top-level consts.
window.MC_LEGACY_MODEL_LABELS = MC_LEGACY_MODEL_LABELS;
// Same reason: the persona editor (claydo.js) builds an effort picker and
// cannot see a module-scoped const.
window.MC_EFFORT_CHOICES = MC_EFFORT_CHOICES;

let _agentSettingsProjectId = null;

async function openAgentSettingsDialog(projectId) {
  _agentSettingsProjectId = projectId;
  return window.EnginePreferences.openProject(projectId);
}

function closeAgentSettingsDialog() {
  window.EnginePreferences?.dismissProject();
  document.getElementById('agent-settings-overlay').classList.remove('visible');
  _agentSettingsProjectId = null;
}

function _renderAgentSettingsDialog() {
  if (_agentSettingsProjectId) return window.EnginePreferences.openProject(_agentSettingsProjectId);
}

// Selects apply immediately (same as the old menu pickers did); the re-render
// keeps the dialog in sync with the refreshed project record.
async function _agentSettingsSet(field, value) {
  const projectId = _agentSettingsProjectId;
  if (!projectId) return;
  if (field === 'agent_model') await setProjectModel(projectId, value);
  else if (field === 'agent_effort') await setProjectEffort(projectId, value);
  else if (field === 'provider') await setProjectProvider(projectId, value);
  else if (field === 'use_streaming_agent') await setProjectStreamingMode(projectId, value);
  _renderAgentSettingsDialog();
}

async function deleteProject(projectId) {
  document.querySelectorAll('.modal-menu-dropdown.open').forEach(d => d.classList.remove('open'));
  const p = allProjects.find(x => x.id === projectId);
  const name = p ? (p.name || p.id) : projectId;
  if (!confirm(`Delete project "${name}"?\n\nThis permanently removes it from Clayrune, with its backlog, settings and run history.\n\nIts folder and its Claude and Codex chats stay on this computer.`)) return;
  try {
    const r = await fetch(API_BASE + `/api/project/${projectId}`, { method: 'DELETE' });
    if (r.ok) {
      closeModalById(projectId);
      await refreshSilent();
    } else {
      alert('Failed to delete project.');
    }
  } catch(e) { alert('Failed to delete project.'); }
}

function minimizeModal(modalId) {
  const entry = openModals.get(modalId);
  if (!entry) return;
  window.GroupedSideMenu?.detachSubmenuScreen(modalId);
  entry.minimized = true;
  entry.savedScrollTop = entry.element.querySelector('.modal-scroll-body')?.scrollTop || 0;
  entry.element.classList.add('minimized');
  window._syncMaximizedBodyClass && window._syncMaximizedBodyClass();

  const tray = document.getElementById('minimized-tray');
  const p = entry.projectId ? allProjects.find(x => x.id === entry.projectId) : null;
  const name = p ? (p.name || p.id) : entry.title || modalId.replace(/^__/, '').replace(/_/g, ' ');
  const statusColor = p ? getStatusColor(p.status) : 'var(--text-faint)';

  const chipEl = document.createElement('div');
  chipEl.className = 'minimized-chip';
  chipEl.id = 'chip-' + modalId;
  chipEl.innerHTML = `
    <span class="chip-status" style="background:${statusColor}"></span>
    <span>${esc(name)}</span>
    <span class="chip-close" onclick="event.stopPropagation(); closeModalById('${esc(modalId)}')" title="Close">&#10005;</span>`;
  chipEl.addEventListener('click', (e) => {
    if (e.target.closest('.chip-close')) return;
    window.GroupedSideMenu?.leaveSubmenu();
    restoreModal(modalId);
  });
  tray.appendChild(chipEl);

  if (focusedModalId === modalId) {
    focusedModalId = null;
    let topId = null, topZ = 0;
    for (const [id, e] of openModals) {
      if (!e.minimized && e.zIndex > topZ) { topZ = e.zIndex; topId = id; }
    }
    if (topId) focusModal(topId);
  }
  _saveOpenModalsSnapshot();
  window.GroupedSideMenu?.syncActive();
}

function showDesktop() {
  for (const [modalId, entry] of openModals) {
    if (!entry.minimized) minimizeModal(modalId);
  }
}
function toggleCommandPalette() {
  cmdPaletteOpen = !cmdPaletteOpen;
  const overlay = document.getElementById('cmd-overlay');
  if (!overlay) return;
  overlay.classList.toggle('visible', cmdPaletteOpen);
  if (cmdPaletteOpen) {
    const inp = document.getElementById('cmd-input');
    if (inp) { inp.value = ''; setTimeout(() => inp.focus(), 100); }
    cmdSelectedIndex = 0;
    renderCommandResults('');
  }
}

function renderCommandResults(query) {
  const results = [];
  const q = query.toLowerCase();

  // Projects group
  const matchingProjects = allProjects.filter(p => !isIncognitoProject(p) && (!q || (p.name||p.id).toLowerCase().includes(q)));
  if (matchingProjects.length) {
    results.push({ type: 'group', label: 'Projects' });
    matchingProjects.forEach(p => results.push({
      type: 'item', icon: '&#x25CF;', text: `Open ${p.name||p.id}`,
      hint: p.status, action: () => { toggleCommandPalette(); openProjectModal(p.id); }
    }));
  }

  // Actions group
  const actions = [
    { text: 'New Project', icon: '<svg class="menu-svg"><use href="#ic-plus"/></svg>', action: () => { toggleCommandPalette(); openNewProjectForm(); } },
    { text: 'Bring in projects', terms: ['Import existing projects'], icon: '<svg class="menu-svg"><use href="#ic-download"/></svg>', action: () => { toggleCommandPalette(); openClaudeImport(); } },
    { text: 'Open Incognito', icon: '<svg class="menu-svg"><use href="#ic-incognito"/></svg>', action: () => { toggleCommandPalette(); openIncognito(); } },
    { text: 'Open Scheduler', icon: '<svg class="menu-svg"><use href="#ic-automation"/></svg>', action: () => { toggleCommandPalette(); openScheduler(); } },
    { text: 'Settings', icon: '<svg class="menu-svg"><use href="#ic-settings"/></svg>', action: () => { toggleCommandPalette(); openSettings(); } },
    { text: 'Shared Rules', icon: '<svg class="menu-svg"><use href="#ic-rules"/></svg>', action: () => { toggleCommandPalette(); openSharedRulesEditor(); } },
    { text: 'Processes', icon: '<svg class="menu-svg"><use href="#ic-processes"/></svg>', action: () => { toggleCommandPalette(); openProcessManager(); } },
    { text: 'Minimize All', icon: '<svg class="menu-svg"><use href="#ic-minimize-all"/></svg>', action: () => { toggleCommandPalette(); showDesktop(); } },
    { text: 'Take Tour', icon: '?', action: () => { toggleCommandPalette(); startTourOrSetup(); } },
    { text: 'Learn with Claydo', icon: '<svg class="menu-svg"><use href="#ic-learn"/></svg>', action: () => { toggleCommandPalette(); openLearn(); } },
  ];
  const grouped = window.GroupedSideMenu?.enabled();
  const available = grouped ? [
    ...window.GroupedSideMenu.paletteActions(toggleCommandPalette),
    ...actions.filter(a => a.text === 'Minimize All' || a.text === 'Take Tour'),
  ] : actions;
  const matchingActions = available.filter(a => !q || [a.text, ...(a.terms || [])].some(t => t.toLowerCase().includes(q)));
  if (matchingActions.length) {
    results.push({ type: 'group', label: 'Actions' });
    matchingActions.forEach(a => results.push({ type: 'item', ...a }));
  }

  // View group
  const views = [
    { text: 'Grid View', icon: '<svg class="menu-svg"><use href="#ic-dashboard"/></svg>', action: () => { toggleCommandPalette(); setView('grid'); } },
    { text: 'List View', icon: '<svg class="menu-svg"><use href="#ic-list"/></svg>', action: () => { toggleCommandPalette(); setView('list'); } },
    { text: 'Toggle Compact', icon: '<svg class="menu-svg"><use href="#ic-advanced"/></svg>', action: () => { toggleCommandPalette(); toggleDensity(); } },
    { text: 'Toggle Feed', icon: '<svg class="menu-svg"><use href="#ic-feed"/></svg>', action: () => { toggleCommandPalette(); toggleFeed(); } },
  ];
  const matchingViews = views.filter(v => !q || v.text.toLowerCase().includes(q));
  if (matchingViews.length) {
    results.push({ type: 'group', label: 'View' });
    matchingViews.forEach(v => results.push({ type: 'item', ...v }));
  }

  // Render
  const container = document.getElementById('cmd-results');
  if (!container) return;
  const items = results.filter(r => r.type === 'item');
  if (cmdSelectedIndex >= items.length) cmdSelectedIndex = Math.max(0, items.length - 1);
  let itemIdx = 0;
  container.innerHTML = results.map(r => {
    if (r.type === 'group') return `<div class="cmd-group-label">${r.label}</div>`;
    const selected = itemIdx === cmdSelectedIndex ? ' selected' : '';
    const html = `<div class="cmd-item${selected}" data-idx="${itemIdx}">
      <span class="ci-icon">${r.icon}</span>
      <span class="ci-text">${esc(r.text)}</span>
      ${r.hint ? `<span class="ci-hint">${esc(r.hint)}</span>` : ''}
    </div>`;
    itemIdx++;
    return html;
  }).join('');

  // Store actions for keyboard execution
  window._cmdActions = items.map(r => r.action);

  // Click handlers
  container.querySelectorAll('.cmd-item').forEach(el => {
    el.addEventListener('click', () => {
      const idx = parseInt(el.dataset.idx);
      const action = window._cmdActions[idx];
      if (action) action();
    });
  });
}

function restoreModal(modalId) {
  const entry = openModals.get(modalId);
  if (!entry) return;
  entry.minimized = false;
  entry.element.classList.remove('minimized');
  window._syncMaximizedBodyClass && window._syncMaximizedBodyClass();
  const chip = document.getElementById('chip-' + modalId);
  if (chip) chip.remove();
  if (entry.projectId && !modalId.startsWith('__hivemind_')) refreshModalById(modalId);
  const scrollBody = entry.element.querySelector('.modal-scroll-body');
  if (scrollBody && entry.savedScrollTop) scrollBody.scrollTop = entry.savedScrollTop;
  focusModal(modalId);
  _saveOpenModalsSnapshot();
}


// ── Pop out a conversation into its own window ──────────────────────────────
// The chat header's "Pop Out" button. The popped window is this same SPA loaded
// as `/?popout=1&p=<project>&s=<session>` (the early script in index.html flips
// the page into chat-only mode; bootPopoutChat below is its boot path).
//
// Slots: every popped window is one more live connection on the origin, and
// Chromium allows 6 per origin, so the SERVER keeps a registry capped at 4
// (mc/blueprints/popout_routes.py). We claim a slot before opening; the popped
// window re-claims on a heartbeat and releases on pagehide.
const POPOUT_WINDOW_FEATURES = 'popup=yes,width=1000,height=860';
const POPOUT_HEARTBEAT_MS = 15000;

// No window opened. Learn's chat lesson says so instead of waiting for one.
function _popoutBlocked(sid) {
  window.dispatchEvent(new CustomEvent('clayrune:popout-blocked', { detail: { sid } }));
}

function _popoutUrl(pid, sid) {
  const u = new URL(location.href);
  u.search = ''; u.hash = '';
  u.searchParams.set('popout', '1');
  u.searchParams.set('p', pid);
  u.searchParams.set('s', sid);
  return u.toString();
}

function _popoutWindowName(sid) {
  return 'mc_popout_' + String(sid).replace(/[^A-Za-z0-9_]/g, '_');
}

// The frozen desktop app (pywebview) exposes this via app.py's js_api. It is how
// a second window opens there: WKWebView swallows script window.open.
function _popoutBridge() {
  const api = window.pywebview && window.pywebview.api;
  return api && typeof api.open_chat_window === 'function' ? api : null;
}

function _popoutTitle(pid, sid) {
  const p = (typeof allProjects !== 'undefined' ? allProjects : []).find(x => x.id === pid);
  const c = agentStatusCache[sid];
  const task = c && c.task ? String(c.task).replace(/\s+/g, ' ').trim().slice(0, 60) : '';
  return [p && p.name, task].filter(Boolean).join(' · ') || 'Clayrune chat';
}

async function _popoutSlot(path, sid) {
  const r = await fetch(API_BASE + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sid }),
  });
  let body = {};
  try { body = await r.json(); } catch (_) {}
  return { status: r.status, body };
}

async function popOutChat(pid, sid) {
  if (!pid || !sid) return;
  const bridge = _popoutBridge();
  let win = null;
  let fresh = false;
  if (!bridge) {
    // Open inside the click, before any await: popup blockers only honour a
    // window.open made in the user gesture. '' + a per-session name returns the
    // EXISTING window for that conversation untouched (so a second click focuses
    // it instead of reloading it), or a new blank one we then point at the chat.
    win = window.open('', _popoutWindowName(sid), POPOUT_WINDOW_FEATURES);
    if (!win) {
      _popoutBlocked(sid);
      showToast('The browser blocked the pop-out window. Allow pop-ups for this site, then try again.', 6000);
      return;
    }
    try { fresh = win.location.href === 'about:blank'; } catch (_) { fresh = false; }
  }
  const dropFresh = () => { if (fresh && win) { try { win.close(); } catch (_) {} } };
  let claim;
  try {
    claim = await _popoutSlot('/api/popout/claim', sid);
  } catch (e) {
    dropFresh();
    showToast('Could not reach the server to open a pop-out window.', 5000);
    return;
  }
  if (claim.status === 409) {
    dropFresh();
    showToast(claim.body.message || 'Too many pop-out windows are open. Close one to pop out another.', 6000);
    return;
  }
  if (claim.status !== 200) {
    dropFresh();
    showToast('Could not open the pop-out window.', 5000);
    return;
  }
  if (bridge) {
    let res = null;
    try { res = await bridge.open_chat_window(pid, sid, _popoutTitle(pid, sid)); } catch (_) {}
    if (!res || !res.ok) {
      _popoutSlot('/api/popout/release', sid).catch(() => {});
      _popoutBlocked(sid);
      showToast('Could not open the pop-out window.', 5000);
    }
    return;
  }
  if (fresh) win.location.href = _popoutUrl(pid, sid);
  else { try { win.focus(); } catch (_) {} }
}

// Boot path of a popped window (called from index.html's boot continuation when
// window.__mcPopout is set): take the slot, show the one conversation, keep the
// slot alive, give it back when the window goes away.
async function bootPopoutChat() {
  const { pid, sid } = window.__mcPopout;
  const say = (msg) => {
    document.body.innerHTML = '<div style="position:fixed;inset:0;display:flex;align-items:center;'
      + 'justify-content:center;padding:24px;text-align:center;font:14px Inter,system-ui,sans-serif;'
      + 'color:var(--text-dim,#8a7560);background:var(--bg,#fdfaf6)">' + esc(msg) + '</div>';
  };
  // Learn's practice gets this window into practice before the project is read.
  if (window.beforePopoutChat) await window.beforePopoutChat();
  try {
    const claim = await _popoutSlot('/api/popout/claim', sid);
    if (claim.status === 409) { say(claim.body.message || 'Too many pop-out windows are open.'); return; }
  } catch (_) { /* server unreachable: the project fetch just succeeded, let the chat try */ }
  if (!allProjects.some(p => p.id === pid)) { say('This conversation’s project no longer exists.'); return; }
  const beat = () => {
    _popoutSlot('/api/popout/claim', sid).catch(() => {});
    document.title = _popoutTitle(pid, sid);
  };
  setInterval(beat, POPOUT_HEARTBEAT_MS);
  // A window left minimized has its timers throttled hard; re-claim the moment it is looked at.
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') beat(); });
  window.addEventListener('pagehide', () => {
    try {
      navigator.sendBeacon(API_BASE + '/api/popout/release',
        new Blob([JSON.stringify({ session_id: sid })], { type: 'application/json' }));
    } catch (_) {}
  });
  await openProjectAtSession(pid, sid);
  document.title = _popoutTitle(pid, sid);
}

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window._flushModalPrefs = _flushModalPrefs;
window._getModalZoom = _getModalZoom;
window._setModalZoom = _setModalZoom;
window._getModalPref = _getModalPref;
window._setModalPref = _setModalPref;
window._saveOpenModalsSnapshot = _saveOpenModalsSnapshot;
window._loadOpenModalsSnapshot = _loadOpenModalsSnapshot;
window.centerModalElement = centerModalElement;
window._positionSettingsModal = _positionSettingsModal;
window.focusModal = focusModal;
window._handleDeepLinkFromUrl = _handleDeepLinkFromUrl;
window.openProjectModal = openProjectModal;
window.openProjectAtSession = openProjectAtSession;
window.popOutChat = popOutChat;
window.bootPopoutChat = bootPopoutChat;
window.closeModalById = closeModalById;
window.toggleModalMenu = toggleModalMenu;
window.toggleModalMenuSub = toggleModalMenuSub;
window.toggleModalMenuAdvanced = toggleModalMenuAdvanced;
window.setProjectStatus = setProjectStatus;
window.setProjectColor = setProjectColor;
window.togglePinConversationSession = togglePinConversationSession;
window.setProjectModel = setProjectModel;
window.setProjectEffort = setProjectEffort;
window.setProjectProvider = setProjectProvider;
window.setProjectStreamingMode = setProjectStreamingMode;
window.editProjectEmoji = editProjectEmoji;
window.closeEmojiPicker = closeEmojiPicker;
window.generateProjectProfile = generateProjectProfile;
window.openProjectProfileDialog = openProjectProfileDialog;
window.closeProfileDialog = closeProfileDialog;
window.saveProfileDialog = saveProfileDialog;
window.openAgentSettingsDialog = openAgentSettingsDialog;
window.closeAgentSettingsDialog = closeAgentSettingsDialog;
window._agentSettingsSet = _agentSettingsSet;
window._modelShortLabel = _modelShortLabel;
window.deleteProject = deleteProject;
window.minimizeModal = minimizeModal;
window.showDesktop = showDesktop;
window.toggleCommandPalette = toggleCommandPalette;
window.renderCommandResults = renderCommandResults;
window.restoreModal = restoreModal;
window.pickEmoji = pickEmoji;
