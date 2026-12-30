// Keep paged rows apart from the recent-chat caches. Neither polling nor
// switching apps discards a page the reader already loaded.
const projects = new Map();

const providerOf = row => row.provider || 'claude';
const historyRowKey = row => row.claude_session_id ? 'claude:' + row.claude_session_id
  : row.mc_session_id ? 'mc:' + row.mc_session_id
  : providerOf(row) + ':' + row.provider_session_id;
const ids = row => [row.claude_session_id, row.mc_session_id, row.provider_session_id,
  ...(row.rolled_from || [])];

function merge(recent, older) {
  const rows = [...recent, ...older];
  const predecessors = new Set(rows.flatMap(row => row.rolled_from || []));
  const seen = new Set();
  return rows.filter(row => {
    const identity = historyRowKey(row);
    if (seen.has(identity) || predecessors.has(row.claude_session_id)) return false;
    seen.add(identity);
    return true;
  });
}

function stateFor(projectId) {
  if (!projects.has(projectId)) {
    projects.set(projectId, { provider: '', apps: null, menu: false, catalog: '',
      pages: new Map(), removed: new Set() });
  }
  return projects.get(projectId);
}

function pageFor(state, provider = state.provider) {
  if (!state.pages.has(provider)) {
    state.pages.set(provider, { rows: [], cursor: undefined, busy: false, failed: false });
  }
  return state.pages.get(provider);
}

function allowed(state, row) {
  return !row.off_record && !row.incognito && !row.redacted
    && !ids(row).some(id => state.removed.has(id));
}

export function findOlderConversation(projectId, match) {
  const state = projects.get(projectId);
  if (!state) return undefined;
  for (const page of state.pages.values()) {
    const row = page.rows.find(row => allowed(state, row) && match(row));
    if (row) return row;
  }
}

export function removeOlderConversation(projectId, id) {
  const state = projects.get(projectId);
  if (!state || !id) return;
  const row = findOlderConversation(projectId, row => ids(row).includes(id));
  for (const alias of row ? ids(row) : [id]) if (alias) state.removed.add(alias);
}

export function restoreOlderConversations(projectId, unmarkedIds) {
  const removed = projects.get(projectId)?.removed;
  for (const id of unmarkedIds || []) removed?.delete(id);
}

