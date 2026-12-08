// Keep overlay ownership, focus and dismissal with the caller. This wrapper
// only gives the visible panel Clayrune's window controls and preferences.
(function () {
  const DESK_ID = '__desk';
  const DESK_PREF = 'desk-window:main';

  function applyTextZoom(modal, content, size) {
    const isDesk = modal.dataset.modalId === DESK_ID;
    if (!isDesk && !modal.classList.contains('desk-v1-popup-window')) return false;
    content.style.setProperty('--desk-zoom-font', size + 'px');
    content.style.setProperty('--desk-text-scale', size / 13);
    if (isDesk) {
      content.toggleAttribute('data-desk-zoom-enlarged', size > 13);
      // Only Desk menu roots read these. Menus in the Desk inherit its scope.
      document.body.style.setProperty('--desk-menu-zoom-font', size + 'px');
      document.body.style.setProperty('--desk-menu-text-scale', size / 13);
    }
    return true;
  }

  function restoreDesk(modal) {
    modal.dataset.modalZoomKey = DESK_PREF;
    const size = window._getModalZoom(DESK_PREF) || 13;
    modalZoomLevels[DESK_PREF] = size;
    window.applyModalZoom(modal, size);
  }

  function attach(kind, content, nativeDialog) {
    const modal = nativeDialog || document.createElement('div');
    modal.classList.add('modal-window', 'desk-v1-popup-window');
    modal.dataset.modalId = '__desk-window-' + kind;
    modal.dataset.modalPrefKey = 'desk-window:' + kind;
    content.classList.add('desk-v1-popup-content');
    modal.__mcBottomLimit = () => window.DeskV1AgentBar?.popupBottom();
    if (!nativeDialog) {
      content.before(modal);
      modal.append(content);
    } else {
      modal.addEventListener('close', () => {
        modal.classList.remove('is-positioned');
        modal.style.removeProperty('left');
        modal.style.removeProperty('top');
      });
    }
    const pref = window._getModalPref(modal.dataset.modalPrefKey);
    if (pref?.width) content.style.width = Math.min(pref.width, window.innerWidth) + 'px';
    if (pref?.height) content.style.height = Math.min(pref.height, window.innerHeight) + 'px';
    // A popup mounted inside the Desk starts with its own zoom scope.
    applyTextZoom(modal, content, 13);
    window.attachModalInteractions(modal, content, (rect) => {
      modal.classList.add('is-positioned');
      const origin = modal.offsetParent?.getBoundingClientRect() || { left: 0, top: 0 };
      modal.style.left = (rect.left - origin.left) + 'px';
      modal.style.top = (rect.top - origin.top) + 'px';
      return origin;
    });
  }

  window.DeskV1Window = { attach, applyTextZoom, restoreDesk };
})();
