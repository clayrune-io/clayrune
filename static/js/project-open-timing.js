// Keep the timing probe independent of project and conversation rendering.
const ENDPOINT = '/api/project-open-timing';
const WINDOW_MS = 30_000;
const RESOURCE_LIMIT = 256;
const DEVICE_KEY = 'mc_project_open_timing_device';
const PROJECT_ROUTES = new Set([
  'agent', 'agent-log', 'backlog', 'conversations', 'documents', 'hivemind',
  'memory', 'preferences', 'session', 'social', 'terminal', 'topics', 'transcript',
  'workflows',
]);
const GLOBAL_ROUTES = new Set([
  'activity', 'agent', 'characters', 'config', 'domains', 'engine', 'floor',
  'health', 'hivemind', 'processes', 'projects', 'remote', 'schedules',
  'settings', 'system', 'test-runs', 'version',
]);
let deviceId;

function browserDevice() {
  if (!deviceId) {
    const saved = localStorage.getItem(DEVICE_KEY);
    if (/^[a-f0-9]{32}$/.test(saved || '')) {
      deviceId = saved;
    } else {
      deviceId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        byte => byte.toString(16).padStart(2, '0')).join('');
      localStorage.setItem(DEVICE_KEY, deviceId);
    }
  }
  return deviceId;
}

function routeName(path) {
  const [, , group, , projectRoute, detail] = path.split('/');
  if (group === 'project') {
    if (!projectRoute) return '/api/project/:project';
    if (!PROJECT_ROUTES.has(projectRoute)) return '/api/project/:project/*';
    const knownDetail = (projectRoute === 'agent' && (detail === 'status' || detail === 'log'))
      || (projectRoute === 'terminal' && detail === 'status');
    const suffix = knownDetail ? '/' + detail : '';
    return '/api/project/:project/' + projectRoute + suffix;
  }
  return GLOBAL_ROUTES.has(group) ? '/api/' + group : '/api/*';
}

function collect(projectId, start) {
  const device = browserDevice();
  const viewportWidth = window.innerWidth;
  const apk = window.__clayruneAPK?.version;
  const apkVersion = /^[0-9][\w.+-]{0,39}$/.test(String(apk)) ? String(apk) : null;
  const resources = [];
  let omitted = 0;
  let bodyMs = null;
  let chatListMs = null;
  let firstChatRowMs = null;
  // Why no row was timed: a chat on screen (`chatViewMs`), a list that has no
  // conversation rows (`listMode` topics or channel), or neither (never came).
  let chatViewMs = null;
  let listMode = null;
  let frame;
  let timer;
  let domObserver;

  function addResources(entries, end) {
    for (const entry of entries) {
      if (entry.startTime < start || entry.responseEnd < entry.startTime
          || entry.responseEnd > end) continue;
      if (!entry.name.startsWith(location.origin + '/api/')) continue;
      const path = new URL(entry.name).pathname;
      if (path === ENDPOINT) continue;
      if (resources.length === RESOURCE_LIMIT) {
        omitted++;
        continue;
      }
      resources.push([
        routeName(path),
        Math.round(entry.startTime - start),
        entry.responseStart ? Math.round(entry.responseStart - entry.startTime) : null,
        Math.round(entry.responseEnd - start),
        entry.transferSize,
        /^[\w/.-]{0,24}$/.test(entry.nextHopProtocol) ? entry.nextHopProtocol : '',
      ]);
    }
  }

  const resourceObserver = new PerformanceObserver(list => {
    addResources(list.getEntries(), start + WINDOW_MS);
  });
  resourceObserver.observe({ type: 'resource', buffered: true });

  function finish(event) {
    const end = event?.type === 'pagehide' ? Math.min(start + WINDOW_MS, performance.now()) : start + WINDOW_MS;
    const elapsed = Math.round(end - start);
    addResources(resourceObserver.takeRecords(), end);
    resourceObserver.disconnect();
    domObserver?.disconnect();
    cancelAnimationFrame(frame);
    clearTimeout(timer);
    window.removeEventListener('pagehide', finish);
    if (_globalConfig?.project_open_timing_enabled === false) return;
    resources.sort((a, b) => a[1] - b[1]);
    fetch(ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      keepalive: true,
      body: JSON.stringify({
        device_id: device, project_id: projectId,
        opened_at_ms: Math.round(performance.timeOrigin + start),
        viewport_width: viewportWidth, apk_version: apkVersion,
        body_ms: bodyMs, chat_list_ms: chatListMs, first_chat_row_ms: firstChatRowMs,
        chat_view_ms: chatViewMs, list_mode: listMode,
        window_ms: elapsed, resources, resources_omitted: omitted,
      }),
    }).then(response => {
      if (!response.ok) console.debug('Project open timing POST returned', response.status);
    }).catch(error => console.debug('Project open timing could not be sent', error));
  }

  function watchRender() {
    if (frame !== undefined) return;
    frame = requestAnimationFrame(() => {
      frame = undefined;
      const elapsed = Math.round(performance.now() - start);
      if (elapsed > WINDOW_MS) return;
      const body = modal.querySelector('.modal-scroll-body');
      if (body?.getClientRects().length) bodyMs ??= elapsed;
      const list = body?.querySelector('.conv-list-scroll, .agent-rail-list');
      if (body?.querySelector('.agent-chat')?.getClientRects().length) chatViewMs ??= elapsed;
      if (list?.getClientRects().length) {
        chatListMs ??= elapsed;
        listMode = list.classList.contains('mconv-topics') ? 'topics'
          : list.classList.contains('mconv-channel') ? 'channel' : 'chats';
        const row = list.querySelector('.conv-row:not(.conv-hidden):not(.channel-row)');
        if (row?.getClientRects().length) firstChatRowMs ??= elapsed;
      }
      if (bodyMs !== null && firstChatRowMs !== null) domObserver.disconnect();
    });
  }

  const modal = openModals.get(projectId)?.element;
  if (modal) {
    domObserver = new MutationObserver(watchRender);
    domObserver.observe(modal, { childList: true, subtree: true, attributes: true,
      attributeFilter: ['class', 'style'] });
    watchRender();
  }
  timer = setTimeout(finish, Math.max(0, Math.ceil(start + WINDOW_MS - performance.now())));
  window.addEventListener('pagehide', finish, { once: true });
}

// The modal manager calls this once before constructing a fresh project window.
// Watch through that existing seam so deep links and boot-restored windows are
// captured along with taps, without changing the conversation or modal modules.
const markSeen = window.markProjectSeen;
window.markProjectSeen = function (projectId) {
  const start = performance.now();
  const result = markSeen(projectId);
  if (!openModals.has(projectId) && projectId !== '_incognito'
      && _globalConfig?.project_open_timing_enabled !== false
      && window.PerformanceObserver?.supportedEntryTypes?.includes('resource')) {
    queueMicrotask(() => {
      if (!openModals.has(projectId)) return;
      try {
        collect(projectId, start);
      } catch (error) {
        console.debug('Project open timing could not start', error);
      }
    });
  }
  return result;
};
