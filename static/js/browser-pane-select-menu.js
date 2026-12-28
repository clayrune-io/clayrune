// The site owns its select. This menu displays a snapshot and sends back an index.
export function makeSelectMenu(win, keyboard, sessionId) {
  let current;
  let dialog;

  function close() {
    const wasOpen = dialog?.open;
    dialog?.remove();
    dialog = null;
    current = null;
    if (wasOpen && keyboard.isConnected) keyboard.focus({ preventScroll: true });
  }

  return data => {
    if (current && data?.id === current) return;
    close();
    if (!data) return;
    current = data.id;
    dialog = document.createElement('dialog');
    dialog.dataset.bp = 'select-menu';
    dialog.setAttribute('aria-label', 'Choose an option');
    dialog.style.cssText = 'box-sizing:border-box;width:min(440px,calc(100vw - 24px));padding:0;' +
      'border:1px solid #826753;border-radius:12px;background:#28231f;color:#fff4e7;' +
      'box-shadow:0 14px 48px #0007;font:inherit';
    const list = document.createElement('div');
    list.style.cssText = 'max-height:min(54dvh,460px);overflow:auto;overscroll-behavior:contain;padding:8px';
    const footer = document.createElement('div');
    footer.style.cssText = 'padding:8px 12px;border-top:1px solid #665445;display:flex;justify-content:end';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn-secondary';
    cancel.textContent = 'Cancel';
    cancel.style.minHeight = '44px';
    footer.append(cancel);
    dialog.append(list, footer);
    win.append(dialog);

    let answering = false;
    const answer = async index => {
      if (current !== data.id || answering) return;
      answering = true;
      dialog.setAttribute('aria-busy', 'true');
      try {
        const r = await fetch((window.API_BASE || '') + '/api/browser/select-menu', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: sessionId(), target_id: data.target_id, id: data.id, index }),
        });
        if (!r.ok && current === data.id) {
          close();
          window.showToast?.('The page’s option menu changed. Open it again.');
        }
      } catch {
        if (current === data.id) close();
        window.showToast?.('The option did not reach the browser pane.');
      }
    };

    const selectable = [];
    let group = -1;
    let selected;
    for (const item of data.options) {
      if (group !== item.group) {
        group = item.group;
        if (group !== -1 && item.heading) {
          const heading = document.createElement('div');
          heading.textContent = item.heading;
          heading.style.cssText = 'padding:8px 10px 4px;color:#edc5a3;font-weight:600;overflow-wrap:anywhere';
          list.append(heading);
        }
      }
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.option = String(item.index);
      button.textContent = item.label || '\u00a0';
      button.disabled = item.disabled;
      button.style.cssText = 'display:block;width:100%;min-height:44px;text-align:start;color:inherit;' +
        `overflow-wrap:anywhere;padding:7px ${group < 0 ? 10 : 22}px;border-radius:6px;border:0;` +
        `background:${item.index === data.selected ? '#584235' : 'transparent'};font:inherit;opacity:${item.disabled ? 0.5 : 1}`;
      if (item.index === data.selected) {
        button.setAttribute('aria-current', 'true');
        if (!item.disabled) selected = button;
      }
      if (!item.disabled) selectable.push(button);
      button.addEventListener('click', () => answer(item.index));
      list.append(button);
    }
    cancel.addEventListener('click', () => answer(null));
    dialog.addEventListener('cancel', event => { event.preventDefault(); answer(null); });
    list.addEventListener('keydown', event => {
      const at = selectable.indexOf(document.activeElement);
      const moves = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: selectable.length - 1 };
      if (Object.hasOwn(moves, event.key)) {
        event.preventDefault();
        selectable[Math.max(0, Math.min(selectable.length - 1, moves[event.key]))]?.focus();
      }
    });
    dialog.showModal();
    (selected || selectable[0] || cancel).focus();
  };
}
