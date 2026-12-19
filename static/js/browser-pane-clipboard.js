// A page's own "Copy" button, finished on THIS device (MC-1280).
//
// browser-pane.js hands every input POST here. The release of a click or tap
// comes back with a one-time token; with it we ask what the page copied and put
// that on this device's clipboard. If the browser refuses (plain http, iOS, the
// tap too long ago), a Copy button appears and the next tap finishes it.
// The text is never logged and lives only in this closure.

// Gaps between looks, ms. Short requests, not one long poll: a browser allows
// six connections per origin, and typing must not queue behind them.
const WAITS = [120, 200, 350, 500, 700, 900];
const OFFER_MS = 30000;
let offer = null;   // { el, timer }

function toast(message) {
  if (typeof window.showToast === 'function') window.showToast(message);
}

function dropOffer() {
  if (!offer) return;
  clearTimeout(offer.timer);
  offer.el.remove();
  offer = null;
}

// The pre-clipboard-API way; the only one a plain-http page has.
function copyBySelection(text) {
  const box = document.createElement('textarea');
  box.value = text;
  box.readOnly = true;
  box.style.cssText = 'position:fixed;left:-9999px;top:0;font-size:16px';
  document.body.appendChild(box);
  box.focus();
  box.select();
  box.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) {}
  box.remove();
  return ok;
}

function showOffer(text) {
  dropOffer();
  const screen = document.querySelector('#mc-browser-pane [data-bp="screen"]');
  if (!screen) return;
  const el = document.createElement('button');
  el.type = 'button';
  el.dataset.bp = 'clip-offer';
  el.textContent = 'Copy';
  el.title = 'The page copied text. Tap to put it on your clipboard.';
  el.style.cssText = 'position:absolute;right:14px;bottom:14px;z-index:9;min-width:88px;min-height:44px;' +
    'background:#3a7ae0;border:none;border-radius:22px;color:#fff;font-size:15px;cursor:pointer;' +
    'box-shadow:0 4px 14px rgba(0,0,0,.45);touch-action:manipulation';
  const finished = () => { dropOffer(); toast('Copied to clipboard'); };
  const failed = () => { el.textContent = 'Couldn’t copy'; };
  el.onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (!navigator.clipboard) { copyBySelection(text) ? finished() : failed(); return; }
    // Called straight from the tap: iOS accepts no other moment.
    navigator.clipboard.writeText(text).then(finished, () => { copyBySelection(text) ? finished() : failed(); });
  };
  screen.parentElement.appendChild(el);
  offer = { el, timer: setTimeout(dropOffer, OFFER_MS) };
}

async function deliver(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    showOffer(text);
    return;
  }
  dropOffer();
  toast('Copied to clipboard');
}

async function follow(sessionId, token) {
  const url = (window.API_BASE || '') + '/api/browser/clipboard';
  for (let i = 0; i < 16; i++) {
    await new Promise(done => setTimeout(done, WAITS[Math.min(i, WAITS.length - 1)]));
    let answer;
    try {
      const response = await fetch(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, token }),
      });
      if (!response.ok) return;
      answer = await response.json();
    } catch (e) { return; }
    if (answer.text) { await deliver(answer.text); return; }
    if (answer.done) return;
  }
}

window.bpClipFollow = (body, response) => {
  if (body.type !== 'mouse' || (body.action !== 'mouseReleased' && body.action !== 'click')) return;
  if (!response.ok) return;
  response.clone().json().then(d => { if (d && d.clip) follow(body.session_id, d.clip); }).catch(() => {});
};
