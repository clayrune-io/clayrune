// Agent text in a post is unsaved until the person's own Save or Send to review.
// This asks before anything walks away from it: Desk navigation
// (desk-v1-shell.js), closing the Desk (modal-manager.js) and reloading the
// page. Nothing here saves.
(function () {
  let asking = false;

  // A close was refused: bring a minimized Desk back, and give a phone's Back
  // button the history entry it just used up.
  function stay() {
    if (openModals.get('__desk')?.minimized) window.restoreModal('__desk');
    window.mcPushSurfaceHistory?.();
  }

  // True when the move is held. `proceed` runs only if the person discards.
  // `next` is the {route, params} being opened, or null for a close.
  function hold(next, proceed) {
    if (!window.DeskV1PostTextEdit.leaving(next)) return false;
    if (asking) return true;
    asking = true;
    window.DeskV1Kit.openConfirmSheet({
      title: 'Text not saved',
      body: 'Discard goes back to the last saved text, including anything you typed since. To keep it, choose Keep editing, then Save.',
      cancelLabel: 'Keep editing',
      confirmLabel: 'Discard',
      // Back already used up a history entry to ask this: put it back.
      onDecline: () => { asking = false; if (!next) stay(); window.DeskV1PhoneBack?.sync(); },
      onConfirm: () => { asking = false; window.DeskV1PostTextEdit.discard(); proceed(); },
    });
    return true;
  }

  window.addEventListener('beforeunload', (event) => {
    if (!window.DeskV1PostTextEdit.leaving(null)) return;
    event.preventDefault();
    event.returnValue = '';
  });

  window.DeskV1PostTextLeave = { hold };
})();
