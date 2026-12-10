// Phone / fold width (960px and below): the Desk chat window can open out to a
// full-height sheet so a long reply can be read. The window itself keeps its
// compact, clear-of-the-buttons layout as the collapsed state; this module owns
// only the on/off state and the header button. desk-v1-agent-window.js reads
// `expanded()` when it places the window.

export const SHEET_GAP = 8; // px left above the sheet so the Desk edge still shows

const chevron = (up) => `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
  <path d="${up ? 'M3 10l5-5 5 5' : 'M3 6l5 5 5-5'}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

export function mountSheet(win, onChange) {
  const button = win.querySelector('[data-chat-expand]');
  let on = false;

  function paint() {
    win.dataset.deskChatSheet = String(on);
    button.setAttribute('aria-pressed', String(on));
    button.setAttribute('aria-label', on ? 'Collapse the chat' : 'Expand the chat to full height');
    button.innerHTML = `${chevron(!on)}<span>${on ? 'Collapse' : 'Expand'}</span>`;
  }

  function set(next) {
    next = !!next;
    if (next === on) return;
    on = next;
    paint();
    onChange();
  }

  button.onclick = () => set(!on);
  paint();
  return { expanded: () => on, set };
}
