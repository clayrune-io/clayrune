// A control only a person's click or tap may use. The press has to be a trusted
// pointer event on the control (or its label): Enter, Space, a script's click()
// and a dispatched event are all refused.
(function () {
  const KEYS = ['Enter', ' '];

  function bind(control, act) {
    const surface = control.closest('label') || control;
    let pressed = false;
    const keys = (event) => {
      pressed = false;
      if (KEYS.includes(event.key)) { event.preventDefault(); event.stopPropagation(); }
    };
    surface.addEventListener('pointerdown', (event) => { pressed = event.isTrusted && event.button === 0; });
    surface.addEventListener('pointercancel', () => { pressed = false; });
    control.addEventListener('keydown', keys);
    control.addEventListener('keyup', keys);
    control.onclick = (event) => {
      const real = pressed && event.isTrusted;
      pressed = false;
      // Preventing a checkbox's click also puts its tick back.
      if (!real) { event.preventDefault(); return; }
      act(event);
    };
  }

  window.DeskV1PointerOnly = { bind };
})();
