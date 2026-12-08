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

  // From the popstate handler. False leaves the press to the surface's own
  // branch, which closes the Desk.
  function popped() {
    if (!held || !onTop()) return false;
    held--;
    if (window.deskV1CanGoBack()) window.deskV1Back();
    else window.closeModalById(DESK);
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
