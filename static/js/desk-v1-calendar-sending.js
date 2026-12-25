// A calendar left open while a post goes out. The page's copy of a post does not change
// by itself: one being sent, or whose approved time has come, stayed as it was until a
// reload (Ron, 2026-12-25: a published blog post that the calendar did not show). While
// a calendar is on screen and such a post exists, its record is read again, and the
// calendar draws once the record moved. Reads only: it never sends anything.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const store = () => window.DeskV1Store;
  const EVERY = 5000;
  // The publisher looks every minute. A post still waiting well after its time is held
  // for a reason the page already shows, so it is not asked about forever.
  const LATE = 15 * 60000;
  const every = () => window.__deskV1SendingPollMs || EVERY;

  function moving(version, now) {
    if (version.state === 'sending') return true;
    if (!['scheduled', 'approved'].includes(version.state) || version.manual) return false;
    if (!version.publishAt) return version.state === 'approved';
    const late = now - new Date(version.publishAt).getTime();
    return late >= 0 && late < LATE;
  }
  const watched = () => {
    const now = Date.now();
    return store().state().families.filter((family) => !family.archivedAt && (family.versions || []).some((v) => moving(v, now)));
  };
  const signature = (family) => JSON.stringify((family.versions || []).map((v) => [v.id, v.state, v.publishAt, v.receipt, v.failure]));

  async function read() {
    const before = new Map(watched().map((family) => [family.id, signature(family)]));
    if (!before.size) return false;
    const rows = await store().api('GET', '/api/desk/pieces');
    const { families } = store().state();
    let moved = false;
    for (const piece of rows) {
      const i = families.findIndex((family) => family.id === piece.id);
      // Changed on this page while the read was out: the page's copy is newer.
      if (i < 0 || !before.has(piece.id) || signature(families[i]) !== before.get(piece.id)) continue;
      if (signature(piece) !== before.get(piece.id)) { families[i] = piece; moved = true; }
    }
    return moved;
  }

  // One loop per calendar element; it ends when the element leaves the page.
  const loops = new WeakMap();
  function follow(el, repaint) {
    const running = loops.has(el);
    loops.set(el, repaint);
    if (running || !store().live()) return;
    const tick = async () => {
      if (!el.isConnected) { loops.delete(el); return; }
      try {
        if (!document.hidden && await read()) window.DeskV1CalendarSettle.whenFree(() => { if (el.isConnected) loops.get(el)?.(); });
      } catch (e) {
        console.warn('[desk] could not read a post that is going out:', e.message || e);
      }
      setTimeout(tick, every());
    };
    setTimeout(tick, every());
  }

  window.DeskV1CalendarSending = { follow };
})();
