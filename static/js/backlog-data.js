// Rows are shared by the project modal and All Backlog. Each list refresh
// replaces its rows, so a detail response cannot overwrite a newer list.
const details = new WeakMap();
const requests = new WeakMap();
const listRequests = new Map();
const project = id => allProjects.find(p => p.id === id);
const path = id => `${API_BASE}/api/project/${encodeURIComponent(id)}/backlog`;
const rowFor = (id, itemId) => project(id)?.backlog?.find(row => row.id === itemId);

export async function fullBacklogItem(projectId, itemId) {
  const row = rowFor(projectId, itemId);
  if (!row?.detail_pending) return row;
  if (details.has(row)) return details.get(row);
  if (!requests.has(row)) {
    const request = (async () => {
      const response = await fetch(`${path(projectId)}/${encodeURIComponent(itemId)}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const item = await response.json();
      details.set(row, item);
      return item;
    })().finally(() => requests.delete(row));
    requests.set(row, request);
  }
  const item = await requests.get(row);
  return rowFor(projectId, itemId) === row ? item : fullBacklogItem(projectId, itemId);
}

export function backlogItemDetails(row) {
  return row.detail_pending ? details.get(row) : row;
}

export async function loadBacklogPanel(projectId, itemId) {
  try {
    const item = await fullBacklogItem(projectId, itemId);
    if (!item) return;
    const modal = openModals.get(projectId)?.element;
    const notes = modal?.querySelector(`#${CSS.escape(`noteslist-${itemId}`)}`);
    const attachments = modal?.querySelector(`#${CSS.escape(`attlist-${itemId}`)}`);
    if (notes) notes.innerHTML = (item.notes || []).map(noteHTML).join('');
    if (attachments) attachments.innerHTML = (item.attachments || []).map(a => attHTML(a, projectId, itemId)).join('');
  } catch (error) {
    showToast(`Couldn't load backlog item: ${error.message}`);
  }
}

export async function refreshProjectBacklog(projectId) {
  const token = Symbol();
  listRequests.set(projectId, token);
  const seq = project(projectId)?.backlog_seq;
  try {
    const response = await fetch(`${path(projectId)}?view=list`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const rows = await response.json();
    const p = project(projectId);
    if (!p || listRequests.get(projectId) !== token) return;
    p.backlog = rows;
    p._backlogFull = true; // A complete list of rows, including closed items.
    p._backlogSeq = seq;
    refreshModalById(projectId);
    if (openModals.has('__all_backlog')) window.renderAllBacklog?.();
    if (openModals.has(projectId)) {
      const expanded = rows.filter(row => openAttPanels.has(row.id)
        || openNotesPanels.has(row.id) || openLinkPanels.has(row.id));
      await Promise.all(expanded.map(row => loadBacklogPanel(projectId, row.id)));
    }
  } catch (error) {
    console.warn('[backlog] list refresh failed', projectId, error);
  } finally {
    if (listRequests.get(projectId) === token) listRequests.delete(projectId);
  }
}

window.refreshProjectBacklog = refreshProjectBacklog;
