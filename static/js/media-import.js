// Shared by Bring in projects and the Media screen.
const imports = new Map();
const skipLabels = {
  unsafe_path: 'unsafe paths',
  secret_file: 'protected files',
  outside_chat: 'paths outside the chat folder',
  missing_file: 'missing files',
  unreadable_file: 'unreadable files',
  unsupported_file: 'unsupported files',
  file_too_large: 'files over 256 MB',
  total_size_limit: 'files over the 1 GB import limit',
  copy_failed: 'files that could not be copied',
  unreadable_chat: 'chats that could not be read',
};
const fileTypes = {
  audio: 'Audio', video: 'Video', model: '3D model', document: 'PDF',
  page: 'Web page', archive: 'Archive', firmware: 'Firmware',
};

// A browser tab can show these. Everything else would only download.
const opensInBrowser = new Set(['audio', 'video', 'document', 'page']);

// The server only shows a web page from a project's own folder, never a copy.
function canOpen(row) {
  return opensInBrowser.has(row.kind)
    && !(row.kind === 'page' && /[\\/]media[\\/]imported[\\/]/.test(row.path));
}

async function request(projectId, method = 'GET') {
  const res = await fetch(API_BASE + '/api/project/' + encodeURIComponent(projectId) + '/media/import', { method });
  const state = await res.json();
  if (!res.ok) return { state: 'failed', error: state.error };
  if (!state.state) throw new Error('Missing media import state');
  return state;
}

function track(projectId, method) {
  if (imports.has(projectId)) return imports.get(projectId);
  const task = (async () => {
    try {
      let state = await request(projectId, method);
      while (state.state === 'running') {
        await new Promise(resolve => setTimeout(resolve, 750));
        state = await request(projectId);
      }
      return state.state === 'idle' && method === 'POST' ? { state: 'failed' } : state;
    } catch {
      return { state: 'failed' };
    } finally {
      imports.delete(projectId);
    }
  })();
  imports.set(projectId, task);
  return task;
}

export function startMediaImport(projectId) {
  return track(projectId, 'POST');
}

export function mediaImportResult(state) {
  if (!state || state.state === 'idle') return '';
  if (state.state === 'running') return 'Looking for media in earlier chats…';
  if (state.state === 'failed') return state.error || 'Could not import media from earlier chats.';
  const parts = [];
  if (state.files) parts.push(state.files + (state.files === 1 ? ' file' : ' files'));
  if (state.diagrams) parts.push(state.diagrams + (state.diagrams === 1 ? ' diagram' : ' diagrams'));
  if (parts.length) return parts.join(' and ') + ' from earlier chats.';
  return state.existing ? 'Media from earlier chats is already in the gallery.' : 'No media found in earlier chats.';
}

export function mediaImportSkipped(state) {
  const skips = Object.entries(state?.skipped || {}).filter(([, count]) => count > 0);
  if (!skips.length) return '';
  const total = skips.reduce((sum, [, count]) => sum + count, 0);
  return '<details class="media-import-skipped"><summary>Skipped (' + total + ')</summary><ul>' +
    skips.map(([key, count]) => '<li>' + count + ' ' + esc(skipLabels[key] || key) + '</li>').join('') +
    '</ul></details>';
}

export function mountMediaImport(host, projectId, onComplete) {
  if (!projectId) return;
  host.innerHTML = '<button type="button" class="btn-secondary" data-import-media>Bring in media from earlier chats</button>' +
    '<span role="status" data-import-status></span><div data-import-skipped></div>';
  const button = host.querySelector('[data-import-media]');
  const status = host.querySelector('[data-import-status]');
  const skipped = host.querySelector('[data-import-skipped]');
  function render(state) {
    button.disabled = state.state === 'running';
    status.textContent = mediaImportResult(state);
    skipped.innerHTML = mediaImportSkipped(state);
  }
  async function waitFor(task) {
    render({ state: 'running' });
    const state = await task;
    if (!host.isConnected) return;
    render(state);
    if (state.state === 'done') onComplete();
  }
  button.addEventListener('click', () => waitFor(startMediaImport(projectId)));
  if (imports.has(projectId)) {
    waitFor(imports.get(projectId));
  } else {
    // A newly opened gallery can show a job already running elsewhere.
    request(projectId).then(state => {
      if (!host.isConnected || button.disabled) return;
      if (state.state === 'running') waitFor(track(projectId, 'GET'));
      else render(state);
    }).catch(() => {});
  }
}

export function isMediaFile(row) {
  return Boolean(row.path) && row.kind !== 'image';
}

export function mediaFileTile(row) {
  const name = String(row.path).split(/[\\/]/).pop();
  const href = API_BASE + '/api/serve-file?path=' + encodeURIComponent(row.path);
  const type = fileTypes[row.kind] || 'File';
  const when = row.ts ? new Date(row.ts * 1000).toLocaleDateString() : '';
  const links = row.missing ? '<span>File missing</span>' :
    (canOpen(row) ? '<a href="' + esc(href + '&inline=1') + '" target="_blank" rel="noopener noreferrer">Open</a>' : '') +
    '<a href="' + esc(href) + '">Download</a>';
  return '<div class="media-tile media-file-tile">' +
    '<div class="media-name" title="' + esc(name) + '">' + esc(name) + '</div>' +
    '<div class="media-when">' + esc(type) + (when ? ' · ' + esc(when) : '') + '</div>' +
    '<div class="media-file-actions">' + links + '</div></div>';
}
