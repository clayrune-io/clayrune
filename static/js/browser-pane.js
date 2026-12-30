// ── Browser pane (Part B) ────────────────────────────────────────────────────
// A visible, interactive browser inside Clayrune. Backend (mc/blueprints/
// browser_routes.py) runs a headless Chromium and screencasts JPEG frames over
// CDP; this pane renders them into an <img> and forwards mouse/keyboard/scroll
// back to /api/browser/input (coords scaled from the displayed image to the
// fixed VIEW_W×VIEW_H render viewport). ES module → everything shared via
// window.* (see discovery_es_module_cross_boundary_globals).

import { openStream, makeBlobPainter } from './browser-pane-stream.js';
import { makeActionNoticeLine } from './browser-pane-action-notice.js';
import { updateAddress } from './browser-pane-address-display.js';
import { inputTiming } from './browser-input-timing.js';

// Human-opened panes default to this persistent profile instead of a
// throwaway one — before this, every login typed into a hand-opened pane was
// gone on the next open (Ron, 2026-09-24). Managed callers use the separate
// guarded launch path. Its unnamed profile selection uses the explicit
// server setting `browser_default_profile`.
const BP_DEFAULT_PROFILE = 'main';

// MC-980: below this the pane is a full-screen phone-browser sheet, not the
// desktop floating window shrunk to fit — same breakpoint every other mobile
// surface in this app uses (mobile.js isMobileChatList). A live check, not a
// captured flag: resizing the HOST window across 960px (rotating a tablet,
// browser DevTools) should be as authoritative as the value at open time.
function _bpIsMobile() { return window.innerWidth <= 960; }

// A fresh/blank tab's real url is the literal string 'about:blank' — showing
// that text in the address bar (Ron, 2026-09-26: had to delete it by hand
// before typing) is not what any phone browser does. Every place that writes
// a URL into the bar goes through this so none of them can regress it back.
function _bpDisplayUrl(u) { return (!u || u === 'about:blank') ? '' : u; }

// A page-shaped emoji (\u{1F4C4}) here used to read as "new tab" (Ron,
// 2026-09-25) rather than "copy" -- an unambiguous two-overlapping-sheets
// glyph (the same shape most toolbars use for a copy action) replaces it.
const _BP_COPY_ICON_SVG =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
  '<rect x="9" y="9" width="13" height="13" rx="2"></rect>' +
  '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>';

// Crosshair for "pick an element" (the picker itself is static/js/browser-pick.js).
const _BP_PICK_ICON_SVG =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
  '<circle cx="12" cy="12" r="7"></circle><path d="M12 2v4M12 18v4M2 12h4M18 12h4"></path></svg>';

const BP_VIEW_W = 1280, BP_VIEW_H = 800;
// The page coordinate space clicks are mapped into. NOT a constant: CDP's
// Emulation.setDeviceMetricsOverride does not take effect, so a 1280x800
// window actually renders a 1264x649 content viewport once browser chrome and
// the scrollbar come out. Mapping into a hardcoded 1280x800 put a click at the
// bottom edge ~150px below where the user aimed, which is what made the pane
// feel misaligned on first load. The server now ships the frame's real
// deviceWidth/deviceHeight and we scale to that; the constants are only a
// first-frame fallback.
let _bpViewW = BP_VIEW_W, _bpViewH = BP_VIEW_H;
// True once the server has sent the frame's CSS-px size (w/h). From then on
// the decoded JPEG's own size is NOT the coordinate space: at a HiDPI launch
// (launch dpr, MC-976; --screen-info since MC-1090) the JPEG is dpr x the CSS viewport, so
// adopting naturalWidth mapped a centre click at dpr 2 to (1280,799) -- the
// page's bottom-right corner -- instead of (640,400).
let _bpServerDims = false;
let _bpSession = null, _bpES = null, _bpMoveTs = 0, _bpPressed = false;
let _bpOpenSeq = 0;   // bumped per openBrowserPane call; a call that is no longer the newest stops after its await
// The mouseup handler lives on `window` (a drag can end off the image), so it
// must be tracked and removed on teardown — otherwise every re-open stacks
// another listener bound to a now-detached <img>. The oldest stale one wins the
// shared _bpPressed flag and reports the release at a detached-rect corner, so
// clicks land in the corner instead of where the user clicked (feels dead).
let _bpUpHandler = null;
// Watches the pane's picture area and tells the server its size, so the page
// is laid out at exactly the size it is shown at (MC-976 zoom: a fixed
// 1280x800 page, or a popup's own tiny window, was stretched to fill the pane
// -- huge blurry text and black bars). Disconnected on teardown like the
// mouseup handler above.
let _bpViewObserver = null;
// Visibility/focus listeners belong to the current pane, like its observer.
let _bpReturnViewOff = null;
// Keeps a maximized pane filling the viewport across a browser-window resize
// (item 4 of the maximize spec). Tracked/removed on teardown like the mouseup
// handler above, for the same reason — a stale one bound to a detached `win`
// would keep resizing an element no longer on the page.
let _bpResizeHandler = null;
// MC-980 mobile menu's outside-click-closes listener — lives on `document`
// (the menu itself is a small popover, a click anywhere else should dismiss
// it), so like _bpUpHandler above it must be tracked and removed on
// teardown or every open/close cycle stacks another one bound to a detached
// menu forever.
let _bpMobMenuOffHandler = null;
// Set when a Ctrl/Cmd+V is let through to the browser, cleared by the `paste`
// event it should produce. Still set after the grace period => no paste event
// arrived, so fall back to the clipboard API. See the keydown handler.
let _bpPasteAt = 0;

// Clipboard-API paste. This is the FALLBACK, not the primary path: readText()
// needs a secure context (so it is undefined over plain-http on the LAN), needs
// the clipboard-read permission (permanently dead once "Block" is clicked), and
// does not exist for web content in Firefox at all. Returns true if it pasted.
async function _bpPasteViaApi() {
  try {
    const t = navigator.clipboard && await navigator.clipboard.readText();
    if (t) { _bpSend({ type: 'text', text: t }); return true; }
  } catch (err) {}
  return false;
}

// Copy the page's current selection to the HOST clipboard via
// /api/browser/selection — shared by the Ctrl/Cmd+C keydown handler and the
// toolbar copy button so both paths behave identically.
async function _bpCopySelection(cut, win) {
  try {
    const session = _bpSession;
    const target = win._bpActiveTab;
    const r = await fetch((window.API_BASE || '') + '/api/browser/selection', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: session, target_id: target }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || d.error || 'The visible tab is unavailable.');
    if (_bpSession !== session || win._bpActiveTab !== target) throw new Error('The visible tab changed.');
    if (d && d.text) {
      await navigator.clipboard.writeText(d.text);
      const canCut = cut && _bpSession === session && win._bpActiveTab === target;
      if (canCut)
        _bpSend({ type: 'key', key: 'Delete', code: 'Delete', keyCode: 46 });
      if (typeof showToast === 'function')
        showToast(canCut ? 'Cut to clipboard' : cut ? 'Copied. The tab changed before cutting.' : 'Copied to clipboard');
    } else if (typeof showToast === 'function') {
      showToast('Nothing selected in the page');
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast('Copy failed: ' + (err && err.message || err));
  }
}

const _bpKeyCodes = {
  Enter: 13, Backspace: 8, Tab: 9, Escape: 27, Delete: 46,
  ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39,
  Home: 36, End: 35, PageUp: 33, PageDown: 34,
};

// Typing is order-sensitive and each keystroke is its own POST: two in flight
// can land swapped ("rno" for "ron", an Enter ahead of the text before it).
// Keyboard-ish kinds therefore go through one chain, a request starting only
// once the previous settled. So do DISCRETE pointer events (press/release/click):
// a tap moves focus, and one that overtook the queued edits typed the tail of
// the previous word into the NEXT field. Continuous input (mouseMoved, wheel)
// stays fire-and-forget -- it carries no focus change and must not queue behind
// typing. A request that hangs is aborted after 5s so one stuck POST cannot
// freeze typing. NOTHING typed is logged here or server-side -- this carries
// passwords.
const _BP_ORDERED = new Set(['text', 'key', 'ime', 'edit', 'zoom', 'site']);
const _BP_ORDERED_MOUSE = new Set(['mousePressed', 'mouseReleased', 'click']);
const _BP_EDIT_MAX_BACKSPACES = 256;   // the server clamps one `edit` to this many
const _bpOrderedQueue = [];
let _bpOrderedBusy = false;

// Two queued text bodies -> one that does the same thing, or null. While a POST
// is in flight the next keystrokes pile up behind it; over a tunnel a POST costs
// a whole round trip, so sending each as its own request made the Nth letter
// appear ~N round trips late (12 characters took 4-6s on the emulator, measured
// 2026-10-02). `b` runs after `a`, so b's Backspaces eat a's tail first.
//   text+text -> text (concatenated);  edit+edit -> edit.
// Code points throughout, like _bpDiffEdit: an emoji is one Backspace.
function _bpMergeTextBodies(a, b) {
  if (a.session_id !== b.session_id || a.type !== b.type) return null;
  // A pinch streams absolute targets: only the newest matters.
  if (a.type === 'zoom' || a.type === 'site') return b;
  if (a.type === 'text') return { ...a, text: (a.text || '') + (b.text || '') };
  if (a.type !== 'edit') return null;
  const aText = Array.from(a.text || ''), bBack = b.delete || 0;
  const back = (a.delete || 0) + Math.max(0, bBack - aText.length);
  if (back > _BP_EDIT_MAX_BACKSPACES) return null;
  return { ...a, delete: back, text: aText.slice(0, Math.max(0, aText.length - bBack)).join('') + (b.text || '') };
}

// Order is the contract: ONE request in flight, the next starting once it
// settled, and only ADJACENT text bodies merge -- a key / press / release
// between them is a barrier nothing crosses. A request that hangs is aborted
// after 5s so one stuck POST cannot freeze typing.
function _bpPumpOrdered() {
  if (_bpOrderedBusy) return;
  _bpOrderedBusy = true;
  const url = (window.API_BASE || '') + '/api/browser/input';
  (async () => {
    try {
      while (_bpOrderedQueue.length) {
        let body = _bpOrderedQueue.shift();
        for (let m; _bpOrderedQueue.length && (m = _bpMergeTextBodies(body, _bpOrderedQueue[0])); ) {
          inputTiming.merged(m, body, _bpOrderedQueue[0]);
          body = m; _bpOrderedQueue.shift();
        }
        const timing = inputTiming.sent(body);
        try {
          const response = await fetch(url, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
            signal: typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(5000) : undefined,
          });
          inputTiming.ack(timing, response);
          _bpNoteSendFailure(response);
          window.bpClipFollow?.(body, response);   // browser-pane-clipboard.js
        } catch (e) { inputTiming.failed(timing); /* aborted or offline: keep typing alive */ }
      }
    } finally { _bpOrderedBusy = false; }
  })();
}

function _bpSend(body) {
  if (!_bpSession) return;
  const full = { session_id: _bpSession, ...body };
  const ordered = _BP_ORDERED.has(body.type) || (body.type === 'mouse' && _BP_ORDERED_MOUSE.has(body.action));
  if (ordered) {
    inputTiming.queued(full, _bpOrderedQueue.length);
    _bpOrderedQueue.push(full); _bpPumpOrdered(); return;
  }
  fetch((window.API_BASE || '') + '/api/browser/input', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(full),
  }).catch(() => {});
}

// A rejected input POST used to vanish: a server that predates the `edit` kind
// answers 400 to every touch-typed word, and the pane just sat there with the
// keyboard open and nothing arriving. Say so (throttled; never the payload).
let _bpFailToastAt = 0;
function _bpNoteSendFailure(res) {
  if (!res || res.ok || Date.now() - _bpFailToastAt < 5000) return;
  _bpFailToastAt = Date.now();
  if (typeof showToast === 'function') showToast(`Input did not reach the page (HTTP ${res.status}). Is the Clayrune server up to date?`);
}

// Soft-keyboard (touch) typing. Android Gboard does not deliver one clean
// keydown per letter: it reports key 'Unidentified' / keyCode 229 and moves
// text through composition (a whole word stays "composing" until space) or
// beforeinput/input. Forwarding keydowns therefore drops the letters, so on a
// touch device the hidden input's own value is the source of truth and every
// `input` event is mirrored to the page as a diff (see _bpDiffEdit). Desktop
// (incl. CJK IME, whose composition the page should underline) is unchanged.
// "Desktop site" on Android drops "Android" from the UA, hence the pointer test.
function _bpIsTouchTyping() {
  try {
    return /Android/i.test(navigator.userAgent) || window.matchMedia('(pointer: coarse)').matches;
  } catch (e) { return false; }
}

// Re-create, for the dashboard's document-level listeners only, the mouse events
// a tap would have produced had we not cancelled touchend.
function _bpReplayTapToHost(target, x, y) {
  if (!target) return;
  const init = { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y, button: 0 };
  try {
    target.dispatchEvent(new MouseEvent('mousedown', { ...init, buttons: 1 }));
    target.dispatchEvent(new MouseEvent('mouseup', { ...init, buttons: 0 }));
    target.dispatchEvent(new MouseEvent('click', { ...init, buttons: 0 }));
  } catch (err) { /* cosmetic: dismissers just stay open */ }
}

// What the page must do to turn `prev` into `next`, assuming its caret sits at
// the end: Backspace the changed tail of `prev`, then type the changed tail of
// `next`. Handles typing, deleting, autocorrect and suggestion replacement
// uniformly. Counts code points (not UTF-16 units) so an emoji is one Backspace.
function _bpDiffEdit(prev, next) {
  let i = 0;
  const n = Math.min(prev.length, next.length);
  while (i < n && prev.charCodeAt(i) === next.charCodeAt(i)) i++;
  if (i > 0 && (prev.charCodeAt(i - 1) & 0xFC00) === 0xD800) i--;   // never split a surrogate pair
  return { del: Array.from(prev.slice(i)).length, text: next.slice(i) };
}

// The <img> is width:100%;height:100% (fills the pane) with object-fit:contain
// (letterboxes the frame inside it) -- so img.getBoundingClientRect() is the
// WHOLE pane, not the picture. Every coordinate/delta must map through the
// CONTENT rect (the letterboxed picture itself), not the element box, or a
// click on the frame's edge lands in a letterbox bar instead.
function _bpContentRect(img) {
  const r = img.getBoundingClientRect();
  const scale = Math.min(r.width / _bpViewW, r.height / _bpViewH) || 1;
  const w = _bpViewW * scale, h = _bpViewH * scale;
  return { left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, width: w, height: h, scale };
}

function _bpCoords(img, e) {
  const c = _bpContentRect(img);
  return {
    x: Math.max(0, Math.min(_bpViewW, (e.clientX - c.left) / c.scale)),
    y: Math.max(0, Math.min(_bpViewH, (e.clientY - c.top) / c.scale)),
  };
}

