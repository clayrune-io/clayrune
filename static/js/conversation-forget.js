// Conversation memory controls: the "off the record" tag on a rail row, and
// the dialog behind its memory button -- Forget this conversation, Undo
// forget, Keep on the record.
//
// The server owns every fact here (mc/off_record.py, mc/conversation_forget.py):
// this file asks /memory-state when the dialog opens and never infers a
// conversation's state from what it last drew. It asks with a POST: the phone
// app's GETs arrive without the headers the server tells a person by. All three actions are
// reversible, so the ceremony is one confirm step and no passcode.

import { removeOlderConversation, restoreOlderConversations } from './conversation-older.js';

const _api = () => (window.API_BASE || '');
const _esc = s => String(s == null ? '' : s).replace(/[&<>"']/g,
  ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
const _attr = s => (window.jsAttr ? window.jsAttr(s) : _esc(s));

function convOffRecordTagHTML(c) {
  if (!c || !(c.off_record || c.incognito)) return '';
  return '<span class="conv-offrecord-tag" title="Off the record: kept as a chat you can reopen, '
    + 'never read by memory or search">off the record</span>';
}

function convMemoryBtnHTML(projectId, c) {
  const id = (c && (c.claude_session_id || c.mc_session_id)) || '';
  if (!id) return '';
  const label = (c.label || c.last_user || c.first_user || '').replace(/\s+/g, ' ').slice(0, 80);
  return `<button class="conv-memory-btn" title="Memory: forget this conversation, or keep it on the record" aria-label="Conversation memory" onclick="event.stopPropagation();openConvMemory('${_attr(projectId)}','${_esc(id)}','${_attr(label)}')">&#8943;</button>`;
}

let _open = null;   // {projectId, id, label, el}

function _close() {
  if (_open && _open.el) _open.el.remove();
  _open = null;
}

async function _call(path, method, body) {
  const r = await fetch(_api() + path, {
    method: method || 'GET',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  let d = {};
  try { d = await r.json(); } catch (_) { /* a non-JSON body is still a failure below */ }
  if (!r.ok) throw new Error(d.message || d.error || `Request failed (${r.status})`);
  return d;
}

function _base(projectId, id) {
  return `/api/project/${encodeURIComponent(projectId)}/conversation/${encodeURIComponent(id)}`;
}

function _shell(inner) {
  if (!_open) return;
  _open.el.querySelector('.convmem-body').innerHTML = inner;
}

function _list(title, items) {
  if (!items || !items.length) return '';
  return `<div class="convmem-list"><div class="convmem-list-title">${_esc(title)}</div><ul>${
    items.map(i => `<li>${_esc(i)}</li>`).join('')}</ul></div>`;
}

// Lines a forget could only match by their title. It removed none of them:
// each one goes only when a person says it is this conversation's.
// Why a titled line was left for a person (`why` on a candidate).
const _CANDIDATE_WHY = {
  rival: 'Another conversation has this title on these days.',
  unproven: 'Another conversation with this title could not be ruled out.',
};

function _candidatesHTML(res) {
  const items = res.log_candidates || [];
  if (!items.length || !res.forget_id) return '';
  return `<div class="convmem-list convmem-candidates"><div class="convmem-list-title">Unmatched, needs a person: these memory lines have this conversation's title. None was removed. Remove a line only if it came from this conversation</div><ul>${
    items.map(c => `<li><span dir="auto">${_esc(c.line)}${
      _CANDIDATE_WHY[c.why] ? `<small class="convmem-why">${_CANDIDATE_WHY[c.why]}</small>` : ''}</span><button class="convmem-btn convmem-mini" onclick="convMemoryConfirmLine('${_attr(res.forget_id)}','${_attr(c.file)}','${_attr(c.sha256)}')">Remove</button></li>`).join('')}</ul></div>`;
}

// What a forget could not do, said in words. Shown after the forget and
// again whenever the dialog is reopened on a forgotten chat.
function _noticesHTML(res) {
  // No agent-log row was left for this chat, so no session-log line can be
  // shown to be its own: say so instead of showing a bare "0 removed".
  const unmatched = res.log_match === 'unmatched'
    ? `<p class="convmem-warn">This conversation is too old to have a row in the agent log, so its session-log lines could not be matched to it. ${
        (res.log_candidates || []).length ? 'The lines that carry its title are listed below and are still in memory.'
          : 'No memory line carries its title.'} Search rows and notes are matched by id and were handled.</p>`
    : '';
  const unchecked = res.signals_unchecked
    ? `<p class="convmem-warn">${res.signals_unchecked} stored learning signal${res.signals_unchecked === 1 ? '' : 's'} carry no conversation id, so ${res.signals_unchecked === 1 ? 'it' : 'they'} could not be checked against this chat.</p>`
    : '';
  const unlisted = (res.rivals_unlisted || []).length
    ? `<p class="convmem-warn">Clayrune could not list the ${_esc(res.rivals_unlisted.join(' and '))} to check for another conversation with this title, so no line was removed by its title.</p>`
    : '';
  return unmatched + unlisted + unchecked;
}

function _resultHTML(res) {
  const moved = res.notes_moved || [];
  const mixed = (res.mixed_notes || []).map(n => n.file);
  // A flagged line that is also a candidate is shown once, where it can be removed.
  const listed = new Set((res.log_candidates || []).map(c => c.line));
  const flagged = (res.flagged_log_lines || []).map(l => l.line).filter(l => !listed.has(l));
  const artifacts = res.artifacts_moved || [];
  const promoted = res.promoted_review || [];
  const signalsWarn = res.signals_error
    ? '<p class="convmem-warn">The learning signals taken from this conversation could not be moved. They are still ignored while it is forgotten.</p>'
    : '';
  const counts = [
    `${res.log_lines_removed || 0} session-log line${res.log_lines_removed === 1 ? '' : 's'} removed`,
    `${res.fts_rows_removed || 0} search row${res.fts_rows_removed === 1 ? '' : 's'} removed`,
    `${moved.length} note${moved.length === 1 ? '' : 's'} moved out of memory`,
  ].concat(artifacts.length ? [
    `${artifacts.length} learned item${artifacts.length === 1 ? '' : 's'} moved out`] : [])
   .concat(res.signals_removed ? [
    `${res.signals_removed} learning signal${res.signals_removed === 1 ? '' : 's'} moved out`] : []).join(' &middot; ');
  return `<p class="convmem-lead">Forgotten. Memory will not read this conversation again.</p>
    <p class="convmem-counts">${counts}</p>
    ${_noticesHTML(res)}${signalsWarn}
    ${_candidatesHTML(res)}
    ${_list('Notes moved to the archive', moved)}
    ${_list('Explorations and proposed skills built from it, moved to the archive', artifacts)}
    ${_list('Review manually: installed skills that were built from this conversation. They were not changed', promoted)}
    ${_list('Left in place: these notes also come from other conversations', mixed)}
    ${_list('Left in place: another conversation with the same title could have written these log lines', flagged)}
    <div class="convmem-actions">
      <button class="convmem-btn" onclick="convMemoryUndo('${_esc(res.forget_id)}')">Undo forget</button>
      <button class="convmem-btn convmem-primary" onclick="closeConvMemory()">Done</button>
    </div>`;
}

function _stateHTML(st) {
  const f = st.forgotten;
  if (f) {
    return `<p class="convmem-lead">This conversation was forgotten${
      f.forgotten_at ? ' on ' + _esc(String(f.forgotten_at).slice(0, 10)) : ''}.</p>
      <p class="convmem-note">Undo puts back the ${(f.notes_moved || []).length} note${
        (f.notes_moved || []).length === 1 ? '' : 's'} and ${f.log_lines_removed || 0} session-log line${
        f.log_lines_removed === 1 ? '' : 's'} that were pulled, and lets memory read the chat again.</p>
      ${_noticesHTML(f)}
      ${_candidatesHTML(f)}
      <div class="convmem-actions">
        <button class="convmem-btn" onclick="closeConvMemory()">Close</button>
        <button class="convmem-btn convmem-primary" onclick="convMemoryUndo('${_esc(f.forget_id)}')">Undo forget</button>
      </div>`;
  }
  const where = st.off_record
    ? 'Off the record. Memory and search do not read this conversation.'
    : 'On the record. Memory and search can read this conversation.';
  const warn = st.registry_readable ? '' :
    '<p class="convmem-warn">The off-the-record registry could not be read, so memory is treating every conversation as off the record until it can.</p>';
  const keep = st.off_record
    ? `<div class="convmem-choice">
        <div><b>Keep on the record</b><span>Let memory read this conversation like any other.${
          st.live ? ' Stop the chat first.' : ''}</span></div>
        <button class="convmem-btn" ${st.live ? 'disabled' : ''} onclick="convMemoryKeep()">Keep</button>
      </div>` : '';
  return `<p class="convmem-lead">${where}</p>${warn}
    <div class="convmem-choice">
      <div><b>Forget this conversation</b><span>Takes it out of memory: its search rows, its session-log lines, and the notes written only from it. Nothing is deleted, the chat stays in your list, and you can undo it.</span></div>
      <button class="convmem-btn convmem-danger" onclick="convMemoryAskForget()">Forget</button>
    </div>
    ${keep}
    <div class="convmem-actions"><button class="convmem-btn" onclick="closeConvMemory()">Close</button></div>`;
}

async function openConvMemory(projectId, id, label) {
  _close();
  const el = document.createElement('div');
  el.className = 'convmem-overlay';
  el.innerHTML = `<div class="convmem-dialog" role="dialog" aria-modal="true" aria-label="Conversation memory">
      <div class="convmem-title">Conversation memory</div>
      <div class="convmem-sub" dir="auto">${_esc(label || id)}</div>
      <div class="convmem-body"><p class="convmem-note">Checking&hellip;</p></div>
    </div>`;
  el.addEventListener('click', e => { if (e.target === el) _close(); });
  document.body.appendChild(el);
  _open = { projectId, id, label, el };
  try {
    const st = await _call(_base(projectId, id) + '/memory-state/read', 'POST', {});
    if (_open && _open.el === el) _shell(_stateHTML(st));
  } catch (e) {
    if (_open && _open.el === el) _shell(_errorHTML(e));
  }
}

function _errorHTML(e) {
  return `<p class="convmem-warn">${_esc(e && e.message ? e.message : 'Something went wrong.')}</p>
    <div class="convmem-actions"><button class="convmem-btn" onclick="closeConvMemory()">Close</button></div>`;
}

function convMemoryAskForget() {
  if (!_open) return;
  _shell(`<p class="convmem-lead">Forget this conversation?</p>
    <p class="convmem-note">Memory stops reading it. Its search rows and session-log lines are removed, and notes written only from it are moved to an archive. The chat itself stays in your list. You can undo this.</p>
    <p class="convmem-note">A session-log line is removed only when no other chat with the same title could have written it. Chats on other engines whose record is gone cannot be checked.</p>
    <div class="convmem-actions">
      <button class="convmem-btn" onclick="closeConvMemory()">Cancel</button>
      <button class="convmem-btn convmem-danger" onclick="convMemoryForget()">Forget</button>
    </div>`);
}

function _refresh(projectId) {
  try { window.loadConversations && window.loadConversations(projectId); } catch (_) { /* list repaints on its own poll */ }
}

async function convMemoryForget() {
  if (!_open) return;
  const { projectId, id } = _open;
  _shell('<p class="convmem-note">Forgetting&hellip;</p>');
  try {
    const res = await _call(_base(projectId, id) + '/forget', 'POST', { confirm: true });
    removeOlderConversation(projectId, id);
    _shell(_resultHTML(res));
    _refresh(projectId);
  } catch (e) { _shell(_errorHTML(e)); }
}

async function convMemoryUndo(forgetId) {
  if (!_open) return;
  const { projectId } = _open;
  _shell('<p class="convmem-note">Restoring&hellip;</p>');
  try {
    const res = await _call(`/api/project/${encodeURIComponent(projectId)}/conversations/forgotten/${
      encodeURIComponent(forgetId)}/undo`, 'POST', {});
    if (!res.still_off_record) restoreOlderConversations(projectId, res.ids_unmarked);
    const conflicts = res.note_conflicts || [];
    const lead = res.still_off_record
      ? 'Restored. This conversation is still off the record, as it was before the forget.'
      : 'Restored. Memory can read this conversation again.';
    _shell(`<p class="convmem-lead">${lead}</p>
      <p class="convmem-counts">${(res.notes_restored || []).length} note${
        (res.notes_restored || []).length === 1 ? '' : 's'} put back &middot; ${
        (res.files_restored || []).length} memory file${(res.files_restored || []).length === 1 ? '' : 's'} restored</p>
      ${_list('Not restored: a newer note now has this name (the old one is still in the archive)', conflicts)}
      ${_list('Not restored: these learned items exist again at their old place', res.artifact_conflicts || [])}
      <div class="convmem-actions"><button class="convmem-btn convmem-primary" onclick="closeConvMemory()">Done</button></div>`);
    _refresh(projectId);
  } catch (e) { _shell(_errorHTML(e)); }
}

async function convMemoryConfirmLine(forgetId, file, sha256) {
  if (!_open) return;
  const { projectId } = _open;
  _shell('<p class="convmem-note">Removing that line&hellip;</p>');
  try {
    const res = await _call(`/api/project/${encodeURIComponent(projectId)}/conversations/forgotten/${
      encodeURIComponent(forgetId)}/confirm-line`, 'POST', { file, sha256 });
    _shell(_resultHTML(res));
  } catch (e) { _shell(_errorHTML(e)); }
}

async function convMemoryKeep() {
  if (!_open) return;
  const { projectId, id } = _open;
  _shell('<p class="convmem-note">Updating&hellip;</p>');
  try {
    const res = await _call(_base(projectId, id) + '/keep-on-record', 'POST', {});
    _shell(`<p class="convmem-lead">On the record.</p>
      <p class="convmem-note">${_esc(res.message || '')}</p>
      <div class="convmem-actions"><button class="convmem-btn convmem-primary" onclick="closeConvMemory()">Done</button></div>`);
    _refresh(projectId);
  } catch (e) { _shell(_errorHTML(e)); }
}

// Capture phase + stopPropagation: Escape closes this dialog only. Without it
// the page's own Escape handler also closed the project modal underneath.
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && _open) { e.preventDefault(); e.stopPropagation(); _close(); }
}, true);

window.convOffRecordTagHTML = convOffRecordTagHTML;
window.convMemoryBtnHTML = convMemoryBtnHTML;
window.openConvMemory = openConvMemory;
window.closeConvMemory = _close;
window.convMemoryAskForget = convMemoryAskForget;
window.convMemoryForget = convMemoryForget;
window.convMemoryUndo = convMemoryUndo;
window.convMemoryKeep = convMemoryKeep;
window.convMemoryConfirmLine = convMemoryConfirmLine;
