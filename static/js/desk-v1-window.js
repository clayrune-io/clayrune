// Keep overlay ownership, focus and dismissal with the caller. This wrapper
// only gives the visible panel Clayrune's window controls and preferences.
(function () {
  function attach(kind, content, nativeDialog) {
    const modal = nativeDialog || document.createElement('div');
    modal.classList.add('modal-window', 'desk-v1-popup-window');
    modal.dataset.modalId = '__desk-window-' + kind;
    modal.dataset.modalPrefKey = 'desk-window:' + kind;
    content.classList.add('desk-v1-popup-content');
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
    window.attachModalInteractions(modal, content, (rect) => {
      modal.classList.add('is-positioned');
      const origin = modal.offsetParent?.getBoundingClientRect() || { left: 0, top: 0 };
      modal.style.left = (rect.left - origin.left) + 'px';
      modal.style.top = (rect.top - origin.top) + 'px';
      return origin;
    });
  }

  window.DeskV1Window = { attach };
})();
