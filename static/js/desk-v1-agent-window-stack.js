// Where the Desk chat sits in the window stack. desk-v1-agent-window.js owns the
// window and its geometry; this module owns only how it is mounted.
//
// While the Desk is the focused window the chat is a top-layer popover, so it
// clears the Desk and its popups. A popover cannot go BEHIND anything, so when
// another dashboard window takes focus (desktop) the chat drops into
// #modal-layer as an ordinary window: just above the Desk, under the window that
// was clicked, and raised again by a click on it.
export function mountStack(win, desk, history) {
  const behind = () => win.dataset.deskChatBehind === 'true';

  // Moving a node drops its focus and its scroll position; keep both.
  function keeping(move) {
    const focus = win.contains(document.activeElement) ? document.activeElement : null;
    const scroll = history.scrollTop;
    move();
    history.scrollTop = scroll;
    focus?.focus({ preventScroll: true });
  }

  // Leave whichever mode it is in; afterwards it is a closed popover.
  function hide() {
    if (behind()) {
      delete win.dataset.deskChatBehind;
      win.style.zIndex = '';
      win.setAttribute('popover', 'manual');
    } else if (win.matches(':popover-open')) win.hidePopover();
  }

  function front(parent) {
    if (win.parentElement === parent && win.matches(':popover-open')) return;
    keeping(() => {
      // It never left the screen, so the opening animation must not replay.
      if (behind()) win.dataset.deskChatStayed = 'true';
      hide();
      parent.append(win);
      win.showPopover();
    });
  }

  function back() {
    if (behind()) return;
    keeping(() => {
      hide();
      win.removeAttribute('popover');
      win.dataset.deskChatBehind = 'true';
      // The Desk's own z: later in the DOM, so above it; the focused window is higher.
      win.style.zIndex = desk.style.zIndex;
      document.getElementById('modal-layer').append(win);
    });
  }

  win.addEventListener('pointerdown', () => {
    // nextModalZ is the dashboard's window counter (index.html).
    if (behind()) win.style.zIndex = nextModalZ++;
  }, true);
  // A button in the thread acts on the Desk, so the Desk comes forward with it.
  win.addEventListener('click', (event) => {
    if (behind() && history.contains(event.target) && event.target.closest('button')) window.focusModal(desk.dataset.modalId);
  }, true);

  return { front, back, hide };
}
