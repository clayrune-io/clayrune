// Desk When stop: the per-chip controls. After each calendar render, adds to the
// chips, agenda rows and tray cards it finds:
//   - "Review" on a version waiting for review, opening that version's own review;
//   - "Time passed" plus "Move it" on a version whose time has gone by unsent.
// "Move it" is the calendar's existing reschedule sheet (DeskV1CalendarDetail),
// not a second way to write a time. Window-bridged, no import.
//
// It decorates the DOM the calendar already drew instead of editing the
// calendar's templates, so desk-v1-calendar.js only gains one call. Every
// control is a real <button>, so it is reachable and operable by keyboard.
(function () {
  const esc = (s) => window.esc(String(s == null ? '' : s));
  const state = () => window.DeskV1Store.state();
  const A = () => window.DeskV1CalendarAttention;

  function _find(versionId) {
    for (const fam of state().families) {
      const v = (fam.versions || []).find((x) => x.id === versionId);
      if (v) return { fam, version: v };
    }
    return null;
  }
  function _channelWord(version) {
    const ch = state().channels.find((c) => c.id === version.channelId);
    return ch ? (ch.label || ch.identity || ch.platform || '') : '';
  }
  function _reviewBtn(fam, version) {
    const where = _channelWord(version);
    return `<button type="button" class="desk-v1-cal-attn-review" data-cal-review-version="${esc(version.id)}"
        aria-label="Review ${esc(fam.title)}${where ? ' on ' + esc(where) : ''}">✋ Review</button>`;
  }

  function _decorateEntry(entry, repaint) {
    const versionId = entry.dataset.calPreviewVersion;
    const found = versionId && _find(versionId);
    if (!found || entry.querySelector('[data-cal-attn-actions]')) return;
    const { fam, version } = found;
    const at = window.deskV1CalendarVersionWhen(version);
    const late = A().passed(version, at);
    const review = version.state === 'needs_review';
    if (!late && !review) return;

    const chip = entry.querySelector('[data-chip-version]');
    let controls = '';
    if (late) {
      entry.dataset.timePassed = 'true';
      if (chip && !chip.querySelector('[data-cal-time-passed]')) {
        chip.dataset.timePassed = 'true';
        chip.insertAdjacentHTML('beforeend', '<span class="desk-v1-cal-attn-passed" data-cal-time-passed>⚠ Time passed</span>');
      }
      controls += `<button type="button" class="desk-v1-cal-attn-move" data-cal-move-it="${esc(version.id)}"
          aria-label="Move it: pick a new time for ${esc(fam.title)}">Move it</button>`;
    }
    if (review) controls += _reviewBtn(fam, version);
    entry.classList.add('desk-v1-cal-entry-attn');
    entry.insertAdjacentHTML('beforeend', `<div class="desk-v1-cal-attn-actions" data-cal-attn-actions>${controls}</div>`);

    const move = entry.querySelector('[data-cal-move-it]');
    if (move) move.onclick = () => {
      if (!chip) return;
      window.DeskV1CalendarDetail.open(chip, fam, version, repaint);
      const input = document.querySelector('[data-cal-detail] [data-kbd-when]');
      if (input) input.focus({ preventScroll: true });
    };
    const rev = entry.querySelector('[data-cal-review-version]');
    if (rev) rev.onclick = () => A().openReview(version.id);
  }

  // A tray card is one post; its Review opens the first version of it that has
  // no time yet and is waiting for review.
  function _decorateCard(card) {
    const fam = state().families.find((f) => f.id === card.dataset.calPreviewFamily);
    if (!fam || card.querySelector('[data-cal-attn-actions]')) return;
    const v = window.DeskV1ComposerChannels.versions(fam)
      .find((x) => x.state === 'needs_review' && !window.deskV1CalendarVersionWhen(x));
    if (!v) return;
    card.classList.add('desk-v1-cal-entry-attn');
    card.insertAdjacentHTML('beforeend', `<div class="desk-v1-cal-attn-actions" data-cal-attn-actions>${_reviewBtn(fam, v)}</div>`);
    card.querySelector('[data-cal-review-version]').onclick = () => A().openReview(v.id);
  }

  function decorate(el, repaint) {
    el.querySelectorAll('.desk-v1-cal-entry[data-cal-preview-version]').forEach((e) => _decorateEntry(e, repaint));
    el.querySelectorAll('.desk-v1-cal-family-card[data-cal-preview-family]').forEach(_decorateCard);
  }

  window.DeskV1CalendarChipActions = { decorate };
})();
