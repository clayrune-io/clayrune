// Desk v1 loading state (MC-1205). One small module, no imports, no dependency
// on the rest of the Desk, so it can be loaded at dashboard boot and painted
// before the Desk family itself has arrived (desk-load.js uses it for that).
//
// Paint the calendar frame while the Desk family or workspace is loading.
(function () {
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const LINKS = [['studio', 'Studio'], ['connections', 'Connections'], ['engagement', 'Engagement']];

  function frame(gate, canNavigate) {
    const failed = gate.kind === 'error';
    const headers = DAYS.map((day) => `<span>${day}</span>`).join('');
    const days = DAYS.map(() => '<div class="desk-v1-loading-day"><span></span><span></span></div>').join('');
    return `<div class="desk-v1-loading-home">
      <aside class="desk-v1-loading-nav" aria-label="Desk calendar">
        <strong>Calendar</strong>
        <button type="button" disabled>+ New campaign</button>
        ${LINKS.map(([route, text]) => `<button type="button" data-loading-route="${route}" ${canNavigate ? '' : 'disabled'}>${text}</button>`).join('')}
      </aside>
      <div class="desk-v1-loading-board" data-store-gate="${gate.kind}" ${failed ? 'role="alert"' : 'role="status" aria-busy="true"'}>
        <strong class="desk-v1-loading-layout">Week · Month · List</strong>
        <div class="desk-v1-loading-head" aria-hidden="true">${headers}</div>
        ${failed
          ? `<div class="desk-v1-loading-error"><p>${esc(gate.message)}</p>
              <button type="button" class="desk-v1-stub-link" data-store-retry>Try again</button></div>`
          : `<p class="desk-v1-loading-caption">${esc(gate.message || 'Loading your workspace…')}</p>
              <div class="desk-v1-loading-grid" aria-hidden="true">${days}</div>`}
      </div>
    </div>`;
  }

  function paintHome(body, gate) {
    if (!body || !['loading', 'error'].includes(gate?.kind)) return false;
    body.innerHTML = frame(gate, true);
    body.querySelectorAll('[data-loading-route]').forEach((btn) => {
      btn.onclick = () => window.deskV1Nav(btn.dataset.loadingRoute);
    });
    return true;
  }

  function preloadHTML(gate) {
    return frame(gate || { kind: 'loading' }, false);
  }

  window.DeskV1Loading = { paintHome, preloadHTML };
})();
