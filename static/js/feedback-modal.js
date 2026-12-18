// Both transports use the textarea verbatim. The version/OS line is an editable prefill.

const FEEDBACK_MODAL_ID = '__feedback';
const FEEDBACK_TO = 'hello@clayrune.io';
const FEEDBACK_SUBJECT = 'Clayrune feedback';
// mailto: links with an over-long encoded URL silently fail to open in some
// mail clients/OSes instead of erroring — stay well under common ~2000-char
// URL limits rather than find that out from a bug report.
const FEEDBACK_MAILTO_MAX = 1800;

function _fbPrefillLine(ctx) {
  const version = (ctx && ctx.version) || 'unknown';
  const os = (ctx && ctx.os) || 'unknown OS';
  return `Clayrune ${version} on ${os}`;
}

function _fbMailtoHref(subject, body) {
  const params = body !== null ? `subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
                                : `subject=${encodeURIComponent(subject)}`;
  return `mailto:${FEEDBACK_TO}?${params}`;
}

function _fbOpenMailto(href) {
  window.location.href = href;
}

async function _fbCopy() {
  const status = document.getElementById('fb-status');
  const message = (document.getElementById('fb-message') || {}).value || '';
  try {
    await navigator.clipboard.writeText(message);
    if (status) { status.textContent = 'Copied to clipboard.'; status.style.color = 'var(--green,#3a9a5c)'; }
  } catch (e) {
    if (status) { status.textContent = 'Could not copy — select the text and copy manually.'; status.style.color = 'var(--danger,#c94a3a)'; }
  }
}
window._fbCopy = _fbCopy;

function _fbOpenFallback(win, message) {
  const status = win.querySelector('#fb-status');
  const fullHref = _fbMailtoHref(FEEDBACK_SUBJECT, message);
  const needsCopy = fullHref.length > FEEDBACK_MAILTO_MAX;
  const href = needsCopy ? _fbMailtoHref(FEEDBACK_SUBJECT, null) : fullHref;
  const link = win.querySelector('#fb-open-email');
  link.href = href;
  link.style.display = '';
  win.querySelector('#fb-copy-btn').style.display = '';
  status.style.color = 'var(--text-faint)';
  status.textContent = needsCopy
    ? 'Clayrune could not confirm delivery. The message is too long for an email link. Use Copy message and paste it into your email.'
    : 'Clayrune could not confirm delivery. You can send the draft from your email app.';
  _fbOpenMailto(href);
}

async function _fbSend() {
  const win = document.querySelector(`[data-modal-id="${FEEDBACK_MODAL_ID}"]`);
  const send = win.querySelector('#fb-send-btn');
  if (send.disabled) return;
  const status = win.querySelector('#fb-status');
  const textarea = win.querySelector('#fb-message');
  const reply = win.querySelector('#fb-reply-to');
  const message = textarea.value;

  if (!message.trim()) {
    status.textContent = 'Write a message first.';
    status.style.color = 'var(--danger,#c94a3a)';
    return;
  }
  if (!reply.reportValidity()) return;

  if (!win.dataset.feedbackWorkerUrl || navigator.onLine === false) {
    _fbOpenFallback(win, message);
    return;
  }

  const payload = { message, website: win.querySelector('#fb-website').value };
  if (reply.value) payload.reply_to = reply.value;
  win.querySelector('#fb-open-email').style.display = 'none';
  win.querySelector('#fb-copy-btn').style.display = 'none';
  send.disabled = textarea.readOnly = reply.readOnly = true;
  status.textContent = 'Sending…';
  status.style.color = 'var(--text-faint)';
  try {
    const workerUrl = new URL(win.dataset.feedbackWorkerUrl);
    if (workerUrl.protocol !== 'https:') throw new Error('Feedback requires HTTPS');
    // Frozen on purpose. The Android app wraps window.fetch and reassigns
    // init.headers to add the tunnel's CF-Access credentials to every request.
    // On this cross-origin POST that fails the Worker's CORS preflight (and the
    // credentials have no business leaving for another host).
    const response = await fetch(workerUrl, Object.freeze({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      redirect: 'error',
      signal: AbortSignal.timeout(8000),
    }));
    if (!response.ok || (await response.json())?.ok !== true) throw new Error('Feedback unavailable');
  } catch {
    send.disabled = textarea.readOnly = reply.readOnly = false;
    if (win.isConnected) _fbOpenFallback(win, message);
    return;
  }
  status.textContent = 'Feedback sent.';
  status.style.color = 'var(--green,#3a9a5c)';
}
window._fbSend = _fbSend;

async function openFeedbackModal() {
  const selector = `[data-modal-id="${FEEDBACK_MODAL_ID}"]`;
  if (document.querySelector(selector)) {
    focusModal(FEEDBACK_MODAL_ID);
    return;
  }
  let ctx;
  try {
    const r = await fetch(API_BASE + '/api/feedback/context', { signal: AbortSignal.timeout(5000) });
    if (r.ok) ctx = await r.json();
  } catch (_) {
    // Prefill is best-effort — an unreachable context endpoint shouldn't
    // block the form; the line is still editable either way.
  }

  if (document.querySelector(selector)) {
    focusModal(FEEDBACK_MODAL_ID);
    return;
  }
  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = FEEDBACK_MODAL_ID;
  win.dataset.feedbackWorkerUrl = ctx?.worker_url || '';
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 460);
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);
  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(FEEDBACK_MODAL_ID, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);

  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">Send feedback</span>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
        <button class="modal-close" onclick="closeModalById('${FEEDBACK_MODAL_ID}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div style="padding:4px 24px 20px 28px;display:flex;flex-direction:column;gap:14px">
      <div>
        <label for="fb-message" style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Message</label>
        <textarea id="fb-message" rows="9"
          style="width:100%;padding:9px 10px;font-size:13px;background:var(--surface2);
                 border:1px solid var(--border);border-radius:4px;color:var(--text);
                 font-family:inherit;resize:vertical">${esc(_fbPrefillLine(ctx))}\n\n</textarea>
      </div>
      <div>
        <label for="fb-reply-to" style="display:block;font-size:11px;color:var(--text-faint);margin-bottom:4px">Your email, for a reply (optional)</label>
        <input id="fb-reply-to" type="email" maxlength="254" autocomplete="email"
          style="width:100%;padding:9px 10px;font-size:13px;background:var(--surface2);border:1px solid var(--border);border-radius:4px;color:var(--text);font-family:inherit">
      </div>
      <div hidden aria-hidden="true"><input id="fb-website" type="text" autocomplete="off" tabindex="-1"></div>
      <div id="fb-status" role="status" style="font-size:11px;line-height:1.5"></div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end;align-items:center">
        <a id="fb-open-email" style="display:none">Open email app</a>
        <button class="btn-secondary" id="fb-copy-btn" onclick="_fbCopy()" style="display:none">Copy message</button>
        <button class="btn-secondary" onclick="closeModalById('${FEEDBACK_MODAL_ID}')">Close</button>
        <button class="btn-add" id="fb-send-btn" onclick="_fbSend()">Send</button>
      </div>
    </div>`;
  content.querySelector('#fb-open-email').addEventListener('click', (event) => {
    event.preventDefault();
    _fbOpenFallback(win, content.querySelector('#fb-message').value);
  });
  focusModal(FEEDBACK_MODAL_ID);
  const ta = document.getElementById('fb-message');
  if (ta) { ta.focus(); ta.selectionStart = ta.selectionEnd = ta.value.length; }
}
window.openFeedbackModal = openFeedbackModal;