// url        — page to open (launch mode) or the label to seed the bar with.
// projectId  — owning project (defaults to the active one).
// sessionId  — OPTIONAL. When given, ATTACH the pane to that already-running
//              session (e.g. one an agent launched via /api/browser/launch)
//              instead of spawning a new one. This is how an agent surfaces a
//              server-side session into the user's UI — see the
//              `[browser-attach:<sid>]` control in browser-chat-marker.js.
// profile    — OPTIONAL. Name of a persistent, signed-in Chromium profile
//              (`~/.clayrune/browser_profiles_named/<name>`). Omit for the
//              throwaway default; pass one for a site you keep logging into.
//              Naming a profile that is already open adopts that session.
async function openBrowserPane(url, projectId, sessionId, profile) {
  // Detach the current VIEW without stopping its backend session — opening or
  // switching must not kill a session another agent (or you) may still want.
  // Only the × button / per-session stop actually ends a session.
  _bpDetachView();
  // Two calls can overlap (a double-click on the Browser button, "View" on the
  // toast while the restore-on-load is still attaching). Each awaits a request
  // below; only the newest goes on to build a pane.
  const openSeq = ++_bpOpenSeq;
  const pid = projectId || window.currentProjectId ||
    (typeof activeProjectId !== 'undefined' ? activeProjectId : null) || 'mission_control';
  let curProfile = null;
  let desktopSite = false;   // the session's "Desktop site" choice; lives server-side, persists with the session
  if (sessionId) {
    // Attach mode: adopt the existing session, read its current URL for the bar.
    _bpSession = sessionId;
    try {
      const st = await fetch((window.API_BASE || '') +
        `/api/project/${encodeURIComponent(pid)}/browser/status`).then(r => r.json());
      const s = (st.sessions || []).find(x => x.session_id === sessionId);
      if (s) { curProfile = s.profile || null; desktopSite = !!s.desktop_site; if (!url) url = s.url; }
    } catch (e) {}
    if (openSeq !== _bpOpenSeq) return;
  } else {
    let data;
    try {
      const res = await fetch((window.API_BASE || '') + '/api/browser/launch', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project_id: pid, url: url || 'about:blank',
                               profile: profile || BP_DEFAULT_PROFILE,
                               dpr: window.devicePixelRatio || 1,
                               mobile: _bpIsMobile() }),
      });
      data = await res.json();
      if (!res.ok) throw new Error(data.error || 'launch failed');
    } catch (e) {
      alert('Browser pane unavailable: ' + e.message);
      return false;
    }
    // Superseded while launching: the session stays running and is listed in
    // the session menu; the newer call owns the view.
    if (openSeq !== _bpOpenSeq) return;
    _bpSession = data.session_id;
    curProfile = data.profile || null;
    desktopSite = !!data.desktop_site;
  }

  // ── DOM ──
  // MC-980: below 960px the pane is a full-screen phone-browser sheet — its
  // own layout, not the desktop floating window squeezed into a small box
  // (no drag, no resize, no minimize/maximize; tabs are a switcher screen,
  // not a strip; toolbar buttons that don't fit a phone's one-thumb reach
  // move into the bottom-bar menu). `mobile` is captured once for this open
  // (matches the `mobile` sent on /api/browser/launch above) so a HOST
  // resize mid-session doesn't half-migrate the DOM; the CDP device-mode
  // switch that actually matters for how the remote PAGE renders is separate
  // and DOES re-evaluate live, in `sendView` below.
  const mobile = _bpIsMobile();
  const win = document.createElement('div');
  win.id = 'mc-browser-pane';
  win.dataset.mobile = mobile ? '1' : '0';
  win.dataset.project = pid;
  if (mobile) {
    win.style.cssText =
      // var(--mc-app-vh, 100dvh): same convention .mc-settings-modal uses
      // (mobile.js sets the var from the VISUAL viewport) rather than a raw
      // 100dvh — Android WebView doesn't reliably recompute dvh after the
      // soft keyboard shows/hides. This IS the black-band fix: the old pane
      // was window.innerHeight*0.92 fixed at open time, so the address bar
      // (or its own screencast) ended up sized to a viewport the phone
      // browser chrome had already changed by the time it painted. Filling
      // the real live height and letting the middle area be flex:1 means
      // there is no gap left over for a band to appear in.
      'position:fixed;inset:0;width:100vw;height:var(--mc-app-vh, 100dvh);' +
      'background:#1e1e1e;border:none;border-radius:0;pointer-events:auto;' +
      'display:flex;flex-direction:column;overflow:hidden';
  } else {
    const W = Math.min(window.innerWidth * 0.96, 1120);
    const H = Math.min(window.innerHeight * 0.92, 760);
    win.style.cssText =
      `position:fixed;left:${Math.max(4, (window.innerWidth - W) / 2)}px;` +
      `top:${Math.max(4, (window.innerHeight - H) / 2)}px;width:${W}px;height:${H}px;` +
      // No hard-coded z-index: the pane joins the shared modal stacking order
      // (nextModalZ) below, so it behaves like every other pop-up instead of
      // pinning itself above everything. pointer-events:auto is required because
      // the #modal-layer host is pointer-events:none.
      'background:#1e1e1e;border:1px solid var(--border,#444);border-radius:10px;pointer-events:auto;' +
      'display:flex;flex-direction:column;box-shadow:0 12px 48px rgba(0,0,0,.5);overflow:hidden';
  }
  // Shared by both layouts: the picture area, IME shadow, downloads, and the
  // dialog/file-chooser overlays are identical on a phone and a desktop — a
  // phone browser doesn't need a different screencast surface, only a
  // different frame around it.
  const _bpMiddleHtml = `
    <div style="flex:1;position:relative;background:#000;display:flex;align-items:center;justify-content:center;overflow:hidden">
      <img data-bp="screen" tabindex="0"
        style="width:100%;height:100%;object-fit:contain;aspect-ratio:${BP_VIEW_W}/${BP_VIEW_H};outline:none;cursor:default;user-select:none;-webkit-touch-callout:none;-webkit-user-select:none" draggable="false">
      <!-- Real, editable keyboard-focus target (gap #7, IME). A plain
           tabindex <img> can receive keydown but browsers only ever engage an
           OS IME (Pinyin/Japanese/Korean input) over an editable element — a
           bare img never gets a compositionstart no matter how it's focused.
           This input takes over keyboard focus in its place; kept 1x1 and
           positioned at the last click so its native candidate window still
           tracks the caret roughly where the user is looking. -->
      <input data-bp="ime-shadow" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"
        style="position:absolute;left:0;top:0;width:1px;height:1px;padding:0;border:0;opacity:0;pointer-events:none">
      <div data-bp="downloads" style="position:absolute;right:8px;bottom:8px;display:flex;flex-direction:column;gap:4px;max-width:280px;pointer-events:none"></div>
      <div data-bp="dialog-overlay" style="display:none;position:absolute;inset:0;background:rgba(0,0,0,.55);align-items:center;justify-content:center;z-index:5">
        <div data-bp="dialog-box" style="background:#2a2a2a;border:1px solid #4a4a4a;border-radius:8px;padding:16px;width:320px;max-width:90%;color:#eee;font-size:13px;box-shadow:0 8px 24px rgba(0,0,0,.5)">
          <div data-bp="dialog-msg" style="white-space:pre-wrap;word-break:break-word;margin-bottom:10px;max-height:160px;overflow:auto"></div>
          <input data-bp="dialog-input" type="text" style="display:none;width:100%;box-sizing:border-box;padding:6px 8px;margin-bottom:10px;background:#111;border:1px solid #444;border-radius:6px;color:#eee">
          <div style="display:flex;justify-content:flex-end;gap:8px">
            <button data-bp="dialog-cancel" style="background:none;border:1px solid #555;color:#ddd;border-radius:6px;padding:5px 12px;cursor:pointer">Cancel</button>
            <button data-bp="dialog-ok" style="background:#3a7ae0;border:none;color:#fff;border-radius:6px;padding:5px 14px;cursor:pointer">OK</button>
          </div>
        </div>
      </div>
      <div data-bp="filechooser-overlay" style="display:none;position:absolute;inset:0;background:rgba(0,0,0,.55);align-items:center;justify-content:center;z-index:5">
        <div data-bp="filechooser-box" style="background:#2a2a2a;border:1px solid #4a4a4a;border-radius:8px;padding:16px;width:320px;max-width:90%;color:#eee;font-size:13px;box-shadow:0 8px 24px rgba(0,0,0,.5)">
          <div style="margin-bottom:10px">The page wants a file<span data-bp="filechooser-multi" style="display:none">s</span>.</div>
          <input data-bp="filechooser-input" type="file" style="width:100%;margin-bottom:10px;color:#eee">
          <div style="display:flex;justify-content:flex-end;gap:8px">
            <button data-bp="filechooser-cancel" style="background:none;border:1px solid #555;color:#ddd;border-radius:6px;padding:5px 12px;cursor:pointer">Cancel</button>
            <button data-bp="filechooser-ok" style="background:#3a7ae0;border:none;color:#fff;border-radius:6px;padding:5px 14px;cursor:pointer">Upload</button>
          </div>
        </div>
      </div>
    </div>`;
  if (mobile) {
    win.innerHTML = `
    <div data-bp="bar" style="display:flex;align-items:center;gap:8px;padding:calc(8px + env(safe-area-inset-top)) 10px 8px;background:#2a2a2a;flex:0 0 auto">
      <button data-bp="hide" title="Back to chat (the browser keeps running)" aria-label="Back to chat" style="background:none;border:none;color:#ddd;font-size:22px;line-height:1;cursor:pointer;padding:4px 8px;flex:0 0 auto"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="display:block"><path d="M5 9l7 7 7-7"/></svg></button>
      <form data-bp="urlform" style="display:contents">
      <input data-bp="url" type="text" inputmode="url" enterkeyhint="go" spellcheck="false" autocapitalize="off"
        value="${_bpDisplayUrl(url).replace(/"/g,'&quot;')}"
        placeholder="Search or type URL"
        style="flex:1;min-width:0;padding:10px 12px;font-size:14px;background:#111;border:1px solid #444;border-radius:8px;color:#eee;outline:none">
      </form>
      <span data-bp="spin" style="display:none;color:#888;font-size:12px;width:14px">&#9679;</span>
      <button data-bp="close" title="Close browser" aria-label="Close browser" style="background:none;border:none;color:#ff8a80;font-size:22px;line-height:1;cursor:pointer;width:40px;height:40px;padding:0;flex:0 0 auto">&#10005;</button>
    </div>
    <div data-bp="tabstrip" style="display:none"></div>
    ${_bpMiddleHtml}
    <div data-bp="bbar" style="display:flex;align-items:center;justify-content:space-around;padding:6px 6px calc(6px + env(safe-area-inset-bottom));background:#242424;flex:0 0 auto;position:relative">
      <button data-bp="back"   title="Back"    style="background:none;border:none;color:#ddd;font-size:20px;cursor:pointer;padding:8px 14px">&#8592;</button>
      <button data-bp="fwd"    title="Forward" style="background:none;border:none;color:#ddd;font-size:20px;cursor:pointer;padding:8px 14px">&#8594;</button>
      <button data-bp="reload" title="Reload"  style="background:none;border:none;color:#ddd;font-size:18px;cursor:pointer;padding:8px 14px">&#8635;</button>
      <button data-bp="tabsbtn" title="Tabs" aria-label="Tabs" style="background:none;border:1px solid #666;border-radius:5px;color:#ddd;font-size:12px;font-weight:700;cursor:pointer;padding:6px 10px;min-width:26px">${1}</button>
      <button data-bp="menu"    title="Menu" aria-label="Menu" style="background:none;border:none;color:#ddd;font-size:20px;cursor:pointer;padding:8px 14px">&#8942;</button>
      <div data-bp="mobmenu" style="display:none;flex-direction:column;position:absolute;right:6px;bottom:calc(100% + 6px);min-width:200px;background:#2a2a2a;border:1px solid #444;border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.5);overflow:hidden;z-index:6;font-size:13px;color:#eee">
        <button data-bp="mm-paste" style="background:none;border:none;color:#eee;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:10px">&#128203; Paste clipboard</button>
        <button data-bp="mm-copy" style="background:none;border:none;color:#eee;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:10px">${_BP_COPY_ICON_SVG} Copy selection</button>
        <button data-bp="print" style="background:none;border:0;color:#eee;text-align:left;padding:12px 16px;cursor:pointer">Print to PDF</button>
        <button data-bp="mm-pick" style="background:none;border:none;color:#eee;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:10px">${_BP_PICK_ICON_SVG} Pick element</button>
        <button data-bp="mm-desktop" role="menuitemcheckbox" aria-checked="false" style="background:none;border:none;color:#eee;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:10px;border-top:1px solid #3a3a3a"><span data-bp="mm-desktop-box" style="display:inline-block;width:16px;height:16px;border:2px solid #888;border-radius:3px;box-sizing:border-box;text-align:center;line-height:12px;font-size:12px;color:#111"></span> Desktop site</button>
        <button data-bp="mm-profile" style="background:none;border:none;color:#eee;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:8px;border-top:1px solid #3a3a3a">Profile: <span data-bp="profile" style="color:#9ecb9e"></span></button>
        <button data-bp="close" style="background:none;border:none;color:#ff8a80;text-align:left;padding:12px 16px;cursor:pointer;display:flex;align-items:center;gap:10px;border-top:1px solid #3a3a3a">&#10005; Close browser</button>
      </div>
    </div>
    <div data-bp="tabswitch" style="display:none;flex-direction:column;position:absolute;inset:0;background:#1e1e1e;z-index:7">
      <div style="display:flex;align-items:center;justify-content:space-between;padding:calc(10px + env(safe-area-inset-top)) 16px 10px;background:#2a2a2a;flex:0 0 auto">
        <span style="color:#eee;font-size:15px;font-weight:600">Tabs</span>
        <button data-bp="tabswitch-close" title="Close" style="background:none;border:none;color:#ddd;font-size:20px;cursor:pointer;padding:2px 8px">&#10005;</button>
      </div>
      <div data-bp="tabswitch-list" style="flex:1;overflow-y:auto;padding:8px 0"></div>
      <button data-bp="tabswitch-new" style="margin:10px 16px calc(16px + env(safe-area-inset-bottom));padding:12px;background:#3a7ae0;border:none;color:#fff;border-radius:8px;font-size:14px;cursor:pointer;flex:0 0 auto">+ New tab</button>
    </div>`;
  } else {
    win.innerHTML = `
    <div data-bp="bar" style="display:flex;align-items:center;gap:6px;padding:8px 10px;background:#2a2a2a;flex:0 0 auto;cursor:move;touch-action:none;user-select:none">
      <button data-bp="back"   title="Back"    style="background:none;border:none;color:#ddd;font-size:16px;cursor:pointer;padding:2px 6px">&#8592;</button>
      <button data-bp="fwd"    title="Forward" style="background:none;border:none;color:#ddd;font-size:16px;cursor:pointer;padding:2px 6px">&#8594;</button>
      <button data-bp="reload" title="Reload"  style="background:none;border:none;color:#ddd;font-size:15px;cursor:pointer;padding:2px 6px">&#8635;</button>
      <button data-bp="paste"  title="Paste clipboard into the page" style="background:none;border:none;color:#ddd;font-size:13px;cursor:pointer;padding:2px 6px">&#128203;</button>
      <button data-bp="copy"   title="Copy page selection to clipboard" style="background:none;border:none;color:#ddd;font-size:13px;cursor:pointer;padding:2px 6px;display:flex;align-items:center">${_BP_COPY_ICON_SVG}</button>
      <button data-bp="print" title="Print to PDF" aria-label="Print to PDF" style="background:none;border:0;color:#ddd;cursor:pointer;padding:2px 6px">&#128424;</button>
      <button data-bp="pick"   title="Pick an element and attach it to the chat" aria-label="Pick an element" style="background:none;border:none;color:#ddd;font-size:13px;cursor:pointer;padding:2px 6px;display:flex;align-items:center">${_BP_PICK_ICON_SVG}</button>
      <button data-bp="sessions" title="Browser sessions" style="background:none;border:none;color:#ddd;font-size:15px;cursor:pointer;padding:2px 6px;position:relative">&#9776;<span data-bp="sesscount" style="position:absolute;top:-3px;right:-3px;background:#4caf50;color:#000;font-size:9px;font-weight:700;border-radius:8px;padding:0 4px;line-height:14px;display:none"></span></button>
      <form data-bp="urlform" style="display:contents">
      <input data-bp="url" type="text" inputmode="url" enterkeyhint="go" spellcheck="false" autocapitalize="off"
        value="${_bpDisplayUrl(url).replace(/"/g,'&quot;')}"
        placeholder="Search or type URL"
        style="flex:1;min-width:60px;padding:6px 10px;font-size:13px;background:#111;border:1px solid #444;border-radius:6px;color:#eee;outline:none">
      </form>
      <span data-bp="profile" title="" style="font-size:10px;padding:0 6px;border:1px solid #4a4a4a;border-radius:99px;color:#9ecb9e;flex:0 0 auto;cursor:pointer;display:none"></span>
      <span data-bp="spin" style="color:#888;font-size:12px;width:14px">&#9679;</span>
      <button data-bp="minimize" title="Minimize" style="background:none;border:none;color:#ddd;font-size:16px;cursor:pointer;padding:2px 8px">&#8211;</button>
      <button data-bp="maximize" title="Maximize" aria-label="Maximize" style="background:none;border:none;color:#ddd;cursor:pointer;padding:2px 8px;display:flex;align-items:center">${_bpMaxIcon(false)}</button>
      <button data-bp="close" title="Close" style="background:none;border:none;color:#ddd;font-size:16px;cursor:pointer;padding:2px 8px">&#10005;</button>
    </div>
    <div data-bp="tabstrip" style="display:none;flex:0 0 auto;gap:2px;padding:4px 8px 0;background:#242424;overflow-x:auto"></div>
    ${_bpMiddleHtml}
    <div data-bp="grip" title="Drag to resize"
      style="position:absolute;right:1px;bottom:1px;width:22px;height:22px;cursor:nwse-resize;touch-action:none;background:linear-gradient(135deg,transparent 45%,#777 45%,#777 55%,transparent 55%,transparent 70%,#777 70%,#777 80%,transparent 80%);border-radius:0 0 9px 0"></div>`;
  }
  // Live inside #modal-layer (z-300 stacking context) alongside terminals and
  // other pop-ups, and take the next slot in the shared modal z-order so it
  // opens on top but does NOT stay pinned above later-focused windows.
  (document.getElementById('modal-layer') || document.body).appendChild(win);
  try { win.style.zIndex = nextModalZ++; } catch (e) { win.style.zIndex = 1000; }
  // Raise-to-front on interaction, exactly like focusModal does for modals, so
  // clicking another window brings it forward and this stops being always-on-top.
  win.addEventListener('mousedown', () => {
    try { win.style.zIndex = nextModalZ++; } catch (e) {}
  }, true);

  // Restore the last size/position the user left the pane at (clamped so a
  // resized-down window can't strand it off-screen). Not a mobile concept —
  // the sheet is always the full screen, nothing to remember between opens.
  if (!mobile) try {
    const g = JSON.parse(localStorage.getItem('mc_browser_pane_geom') || 'null');
    if (g && g.w > 240 && g.h > 180) {
      win.style.width = Math.min(g.w, window.innerWidth) + 'px';
      win.style.height = Math.min(g.h, window.innerHeight) + 'px';
      win.style.left = Math.max(0, Math.min(g.l, window.innerWidth - 60)) + 'px';
      win.style.top = Math.max(0, Math.min(g.t, window.innerHeight - 40)) + 'px';
    }
  } catch (e) {}
  const _bpSaveGeom = () => {
    if (mobile) return;
    try {
      localStorage.setItem('mc_browser_pane_geom', JSON.stringify(
        { l: win.offsetLeft, t: win.offsetTop, w: win.offsetWidth, h: win.offsetHeight }));
    } catch (e) {}
  };

  const $ = sel => win.querySelector(`[data-bp="${sel}"]`);
  const img = $('screen'), urlInput = $('url'), spin = $('spin');
  const showActionNotice = makeActionNoticeLine(img.parentElement);
  const imeShadow = $('ime-shadow');
  inputTiming.observeInput(imeShadow);
  const printButton = $('print');
  const printPage = () => {
    if (printButton.hidden || !win._bpActiveTab) return;
    const menu = $('mobmenu');
    if (menu) menu.style.display = 'none';
    const sid = _bpSession;
    const targetId = win._bpActiveTab;
    import('./browser-pane-print.js').then(module => module.printPage(sid, targetId))
      .catch(() => window.showToast?.('The print control could not open.'));
  };
  printButton.addEventListener('click', printPage);

  // Profile indicator — the sessions menu already lets you SWITCH profile,
  // but gave no ambient sign of which one a pane is currently on. A signed-in
  // ('main' or a named saved login) badge is green; a throwaway session (only
  // reachable today via an agent launch with no profile) is dim so a
  // just-typed login is visibly at risk of being lost on close.
  const profileBadge = $('profile');
  const _bpSetProfileBadge = (name) => {
    if (name) {
      profileBadge.textContent = name;
      profileBadge.title = `Signed-in profile: ${name} — click for sessions/profiles`;
      profileBadge.style.display = '';
      profileBadge.style.color = '#9ecb9e'; profileBadge.style.borderColor = '#4a4a4a';
    } else {
      profileBadge.textContent = 'temp';
      profileBadge.title = 'Throwaway session — closing it loses any login (click for sessions/profiles)';
      profileBadge.style.display = '';
      profileBadge.style.color = '#e0b366'; profileBadge.style.borderColor = '#5a4a30';
    }
  };
  _bpSetProfileBadge(curProfile);
  profileBadge.onclick = (e) => { e.stopPropagation(); _bpToggleSessionMenu(win, pid); };

  win.querySelectorAll('[data-bp="close"]').forEach(btn => { btn.onclick = closeBrowserPane; });
  $('back').onclick = () => _bpSend({ type: 'back' });
  $('fwd').onclick = () => _bpSend({ type: 'forward' });
  $('reload').onclick = () => _bpSend({ type: 'reload' });
  // A real <form> + 'submit', not a keydown('Enter') check: Android's virtual
  // keyboard "Go"/search action frequently delivers keydown as keyCode 229 /
  // key:"Unidentified" instead of a real Enter (Ron, 2026-09-26 — typed a URL
  // on the mobile pane, tapped Go, nothing happened). Submitting a <form> is
  // the one thing every mobile keyboard's action button reliably triggers
  // regardless of what keydown reports for it; a real Enter key still works
  // the same way, since pressing Enter in a form field submits the form.
  const urlForm = $('urlform');
  (urlForm || urlInput).addEventListener('submit', e => {
    e.preventDefault();
    _bpSend({ type: 'navigate', url: urlInput.value.trim() });
    imeShadow.focus();
  });
  // Tap-to-select, like every browser's own address bar: focusing the field
  // selects the existing URL (or does nothing to an already-empty
  // about:blank field) so typing replaces it instead of editing in place.
  urlInput.addEventListener('focus', () => urlInput.select());

  if (mobile) {
    // ── mobile: bottom-bar menu (clipboard/copy/profile) — same handlers the
    // desktop toolbar buttons use, just reached through one "⋮" instead of
    // three buttons a thumb has no room for next to a full-width address bar.
    const menu = $('mobmenu');
    $('menu').onclick = (e) => {
      e.stopPropagation();
      menu.style.display = menu.style.display === 'none' ? 'flex' : 'none';
    };
    if (_bpMobMenuOffHandler) document.removeEventListener('pointerdown', _bpMobMenuOffHandler, true);
    _bpMobMenuOffHandler = (e) => {
      if (menu.style.display !== 'none' && !menu.contains(e.target) && !e.target.closest('[data-bp="menu"]'))
        menu.style.display = 'none';
    };
    document.addEventListener('pointerdown', _bpMobMenuOffHandler, true);
    // No imeShadow.focus() here (that raised the keyboard for nothing); the
    // text goes to whatever the page has focused via CDP either way. When the
    // clipboard API is unavailable (plain http) the paste sheet takes over.
    $('mm-paste').onclick = () => { menu.style.display = 'none'; pasteFromClipboard(); };
    $('mm-copy').onclick = async () => { menu.style.display = 'none'; imeShadow.focus(); await _bpCopySelection(false, win); };
    // "Back to chat" HIDES the pane (same minimize path as desktop, chip in the
    // dock) and leaves the session running; only the menu's "Close browser"
    // ends it. It used to POST /api/browser/stop behind a back arrow, so a
    // reflexive "go back" killed the session (Ron, 2026-10-02).
    $('hide').onclick = () => { menu.style.display = 'none'; _bpMinimizePane(win, pid); };
    $('mm-profile').onclick = (e) => { e.stopPropagation(); menu.style.display = 'none'; _bpToggleSessionMenu(win, pid); };
    // The profile name sits INSIDE this item on a phone; its own desktop-badge
    // handler stopped the tap before it reached here, leaving the menu open.
    profileBadge.onclick = null;
    // "Desktop site", like Chrome's: the server swaps the UA and reloads the page
    // under it; the choice is remembered on the session, not in this tab.
    const paintDesktopSite = () => {
      $('mm-desktop').setAttribute('aria-checked', desktopSite ? 'true' : 'false');
      const box = $('mm-desktop-box');
      box.textContent = desktopSite ? '✓' : '';
      box.style.background = desktopSite ? '#9ecb9e' : 'none';
    };
    paintDesktopSite();
    $('mm-desktop').onclick = () => {
      desktopSite = !desktopSite;
      paintDesktopSite();
      menu.style.display = 'none';
      _bpSend({ type: 'site', desktop: desktopSite });
    };

    // ── mobile: tab switcher screen, not a strip — see _bpRenderMobileTabSwitcher.
    const switcher = $('tabswitch');
    $('tabsbtn').onclick = () => { switcher.style.display = 'flex'; _bpRenderMobileTabSwitcher(win); };
    $('tabswitch-close').onclick = () => { switcher.style.display = 'none'; };
    $('tabswitch-new').onclick = () => {
      _bpSend({ type: 'new_tab' });
      switcher.style.display = 'none';
      urlInput.value = ''; urlInput.focus();
    };
  } else {
    $('minimize').onclick = () => _bpMinimizePane(win, pid);
    // Touch has no Ctrl+V, so the keyboard path can't be the only way in. The
    // prompt box is itself a native paste target, which is what makes this work
    // on a phone (long-press → Paste) and wherever readText() is unavailable.
    $('paste').onclick = async () => {
      imeShadow.focus();
      if (await _bpPasteViaApi()) return;
      const t = prompt('Paste here and press OK — this types it into the page:');
      if (t) _bpSend({ type: 'text', text: t });
    };
    $('copy').onclick = async () => { imeShadow.focus(); await _bpCopySelection(false, win); };
    $('sessions').onclick = (e) => { e.stopPropagation(); _bpToggleSessionMenu(win, pid); };
  }

  // Element picker (own module): wires the pick / mm-pick buttons above.
  if (window.bpPickInit) window.bpPickInit({
    win, img, mobile,
    getSession: () => _bpSession,
    getTarget: () => win._bpActiveTab,
    getProject: () => pid,
    geometry: () => ({ ..._bpContentRect(img), viewW: _bpViewW, viewH: _bpViewH }),
  });

  // ── move (drag the toolbar) + resize (corner grip) — pointer events cover
  //    mouse and touch alike; setPointerCapture keeps the gesture even off-element.
  //    Not wired at all on mobile: the sheet is fixed full-screen, no window
  //    geometry to drag or resize (item 3 of MC-980's report — a draggable
  //    floating window is exactly what a phone pane must NOT be). `grip`
  //    itself doesn't exist in the mobile markup, so `bar`/`grip` are only
  //    used past this point when `!mobile`.
  const bar = $('bar'), grip = $('grip');
  let drag = null, rz = null;
  if (!mobile) {
    bar.addEventListener('pointerdown', e => {
      if (e.target.closest('button') || e.target.tagName === 'INPUT') return;  // let controls work
      if (_bpMaxState) return;  // dragging a maximized pane would strand it mid-move, half-restored
      drag = { sx: e.clientX, sy: e.clientY, l: win.offsetLeft, t: win.offsetTop };
      bar.setPointerCapture(e.pointerId);
    });
    bar.addEventListener('pointermove', e => {
      if (!drag) return;
      const nl = Math.max(80 - win.offsetWidth, Math.min(window.innerWidth - 60, drag.l + e.clientX - drag.sx));
      const nt = Math.max(0, Math.min(window.innerHeight - 40, drag.t + e.clientY - drag.sy));
      win.style.left = nl + 'px'; win.style.top = nt + 'px';
    });
    const _endDrag = () => { if (drag) { drag = null; _bpSaveGeom(); } };
    bar.addEventListener('pointerup', _endDrag);
    bar.addEventListener('pointercancel', _endDrag);
    grip.addEventListener('pointerdown', e => {
      e.preventDefault();
      rz = { sx: e.clientX, sy: e.clientY, w: win.offsetWidth, h: win.offsetHeight };
      grip.setPointerCapture(e.pointerId);
    });
    grip.addEventListener('pointermove', e => {
      if (!rz) return;
      win.style.width = Math.max(320, Math.min(window.innerWidth, rz.w + e.clientX - rz.sx)) + 'px';
      win.style.height = Math.max(240, Math.min(window.innerHeight, rz.h + e.clientY - rz.sy)) + 'px';
    });
    const _endRz = () => { if (rz) { rz = null; _bpSaveGeom(); } };
    grip.addEventListener('pointerup', _endRz);
    grip.addEventListener('pointercancel', _endRz);
  }

  // ── touch state + long-press menu + paste sheet (shared by every layout) ──
  // A finger long-press on the frame can't raise the browser's native Paste
  // menu (the frame is an <img>, and the real field lives in the remote page),
  // so the pane shows its own Paste / Copy menu at the finger. Paste reads the
  // clipboard when the browser allows it and otherwise opens the paste sheet:
  // a plain textarea, which every phone lets you long-press -> Paste into.
  let touch = null, lastTouchAt = 0, lpTimer = null, lpHideTimer = null;
  // Pinch-to-zoom: the page's own scale (reported by each frame), and the
  // gesture in flight. mc/browser_zoom.py applies pinch scale in Chromium.
  let pageScale = 1, pinch = null;
  const _pinchGeom = (e) => {
    const a = e.touches[0], b = e.touches[1];
    return { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1,
             cx: (a.clientX + b.clientX) / 2, cy: (a.clientY + b.clientY) / 2 };
  };
  const _sendPinch = (p) => {
    p.sentAt = Date.now();
    _bpSend({ type: 'zoom', scale: p.target, ..._bpCoords(img, { clientX: p.cx, clientY: p.cy }) });
  };
  const box0 = img.parentElement;
  const lpBtn = 'background:none;border:none;color:#eee;padding:12px 18px;font-size:15px;cursor:pointer;touch-action:manipulation';
  const lpMenu = document.createElement('div');
  lpMenu.dataset.bp = 'lp-menu';
  lpMenu.style.cssText = 'display:none;position:absolute;z-index:6;background:#2a2a2a;border:1px solid #555;border-radius:10px;box-shadow:0 6px 20px rgba(0,0,0,.5);overflow:hidden';
  lpMenu.innerHTML = `<button data-bp="lp-paste" style="${lpBtn}">Paste</button><button data-bp="lp-copy" style="${lpBtn};border-left:1px solid #444">Copy</button>`;
  box0.appendChild(lpMenu);
  const pasteSheet = document.createElement('div');
  pasteSheet.dataset.bp = 'paste-sheet';
  // Pinned to the TOP of the frame area so the soft keyboard never covers it.
  pasteSheet.style.cssText = 'display:none;position:absolute;left:0;right:0;top:0;z-index:8;background:#2a2a2a;border-bottom:1px solid #555;padding:10px;flex-direction:column;gap:8px';
  pasteSheet.innerHTML = `
    <div style="color:#bbb;font-size:12px">Long-press the box, choose Paste, then Send. It is typed into the page.</div>
    <textarea data-bp="paste-text" rows="3" autocomplete="off" autocapitalize="off" spellcheck="false"
      style="width:100%;box-sizing:border-box;font-size:16px;background:#111;color:#eee;border:1px solid #444;border-radius:8px;padding:8px"></textarea>
    <div style="display:flex;justify-content:flex-end;gap:8px">
      <button data-bp="paste-cancel" style="background:none;border:1px solid #555;color:#ddd;border-radius:6px;padding:8px 14px;cursor:pointer">Cancel</button>
      <button data-bp="paste-send" style="background:#3a7ae0;border:none;color:#fff;border-radius:6px;padding:8px 18px;cursor:pointer">Send</button>
    </div>`;
  box0.appendChild(pasteSheet);
  const pasteText = pasteSheet.querySelector('[data-bp="paste-text"]');
  const hideLongPress = () => { clearTimeout(lpHideTimer); lpMenu.style.display = 'none'; };
  const openPasteSheet = () => {
    hideLongPress();
    pasteText.value = '';
    pasteSheet.style.display = 'flex';
    pasteText.focus();
  };
  const closePasteSheet = () => { pasteSheet.style.display = 'none'; pasteText.blur(); };
  pasteSheet.querySelector('[data-bp="paste-cancel"]').onclick = closePasteSheet;
  pasteSheet.querySelector('[data-bp="paste-send"]').onclick = () => {
    const t = pasteText.value;
    closePasteSheet();
    if (t) _bpSend({ type: 'text', text: t });
  };
  const pasteFromClipboard = async () => { if (!(await _bpPasteViaApi())) openPasteSheet(); };
  const showLongPress = (t, cx, cy) => {
    if (!t || t.long) return;
    t.long = true;
    // Click first so the remote field under the finger is focused when Paste lands.
    const c = _bpCoords(img, { clientX: cx, clientY: cy });
    _bpSend({ type: 'mouse', action: 'mousePressed', button: 'left', buttons: 1, clickCount: 1, ...c });
    _bpSend({ type: 'mouse', action: 'mouseReleased', button: 'left', buttons: 0, clickCount: 1, ...c });
    const r = box0.getBoundingClientRect();
    lpMenu.style.display = 'flex';
    lpMenu.style.left = Math.max(4, Math.min(r.width - lpMenu.offsetWidth - 4, cx - r.left - lpMenu.offsetWidth / 2)) + 'px';
    lpMenu.style.top = Math.max(4, cy - r.top - lpMenu.offsetHeight - 16) + 'px';
    try { if (navigator.vibrate) navigator.vibrate(12); } catch (e) {}
    clearTimeout(lpHideTimer); lpHideTimer = setTimeout(hideLongPress, 7000);
  };
  lpMenu.querySelector('[data-bp="lp-paste"]').onclick = () => { hideLongPress(); pasteFromClipboard(); };
  lpMenu.querySelector('[data-bp="lp-copy"]').onclick = () => { hideLongPress(); _bpCopySelection(false, win); };

  // ── mobile: the soft keyboard must not re-layout the pane ──
  // mobile.js shrinks --mc-app-vh by the keyboard's height whenever a text field
  // is focused (the hidden ime-shadow counts), so every keyboard open shrank the
  // pane, re-fit the remote page to the shorter box (the ResizeObserver below
  // reports it) and rescaled the frame under the user's finger. Freeze the pane
  // at its full height while focus is inside it: the keyboard then overlays the
  // bottom of the frame, the frame stays put, and the browser pans only if it
  // must reveal the focused input. Thawed when focus leaves the pane, and on
  // rotation (a stale frozen height would be the wrong shape).
  if (mobile) {
    let frozenH = 0, frozenW = 0;
    const freeze = () => {
      if (frozenH) return;
      const h = Math.max(win.getBoundingClientRect().height, window.innerHeight);
      if (h < 100) return;
      frozenH = h; frozenW = window.innerWidth;
      win.style.height = h + 'px';
    };
    const thaw = () => { if (!frozenH) return; frozenH = 0; win.style.height = 'var(--mc-app-vh, 100dvh)'; };
    win.addEventListener('focusin', freeze);
    win.addEventListener('focusout', () => setTimeout(() => { if (!win.contains(document.activeElement)) thaw(); }, 0));
    if (_bpResizeHandler) window.removeEventListener('resize', _bpResizeHandler);
    _bpResizeHandler = () => {
      if (!frozenH || window.innerWidth === frozenW) return;
      thaw();
      setTimeout(() => { if (win.contains(document.activeElement)) freeze(); }, 400);
    };
    window.addEventListener('resize', _bpResizeHandler);
  }

  // ── input forwarding ──
  img.addEventListener('mousedown', e => {
    e.preventDefault(); _bpPressed = true;
    // Keyboard focus goes to imeShadow, not img (see its declaration) — parked
    // at the click point so an OS IME's candidate window follows the caret.
    imeShadow.style.left = e.offsetX + 'px'; imeShadow.style.top = e.offsetY + 'px';
    _resetShadow();
    imeShadow.focus();
    const c = _bpCoords(img, e);
    _bpSend({ type: 'mouse', action: 'mousePressed', button: 'left', buttons: 1, clickCount: 1, ...c });
  });
  // Replace any prior handler so exactly one mouseup listener is ever live.
  if (_bpUpHandler) window.removeEventListener('mouseup', _bpUpHandler);
  _bpUpHandler = function _bpUp(e) {
    if (!_bpPressed) return; _bpPressed = false;
    const c = _bpCoords(img, e);
    _bpSend({ type: 'mouse', action: 'mouseReleased', button: 'left', buttons: 0, clickCount: 1, ...c });
  };
  window.addEventListener('mouseup', _bpUpHandler);
  img.addEventListener('mousemove', e => {
    const now = Date.now(); if (now - _bpMoveTs < 55) return; _bpMoveTs = now;
    const c = _bpCoords(img, e);
    _bpSend({ type: 'mouse', action: 'mouseMoved', buttons: _bpPressed ? 1 : 0, ...c });
  });
  // Right-click: forward to the page as a real right button click instead of
  // popping Clayrune's own context menu over the frame. Without preventDefault
  // here the HOST page's menu ("Inspect", "Save image as…" for the <img>
  // itself) appeared instead of anything the target page could ever show.
  img.addEventListener('contextmenu', e => {
    e.preventDefault();
    // A finger long-press fires this too (Android's own timing). That is the
    // paste/copy gesture, not a right click -- open the pane's menu instead.
    if (touch || Date.now() - lastTouchAt < 1500) { if (touch) showLongPress(touch, e.clientX, e.clientY); return; }
    const c = _bpCoords(img, e);
    _bpSend({ type: 'mouse', action: 'click', button: 'right', clickCount: 1, ...c });
  });
  img.addEventListener('wheel', e => {
    e.preventDefault(); const c = _bpCoords(img, e);
    _bpSend({ type: 'wheel', deltaX: e.deltaX, deltaY: e.deltaY, ...c });
  }, { passive: false });
  imeShadow.addEventListener('keydown', async e => {
    // While an IME composition is in progress, the browser also fires keydown
    // for each keystroke that builds it (e.g. every Latin letter typed toward
    // a Pinyin candidate) with e.isComposing true. Forwarding those as text
    // too would double-send: the composed characters arrive again, correctly,
    // on compositionend below.
    if (e.isComposing) return;
    const mod = (e.ctrlKey || e.metaKey) && !e.altKey;
    const k = (e.key || '').toLowerCase();
    if (mod && !e.shiftKey && k === 'p') {
      e.preventDefault();
      if (!e.repeat) printPage();
      return;
    }
    // ── clipboard bridge (host clipboard <-> the page in the pane) ──
    if (mod && k === 'v') {                       // paste: host clipboard → page
      // Deliberately NO preventDefault here. Cancelling the Ctrl+V keydown also
      // cancels the native `paste` event — which was the whole bug: the pane
      // suppressed the one clipboard path that always works and then relied on
      // clipboard.readText(), which needs a secure context AND a permission the
      // user may have blocked. Measured in Chromium: with preventDefault only
      // the keydown fires; without it, a `paste` event follows carrying the
      // text. The listener below consumes it and clears _bpPasteAt.
      _bpPasteAt = Date.now();
      setTimeout(async () => {
        if (!_bpPasteAt) return;                  // the paste event handled it
        _bpPasteAt = 0;
        if (await _bpPasteViaApi()) return;
        if (typeof showToast === 'function')
          showToast('Paste blocked by the browser — use the 📋 button in the pane toolbar');
      }, 200);
      return;
    }
    if (mod && (k === 'c' || k === 'x')) {          // copy / cut: page selection → host
      e.preventDefault();
      await _bpCopySelection(k === 'x', win);
      return;
    }
    if ((e.ctrlKey || e.metaKey || e.altKey) &&
        !['Control', 'Alt', 'Meta', 'Shift'].includes(e.key)) {
      // Forward every other modified combo (Ctrl+F, Ctrl+A, Alt+ArrowDown, …)
      // to the PAGE instead of letting it through to the host (gap #7) —
      // before this, `return` here left the keydown unhandled and Clayrune's
      // own browser chrome caught it (Ctrl+F opened the host's Find, not the
      // pane's). _key_event_params (browser_routes.py) already parses this
      // "Ctrl+f"-style combo string, same convention _bpKeyCodes/{v,c,x} above
      // don't need since those are pane-local shortcuts, not page ones.
      // The e.key exclusion matters: pressing Ctrl alone fires its OWN keydown
      // (key:'Control', ctrlKey:true) before the letter's — without it every
      // Ctrl-anything chord sent a bogus leading "Ctrl+Control" first.
      e.preventDefault();
      let combo = '';
      if (e.ctrlKey) combo += 'Ctrl+';
      if (e.altKey) combo += 'Alt+';
      if (e.metaKey) combo += 'Meta+';
      combo += e.key;
      _bpSend({ type: 'key', key: combo, code: e.code, keyCode: e.keyCode });
      return;
    }
    // A bare modifier press (Ctrl/Alt/Meta/Shift alone, no other key yet) is
    // not a shortcut and forwards nothing — but IS the host's own chord in
    // progress, so let it through rather than preventDefault-ing it for no
    // reason.
    if (['Control', 'Alt', 'Meta', 'Shift'].includes(e.key)) return;
    if (_bpIsTouchTyping()) {
      // Soft keyboard: text is mirrored from the `input` event below, never from
      // keydown (Gboard reports 229/'Unidentified' for ordinary letters, and
      // preventDefault-ing those is what ate the typing). So leave every text
      // key alone, and Backspace too while the shadow holds text -- the field
      // deletes it and `input` forwards the deletion. Anything else (Enter, Tab,
      // arrows, Backspace on an empty field) is a real key for the page.
      if (e.keyCode === 229 || e.key === 'Unidentified' || e.key.length === 1) return;
      if (e.key === 'Backspace' && imeShadow.value) return;
      if (e.key === 'Backspace') _bpLastBackspaceAt = Date.now();
      if (e.key === 'Enter') _resetShadow();     // a new line is a new typing context
    }
    e.preventDefault();
    if (e.key.length === 1) _bpSend({ type: 'text', text: e.key });
    else if (_bpKeyCodes[e.key] != null)
      _bpSend({ type: 'key', key: e.key, code: e.code, keyCode: _bpKeyCodes[e.key] });
  });

  // ── touch typing: the shadow input's VALUE is the source of truth ──
  // `_shadowMirror` is what the page has been sent for the shadow's current
  // value. Each `input` event sends the diff against it (see _bpDiffEdit), so a
  // word Gboard keeps "composing" until space reaches the page letter by letter
  // (an email or password with no space would otherwise never commit), a
  // suggestion pick replaces rather than doubles, and Backspace deletes one.
  // The shadow is emptied a beat after typing stops (never mid-composition) so
  // it can't grow, and on every new tap so a stale word can't be autocorrected
  // into text that now belongs to a different field.
  let _shadowMirror = '', _shadowComposing = false, _shadowResetTimer = null, _bpLastBackspaceAt = 0;
  const _resetShadow = () => {
    clearTimeout(_shadowResetTimer);
    if (_shadowComposing) return;
    imeShadow.value = ''; _shadowMirror = '';
  };
  // A TAP moves to a different field, so whatever Gboard is still composing
  // belongs to the old one. Re-focusing the already-focused input does not end
  // a composition (no focusout, no compositionend), and the plain reset above
  // deliberately skips a composing shadow -- so the old word survived and its
  // autocorrect replayed into the new field. Blurring finishes the composition
  // and makes the IME restart on the next focus; then the shadow is emptied.
  const _endShadowComposition = () => {
    if (_shadowComposing && document.activeElement === imeShadow) imeShadow.blur();
    _shadowComposing = false;
    _resetShadow();
  };
  const _scheduleShadowReset = () => {
    clearTimeout(_shadowResetTimer);
    _shadowResetTimer = setTimeout(_resetShadow, 1500);
  };
  imeShadow.addEventListener('input', () => {
    if (!_bpIsTouchTyping()) return;
    const next = imeShadow.value;
    const d = _bpDiffEdit(_shadowMirror, next);
    _shadowMirror = next;
    if (d.del || d.text) _bpSend({ type: 'edit', delete: d.del, text: d.text });
    _scheduleShadowReset();
  });
  // Gboard's Backspace on an EMPTY field changes no value, so no `input` fires;
  // it arrives as beforeinput deleteContentBackward (keydown 229) instead. Same
  // for a keyboard "Enter" delivered as a line break. The 80ms guard stops a
  // device that reports BOTH this and a real Backspace keydown from deleting twice.
  imeShadow.addEventListener('beforeinput', e => {
    if (!_bpIsTouchTyping()) return;
    if (e.inputType === 'deleteContentBackward' && !imeShadow.value) {
      if (Date.now() - _bpLastBackspaceAt < 80) return;
      _bpLastBackspaceAt = Date.now();
      _bpSend({ type: 'key', key: 'Backspace', code: 'Backspace', keyCode: 8 });
    } else if (e.inputType === 'insertLineBreak' || e.inputType === 'insertParagraph') {
      e.preventDefault();
      _bpSend({ type: 'key', key: 'Enter', code: 'Enter', keyCode: 13 });
      _resetShadow();
    }
  });
  imeShadow.addEventListener('compositionstart', () => { _shadowComposing = true; });
  imeShadow.addEventListener('focusout', () => { _shadowComposing = false; });

  // ── IME composition (gap #7) — CJK and other composed input. imeShadow is a
  // real editable <input> (see its declaration) because Chromium only ever
  // engages an OS IME over an editable element; a bare tabindex <img> never
  // gets a compositionstart no matter how it's focused. 'update' mirrors the
  // in-progress (underlined, uncommitted) text so the PAGE's own composition
  // UI tracks it; 'end' commits the final text via insertText. imeShadow's
  // own value is cleared after commit so it never accumulates text the pane
  // has already forwarded.
  // On a touch device the `input` mirror above already delivered everything the
  // composition produced, so forwarding it here too would double-send.
  imeShadow.addEventListener('compositionupdate', e => {
    if (_bpIsTouchTyping()) return;
    _bpSend({ type: 'ime', phase: 'update', text: e.data || '' });
  });
  imeShadow.addEventListener('compositionend', e => {
    _shadowComposing = false;
    if (_bpIsTouchTyping()) { _scheduleShadowReset(); return; }
    _bpSend({ type: 'ime', phase: 'end', text: e.data || '' });
    imeShadow.value = '';
  });

  // The primary paste path. Fires on the focused imeShadow input and carries
  // the text directly, so it needs no clipboard permission, works over plain
  // http on the LAN, and works where readText() does not exist.
  imeShadow.addEventListener('paste', e => {
    e.preventDefault();
    _bpPasteAt = 0;                   // handled — cancel the keydown fallback
    const cd = e.clipboardData || window.clipboardData;
    const t = cd ? cd.getData('text/plain') : '';
    if (t) _bpSend({ type: 'text', text: t });
  });

  // ── touch: drag-to-scroll, tap-to-click (mouse events don't map on phones) ──
  // preventDefault on move/end also suppresses the synthetic mouse events so a
  // scroll isn't mis-fired as a click.
  img.addEventListener('touchstart', e => {
    clearTimeout(lpTimer);
    if (e.touches.length === 2) {
      hideLongPress();
      pinch = { ..._pinchGeom(e), s0: pageScale, d0: 0, target: pageScale, sentAt: 0, dirty: false };
      pinch.d0 = pinch.d;
      touch = null;
      return;
    }
    if (e.touches.length !== 1) { touch = null; return; }
    const t = e.touches[0];
    touch = { x: t.clientX, y: t.clientY, sx: t.clientX, sy: t.clientY, moved: false, long: false };
    lastTouchAt = Date.now();
    hideLongPress();
    // NOT imeShadow.focus() here: focusing on finger-DOWN opened the keyboard the
    // instant a long-press began, which resized the screen and slid the target
    // out from under the finger. Focus moves to touchend, and only for a tap.
    lpTimer = setTimeout(() => { if (touch && !touch.moved) showLongPress(touch, touch.sx, touch.sy); }, 500);
  }, { passive: true });
  img.addEventListener('touchmove', e => {
    if (pinch && e.touches.length === 2) {
      e.preventDefault();
      const g = _pinchGeom(e), c = _bpContentRect(img);
      // The fingers' midpoint moving pans (same wheel path as a one-finger drag);
      // their spread changing zooms, about that midpoint.
      if (Math.abs(g.cx - pinch.cx) > 0.5 || Math.abs(g.cy - pinch.cy) > 0.5) {
        _bpSend({ type: 'wheel', ..._bpCoords(img, { clientX: g.cx, clientY: g.cy }),
                  deltaX: (pinch.cx - g.cx) / c.scale, deltaY: (pinch.cy - g.cy) / c.scale });
      }
      pinch.cx = g.cx; pinch.cy = g.cy;
      pinch.target = Math.max(0.25, Math.min(5, pinch.s0 * g.d / pinch.d0));
      pinch.dirty = true;
      // ~15 requests a second: each is a POST, over a tunnel a round trip.
      if (Date.now() - pinch.sentAt > 70) { pinch.dirty = false; _sendPinch(pinch); }
      return;
    }
    if (!touch || e.touches.length !== 1) return;
    e.preventDefault();
    const t = e.touches[0], c = _bpContentRect(img);
    if (Math.abs(t.clientX - touch.sx) > 6 || Math.abs(t.clientY - touch.sy) > 6) { touch.moved = true; clearTimeout(lpTimer); }
    // finger up → content scrolls down: deltaY = (prev - current), scaled to page px.
    // One uniform scale (not separate w/h ratios) -- the content rect never
    // distorts the frame's aspect, so x and y scale by the same factor.
    _bpSend({
      type: 'wheel', ..._bpCoords(img, t),
      deltaX: (touch.x - t.clientX) / c.scale,
      deltaY: (touch.y - t.clientY) / c.scale,
    });
    touch.x = t.clientX; touch.y = t.clientY;
  }, { passive: false });
  img.addEventListener('touchend', e => {
    clearTimeout(lpTimer);
    lastTouchAt = Date.now();
    if (pinch) {                    // the last send of a gesture must not be a throttled-away one
      if (pinch.dirty) _sendPinch(pinch);
      if (e.touches.length < 2) pinch = null;
      if (e.cancelable) e.preventDefault();
      return;
    }
    if (touch && !touch.moved && !touch.long) {  // a tap → click at the start point
      // Suppress the synthesized mousedown/up that would follow: the pane's
      // mousedown handler would send the same press a second time (a double
      // click -- a checkbox tapped once toggled twice).
      if (e.cancelable) e.preventDefault();
      // End the previous field's composition BEFORE the click is queued, so any
      // edit the blur flushes is ordered ahead of the press, not after it.
      _endShadowComposition();
      const c = _bpCoords(img, { clientX: touch.sx, clientY: touch.sy });
      // A full click positions Chromium's pointer before the press. Native picker
      // indicators use that position, and a phone tap has no preceding mousemove.
      _bpSend({ type: 'mouse', action: 'click', button: 'left', ...c });
      // Keyboard focus, as the suppressed mousedown used to do it.
      const r = img.getBoundingClientRect();
      imeShadow.style.left = (touch.sx - r.left) + 'px'; imeShadow.style.top = (touch.sy - r.top) + 'px';
      imeShadow.focus();
      // The suppressed mouse events also carried the dashboard's own "click
      // outside" dismissers (the ⋮ menu, session menus: document mousedown;
      // others: click). Replay them on the frame's PARENT -- not the <img>, whose
      // own mousedown handler would send the press a second time.
      _bpReplayTapToHost(img.parentElement, touch.sx, touch.sy);
    } else if (touch && touch.long && e.cancelable) {
      e.preventDefault();                        // no synthesized click after a long-press
    }
    touch = null;
  });
  img.addEventListener('touchcancel', () => { clearTimeout(lpTimer); touch = null; pinch = null; });

  // ── frame stream ──
  // Binary frames first, SSE as the fallback (browser-pane-stream.js); either way
  // `onStream` gets the same event object, a frame carrying `img` (base64) or `blob`.
  const stopTimingFrames = inputTiming.observeFrames(img);
  const paintBlob = makeBlobPainter(img);
  // Fallback for the frame's true size when the server is older than this
  // file and sends no w/h: the decoded JPEG IS the viewport. CDP only scales a
  // frame down when the viewport exceeds maxWidth/maxHeight, and the window is
  // launched at exactly that size, so naturalWidth/Height is the page's own
  // coordinate space. Without this, clicks map into a 1280x800 space that does
  // not exist and land up to ~150px low.
  img.addEventListener('load', () => {
    if (_bpServerDims) return;
    const w = img.naturalWidth, h = img.naturalHeight;
    if (w && h && (w !== _bpViewW || h !== _bpViewH)) {
      _bpViewW = w; _bpViewH = h;
      img.style.aspectRatio = w + '/' + h;
    }
  });
  const onStream = d => {
    if (d.w && d.h) _bpServerDims = true;
    if (d.w && d.h && (d.w !== _bpViewW || d.h !== _bpViewH)) {
      // Adopt the frame's real viewport for BOTH hit-testing and layout. Setting
      // aspect-ratio from the frame also kills the vertical stretch the fixed
      // 1280/800 ratio caused (an <img> defaults to object-fit:fill).
      _bpViewW = d.w; _bpViewH = d.h;
      img.style.aspectRatio = d.w + '/' + d.h;
    }
    if (d.s) pageScale = d.s;
    if (d.blob) { paintBlob(d.blob); spin.style.color = '#4caf50'; }
    else if (d.img) { img.src = 'data:image/jpeg;base64,' + d.img; spin.style.color = '#4caf50'; }
    updateAddress(urlInput, d, _bpDisplayUrl);
    if (d.status && d.status !== 'running') {
      spin.textContent = '×'; spin.style.color = '#e57373';
      // A session that died before its first tab attached never sends `tabs`,
      // so the strip (and its "+") never appears and the screen stays black
      // with nothing but this red x (MC-976: Ron's 'main' pane, Chromium
      // exited rc=21 on a profile dir a leftover Chromium still held). Say
      // why, on the screen itself.
      if (d.status === 'error') _bpShowEnded(win, d.error || 'the browser session ended');
    }
    // A download never repaints the page (Chromium generates no screencast
    // frame for it — see the root-cause note on Browser.downloadWillBegin in
    // browser_routes.py), so this SSE message is the ONLY signal a download
    // happened at all. Without it the pane just sits there looking frozen.
    if (d.downloads) _bpRenderDownloads(win, d.downloads);
    // 'tabs'/'dialog' membership (not truthiness) matters: an empty tabs array
    // and a cleared (null) dialog are both real, intentional states the SSE
    // stream sends deliberately (see _stream_gen) — a falsy check would treat
    // "dialog just closed" as "no update" and leave the answer box stuck up.
    if ('tabs' in d) _bpRenderTabs(win, d.tabs, d.active_target_id);
    if ('dialog' in d) _bpRenderDialog(win, d.dialog);
    if ('file_chooser' in d) _bpRenderFileChooser(win, d.file_chooser);
    if ('select_menu' in d) renderSelectMenu(d.select_menu);
    if ('date_picker' in d) renderDatePicker(d.date_picker);
    if ('fullscreen' in d) renderFullscreen(d.fullscreen);
    if (d.save_picker_notice) {
      const { target_id: target } = d.save_picker_notice;
      import('./browser-pane-save-picker.js').then(({ showSavePickerNotice }) => {
        if (win.isConnected && win._bpActiveTab === target) showSavePickerNotice();
      }).catch(() => {
        if (win.isConnected && win._bpActiveTab === target) {
          window.showToast?.('The site’s file picker could not open.');
        }
      });
    }
    if (d.date_picker_failed) datePicker?.failure(d.date_picker_failed);
    if ('http_signin' in d) renderHttpSignIn(d.http_signin);
    if (d.action_notice) showActionNotice(d.action_notice);
  };
  if (_bpES) { try { _bpES.close(); } catch (e) {} }   // never overwrite a live stream handle
  let fullscreenControl;
  let latestFullscreen;
  function renderFullscreen(data) {
    latestFullscreen = data;
    if (fullscreenControl) fullscreenControl(data);
    else if (data) import('./browser-pane-fullscreen.js').then(({ makeFullscreenControl }) => {
      if (!win.isConnected || fullscreenControl) return;
      fullscreenControl = makeFullscreenControl(win, imeShadow,
        () => _bpSend({ type: 'key', key: 'Escape', code: 'Escape', keyCode: 27 }));
      fullscreenControl(latestFullscreen);
    }).catch(() => window.showToast?.('Use Escape to leave fullscreen.'));
  }

  let selectMenu;
  let latestSelectMenu;
  const renderSelectMenu = data => {
    latestSelectMenu = data;
    if (selectMenu) selectMenu(data);
    else if (data) import('./browser-pane-select-menu.js').then(({ makeSelectMenu }) => {
      if (!win.isConnected || selectMenu) return;
      selectMenu = makeSelectMenu(win, imeShadow, () => _bpSession);
      selectMenu(latestSelectMenu);
    }).catch(() => window.showToast?.('The option menu could not open.'));
  };
  let datePicker;
  let latestDatePicker;
  const renderDatePicker = data => {
    latestDatePicker = data;
    if (datePicker) datePicker.render(data);
    else if (data) import('./browser-pane-date-picker.js').then(({ makeDatePicker }) => {
      if (!win.isConnected || datePicker) return;
      datePicker = makeDatePicker(win, imeShadow, () => _bpSession);
      datePicker.render(latestDatePicker);
    }).catch(() => window.showToast?.('The date or time picker could not open.'));
  };
  let httpSignIn;
  let latestSignIn;
  const renderHttpSignIn = data => {
    latestSignIn = data;
    if (httpSignIn) httpSignIn(data);
    else if (data) import('./browser-pane-http-signin.js').then(({ makeHttpSignIn }) => {
      if (!win.isConnected || httpSignIn) return;
      httpSignIn = makeHttpSignIn(win, imeShadow, () => _bpSession);
      httpSignIn(latestSignIn);
    }).catch(() => window.showToast?.('The site’s sign-in prompt could not open.'));
  };
  _bpES = openStream(_bpSession, onStream);
  _bpES.onerror = () => { if (spin) spin.style.color = '#e57373'; };
  _bpES.onclose = () => { stopTimingFrames(); paintBlob.release(); };

  // ── the page is the pane's size ──
  // ResizeObserver fires once on observe() and again on every change (corner
  // grip, window resize, the tab strip appearing), debounced so a drag sends
  // one request at the end, not one per pointermove. A zero-ish box is a
  // minimized/hidden pane -- keep the page at its last real size.
  const screenBox = img.parentElement;
  let viewTimer = null, lastView = '';
  const sendView = () => {
    if (!win.isConnected) return;
    const w = Math.floor(screenBox.clientWidth), h = Math.floor(screenBox.clientHeight);
    const mode = _bpIsMobile();
    const viewKey = w + 'x' + h + ':' + mode;
    if (w < 50 || h < 50 || lastView === viewKey) return;
    lastView = viewKey;
    // `mobile` (MC-980) tells the backend which CDP device-mode this report
    // should put the session in — re-evaluated live (not the `mobile` this
    // open captured) so an attach from the other kind of client, or the host
    // window crossing 960px, switches the remote page's presentation to match
    // rather than leaving it stuck in whichever mode first launched it.
    _bpSend({ type: 'viewport', w, h, mobile: mode });
  };
  if (_bpViewObserver) _bpViewObserver.disconnect();
  _bpViewObserver = new ResizeObserver(() => { clearTimeout(viewTimer); viewTimer = setTimeout(sendView, 150); });
  _bpViewObserver.observe(screenBox);

  // Returning to this device need not resize its pane. Forget the local
  // report so the backend can compare with the OTHER viewer's current mode.
  // Its mode-transition guard reloads only on a change, so same-mode returns
  // preserve forms. Never reclaim on pointer/key input under the user's hand.
  const returnView = () => {
    if (document.visibilityState !== 'visible' || !win.isConnected ||
        screenBox.clientWidth < 50 || screenBox.clientHeight < 50) return;
    clearTimeout(viewTimer);
    lastView = '';
    sendView();
  };
  document.addEventListener('visibilitychange', returnView);
  window.addEventListener('focus', returnView);
  _bpReturnViewOff = () => {
    clearTimeout(viewTimer);
    document.removeEventListener('visibilitychange', returnView);
    window.removeEventListener('focus', returnView);
  };

  // ── maximize/restore — wired here (not with the other buttons above) so it
  // can call `sendView` directly instead of waiting on the ResizeObserver's
  // 150ms debounce: a toggle should re-fit the remote page immediately, the
  // same "existing fit-to-pane path" a corner-grip drag relies on the debounce
  // for. `grip` is hidden while maximized -- free-resizing a filled viewport
  // makes no sense, same as a maximized OS window. None of this exists on
  // mobile: the sheet has no maximize button and is already full-screen.
  if (!mobile) {
    const maxBtn = $('maximize');
    maxBtn.onclick = () => _bpToggleMaximize(win, grip, maxBtn, sendView);
    bar.addEventListener('dblclick', e => {
      if (e.target.closest('button') || e.target.tagName === 'INPUT') return;
      _bpToggleMaximize(win, grip, maxBtn, sendView);
    });
    if (_bpResizeHandler) window.removeEventListener('resize', _bpResizeHandler);
    _bpResizeHandler = () => { if (_bpMaxState) _bpApplyMaximizedRect(win); };
    window.addEventListener('resize', _bpResizeHandler);
  }

  // Not when the address bar already has the cursor: taking it away mid-word let the
  // next stream event reset the bar, and the typed address was sent empty (MC-1314).
  setTimeout(() => { if (document.activeElement !== urlInput) imeShadow.focus(); }, 100);
  // Remember the open session so a page refresh (which wipes the SPA DOM but
  // leaves the backend Chromium running) can re-attach instead of orphaning it.
  try { localStorage.setItem('mc_browser_pane_open', JSON.stringify({ sid: _bpSession, pid })); } catch (e) {}
}

