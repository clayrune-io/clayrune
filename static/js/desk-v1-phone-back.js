// The phone's Back button inside the Desk steps one Desk page.
//
// mobile.js gives every surface ONE history entry, so Back closed the whole Desk
// from any depth. This adds one more entry per Desk page below the first. They
// are pushed as the person goes IN, never during popstate: the Android WebView
// ignores a push made there (index.html's popstate comment).
//
// An on-screen back leaves its entry where it is. The next page in reuses it, a
// phone Back on the first page closes the Desk through it, and any close sweeps
// what is left (`drain`, read by modal-manager.js). A PC pushes nothing.
//
// An open confirm sheet or post More menu takes the Back first. Home has no
// entry to spare for it, and the Discard ask is opened BY a Back, so a Back that
// leaves the page in place returns to the entry it left (history.forward()).
(function () {
  const DESK = '__desk';
  let held = 0; // our entries, above the surface's own

  function sync() {
    if (!window.isMobileChatList?.() || !openModals.has(DESK)) return;
    // Under the page entries; a no-op while it is already there.
    window.mcPushSurfaceHistory();
    for (const want = window.deskV1Depth() - 1; held < want; held++) {
      history.pushState({ mc: 'desk-page' }, '');
    }
  }

  // A window opened over the Desk keeps its own back behaviour.
  function onTop() {
    const desk = openModals.get(DESK);
    return !!desk && !desk.minimized
      && ![...openModals.values()].some((m) => !m.minimized && m.zIndex > desk.zIndex);
  }

  // How to dismiss what is open over the page, or null. A sheet is dismissed
  // through its own Cancel button, so Back can never confirm.
  function popup() {
    const cancel = [...document.querySelectorAll('.desk-v1-rules-confirm-overlay [data-confirm-decline]')].pop();
    if (cancel) return () => cancel.click();
    if (document.querySelector('.desk-v1-post-actions-menu')) return () => window.DeskV1PostActions.close();
    const calendarSheet = document.querySelector('dialog.dc-calendar-sheet[open] [data-sheet-close]');
    if (calendarSheet) return () => calendarSheet.click();
    const sheet = document.querySelector('[data-campaign-sheet] [data-cs-cancel]');
    if (sheet) return () => sheet.click();
    return null;
  }

  function giveBack() {
    _mcSuppressPop = true; // index.html: the popstate this causes is our own
    history.forward();
  }

  // From the popstate handler. False leaves the press to the surface's own
  // branch, which closes the Desk.
  function popped() {
    if (!onTop()) return false;
    const dismiss = popup();
    if (dismiss) {
      dismiss();
      giveBack();
      return true;
    }
    if (!held) return false;
    held--;
    if (!window.deskV1CanGoBack()) {
      window.closeModalById(DESK);
      return true;
    }
    const depth = window.deskV1Depth();
    window.deskV1Back();
    if (window.deskV1Depth() === depth) { // held to ask about unsaved text
      held++;
      giveBack();
    }
    return true;
  }

  // How many of our entries a closed Desk left for the caller to unwind.
  function drain() {
    if (openModals.has(DESK)) return 0;
    const left = held;
    held = 0;
    return left;
  }

  window.DeskV1PhoneBack = { sync, popped, drain };
})();
