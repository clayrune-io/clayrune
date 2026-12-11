// Calendar Home: the Unscheduled tray's left border is a drag handle that widens the
// tray so its cards read more easily. Desktop layout only (the stylesheet hides the
// handle in the phone and single-column layouts, where the tray is a sheet).
//
// The width is a px preference. It is written to --dc-tray-px on the calendar root,
// and desk-v1-calendar-home-tray-resize.css clamps it between the default width and
// half the Desk, so a narrower window never has to repaint to stay valid. The root is
// rebuilt on every repaint, so bind() runs again each time and re-applies it.
(function () {
  const preference = 'desk-v1-calendar-tray-width';
  const DEFAULT_EM = 16; // the tray's width before it was resizable: the minimum
  const KEY_STEP = 24;

  function stored() {
    try { return Number(localStorage.getItem(preference)) || 0; } catch { return 0; }
  }

  function store(px) {
    try { localStorage.setItem(preference, String(Math.round(px))); } catch { /* storage can be disabled */ }
  }

  // What the stylesheet clamps to: the default width up to half the Desk.
  function limits(root) {
    const em = parseFloat(getComputedStyle(root).fontSize) || 13;
    const min = DEFAULT_EM * em;
    return { min, max: Math.max(min, root.clientWidth / 2) };
  }

  function show(root, px) {
    root.style.setProperty('--dc-tray-px', `${Math.round(px)}px`);
    root.dataset.trayWidth = '';
  }

  function bind(root) {
    const tray = root.querySelector('.dc-tray');
    if (!tray) return;
    if (stored()) show(root, stored());
    const handle = document.createElement('div');
    handle.className = 'dc-tray-resize';
    handle.tabIndex = 0;
    handle.setAttribute('role', 'separator');
    handle.setAttribute('aria-orientation', 'vertical');
    handle.setAttribute('aria-label', 'Resize the Unscheduled tray');
    tray.prepend(handle);

    const sign = () => (getComputedStyle(root).direction === 'rtl' ? -1 : 1);
    const widen = (width) => {
      const { min, max } = limits(root);
      const next = Math.max(min, Math.min(max, width));
      show(root, next);
      handle.setAttribute('aria-valuenow', String(Math.round(next)));
      handle.setAttribute('aria-valuemin', String(Math.round(min)));
      handle.setAttribute('aria-valuemax', String(Math.round(max)));
      return next;
    };
    let drag = null;
    handle.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      handle.setPointerCapture(event.pointerId);
      drag = { x: event.clientX, width: tray.getBoundingClientRect().width };
      handle.dataset.dragging = '';
    });
    handle.addEventListener('pointermove', (event) => {
      if (drag) drag.next = widen(drag.width + (drag.x - event.clientX) * sign());
    });
    const finish = () => {
      if (!drag) return;
      if (drag.next) store(drag.next);
      drag = null;
      delete handle.dataset.dragging;
    };
    handle.addEventListener('pointerup', finish);
    handle.addEventListener('pointercancel', finish);
    handle.addEventListener('lostpointercapture', finish);
    handle.addEventListener('keydown', (event) => {
      const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!direction) return;
      event.preventDefault();
      store(widen(tray.getBoundingClientRect().width - direction * sign() * KEY_STEP));
    });
  }

  window.DeskV1CalendarHomeTrayResize = { bind };
})();
