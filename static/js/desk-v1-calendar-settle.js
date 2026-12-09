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

  const release = () => { clearTimeout(timer); pressed = false; };
  const letGoSoon = () => { clearTimeout(timer); timer = setTimeout(release, NO_CLICK); };
  document.addEventListener('pointerdown', () => { clearTimeout(timer); pressed = true; }, true);
  document.addEventListener('pointerup', letGoSoon, true);
  document.addEventListener('pointercancel', release, true);
  // Bubbled to the document, so the clicked control's own handler has run first.
  document.addEventListener('click', () => setTimeout(release, 0));

  // Anything the person opened over the calendar: a post's sheet, a short form, the
  // post actions menu, the place picker.
  const open = () => !!window.DeskV1CalendarDetail?.isOpen()
    || !!document.querySelector('dialog[open], .desk-v1-post-actions-menu, [data-cal-tray-picker]');

  // Runs `fn` once nothing is open and no press is half done.
  function whenFree(fn) {
    const look = () => { if (pressed || open()) setTimeout(look, LOOK); else fn(); };
    // After this tick: every pointerdown listener, a sheet closing itself included, has run.
    setTimeout(look, 0);
  }

  // `repaint` draws the calendar in `el`; it runs after every answer that changed
  // something, as soon as nothing is open. Stops by itself once `el` leaves the page.
  function follow(el, repaint) {
    let waiting = false;
    const stop = window.DeskV1AutopilotMarks.watch(() => {
      if (!el.isConnected) { stop(); return; }
      if (waiting) return;
      waiting = true;
      whenFree(() => { waiting = false; if (el.isConnected) repaint(); });
    });
    return stop;
  }

  window.DeskV1CalendarSettle = { follow, whenFree, open };
})();
