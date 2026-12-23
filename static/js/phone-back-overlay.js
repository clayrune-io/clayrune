// One phone-Back step for something shown over the whole app.
//
// Back closes the overlay and nothing under it, wherever it was opened from.
// The history entry is pushed when the overlay opens, never during popstate:
// the Android WebView ignores a push made there (index.html's popstate comment).
(function () {
  const open = []; // innermost last

  // Returns release(): call it whenever the overlay closes. After a phone Back
  // the entry is already gone, so it does nothing then.
  function push(close) {
    const entry = { close };
    history.pushState({ mc: 'overlay' }, '');
    open.push(entry);
    return () => {
      const at = open.indexOf(entry);
      if (at < 0) return;
      open.splice(at, 1);
      window._mcUnwindHistory(1);
    };
  }

  // From the popstate handler. True when this press belonged to an overlay.
  function popped() {
    const entry = open.pop();
    if (!entry) return false;
    entry.close();
    return true;
  }

  window.PhoneBackOverlay = { push, popped };
})();
