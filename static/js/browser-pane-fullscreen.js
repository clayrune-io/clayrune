export function makeFullscreenControl(win, keyboard, escape) {
  let button;
  return fullscreen => {
    if (!fullscreen) {
      button?.remove();
      button = null;
      return;
    }
    if (button || fullscreen.target_id !== win._bpActiveTab) return;
    button = document.createElement('button');
    button.dataset.bp = 'exit-fullscreen';
    button.type = 'button';
    button.className = 'btn-add';
    button.textContent = 'Exit fullscreen';
    button.style.cssText = 'position:absolute;top:8px;right:8px;z-index:4;min-height:44px;padding:0 12px';
    button.addEventListener('click', () => {
      if (fullscreen.target_id !== win._bpActiveTab) return;
      keyboard.focus({ preventScroll: true });
      escape();
    });
    win.querySelector('[data-bp="screen"]').parentElement.append(button);
  };
}
