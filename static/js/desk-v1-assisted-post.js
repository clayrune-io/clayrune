// Assisted posting, as the person sees it (one unit, one file).
//
// An account with capability `assisted` (Instagram today) is never published to by the Desk.
// On an approved version for it, this module offers one button, "Fill in on Instagram": it asks
// for the dashboard passcode (human-only, like Approve) and calls
// POST /api/desk/pieces/<piece>/versions/<version>/assisted-post. The server opens the account's
// browser pane if needed and answers with an event stream: the pane (shown here at once, so the
// person watches it being filled in), then the server's own message (ready for you, or where it
// stopped). Clayrune never presses the final button; this screen cannot, because the route cannot.
//
// It also owns the one-time switch for an existing read-only account of such a platform:
// PATCH capability 'assisted', passcode-gated. Wording comes from the shared copy set
// (desk-v1-connect-copy.js `words`).
import { ConnectCopy as C } from './desk-v1-connect-copy.js';
import './desk-v1-youtube-post.js';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const W = () => C.words;
const NAMES = { instagram: 'Instagram', youtube: 'YouTube' };
const FILL_NAMES = { ...NAMES, linkedin: 'LinkedIn' };
const name = ch => FILL_NAMES[ch?.platform] || (ch?.platform ? ch.platform[0].toUpperCase() + ch.platform.slice(1) : '');
const isAssisted = ch => !!ch && ch.capability === 'assisted';
const canEnable = ch => !!ch && ch.capability === 'none' && ch.platform in NAMES;
// `fill_in`: the server says Post it also fills this by-hand account's post in (LinkedIn).
const fills = ch => isAssisted(ch) || !!ch?.fill_in;
const fillable = v => !!v && (v.state === 'approved' || v.state === 'scheduled');
const busy = new Set();
const panes = new Map();   // version id -> {pid, sid} of the pane this run used

function _say(root, state, text) {
  const out = root.querySelector('[data-assisted-status]');
  if (!out) return;
  out.dataset.state = state;
  out.textContent = text;
  // Post it offers the by-hand way again when a fill-in stops (desk-v1-post-it.js).
  if (state === 'failed') root.dispatchEvent(new CustomEvent('desk-fill-failed', { bubbles: true }));
}

async function _send(url, method, proof, body = {}) {
  if (typeof window.humanProofFetch !== 'function') throw new Error('the passcode prompt is not available');
  return window.humanProofFetch(url, { method, body: JSON.stringify(body) }, proof);
}

const _projectId = () => window.currentProjectId || (typeof activeProjectId !== 'undefined' ? activeProjectId : null) || 'mission_control';

// Read the route's event stream: show the pane when it is announced, return the final answer.
async function _follow(response, onPane) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    buf += done ? '\n\n' : decoder.decode(value, { stream: true });
    const events = buf.split('\n\n');
    buf = events.pop() || '';
    for (const ev of events) {
      const line = ev.split('\n').find(l => l.startsWith('data: '));
      if (!line) continue;
      const msg = JSON.parse(line.slice(6));
      if (msg.type === 'pane') await onPane(msg);
      else if (msg.type === 'result') { reader.cancel().catch(() => {}); return { ok: msg.status < 400, status: msg.status, body: msg.body }; }
    }
    if (done) throw new Error('the connection to the server ended before it finished');
  }
}

// The fallback button, only for a stop whose next move is in the pane.
function _offerPane(box, version, pane) {
  box.querySelector('[data-assisted-open-pane]')?.remove();
  if (!pane) return;
  box.insertAdjacentHTML('beforeend', `<button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-assisted-open-pane>${esc(W().assistedOpenPane)}</button>`);
  box.querySelector('[data-assisted-open-pane]').onclick = () => {
    const seen = panes.get(version.id);
    // The pane this run used is re-shown as it is: a fresh launch would reload over the page.
    if (seen && seen.sid && !pane.gone) return window.openBrowserPane(null, seen.pid, seen.sid);
    return window.openBrowserPane(pane.url, _projectId(), null, pane.profile);
  };
}

// The button for one version, or '' when this version/account does not take it.
function fillHTML(channel, version) {
  if (!fills(channel) || !fillable(version)) return '';
  return `<div class="desk-v1-assisted" data-assisted-post="${esc(version.id)}">
    <button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-assisted-fill>${esc(`${W().assistedFillOn} ${name(channel)}`)}</button>
    <span role="status" aria-live="polite" data-assisted-status></span>
  </div>`;
}

