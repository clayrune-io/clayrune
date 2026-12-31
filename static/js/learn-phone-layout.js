// ── Learn: making room on a phone ────────────────────────────────────────────
// On a phone the lesson has two things the app knows nothing about: the practice
// notice and the lesson card. Neither may sit on what the lesson asks for.
//
//   - the notice gets a strip of its own at the top (static/css/learn-phone.css
//     moves the app down by --lrn-strip)
//   - while a dialog is open the card stays at the bottom and the dialog is
//     given the room above it, so it scrolls instead of being covered
//
// Wider screens keep the engine's own placement: every call here is a no-op.

const PHONE = '(max-width: 600px)';   // the same query as learn-phone.css
const _phone = () => window.matchMedia(PHONE).matches;

// Height of the notice's strip, 0 where there is none.
export function phoneStrip() {
  const banner = _phone() && document.getElementById('lrn-banner');
  return banner ? banner.getBoundingClientRect().height : 0;
}

export function dialogOnPhone() {
  if (!_phone()) return null;
  return document.querySelector('.mc-dialog-overlay.visible .mc-dialog')
    || document.querySelector('.persona-editor .persona-editor-inner');
}

// `card` is the lesson card, already docked. The room it takes is read from
// where it really is, so the tab bar and an open keyboard are counted.
export function reserveForCard(dialog, card) {
  if (!dialog) return;
  const room = Math.max(0, Math.round(window.innerHeight - card.getBoundingClientRect().top) + 8) + 'px';
  if (document.body.style.getPropertyValue('--lrn-dialog-bottom') === room) return;
  document.body.style.setProperty('--lrn-dialog-bottom', room);
  // The dialog just changed height: what was scrolled into view may not be any
  // more, so let the lesson bring its target back once (learn-lessons/in-pane.js).
  dialog.querySelectorAll('[data-lrn-scrolled]').forEach((el) => { delete el.dataset.lrnScrolled; });
}