export function createOlderChats({ recentRows, visible, refresh, appName }) {
  const button = (action, label, attrs = '') =>
    `<button type="button" data-older-action="${action}" ${attrs}>${esc(label)}</button>`;
  const root = projectId => Array.from(document.querySelectorAll('[data-older-project]'))
    .find(el => el.dataset.olderProject === projectId);

  function repaint(projectId, resetScroll = false) {
    refresh(projectId);
    if (resetScroll) queueMicrotask(() => {
      const list = root(projectId)?.closest('.modal-window')
        ?.querySelector('.agent-rail-list, .conv-list-scroll');
      if (list) list.scrollTop = 0;
    });
  }

  async function requestPage(projectId, query) {
    const response = await fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/conversation-pages?${query}`);
    if (response.status === 410) return null;
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (!Array.isArray(data.rows) || !(data.next_cursor === null || Array.isArray(data.next_cursor))) {
      throw new Error('Expected chat page');
    }
    return data;
  }

  function rowsFor(projectId, recent, provider, rows, state) {
    const onRecord = row => allowed(state, row) && visible(projectId, row);
    if (!provider) return merge(recent, rows.filter(onRecord));
    const freshest = new Map(recent.map(row => [historyRowKey(row), row]));
    return rows.map(row => freshest.get(historyRowKey(row)) || row)
      .filter(row => providerOf(row) === provider && onRecord(row));
  }

  async function load(projectId) {
    const state = stateFor(projectId);
    const provider = state.provider;
    const page = pageFor(state);
    if (page.busy || page.cursor === null) return;
    page.busy = true;
    page.failed = false;
    repaint(projectId);
    let cursor = page.cursor;
    let rows = page.rows;
    let restarted = false;
    try {
      const recent = recentRows(projectId);
      const displayed = new Set(rowsFor(projectId, recent, provider, rows, state).map(historyRowKey));
      // The regular list can already include older agent-log rows. Walk past
      // duplicates and hidden rows until the click adds something or reaches the end.
      for (;;) {
        const query = new URLSearchParams({ limit: '20', provider });
        if (cursor) query.set('cursor', JSON.stringify(cursor));
        const result = await requestPage(projectId, query);
        if (!result) {
          if (restarted) throw new Error('Chat page expired');
          restarted = true;
          cursor = undefined;
          continue;
        }
        if (result.apps) state.apps = result.apps;
        rows = merge(rows, result.rows);
        cursor = result.next_cursor;
        if (!cursor || rowsFor(projectId, recent, provider, rows, state)
          .some(row => !displayed.has(historyRowKey(row)))) break;
      }
      page.rows = rows;
      page.cursor = cursor;
    } catch (error) {
      console.warn('[Clayrune] Older chats could not load:', error);
      page.failed = true;
    } finally {
      page.busy = false;
      repaint(projectId);
    }
  }

  async function loadApps(projectId, state) {
    state.catalog = 'loading';
    repaint(projectId);
    try {
      const result = await requestPage(projectId, new URLSearchParams({ apps: '1' }));
      if (!Array.isArray(result?.apps)) throw new Error('Expected chat apps');
      state.apps = result.apps;
      state.catalog = '';
    } catch (error) {
      console.warn('[Clayrune] Chat apps could not load:', error);
      state.catalog = 'failed';
    }
    repaint(projectId);
  }

  document.addEventListener('click', event => {
    const control = event.target.closest?.('[data-older-action]');
    const projectId = control?.closest('[data-older-project]')?.dataset.olderProject;
    if (!projectId) return;
    const state = stateFor(projectId);
    switch (control.dataset.olderAction) {
      case 'more':
        void load(projectId);
        break;
      case 'apps':
        state.menu = !state.menu;
        if (state.menu && !state.apps && state.catalog !== 'loading') void loadApps(projectId, state);
        else repaint(projectId);
        break;
      case 'retry-apps':
        void loadApps(projectId, state);
        break;
      case 'select':
        state.provider = control.dataset.app || '';
        state.menu = false;
        repaint(projectId, true);
        if (state.provider && pageFor(state).cursor === undefined) void load(projectId);
        break;
    }
  });

  return {
    rows(projectId, recent) {
      const state = projects.get(projectId);
      const page = state?.pages.get(state.provider);
      return page ? rowsFor(projectId, recent, state.provider, page.rows, state) : recent;
    },
    provider: projectId => projects.get(projectId)?.provider || '',
    filter(projectId) {
      if (projectId === '_incognito') return '';
      const state = projects.get(projectId);
      const provider = state?.provider || '';
      const menu = state?.menu;
      let choices = '';
      if (menu) {
        if (state.catalog === 'loading') choices = '<span role="status">Loading apps…</span>';
        else if (state.catalog === 'failed') choices = '<span role="status">Could not load apps.</span>'
          + button('retry-apps', 'Retry');
        else if (provider || state.apps?.length > 1) choices = ['', ...(state.apps || [])].map(app =>
          button('select', app ? appName(app) : 'All apps',
            `data-app="${esc(app)}" aria-pressed="${app === provider}"`)).join('');
        else choices = state.apps?.length === 1
          ? '<span role="status">Only one app has chats here.</span>'
          : '<span role="status">No apps have chats here yet.</span>';
      }
      return `<div class="chat-app-filter" data-older-project="${esc(projectId)}">
        ${button('apps', provider ? appName(provider) : 'All apps',
          `aria-expanded="${!!menu}" aria-label="Filter by app, ${esc(provider ? appName(provider) : 'All apps')}"`)}
        ${menu ? `<div class="chat-app-choices">${choices}</div>` : ''}
      </div>`;
    },
    footer(projectId) {
      if (projectId === '_incognito') return '';
      const state = projects.get(projectId);
      const page = state?.pages.get(state.provider);
      const text = page?.busy ? 'Loading chats…' : page?.failed ? 'Could not load chats.'
        : page?.cursor === null ? 'No more chats.' : '';
      return `<div class="chat-older-footer" data-older-project="${esc(projectId)}">
        <span role="status">${text}</span>
        ${page?.busy || page?.cursor === null ? '' : button('more', page?.failed ? 'Retry' : 'Load older chats')}
      </div>`;
    },
  };
}
