// Post the LinkedIn Company Page by hand while LinkedIn's API review is pending (one unit, one file).
//
// A LinkedIn organisation account that posts through the API (capability `direct`) cannot be used
// until LinkedIn approves `w_organization_social`, which can take weeks. Until then it reports
// "not ready" and a campaign that places it cannot start. This module offers the one plain choice
// on the account's Channels detail: "Post by hand until LinkedIn approves". That is PATCH
// capability 'manual' (human-only, passcode retyped, the same gate as the Instagram/YouTube
// switch in desk-v1-assisted-post.js): the Desk then raises a task for each approved post, the
// person posts it on LinkedIn themselves and presses "I posted it". Clayrune never posts on this
// path. The way back is PATCH capability 'direct'.
//
// `status(ch)` is also what desk-v1-connection-status.js asks, so Channels and Launch agree: the
// server's `publish` is the truth Launch reads (`connected`), and this module names the one state
// Channels used to hide, a direct account whose review is still pending.
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const COPY = Object.freeze({
  enable: 'Post by hand until LinkedIn approves',
  enableHint: 'Clayrune cannot post to this Company Page until LinkedIn finishes its review. Choose this to start campaigns now: each approved post becomes a task, you post it on LinkedIn yourself and press "I posted it".',
  enableTitle: 'Post this Company Page by hand',
  enableText: 'Re-enter your dashboard passcode to post this LinkedIn Company Page by hand. Clayrune will never post to it on this setting.',
  enabling: 'Saving…',
  byHandWord: 'Posted by hand',
  byHandLine: 'You post to this Company Page yourself: each approved post becomes a task, and you press "I posted it" when it is up. Clayrune does not post here.',
  byHandFillLine: 'You post to this Company Page yourself: Post it fills in each approved post on the page\'s own screen, you press Post there, then "I posted it". Clayrune never presses Post.',
  back: 'Post through LinkedIn again',
  backHint: 'Use this once LinkedIn has approved the review. Until then the account shows as waiting.',
  backTitle: 'Post this Company Page through LinkedIn',
  backText: 'Re-enter your dashboard passcode to let the Desk post to this LinkedIn Company Page through LinkedIn again, once LinkedIn approves it.',
  noPasscode: 'The dashboard passcode was not entered, so nothing was done.',
  failed: 'The account was not changed.',
});

const isOrg = ch => !!ch && ch.platform === 'linkedin' && ch.account_kind === 'organization' && !ch.preview;
const isByHand = ch => isOrg(ch) && ch.capability === 'manual';
// The reason text is the server's (mc/desk_accounts.LINKEDIN_PENDING_REASON); the match is on its stable words.
const isPending = ch => isOrg(ch) && ch.capability === 'direct' && !!ch.publish && ch.publish.ready === false
  && /review pending/i.test(ch.publish.reason || '');

function _say(root, state, text) {
  const out = root && root.querySelector('[data-linkedin-hand-status]');
  if (!out) return;
  out.dataset.state = state;
  out.textContent = text;
}

// What Channels says about the account's posting, or null when this module has no opinion.
function status(ch) {
  if (isByHand(ch)) return { kind: 'ready', word: COPY.byHandWord };
  if (isPending(ch)) return { kind: 'waiting' };
  return null;
}

function accountHTML(ch) {
  if (isByHand(ch)) {
    return `<div class="desk-v1-conn-publish" data-conn-publish data-ready="true" data-linkedin-by-hand="on">
      <span class="desk-v1-how-field-label">Publishing</span> <span data-conn-publish-text>${esc(ch.fill_in ? COPY.byHandFillLine : COPY.byHandLine)}</span>
      <div class="desk-v1-rules-hint">${esc(COPY.backHint)}</div>
      <button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-linkedin-hand-back>${esc(COPY.back)}</button>
      <span role="status" aria-live="polite" data-linkedin-hand-status></span>
    </div>`;
  }
  if (!isPending(ch)) return '';
  return `<div class="desk-v1-conn-publish" data-linkedin-by-hand="offer">
    <div class="desk-v1-rules-hint">${esc(COPY.enableHint)}</div>
    <button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-linkedin-hand-enable>${esc(COPY.enable)}</button>
    <span role="status" aria-live="polite" data-linkedin-hand-status></span>
  </div>`;
}

async function _move(box, button, ch, capability, proof, onDone) {
  if (typeof window.humanProofFetch !== 'function') { _say(box, 'failed', 'the passcode prompt is not available'); return; }
  button.disabled = true;
  _say(box, 'working', COPY.enabling);
  try {
    const res = await window.humanProofFetch(`/api/desk/accounts/${encodeURIComponent(ch.id)}`,
      { method: 'PATCH', body: JSON.stringify({ capability }) }, proof);
    if (res === null) _say(box, 'cancelled', COPY.noPasscode);
    else if (res.ok) {
      ch.capability = capability;
      if (res.body && res.body.publish) { ch.publish = res.body.publish; ch.connected = !!res.body.publish.ready; }
      if (res.body && res.body.posting) ch.posting = res.body.posting;
      if (res.body) ch.fill_in = res.body.fill_in === true;
      if (onDone) onDone();
      return;
    } else _say(box, 'failed', (res.body && res.body.error) || `${COPY.failed} (HTTP ${res.status})`);
  } catch (e) {
    _say(box, 'failed', `${COPY.failed} ${e && e.message ? e.message : ''}`.trim());
  }
  button.disabled = false;
}

function bindAccount(row, ch, onDone) {
  const enable = row.querySelector('[data-linkedin-hand-enable]');
  if (enable) enable.onclick = () => _move(enable.closest('[data-linkedin-by-hand]'), enable, ch, 'manual',
    { title: COPY.enableTitle, description: COPY.enableText }, onDone);
  const back = row.querySelector('[data-linkedin-hand-back]');
  if (back) back.onclick = () => _move(back.closest('[data-linkedin-by-hand]'), back, ch, 'direct',
    { title: COPY.backTitle, description: COPY.backText }, onDone);
}

window.DeskV1LinkedinByHand = Object.freeze({ isOrg, isByHand, isPending, status, accountHTML, bindAccount, COPY });