function bindFill(root, family, version, channel) {
  const box = root.querySelector(`[data-assisted-post="${CSS.escape(version.id)}"]`);
  const button = box && box.querySelector('[data-assisted-fill]');
  if (!button) return;
  const url = `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(version.id)}/assisted-post`;
  button.disabled = busy.has(version.id);
  button.onclick = async () => {
    if (busy.has(version.id)) return;
    busy.add(version.id);
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    _say(box, 'working', W().assistedWorking);
    _offerPane(box, version, null);
    panes.delete(version.id);
    let shown = false;
    // On a phone the pane covers this card, so the outcome is also a toast.
    const finish = (state, text) => { _say(box, state, text); if (shown && typeof window.showToast === 'function') window.showToast(text, 9000); };
    try {
      let res = await _send(url, 'POST', { title: W().assistedProofTitle, description: channel.platform === 'youtube' ? window.DeskV1YouTubePost.uploadProof : W().assistedProofText, busyText: W().assistedWorking, stream: true }, { project_id: _projectId() });
      if (res && res.ok && res.response) {
        res = await _follow(res.response, async (pane) => {
          panes.set(version.id, { pid: pane.project_id || _projectId(), sid: pane.session_id });
          shown = true;
          await window.openBrowserPane(null, pane.project_id || _projectId(), pane.session_id);
        });
      }
      if (res === null) _say(box, 'cancelled', W().assistedNoPasscode);
      else if (res.ok) finish('ready', `${res.body.message || W().assistedDone}${res.body.final_button_present === false ? ` ${W().assistedNoFinal}` : ''}`);
      else {
        finish('failed', (res.body && (res.body.error || res.body.message)) || `${W().assistedFailed} (HTTP ${res.status})`);
        const pane = res.body && res.body.pane;
        _offerPane(box, version, pane && { ...pane, gone: res.body.code === 'pane_not_open' || res.body.code === 'pane_unavailable' });
      }
    } catch (e) {
      _say(box, 'failed', `${W().assistedFailed} ${e && e.message ? e.message : ''}`.trim());
    } finally {
      busy.delete(version.id);
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  };
}

// Put the button into `host` (a node already on screen) and wire it.
function mount(host, family, version, channel) {
  if (!host) return;
  const html = fillHTML(channel, version);
  if (!html) return;
  host.insertAdjacentHTML('beforeend', html);
  bindFill(host, family, version, channel);
}

// Connections: the word and line for an assisted account, and the one-time switch for a read-only one.
function statusWord(ch) { return isAssisted(ch) ? W().assistedStatus : null; }

function accountHTML(ch) {
  if (isAssisted(ch)) {
    return `<div class="desk-v1-conn-publish" data-conn-publish data-ready="true" data-assisted-account><span class="desk-v1-how-field-label">Publishing</span> <span data-conn-publish-text>${esc(W().assistedLine)}</span></div>`;
  }
  if (!canEnable(ch)) return '';
  return `<div class="desk-v1-conn-publish" data-assisted-enable-box>
    <button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-assisted-enable>${esc(W().assistedEnable)}</button>
    <span role="status" aria-live="polite" data-assisted-status></span>
  </div>`;
}

function bindAccount(row, ch, onDone) {
  const button = row.querySelector('[data-assisted-enable]');
  if (!button) return;
  button.onclick = async () => {
    const box = button.closest('[data-assisted-enable-box]');
    button.disabled = true;
    _say(box, 'working', W().assistedEnabling);
    try {
      const res = await _send(`/api/desk/accounts/${encodeURIComponent(ch.id)}`, 'PATCH',
        { title: W().assistedEnableProofTitle, description: W().assistedEnableProofText }, { capability: 'assisted' });
      if (res === null) _say(box, 'cancelled', W().assistedNoPasscode);
      else if (res.ok) { ch.capability = 'assisted'; if (res.body && res.body.publish) ch.publish = res.body.publish; if (onDone) onDone(); return; }
      else _say(box, 'failed', (res.body && res.body.error) || `${W().assistedEnableFailed} (HTTP ${res.status})`);
    } catch (e) {
      _say(box, 'failed', `${W().assistedEnableFailed} ${e && e.message ? e.message : ''}`.trim());
    }
    button.disabled = false;
  };
}

window.DeskV1AssistedPost = Object.freeze({ isAssisted, canEnable, fillHTML, bindFill, mount, statusWord, accountHTML, bindAccount });
