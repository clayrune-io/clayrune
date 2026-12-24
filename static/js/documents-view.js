// ── Documents tab: which list is showing, loading it, what a row opens ───────
// The default list is plans plus the documents agents presented to a person in
// a chat; "All agent files" is everything agents wrote (MC-1302, mc/
// documents_tab.py). renderDocumentsTab (agent-log.js) paints the rows.
//
// A failed request is never shown as "No documents": the tab says so and
// offers Retry, keeping whatever list it already had.

const _view = {};      // projectId → 'all' | '' (default)
const _inflight = {};  // 'projectId|view' → pending fetch promise
const _failed = {};    // projectId → why the last list request failed

function documentsView(projectId) { return _view[projectId] || ''; }

// One fetch in flight per project and list: a second call joins it.
function loadProjectDocuments(projectId) {
  // Only rebuild the modal when the tab's panel is not in the DOM yet; the
  // rebuild paints the cached list (index.html refreshModalById) or Loading...
  if (!document.getElementById(`documents-list-${projectId}`)) refreshModal();
  const view = documentsView(projectId);
  const key = `${projectId}|${view}`;
  if (_inflight[key]) return _inflight[key];
  const req = (async () => {
    let rows = null;
    let why = '';
    try {
      const res = await fetch(API_BASE + `/api/project/${projectId}/documents`
        + (view ? `?view=${view}` : ''));
      if (!res.ok) throw new Error('HTTP ' + res.status);
      rows = await res.json();
    } catch (e) {
      why = String((e && e.message) || e);
    } finally {
      delete _inflight[key];
    }
    if (documentsView(projectId) !== view) return;   // the switch moved on
    if (rows) {
      documentsCache[projectId] = rows;
      delete _failed[projectId];
    } else {
      _failed[projectId] = why;
    }
    window.renderDocumentsTab(projectId);
  })();
  _inflight[key] = req;
  return req;
}

function _showLoading(projectId) {
  const list = document.getElementById(`documents-list-${projectId}`);
  if (list && !documentsCache[projectId]) {
    list.innerHTML = '<div style="color:var(--text-faint);font-style:italic">Loading...</div>';
  }
}

function retryProjectDocuments(projectId) {
  delete _failed[projectId];
  _showLoading(projectId);
  return loadProjectDocuments(projectId);
}

function documentsLoadFailed(projectId) { return !!_failed[projectId]; }

function documentsFailedHtml(projectId) {
  if (!_failed[projectId]) return '';
  const what = documentsCache[projectId]
    ? 'Could not refresh the list. Showing the last one loaded.'
    : 'Could not load the documents list.';
  return '<div class="documents-load-error" role="alert">'
    + `<span>${what} (${esc(_failed[projectId])})</span>`
    + `<button class="btn-plans-action" onclick="retryProjectDocuments('${window.jsAttr(projectId)}')">Retry</button>`
    + '</div>';
}

function documentsViewSwitchHTML(projectId) {
  return `<label class="documents-view-switch">
    <input type="checkbox" ${documentsView(projectId) === 'all' ? 'checked' : ''}
      onchange="setDocumentsView('${window.jsAttr(projectId)}', this.checked)"> All agent files</label>`;
}

function setDocumentsView(projectId, all) {
  _view[projectId] = all ? 'all' : '';
  delete documentsCache[projectId];
  delete _failed[projectId];
  window.clearDocSelection?.(projectId);
  _showLoading(projectId);
  window.docSearchRerun?.(projectId);
  return loadProjectDocuments(projectId);
}

function documentsEmptyHtml(projectId) {
  const text = documentsView(projectId) === 'all'
    ? 'No plans, and no markdown files written by agents in this project yet.'
    : 'No documents yet. Plans, and documents an agent links or names to you in a chat, show up here. '
      + 'Turn on "All agent files" to see everything agents wrote.';
  return `<div style="color:var(--text-faint);font-style:italic">${esc(text)}</div>`;
}

const _isMarkdown = (path) => /\.(md|markdown)$/i.test(path);

// Markdown opens in the document reader; anything else goes the way a chat's
// [file:] link does (text preview, the browser's own viewer, or a download).
function openListedDocument(path, title, projectId) {
  if (_isMarkdown(path)) return window.openDocFromHistory(path, title, projectId);
  const kind = window.fileLinkKind(path);
  if (kind === 'text') return window.openFileViewer(path);
  window.open(API_BASE + '/api/serve-file?' + (kind === 'download' ? '' : 'inline=1&')
    + 'path=' + encodeURIComponent(path), '_blank', 'noopener');
}

// Export of a file the markdown read route refuses.
function downloadListedDocument(path) {
  const a = document.createElement('a');
  a.href = API_BASE + '/api/serve-file?path=' + encodeURIComponent(path);
  a.download = path.split(/[\\/]/).pop();
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

// A presented row carries the transcript id, and the chat's own id when known;
// a plan row carries only the latter.
function documentChatLinkHTML(projectId, row) {
  const conversation = row.conversation_id || '';
  const session = conversation || row.kind === 'plan' ? (row.session_id || '') : '';
  if (!conversation && !session) return '';
  return `<button class="doc-chat-link" onclick="event.stopPropagation();openDocumentChat('${window.jsAttr(projectId)}','${window.jsAttr(conversation)}','${window.jsAttr(session)}')">Open chat</button>`;
}

function openDocumentChat(projectId, conversationId, sessionId) {
  window.switchModalTab(projectId, 'agent');
  return window.openConversation(projectId, conversationId, sessionId, false);
}

window.loadProjectDocuments = loadProjectDocuments;
window.retryProjectDocuments = retryProjectDocuments;
window.documentsView = documentsView;
window.documentsLoadFailed = documentsLoadFailed;
window.documentsFailedHtml = documentsFailedHtml;
window.documentsViewSwitchHTML = documentsViewSwitchHTML;
window.setDocumentsView = setDocumentsView;
window.documentsEmptyHtml = documentsEmptyHtml;
window.openListedDocument = openListedDocument;
window.downloadListedDocument = downloadListedDocument;
window.documentChatLinkHTML = documentChatLinkHTML;
window.openDocumentChat = openDocumentChat;