// ── minimize/restore ────────────────────────────────────────────────────────
// Reuses the SAME dock (#minimized-tray) and chip styling (.minimized-chip)
// every other modal minimizes into (modal-manager.js: minimizeModal /
// restoreModal) for visual consistency, but the pane isn't registered in
// modal-manager's `openModals` map — it's a standalone element, not a
// project modal — so this is a parallel, self-contained implementation
// rather than a call into minimizeModal/restoreModal.
//
// What "costs nothing hidden" means here: the backend Chromium session and
// the SSE connection both stay alive (so a download finishing while
// minimized still reaches the pane and shows a toast — see the `downloads`
// branch in the SSE handler above), but Page.startScreencast is explicitly
// stopped, which is the one part of this pipeline with a real per-frame
// cost (JPEG capture + base64 + transfer at up to 30fps). Restoring re-arms
// it, same as a fresh navigation does server-side.
let _bpMinimizedChip = null;

function _bpMinimizePane(win, pid) {
  if (!win || !win.isConnected) return;
  const tray = document.getElementById('minimized-tray');
  if (!tray) return;  // no dock on this surface — nothing to minimize into
  win.style.display = 'none';
  _bpSend({ type: 'screencast', action: 'stop' });
  if (_bpMinimizedChip) { try { _bpMinimizedChip.remove(); } catch (e) {} }
  const chip = document.createElement('div');
  chip.className = 'minimized-chip';
  chip.id = 'chip-bp-' + _bpSession;
  const urlInput = win.querySelector('[data-bp="url"]');
  const label = ((urlInput && urlInput.value) || 'Browser').replace(/^https?:\/\//, '');
  chip.innerHTML = `
    <span class="chip-status" style="background:#4caf50"></span>
    <span>&#127760; ${_bpEsc(label)}</span>
    <span class="chip-close" title="Close">&#10005;</span>`;
  chip.addEventListener('click', (e) => {
    if (e.target.closest('.chip-close')) { closeBrowserPane(); return; }
    _bpRestorePane(win);
  });
  tray.appendChild(chip);
  _bpMinimizedChip = chip;
}

function _bpRestorePane(win) {
  if (!win) return;
  win.style.display = 'flex';
  _bpSend({ type: 'screencast', action: 'start' });
  if (_bpMinimizedChip) { try { _bpMinimizedChip.remove(); } catch (e) {} _bpMinimizedChip = null; }
  try { win.style.zIndex = nextModalZ++; } catch (e) {}
  const imeShadow = win.querySelector('[data-bp="ime-shadow"]');
  if (imeShadow) imeShadow.focus();
  // win's geometry (including a maximized rect — see _bpMaxState) was left
  // untouched by minimize, so restoring from the dock chip comes back exactly
  // as it was, maximized or not. Re-fit now rather than waiting on the
  // ResizeObserver debounce: display:none -> flex does retrigger it, but this
  // makes the re-fit deterministic instead of racing a 150ms timer.
  const screenBox = win.querySelector('[data-bp="screen"]');
  const box = screenBox && screenBox.parentElement;
  if (box) {
    const w = Math.floor(box.clientWidth), h = Math.floor(box.clientHeight);
    if (w >= 50 && h >= 50) _bpSend({ type: 'viewport', w, h, mobile: _bpIsMobile() });
  }
}

// ── maximize/restore ─────────────────────────────────────────────────────────
// Mirrors the project modal's maximize control (render-core.js .modal-maximize
// / interactions.js toggleModalMaximize): same glyph pair, same 'Maximize' /
// 'Restore' title. The pane isn't a registered modal (openModals doesn't know
// about it — see the minimize/restore comment above), so this can't ride
// applySnap/unSnap; it reimplements just the geometry-capture/restore contract
// against the pane's own inline-styled `win` element instead.
let _bpMaxState = null;  // {l,t,w,h} pre-maximize geometry, or null when not maximized

function _bpMaxIcon(isFull) {
  // window._maxBtnInner (interactions.js) draws the identical glyph the modal
  // maximize button uses; call it live rather than duplicating the two SVGs,
  // with an inline fallback for the one call site (the pane's initial HTML)
  // that can run before interactions.js has finished loading.
  if (typeof window._maxBtnInner === 'function') return window._maxBtnInner(isFull);
  return isFull
    ? '<svg width="12" height="12" viewBox="0 0 14 14" fill="none" aria-hidden="true">' +
      '<rect x="1.5" y="4.5" width="8" height="8" rx="1.5" stroke="currentColor" stroke-width="1.3"/>' +
      '<path d="M4.7 4.3V2.8a1.3 1.3 0 0 1 1.3-1.3h5.2a1.3 1.3 0 0 1 1.3 1.3V8a1.3 1.3 0 0 1-1.3 1.3H9.8" ' +
      'stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>'
    : '<svg width="12" height="12" viewBox="0 0 14 14" fill="none" aria-hidden="true">' +
      '<rect x="2" y="2" width="10" height="10" rx="1.5" stroke="currentColor" stroke-width="1.3"/></svg>';
}

// Maximized = fills the whole Clayrune viewport (not just the workspace rect
// the modal snap system carves out around the sidebar/header — the pane has
// no such chrome to avoid). Border/radius are cleared too, matching
// .modal-window.is-maximized .modal-content (render-core.js) — leaving the
// 1px border on would make the box 2px wider/taller than the viewport it's
// meant to exactly fill.
function _bpApplyMaximizedRect(win) {
  win.style.left = '0px';
  win.style.top = '0px';
  win.style.width = window.innerWidth + 'px';
  win.style.height = window.innerHeight + 'px';
  win.style.border = 'none';
  win.style.borderRadius = '0';
}

function _bpToggleMaximize(win, grip, btn, sendView) {
  if (!win || !win.isConnected) return;
  if (_bpMaxState) {
    const g = _bpMaxState; _bpMaxState = null;
    win.style.left = g.left; win.style.top = g.top;
    win.style.width = g.width; win.style.height = g.height;
    win.style.border = g.border; win.style.borderRadius = g.borderRadius;
    if (grip) grip.style.display = '';
  } else {
    // Captured as the exact CSS strings already on `win` (not offsetWidth/
    // offsetHeight, which include the border and would inflate the box by
    // 2x the border width if reapplied straight to style.width/height on
    // restore).
    _bpMaxState = {
      left: win.style.left, top: win.style.top,
      width: win.style.width, height: win.style.height,
      border: win.style.border, borderRadius: win.style.borderRadius,
    };
    _bpApplyMaximizedRect(win);
    // Free-resizing a maximized (viewport-filling) window makes no sense —
    // same reason a maximized OS window's edges aren't draggable.
    if (grip) grip.style.display = 'none';
  }
  if (btn) {
    btn.innerHTML = _bpMaxIcon(!!_bpMaxState);
    btn.title = _bpMaxState ? 'Restore' : 'Maximize';
    btn.setAttribute('aria-label', btn.title);
  }
  if (typeof sendView === 'function') sendView();
}

let _bpDoneToasted = new Set();

function _bpRenderDownloads(win, downloads = win?._bpDownloads) {
  const box = win && win.querySelector('[data-bp="downloads"]');
  if (!box) return;
  win._bpDownloads = downloads;
  if (win._bpTabs?.find(tab => tab.target_id === win._bpActiveTab)?.agent_control) {
    downloads = downloads?.filter(download => !download.printed);
  }
  // 'canceled' used to be filtered out here — but a cap-cancel or a
  // denied-in-a-throwaway-session download IS the outcome, not noise, and
  // hiding it left the pane looking exactly as frozen as the no-signal-at-all
  // bug this whole downloads UI exists to fix. Show it with its reason.
  box.innerHTML = (downloads || []).map(d => {
    const pct = d.total_bytes ? Math.round(100 * d.received_bytes / d.total_bytes) : null;
    const label = _bpEsc(d.filename || d.guid);
    if (d.state === 'completed') {
      const href = d.serve_url ? (window.API_BASE || '') + d.serve_url : null;
      return `<div style="pointer-events:auto;background:#242424;border:1px solid #444;border-radius:6px;padding:6px 8px;font-size:11px;color:#eee">
        <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">&#10003; ${label}</div>
        ${href ? `<a href="${href}" target="_blank" style="color:#8ab4f8">Open / download</a>`
               : `<span style="color:#e57373">${_bpEsc(d.error || 'could not be saved')}</span>`}
      </div>`;
    }
    if (d.state === 'canceled') {
      return `<div style="pointer-events:auto;background:#242424;border:1px solid #444;border-radius:6px;padding:6px 8px;font-size:11px;color:#eee">
        <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">&#10005; ${label}</div>
        <span style="color:#e57373">${_bpEsc(d.error || 'canceled')}</span>
      </div>`;
    }
    return `<div style="pointer-events:none;background:#242424;border:1px solid #444;border-radius:6px;padding:6px 8px;font-size:11px;color:#eee">
      <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">&#8681; ${label}</div>
      <div style="height:3px;background:#111;border-radius:2px;margin-top:4px;overflow:hidden">
        <div style="height:100%;background:#4caf50;width:${pct != null ? pct : 30}%"></div>
      </div>
    </div>`;
  }).join('');
  for (const d of (downloads || [])) {
    if (d.state === 'completed' && !_bpDoneToasted.has(d.guid)) {
      _bpDoneToasted.add(d.guid);
      if (typeof showToast === 'function') {
        showToast(d.serve_url ? `\u{1F4E5} Downloaded: ${d.filename}`
                               : `Download finished but couldn't be saved: ${d.error || d.filename}`);
      }
    }
    if (d.state === 'canceled' && !_bpDoneToasted.has(d.guid)) {
      _bpDoneToasted.add(d.guid);
      if (typeof showToast === 'function') showToast(`Download canceled: ${d.error || d.filename}`);
    }
  }
}

// ── tab strip — window.open()/target=_blank/OAuth popups surfaced as tabs,
// plus a real "+" new-tab control at the end (the standard browser place) ──
// `tabs` is the array the `tabs` SSE payload carries (see _stream_gen);
// `activeId` is session['active_target_id']. Stays visible even with a single
// tab (Ron, 2026-09-25) so "+" has somewhere to live -- hiding the whole strip
// until a SECOND tab existed meant there was no way to ever open one.
function _bpRenderTabs(win, tabs, activeId) {
  if (!win) return;
  tabs = tabs || [];
  win._bpTabs = tabs;
  win._bpActiveTab = activeId;
  if (win._bpDownloads) _bpRenderDownloads(win);
  const print = win.querySelector('[data-bp="print"]');
  if (print) print.hidden = Boolean(tabs.find(tab => tab.target_id === activeId)?.agent_control);
  // MC-980: the mobile sheet has no tab STRIP at all — tabs are a full-screen
  // switcher (_bpRenderMobileTabSwitcher) opened from the bottom bar's count
  // button. Stash the data on `win` either way (the switcher, opened later
  // from a click, has no SSE payload of its own to read) and just keep the
  // count button's badge current; re-render the switcher live only if it's
  // the screen currently on top.
  if (win.dataset.mobile === '1') {
    const btn = win.querySelector('[data-bp="tabsbtn"]');
    if (btn) btn.textContent = String(tabs.length || 1);
    const switcher = win.querySelector('[data-bp="tabswitch"]');
    if (switcher && switcher.style.display !== 'none') _bpRenderMobileTabSwitcher(win);
    return;
  }
  const strip = win.querySelector('[data-bp="tabstrip"]');
  if (!strip) return;
  if (!tabs.length) { strip.style.display = 'none'; strip.innerHTML = ''; return; }
  strip.style.display = 'flex';
  const closeable = tabs.length > 1;  // the pane's own [x] already closes a lone tab
  strip.innerHTML = tabs.map(t => {
    const active = t.target_id === activeId;
    const label = _bpEsc((t.agent_control ? 'Agent · ' : '') + (t.title || t.url || 'New tab')).slice(0, 40);
    return `<div data-bp-tab="${_bpEsc(t.target_id)}" title="${_bpEsc(t.url || '')}"
      style="display:flex;align-items:center;gap:6px;max-width:180px;padding:5px 8px;border-radius:6px 6px 0 0;
      cursor:pointer;font-size:11px;color:${active ? '#fff' : '#aaa'};background:${active ? '#111' : '#2f2f2f'};
      white-space:nowrap;overflow:hidden">
      <span style="overflow:hidden;text-overflow:ellipsis">${label}</span>
      ${closeable ? `<span data-bp-tab-close="${_bpEsc(t.target_id)}" style="opacity:.7;padding:0 2px">&#10005;</span>` : ''}
    </div>`;
  }).join('') + `<div data-bp="tab-new" title="New tab" style="display:flex;align-items:center;
    justify-content:center;width:24px;padding:5px 0;border-radius:6px 6px 0 0;cursor:pointer;
    font-size:14px;color:#aaa;flex:0 0 auto">+</div>`;
  strip.querySelectorAll('[data-bp-tab]').forEach(el => {
    el.addEventListener('click', (e) => {
      if (e.target.closest('[data-bp-tab-close]')) return;
      _bpSendTabAction('activate', el.getAttribute('data-bp-tab'));
    });
  });
  strip.querySelectorAll('[data-bp-tab-close]').forEach(el => {
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      _bpSendTabAction('close', el.getAttribute('data-bp-tab-close'));
    });
  });
  const newBtn = strip.querySelector('[data-bp="tab-new"]');
  if (newBtn) newBtn.addEventListener('click', () => {
    _bpSend({ type: 'new_tab' });
    // Optimistic: the new tab starts on about:blank, so there is nothing an
    // incoming SSE frame would clobber -- focusing now (rather than waiting
    // for the tab to actually attach) is what makes typing feel instant. The
    // SSE handler's `document.activeElement !== urlInput` guard (~line 519)
    // keeps this focus from being fought once frames for the new tab arrive.
    const urlInput = win.querySelector('[data-bp="url"]');
    if (urlInput) { urlInput.value = ''; urlInput.focus(); }
  });
}

// ── mobile tab switcher — a full screen (data-bp="tabswitch"), not a strip;
// same data _bpRenderTabs already stashed on `win`. Opened from the bottom
// bar's tabs-count button, closed by its own × or by picking/creating a tab.
function _bpRenderMobileTabSwitcher(win) {
  const overlay = win && win.querySelector('[data-bp="tabswitch"]');
  const list = overlay && overlay.querySelector('[data-bp="tabswitch-list"]');
  if (!list) return;
  const tabs = win._bpTabs || [];
  const activeId = win._bpActiveTab;
  list.innerHTML = tabs.map(t => {
    const active = t.target_id === activeId;
    const label = _bpEsc((t.agent_control ? 'Agent · ' : '') + (t.title || t.url || 'New tab'));
    const closeable = tabs.length > 1;
    return `<div data-bp-tab="${_bpEsc(t.target_id)}" title="${_bpEsc(t.url || '')}"
      style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 16px;
      border-radius:10px;margin:6px 10px;background:${active ? '#2f3a2f' : '#242424'};
      border:1px solid ${active ? '#4caf50' : '#3a3a3a'}">
      <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#eee;font-size:14px;flex:1">${label}</span>
      ${closeable ? `<span data-bp-tab-close="${_bpEsc(t.target_id)}" style="color:#aaa;font-size:18px;padding:2px 8px;flex:0 0 auto">&#10005;</span>` : ''}
    </div>`;
  }).join('') || '<div style="padding:16px;color:#888;font-size:13px;text-align:center">No tabs</div>';
  list.querySelectorAll('[data-bp-tab]').forEach(el => {
    el.addEventListener('click', (e) => {
      if (e.target.closest('[data-bp-tab-close]')) return;
      _bpSendTabAction('activate', el.getAttribute('data-bp-tab'));
      overlay.style.display = 'none';
    });
  });
  list.querySelectorAll('[data-bp-tab-close]').forEach(el => {
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      _bpSendTabAction('close', el.getAttribute('data-bp-tab-close'));
    });
  });
}

function _bpShowEnded(win, reason) {
  const img = win && win.querySelector('[data-bp="screen"]');
  const box = img && img.parentElement;
  if (!box || box.querySelector('[data-bp="ended"]')) return;
  const el = document.createElement('div');
  el.setAttribute('data-bp', 'ended');
  el.style.cssText = 'position:absolute;inset:0;display:flex;align-items:center;justify-content:center;' +
    'padding:24px;text-align:center;color:#e0e0e0;font-size:13px;line-height:1.5;background:rgba(0,0,0,.6)';
  el.textContent = 'Browser session ended: ' + reason + '. Close the pane and open it again.';
  box.appendChild(el);
}

function _bpSendTabAction(action, targetId) {
  if (!_bpSession) return;
  fetch((window.API_BASE || '') + '/api/browser/tab', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: _bpSession, target_id: targetId, action }),
  }).catch(() => {});
}

// ── JS dialogs (alert/confirm/prompt) — Page.javascriptDialogOpening ──
// `dlg` is null when there is nothing to answer (including "just closed");
// an unanswered dialog only pauses the PAGE's own JS (see browser_dialog's
// docstring) so leaving this overlay up costs nothing but does need to be
// torn down the moment the backend reports the dialog gone.
function _bpRenderDialog(win, dlg) {
  const overlay = win && win.querySelector('[data-bp="dialog-overlay"]');
  if (!overlay) return;
  if (!dlg) { overlay.style.display = 'none'; return; }
  const msgEl = win.querySelector('[data-bp="dialog-msg"]');
  const inputEl = win.querySelector('[data-bp="dialog-input"]');
  const cancelBtn = win.querySelector('[data-bp="dialog-cancel"]');
  const okBtn = win.querySelector('[data-bp="dialog-ok"]');
  const isPrompt = dlg.type === 'prompt';
  msgEl.textContent = dlg.message || '';
  inputEl.style.display = isPrompt ? '' : 'none';
  inputEl.value = dlg.default_prompt || '';
  // beforeunload has no meaningful Cancel/OK distinction here — the pane isn't
  // actually navigating away underneath the user, so treat it like a confirm.
  cancelBtn.style.display = dlg.type === 'alert' ? 'none' : '';
  overlay.style.display = 'flex';
  const answer = (accept) => {
    if (!_bpSession) return;
    fetch((window.API_BASE || '') + '/api/browser/dialog', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: _bpSession, target_id: dlg.target_id, dialog_generation: dlg.dialog_generation,
        accept, text: isPrompt ? inputEl.value : '' }),
    }).catch(() => {});
    overlay.style.display = 'none';
  };
  okBtn.onclick = () => answer(true);
  cancelBtn.onclick = () => answer(false);
  if (isPrompt) setTimeout(() => inputEl.focus(), 0);
}

// ── file chooser (Page.fileChooserOpened) — a picker on the USER's device ──
// Before this, <input type=file> inside the pane opened Chromium's native
// picker on the SERVER's desktop (invisible to whoever is looking at the
// pane, and blocking the page until someone at the server dismissed it — see
// browser_file_chooser's docstring). The backend intercepts it and reports
// `mode` here instead; this overlay is what actually lets the human pick a
// file from THEIR OWN device (works over the phone/remote console too,
// same as the rest of the pane) and uploads it through the multipart route,
// which is the only path that ever reaches DOM.setFileInputFiles — there is
// no field anywhere a caller can put a server path in its place.
function _bpRenderFileChooser(win, fc) {
  const overlay = win && win.querySelector('[data-bp="filechooser-overlay"]');
  if (!overlay) return;
  if (!fc) { overlay.style.display = 'none'; return; }
  const inputEl = win.querySelector('[data-bp="filechooser-input"]');
  const multiEl = win.querySelector('[data-bp="filechooser-multi"]');
  const cancelBtn = win.querySelector('[data-bp="filechooser-cancel"]');
  const okBtn = win.querySelector('[data-bp="filechooser-ok"]');
  const multi = fc.mode === 'selectMultiple';
  inputEl.multiple = multi;
  inputEl.value = '';
  multiEl.style.display = multi ? '' : 'none';
  overlay.style.display = 'flex';
  const cancel = () => {
    if (!_bpSession) return;
    const fd = new FormData();
    fd.append('session_id', _bpSession);
    fd.append('action', 'cancel');
    fetch((window.API_BASE || '') + '/api/browser/file-chooser', { method: 'POST', body: fd }).catch(() => {});
    overlay.style.display = 'none';
  };
  cancelBtn.onclick = cancel;
  okBtn.onclick = () => {
    if (!_bpSession || !inputEl.files.length) return;
    const fd = new FormData();
    fd.append('session_id', _bpSession);
    for (const f of inputEl.files) fd.append('file', f);
    fetch((window.API_BASE || '') + '/api/browser/file-chooser', { method: 'POST', body: fd })
      .then(r => r.json()).then(d => {
        if (d && d.error && typeof showToast === 'function') showToast('Upload failed: ' + d.error);
      }).catch(() => {});
    overlay.style.display = 'none';
  };
}

function closeBrowserPane() {
  if (_bpReturnViewOff) { _bpReturnViewOff(); _bpReturnViewOff = null; }
  if (_bpMinimizedChip) { try { _bpMinimizedChip.remove(); } catch (e) {} _bpMinimizedChip = null; }
  if (_bpES) { try { _bpES.close(); } catch (e) {} _bpES = null; }
  if (_bpUpHandler) { window.removeEventListener('mouseup', _bpUpHandler); _bpUpHandler = null; }
  if (_bpMobMenuOffHandler) { document.removeEventListener('pointerdown', _bpMobMenuOffHandler, true); _bpMobMenuOffHandler = null; }
  if (_bpViewObserver) { _bpViewObserver.disconnect(); _bpViewObserver = null; }
  if (_bpResizeHandler) { window.removeEventListener('resize', _bpResizeHandler); _bpResizeHandler = null; }
  _bpMaxState = null;
  _bpPressed = false;
  // Reset the viewport guess: the next session may render at a different
  // size, and a stale value would mis-map every click before its first frame.
  _bpViewW = BP_VIEW_W; _bpViewH = BP_VIEW_H; _bpServerDims = false;
  // Explicit close ends the backend session — so don't restore it on next load.
  try { localStorage.removeItem('mc_browser_pane_open'); } catch (e) {}
  if (_bpSession) {
    fetch((window.API_BASE || '') + '/api/browser/stop', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: _bpSession }),
    }).catch(() => {});
    _bpSession = null;
  }
  const win = document.getElementById('mc-browser-pane');
  if (win) win.remove();
}

// ── Multi-session switcher ──────────────────────────────────────────────────
// One pane, many sessions. The pane is a VIEWER: switching just re-binds it to
// another running session (never stops one); a badge + poll surface sessions
// that agents launch via the API so they are all discoverable and viewable.
let _bpKnownSids = null;   // sids seen by the poller (null until first poll)
let _bpPollTimer = null;
let _bpPollPid = null;     // project the poller last looked at (re-baseline on change)

function _bpEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function _bpActivePid() {
  return window.currentProjectId ||
    (typeof activeProjectId !== 'undefined' ? activeProjectId : null) || 'mission_control';
}
async function _bpFetchSessions(pid) {
  try {
    const st = await fetch((window.API_BASE || '') +
      `/api/project/${encodeURIComponent(pid || _bpActivePid())}/browser/status`).then(r => r.json());
    return (st.sessions || []).filter(s => s.status === 'running');
  } catch (e) { return []; }
}

// Detach the pane VIEW (close the stream, remove the window) WITHOUT stopping
// the backend session or clearing the restore flag. Used on switch/re-open.
function _bpDetachView() {
  if (_bpReturnViewOff) { _bpReturnViewOff(); _bpReturnViewOff = null; }
  if (_bpMinimizedChip) { try { _bpMinimizedChip.remove(); } catch (e) {} _bpMinimizedChip = null; }
  if (_bpES) { try { _bpES.close(); } catch (e) {} _bpES = null; }
  if (_bpUpHandler) { window.removeEventListener('mouseup', _bpUpHandler); _bpUpHandler = null; }
  if (_bpMobMenuOffHandler) { document.removeEventListener('pointerdown', _bpMobMenuOffHandler, true); _bpMobMenuOffHandler = null; }
  if (_bpViewObserver) { _bpViewObserver.disconnect(); _bpViewObserver = null; }
  if (_bpResizeHandler) { window.removeEventListener('resize', _bpResizeHandler); _bpResizeHandler = null; }
  _bpMaxState = null;
  _bpPressed = false;
  // Reset the viewport guess: the next session may render at a different
  // size, and a stale value would mis-map every click before its first frame.
  _bpViewW = BP_VIEW_W; _bpViewH = BP_VIEW_H; _bpServerDims = false;
  const w = document.getElementById('mc-browser-pane');
  if (w) w.remove();
}

// Re-bind the pane to another running session (view-only; nothing is stopped).
function switchBrowserSession(sid, pid) {
  if (!sid) return;
  if (sid === _bpSession && document.getElementById('mc-browser-pane')) return;
  openBrowserPane(null, pid || _bpActivePid(), sid);
}

// Stop a specific backend session. If it is the one being viewed, close the view too.
function stopBrowserSession(sid, pid) {
  window.askServer('/api/browser/stop', { body: { session_id: sid } }).then(stop => {
    if (stop.ok || stop.status === 404) return;
    window.sayNotThrough('browser:' + sid, `Stop did not get through: ${stop.error}. The browser session may still be running.`,
      () => stopBrowserSession(sid, pid));
  });
  if (sid === _bpSession) {
    if (_bpReturnViewOff) { _bpReturnViewOff(); _bpReturnViewOff = null; }
    if (_bpES) { try { _bpES.close(); } catch (e) {} _bpES = null; }
    try { localStorage.removeItem('mc_browser_pane_open'); } catch (e) {}
    _bpSession = null;
    const w = document.getElementById('mc-browser-pane'); if (w) w.remove();
  }
  setTimeout(_bpPollStatus, 250);
}

function _bpToggleSessionMenu(win, pid) {
  const existing = win.querySelector('[data-bp="sessmenu"]');
  if (existing) { existing.remove(); return; }
  const menu = document.createElement('div');
  menu.setAttribute('data-bp', 'sessmenu');
  // Phone: a sheet pinned above the bottom bar, where the tap was, leaving a
  // strip of page above it to tap it shut. Desktop: the drop-down under the
  // toolbar. Both scroll: a long list of saved logins is taller than any pane,
  // and the pane clips what overflows it.
  let place = 'top:42px;left:8px;min-width:280px;max-width:92%;max-height:calc(100% - 52px);font-size:12px;';
  if (win.dataset.mobile === '1') {
    const top = win.querySelector('[data-bp="bar"]').offsetHeight;
    const bottom = win.querySelector('[data-bp="bbar"]').offsetHeight;
    place = `left:8px;right:8px;bottom:${bottom + 6}px;max-height:calc(100% - ${top + bottom + 62}px);font-size:14px;`;
  }
  menu.style.cssText = 'position:absolute;' + place +
    'overflow-y:auto;overscroll-behavior:contain;box-sizing:border-box;background:#242424;' +
    'border:1px solid #444;border-radius:8px;box-shadow:0 8px 28px rgba(0,0,0,.5);z-index:5;' +
    'padding:6px;color:#eee';
  win.appendChild(menu);
  _bpRenderSessionMenu(menu, pid);
  setTimeout(() => {
    // pointerdown, not mousedown: a tap on the page picture never produces one.
    const off = (ev) => {
      if (!menu.contains(ev.target) && !ev.target.closest('[data-bp="sessions"]')) {
        menu.remove(); document.removeEventListener('pointerdown', off, true);
      }
    };
    document.addEventListener('pointerdown', off, true);
  }, 0);
}

// The saved-profile list can be slow (the server walked every profile on disk:
// 56-68s with 31 of them, 2026-12-07), so it never gates the menu. The last
// answer is shown meanwhile and one request is shared between repaints.
let _bpProfilesCache = null;
let _bpProfilesRequest = null;

function _bpFetchProfiles() {
  if (_bpProfilesRequest) return _bpProfilesRequest;
  const request = (async () => {
    try {
      const r = await fetch((window.API_BASE || '') + '/api/browser/profiles');
      const list = (await r.json()).profiles || [];
      if (_bpProfilesRequest === request) _bpProfilesCache = list;
      return list;
    } catch (e) {
      return _bpProfilesCache || [];
    } finally {
      if (_bpProfilesRequest === request) _bpProfilesRequest = null;
    }
  })();
  _bpProfilesRequest = request;
  return request;
}

// Forget a saved profile — this is the sign-out, so it asks.
async function forgetBrowserProfile(name, menu, pid) {
  if (!confirm(`Forget "${name}"?\n\nThis deletes its cookies — anything signed in there is signed out.`)) return;
  try {
    const r = await fetch((window.API_BASE || '') + '/api/browser/profiles/' +
      encodeURIComponent(name), { method: 'DELETE' });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.statusText);
    if (_bpProfilesCache) _bpProfilesCache = _bpProfilesCache.filter(p => p.name !== name);
    _bpProfilesRequest = null;   // one already in flight may still list it
  } catch (e) { alert('Could not forget it: ' + e.message); }
  if (menu && menu.isConnected) _bpRenderSessionMenu(menu, pid);
}

async function _bpRenderSessionMenu(menu, pid) {
  const seq = menu._bpSeq = (menu._bpSeq || 0) + 1;
  const stale = () => !menu.isConnected || menu._bpSeq !== seq;
  if (!menu.firstChild) menu.innerHTML = '<div style="padding:8px;color:#999">Loading&hellip;</div>';
  const profilesRequest = _bpFetchProfiles();
  const [sessions] = await Promise.all([
    _bpFetchSessions(pid),
    window.bpAgentReadLoad ? window.bpAgentReadLoad() : null,   // browser-agent-read.js
  ]);
  if (stale()) return;
  _bpPaintSessionMenu(menu, pid, sessions, _bpProfilesCache);
  profilesRequest.then(profiles => {
    if (!stale()) _bpPaintSessionMenu(menu, pid, sessions, profiles);
  });
}

// `profiles` is null while the first list is still on its way.
function _bpPaintSessionMenu(menu, pid, sessions, profiles) {
  const scrolled = menu.scrollTop;
  const rows = sessions.map(s => {
    const active = s.session_id === _bpSession;
    const label = (s.url && s.url !== 'about:blank') ? s.url : 'about:blank';
    // The profile badge is what tells a signed-in tab from a throwaway one —
    // without it two rows on the same site look identical.
    const badge = s.profile ? `<span title="Signed-in profile: ${_bpEsc(s.profile)}"
      style="font-size:10px;padding:0 5px;border:1px solid #4a4a4a;border-radius:99px;color:#9ecb9e;flex:0 0 auto">${_bpEsc(s.profile)}</span>` : '';
    return `<div data-sid="${_bpEsc(s.session_id)}" style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:6px;border-radius:6px;cursor:pointer;${active ? 'background:#2f3a2f' : ''}">
      <span style="width:8px;height:8px;border-radius:50%;background:${active ? '#4caf50' : '#666'};flex:0 0 auto"></span>
      <span style="flex:1 1 140px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${_bpEsc(label)}">${_bpEsc(label)}</span>
      ${badge}
      ${s.profile && window.bpAgentReadChip ? window.bpAgentReadChip(s.profile) : ''}
      ${s.profile && window.bpSessionGrantButton ? window.bpSessionGrantButton() : ''}
      <span data-stop="${_bpEsc(s.session_id)}" role="button" aria-label="Stop this session" title="Stop this session" style="color:#e57373;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;width:40px;height:40px;margin:-6px -6px -6px 0;font-size:16px;flex:0 0 auto">&#10005;</span>
    </div>`;
  }).join('') || '<div style="padding:8px;color:#999">No running sessions</div>';

  // Only profiles that are NOT already open — an open one is in the list above,
  // and "Open" on it would just re-adopt the same session.
  const open = new Set(sessions.map(s => s.profile));
  const idle = (profiles || []).filter(p => !p.in_use_by && !open.has(p.name));
  const saved = !profiles ? '<div style="padding:8px 6px;color:#999">Loading saved logins&hellip;</div>' : idle.length ? `
    <div style="margin-top:4px;padding:6px 6px 2px;border-top:1px solid #3a3a3a;color:#999;font-size:10px">
      SAVED LOGINS — these keep their cookies
    </div>` + idle.map(p => `
    <div data-prof="${_bpEsc(p.name)}" style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:6px;border-radius:6px;cursor:pointer">
      <span style="width:8px;height:8px;border-radius:50%;background:#8ab4f8;flex:0 0 auto"></span>
      <span style="flex:1 1 140px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${_bpEsc(p.name)}</span>
      ${window.bpAgentReadChip ? window.bpAgentReadChip(p.name) : ''}
      ${window.bpSessionGrantButton ? window.bpSessionGrantButton() : ''}
      ${p.size_mb == null ? '' : `<span style="color:#777;font-size:10px;flex:0 0 auto">${_bpEsc(p.size_mb)} MB</span>`}
      <span data-forget="${_bpEsc(p.name)}" title="Forget it — signs this profile out" style="color:#e57373;cursor:pointer;padding:0 4px;flex:0 0 auto">&#10005;</span>
    </div>`).join('') : '';

  menu.innerHTML = rows + saved +
    `<div data-newbp="1" style="margin-top:4px;padding:6px;border-top:1px solid #3a3a3a;color:#8ab4f8;cursor:pointer">&#43; New browser</div>
     <div data-newprof="1" style="padding:6px;color:#8ab4f8;cursor:pointer">&#43; New signed-in browser&hellip;</div>`;
  if (menu.closest('[data-mobile="1"]')) {
    // Finger-sized targets, two lines a row: dot, name and ✕, then the chips.
    menu.querySelectorAll('[data-sid], [data-prof]').forEach(row => {
      const [dot, name] = row.children;
      const x = row.querySelector('[data-stop], [data-forget]');
      dot.style.order = '-3';
      name.style.order = '-2';
      name.style.flexBasis = 'calc(100% - 70px)';
      x.style.cssText += ';order:-1;margin:0;display:inline-flex;align-items:center;justify-content:center;width:40px;height:40px';
    });
    menu.querySelectorAll('button').forEach(b => {
      b.style.minHeight = '32px'; b.style.padding = '0 8px'; b.style.fontSize = '11px';
    });
    menu.querySelectorAll('[data-newbp],[data-newprof]').forEach(x => { x.style.padding = '12px 6px'; });
  }
  menu.scrollTop = scrolled;
  menu.querySelectorAll('[data-sid]').forEach(row => {
    row.addEventListener('click', (e) => {
      if (e.target.closest('[data-stop]')) return;
      switchBrowserSession(row.dataset.sid, pid);
    });
  });
  menu.querySelectorAll('[data-stop]').forEach(x => {
    x.addEventListener('click', (e) => {
      e.stopPropagation();
      stopBrowserSession(x.dataset.stop, pid);
      _bpRenderSessionMenu(menu, pid);
    });
  });
  menu.querySelectorAll('[data-prof]').forEach(row => {
    row.addEventListener('click', (e) => {
      if (e.target.closest('[data-forget]')) return;
      menu.remove();
      openBrowserPane('about:blank', pid, null, row.dataset.prof);
    });
  });
  menu.querySelectorAll('[data-agentread]').forEach(x => {
    x.addEventListener('click', (e) => {
      e.stopPropagation();
      if (window.bpAgentReadEdit) {
        window.bpAgentReadEdit(x.dataset.agentread, () => { if (menu.isConnected) _bpRenderSessionMenu(menu, pid); });
      }
    });
  });
  menu.querySelectorAll('[data-session-grants]').forEach(button => {
    button.addEventListener('click', e => {
      e.stopPropagation();
      const row = button.closest('[data-sid], [data-prof]');
      const profile = row.dataset.prof || sessions.find(s => s.session_id === row.dataset.sid)?.profile;
      if (profile && window.bpSessionGrantEdit) window.bpSessionGrantEdit(profile);
    });
  });
  menu.querySelectorAll('[data-forget]').forEach(x => {
    x.addEventListener('click', (e) => {
      e.stopPropagation();
      forgetBrowserProfile(x.dataset.forget, menu, pid);
    });
  });
  const nb = menu.querySelector('[data-newbp]');
  if (nb) nb.addEventListener('click', () => { menu.remove(); openBrowserPane('about:blank', pid); });
  const np = menu.querySelector('[data-newprof]');
  if (np) np.addEventListener('click', () => {
    const name = (prompt('Name this profile — logins in it are remembered under this name.\n\nLowercase letters, digits, . - _ (e.g. reddit)') || '').trim().toLowerCase();
    if (!name) return;
    menu.remove();
    openBrowserPane('about:blank', pid, null, name);
  });
}

// Poll so agent-launched sessions are discoverable even when the pane is shut:
// keep the Browser-button badge current and toast genuinely new sessions.
async function _bpPollStatus() {
  // The project window in front, or the last one that was.
  const front = typeof focusedModalId !== 'undefined' && focusedModalId
    ? openModals.get(focusedModalId)?.element.querySelector('.project-browser-btn')?.dataset.project : '';
  const pid = front || _bpPollPid || _bpActivePid();
  // Switching projects re-baselines silently so we don't toast the new
  // project's pre-existing sessions as if they just opened.
  if (pid !== _bpPollPid) { _bpKnownSids = null; _bpPollPid = pid; }
  const paneProject = document.getElementById('mc-browser-pane')?.dataset.project;
  const projects = new Set([pid, ...[...document.querySelectorAll('.project-browser-btn')].map(button => button.dataset.project)]);
  if (paneProject) projects.add(paneProject);
  await Promise.all([...projects].map(async project => {
    const sessions = await _bpFetchSessions(project);
    window.paintBrowserCount?.(project, sessions.length);
    const win = document.getElementById('mc-browser-pane');
    if (win?.dataset.project === project) {
      const c = win.querySelector('[data-bp="sesscount"]');
      if (c) { if (sessions.length > 1) { c.textContent = sessions.length; c.style.display = ''; } else c.style.display = 'none'; }
    }
    if (project === _bpPollPid && project === pid) _bpNoticeSessions(sessions, project);
  }));
}

function _bpNoticeSessions(sessions, pid) {
  const cur = new Set(sessions.map(s => s.session_id));
  if (_bpKnownSids !== null) {
    const fresh = sessions.filter(s => !_bpKnownSids.has(s.session_id) && s.session_id !== _bpSession);
    if (fresh.length) _bpNotifyNewSessions(fresh, pid);
  }
  _bpKnownSids = cur;
}

// An agent opens browsers in bursts (a login flow, then a submit flow), and one
// toast per session buried a phone screen under six of them. They coalesce into
// a single keyed toast that counts up instead.
let _bpPending = [];       // sessions announced but not yet viewed/dismissed
let _bpPendingPid = null;

function _bpShortUrl(u, max = 72) {
  const s = String(u || '');
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
}

function _bpNotifyNewSessions(fresh, pid) {
  // The toast IS the way in: no project window has to be open for it.
  const container = document.getElementById('toast-container');
  const showing = container && Array.from(container.children).some(
    c => c.dataset.toastKey === 'bp-new-session' && !c.classList.contains('toast-out'));
  // Once the previous toast is gone (viewed, swiped, or timed out) the count
  // starts over — otherwise a later single session would announce itself as #7.
  if (!showing || _bpPendingPid !== pid) { _bpPending = []; _bpPendingPid = pid; }

  for (const s of fresh) {
    if (_bpPending.some(p => p.sid === s.session_id)) continue;
    _bpPending.push({
      sid: s.session_id,
      url: (s.url && s.url !== 'about:blank') ? s.url : 'a new browser',
    });
  }
  const n = _bpPending.length;
  if (!n) return;
  const newest = _bpPending[n - 1];

  if (typeof showActionToast !== 'function') {
    if (typeof showToast === 'function') {
      showToast(`\u{1F310} ${n} browser session${n > 1 ? 's' : ''} opened`);
    }
    return;
  }
  const head = n === 1 ? 'A browser session opened' : `${n} browser sessions opened`;
  const sub = n === 1 ? newest.url : `Newest: ${newest.url}`;
  showActionToast(
    `\u{1F310} ${head}<br><span style="opacity:.7;font-size:11px;word-break:break-all">${_bpEsc(_bpShortUrl(sub))}</span>`,
    [{
      label: n === 1 ? 'View' : 'View newest', primary: true,
      onclick: () => { _bpPending = []; openBrowserPane(null, pid, newest.sid); },
    }],
    { key: 'bp-new-session', autoDismissMs: 12000 });
}
function _bpStartPoll() {
  if (window.__mcPopout) return;   // a pop-out chat window has no Browser button or tray: no pane, no poll
  if (_bpPollTimer) return;
  _bpPollStatus();
  _bpPollTimer = setInterval(_bpPollStatus, 5000);
}

// The 🌐 Browser button: attach to the most-recent running session if any
// (so you don't spawn duplicates), otherwise launch a fresh one.
async function browserButtonClick(pid) {
  const p = pid || _bpActivePid();
  const sessions = await _bpFetchSessions(p);
  if (sessions.length) {
    const byRecent = sessions.slice().sort((a, b) => (b.started_at || '').localeCompare(a.started_at || ''));
    // Prefer the most-recent session that's actually on a page, so clicking
    // Browser doesn't land you on a stray about:blank when a real one exists.
    const pick = byRecent.find(s => s.url && s.url !== 'about:blank') || byRecent[0];
    openBrowserPane(null, p, pick.session_id);
  } else {
    openBrowserPane('about:blank', p);
  }
}

// On SPA boot, restore the pane if its backend session is still running (i.e.
// the user refreshed rather than closing it). A dead session — e.g. after a
// server restart, which kills all panes — clears the flag so no ghost pane
// pops up. This also stops refreshes from leaking orphaned Chromiums.
function _bpRestoreOnLoad() {
  // A pop-out chat window is the same SPA on the same origin, so it reads the
  // dashboard's mc_browser_pane_open. Re-attaching there laid the remote page
  // out again at the pop-out's size and put a Close that stops the session
  // the dashboard is using over the chat.
  if (window.__mcPopout) return;
  let saved;
  try { saved = JSON.parse(localStorage.getItem('mc_browser_pane_open') || 'null'); } catch (e) { saved = null; }
  if (!saved || !saved.sid) return;
  const pid = saved.pid || 'mission_control';
  fetch((window.API_BASE || '') + `/api/project/${encodeURIComponent(pid)}/browser/status`)
    .then(r => r.json())
    .then(st => {
      const s = (st.sessions || []).find(x => x.session_id === saved.sid && x.status === 'running');
      if (s) openBrowserPane(null, pid, saved.sid);
      else { try { localStorage.removeItem('mc_browser_pane_open'); } catch (e) {} }
    })
    .catch(() => {});
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => { _bpRestoreOnLoad(); _bpStartPoll(); });
} else {
  setTimeout(() => { _bpRestoreOnLoad(); _bpStartPoll(); }, 0);
}

window._bpMergeTextBodies = _bpMergeTextBodies;   // pinned by tools/smoke/browser-pane-mobile-site.mjs
window.openBrowserPane = openBrowserPane;
window.closeBrowserPane = closeBrowserPane;
// Attach the UI pane to an already-running session (agent-launched via API).
window.attachBrowserPane = (sessionId, projectId) => openBrowserPane(null, projectId, sessionId);
window.browserButtonClick = browserButtonClick;
window.switchBrowserSession = switchBrowserSession;
window.stopBrowserSession = stopBrowserSession;
