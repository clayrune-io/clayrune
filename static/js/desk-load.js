// Desk loader (MC-1205). The only Desk code that is part of dashboard boot: a
// small module that loads the rest of the Desk on first use.
//   - openDesk() (desk-open.js) calls open(). If the Desk is already loaded this
//     is a plain deskV1Open(). If not, it paints a Desk window with the home
//     page's loading frame IN THE SAME FRAME as the click, then swaps in the real
//     Desk when the load settles. It never starts a second load: every caller
//     shares one promise.
//   - Code outside the Desk that needs Desk code (the vault popup, the secrets
//     panel, browser accounts) awaits DeskLoad.ready() instead of loading a Desk
//     file itself.
(function () {
  const ENTRY = '/static/js/desk-v1-entry.js';
  const MODAL_ID = '__desk';

  let _promise = null;
  let _loaded = false;

  // The one load. A failure clears the promise so Try again can start over. The
  // retry asks for the entry under a new URL (`&try=N`) because a browser keeps a
  // FAILED module fetch per URL; desk-v1-entry.js knows what already ran and only
  // requests what failed.
  let _attempt = 0;
  function ready() {
    if (_promise) return _promise;
    const url = window.mcStaticUrl?.(ENTRY) || ENTRY;
    const requestUrl = _attempt ? url + (url.includes('?') ? '&' : '?') + 'try=' + _attempt : url;
    _promise = import(requestUrl)
      .then((m) => m.loadDesk())
      .then(() => { _loaded = true; })
      .catch((e) => { _promise = null; _attempt++; throw e; });
    return _promise;
  }

  function _modalEntry() { return (typeof openModals !== 'undefined') ? openModals.get(MODAL_ID) : null; }

  // The Desk window with nothing in it but the home page's loading frame. It is
  // registered as the `__desk` modal so closing, minimizing and stacking work,
  // but it has no `.desk-v1-shell`: anything waiting for the real Desk keeps
  // waiting until the swap.
  let _placeholder = null;
  function _paintPlaceholder() {
    const existing = _modalEntry();
    if (existing && existing.element === _placeholder) {
      if (existing.minimized && typeof restoreModal === 'function') restoreModal(MODAL_ID);
      focusModal(MODAL_ID);
      return;
    }
    const win = document.createElement('div');
    win.className = 'modal-window';
    win.dataset.modalId = MODAL_ID;
    const content = document.createElement('div');
    content.className = 'modal-content';
    _clampModalSize(content, 1080);
    const max = (typeof window._maxBtnInner === 'function') ? window._maxBtnInner(false) : '&#9633;';
    content.innerHTML = `
      <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
        <span style="font-size:calc(var(--desk-zoom-font, 13px) * 16 / 13);font-weight:700;color:var(--text)">The Desk</span>
        <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
          <button class="modal-minimize" onclick="minimizeModal('${MODAL_ID}')" title="Minimize">&#x2015;</button>
          <button class="modal-maximize" onclick="toggleModalMaximize('${MODAL_ID}')" title="Maximize" aria-label="Maximize">${max}</button>
          <button class="modal-close" onclick="closeModalById('${MODAL_ID}')" title="Close">&#10005;</button>
        </div>
      </div>
      <div class="desk-v1-preload" id="desk-v1-preload"></div>`;
    win.appendChild(content);
    document.getElementById('modal-layer').appendChild(win);
    const z = nextModalZ++;
    win.style.zIndex = z;
    openModals.set(MODAL_ID, { projectId: null, element: win, minimized: false, zIndex: z });
    centerModalElement(win);
    focusModal(MODAL_ID);
    _placeholder = win;
    _paintBody({ kind: 'loading', message: 'Opening the Desk…' });
  }

  function _paintBody(gate) {
    const host = document.getElementById('desk-v1-preload');
    if (!host) return;
    const L = window.DeskV1Loading;
    host.innerHTML = L ? L.preloadHTML(gate) : '';
    const retry = host.querySelector('[data-store-retry]');
    if (retry) retry.addEventListener('click', () => { _paintBody({ kind: 'loading', message: 'Opening the Desk…' }); _openWhenReady(); });
  }

  function _stillOurs() {
    const e = _modalEntry();
    return !!(_placeholder && e && e.element === _placeholder);
  }

  // Swap the placeholder for the real Desk, unless the person closed it first.
  function _openWhenReady() {
    return ready().then(() => {
      if (!_stillOurs()) return;
      const old = _placeholder;
      _placeholder = null;
      openModals.delete(MODAL_ID);
      old.remove();
      window.deskV1Open();
    }, (e) => {
      console.error('[desk] could not load the Desk', e);
      if (_stillOurs()) _paintBody({ kind: 'error', message: 'The Desk could not be loaded: ' + ((e && e.message) || e) });
    });
  }

  // openDesk()'s body. Resolves once the real Desk is open (or the person closed
  // the window, or the load failed and the error is showing).
  let _opening = null;
  function open() {
    if (_loaded && typeof window.deskV1Open === 'function') { window.deskV1Open(); return Promise.resolve(); }
    _paintPlaceholder();
    if (!_opening) _opening = _openWhenReady().then(() => { _opening = null; });
    return _opening;
  }

  window.DeskLoad = { ready, open, isLoaded: () => _loaded };
})();
