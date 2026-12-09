// When a Desk calendar may repaint for the answer to a background read.
//
// Every calendar on screen follows the Autopilot status read (desk-v1-autopilot-marks.js):
// whichever opened it, whenever the answer lands, each one draws again. A repaint puts
// away whatever the person has open, so the repaint waits until nothing is open, and
// until a press that started while something was open has finished its click: closing a
// sheet on pointerdown and repainting at once would remove the button the person is
// pressing before the click reaches it.
(function () {
  const LOOK = 120;
  // A press with no click after it (dragged off, cancelled) stops holding the repaint.
  const NO_CLICK = 400;
  let pressed = false;
  let timer = 0;
  // Repaints that are waiting for a press to finish.
  let waiting = [];

  const release = () => {
    clearTimeout(timer);
    pressed = false;
    const run = waiting;
    waiting = [];
    run.forEach((look) => look());
  };
  const letGoSoon = () => { clearTimeout(timer); timer = setTimeout(release, NO_CLICK); };
  document.addEventListener('pointerdown', () => { clearTimeout(timer); pressed = true; }, true);
  document.addEventListener('pointerup', letGoSoon, true);
  document.addEventListener('pointercancel', release, true);
  // Bubbled to the document, so the clicked control's own handler has run first: a
  // repaint that waited for this click draws before the click returns, as it would
  // had nothing been waiting.
  document.addEventListener('click', release);

  // Anything the person opened over the calendar: a post's sheet, a short form, the
  // post actions menu, the place picker.
  const open = () => !!window.DeskV1CalendarDetail?.isOpen()
    || !!document.querySelector('dialog[open], .desk-v1-post-actions-menu, [data-cal-tray-picker]');

  // Runs `fn` once nothing is open and no press is half done.
  function whenFree(fn) {
    const look = () => {
      if (pressed) { waiting.push(look); return; }
      // A post's sheet draws the calendar the moment it closes: the next thing the
      // person does may be a drag, which a repaint under it would cancel.
      const detail = window.DeskV1CalendarDetail;
      // The sheet closes from its own pointerdown listener, which runs before this
      // module's: draw after that press has been noted, not inside it, or the press
      // that closed the sheet loses the control it was aimed at.
      // Closed any other way (its button, Escape) it draws at once, as it always did.
      if (detail?.isOpen()) { detail.whenClosed(() => (window.event?.type === 'pointerdown' ? setTimeout(look, 0) : look())); return; }
      if (open()) setTimeout(look, LOOK); else fn();
    };
    // After this tick: every pointerdown listener, a sheet closing itself included, has run.
    setTimeout(look, 0);
  }

  // `repaint` draws the calendar in `el`; it runs after every answer that changed
  // something, as soon as nothing is open. Stops by itself once `el` leaves the page.
  const following = new WeakMap();
  function follow(el, repaint) {
    // Drawing the calendar again in the same element replaces its watcher: one answer, one repaint.
    following.get(el)?.();
    let queued = false;
    const stop = window.DeskV1AutopilotMarks.watch(() => {
      if (!el.isConnected) { stop(); return; }
      if (queued) return;
      queued = true;
      whenFree(() => { queued = false; if (el.isConnected) repaint(); });
    });
    following.set(el, stop);
    return stop;
  }

  window.DeskV1CalendarSettle = { follow, whenFree, open };
})();
