// ── Learn practice: a popped-out practice chat (browser only) ────────────────
// The chat header's Pop Out opens this same app in a second window. Without
// this file that window loads outside practice: it cannot find the practice
// project and it writes to the real server. Here the second window is put back
// into practice (its data is the run's localStorage), tells the lesson window
// which chat it is showing, and closes when the run is left.
//
// The two windows share nothing but localStorage:
//   learn.practice.popout       {runId}       written by the lesson window on
//                                             enter, removed on leave
//   learn.practice.popoutShown  {runId, sid}  written by the popped window while
//                                             that chat is on screen

const LS_RUN = 'learn.practice.popout';
const LS_SHOWN = 'learn.practice.popoutShown';
const CHECK_MS = 400;
const BANNER = 'Practice only. This is your popped-out chat; nothing here is real.';
const ENDED = 'Practice ended. You can close this window.';

function _read(key) {
  try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch (e) { return null; }
}
function _write(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); }
  catch (e) { console.warn('[learn] could not tell the other practice window:', e); }
}

export const practicePopout = {
  // The window-slot writes popOutChat and the popped window make. Both are about
  // the practice chat only, so neither goes to the server.
  route(method, path) {
    if (method !== 'POST' || (path !== '/api/popout/claim' && path !== '/api/popout/release')) return null;
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  },
  // Lesson window.
  enter(runId) {
    const shown = _read(LS_SHOWN);
    if (shown && shown.runId !== runId) localStorage.removeItem(LS_SHOWN);
    _write(LS_RUN, { runId });
  },
  leave() {
    localStorage.removeItem(LS_RUN);
    localStorage.removeItem(LS_SHOWN);
  },
  // The session a popped window of this run is showing right now, or ''.
  shownSid(runId) {
    const s = _read(LS_SHOWN);
    return s && s.runId === runId ? String(s.sid || '') : '';
  },
};

function _chatOnScreen(sid) {
  const out = document.getElementById('agent-output-' + sid);
  if (!out) return false;
  const r = out.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && !!out.textContent.trim();
}

function _ended() {
  // Let go of the name, so a later Pop Out never lands on this dead window.
  window.name = '';
  window.close();
  // A window the script may not close says so instead of sitting there live.
  document.body.innerHTML = '<div id="lrn-popout-ended" style="position:fixed;inset:0;display:flex;'
    + 'align-items:center;justify-content:center;padding:24px;text-align:center;'
    + 'font:14px Inter,system-ui,sans-serif;color:var(--text,#4a3a2a);background:var(--bg,#fdfaf6)">'
    + ENDED + '</div>';
}

// Popped window only. `activate(runId)` switches this tab into practice.
export function bootPracticePopout(practicePid, activate) {
  const view = window.__mcPopout;
  if (!view || view.pid !== practicePid) return;
  const run = _read(LS_RUN);
  const runId = run ? String(run.runId || '') : '';
  // Practice even when the run is over: a window about the practice project
  // must never write to the server.
  activate(runId);

  // A beacon goes round the fetch routing: the slot release stays in the tab.
  const realBeacon = navigator.sendBeacon ? navigator.sendBeacon.bind(navigator) : null;
  if (realBeacon) navigator.sendBeacon = (url, data) => (String(url).includes('/api/popout/') ? true : realBeacon(url, data));

  let over = false;
  let timer = null;
  const check = () => {
    if (over) return;
    const now = _read(LS_RUN);
    if (!runId || !now || now.runId !== runId) {
      over = true;
      if (timer) clearInterval(timer);
      _ended();
      return;
    }
    const shown = _read(LS_SHOWN);
    const mine = !!shown && shown.runId === runId && shown.sid === view.sid;
    if (_chatOnScreen(view.sid)) { if (!mine) _write(LS_SHOWN, { runId, sid: view.sid }); }
    else if (mine) localStorage.removeItem(LS_SHOWN);
  };
  // bootPopoutChat (modal-manager.js) awaits this before it looks for the project:
  // the first project read went out before practice was on.
  window.beforePopoutChat = async () => {
    if (typeof window.fetchProjects === 'function') await window.fetchProjects();
    const banner = document.createElement('div');
    banner.className = 'lrn-root';
    banner.innerHTML = `<div class="lrn-banner">${BANNER}</div>`;
    document.body.appendChild(banner);
    document.documentElement.classList.add('lrn-popout');   // room for the banner
    timer = setInterval(check, CHECK_MS);
  };
  window.addEventListener('storage', (e) => { if (e.key === LS_RUN) check(); });
  window.addEventListener('pagehide', () => {
    const shown = _read(LS_SHOWN);
    if (shown && shown.sid === view.sid) localStorage.removeItem(LS_SHOWN);
  });
}
