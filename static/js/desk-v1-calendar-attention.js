// Desk When stop: what needs the person's eyes, and which of it is late.
// Owns the attention bar above the calendar and the one rule for "this version's
// time has passed", which the per-chip controls (desk-v1-calendar-chip-actions.js)
// read too, so the bar and the chips can never disagree. Window-bridged, no import.
//
// It READS versions and NAVIGATES to the existing review screen; it writes
// nothing and approves nothing. Who may approve is still decided on that screen.
(function () {
  const esc = (s) => window.esc(String(s == null ? '' : s));
  const state = () => window.DeskV1Store.state();
  const live = () => !!(window.DeskV1Store && window.DeskV1Store.live());
  const when = (v) => window.deskV1CalendarVersionWhen(v);

  // A version a platform already has, or one nobody will post any more: its time
  // is history, not a lapse. Same list the calendar and the review screen use.
  const SENT = ['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'failed'];
  const DONE = SENT.concat(['archived', 'skipped']);

  // Demo mode: the fixtures' dates are not tied to the clock (the review screen
  // says the same: "Demo: any time counts"), so only a live Desk can have a
  // time that has passed.
  function passed(version, at) {
    if (!live() || !at || DONE.includes(version.state)) return false;
    return at.getTime() < Date.now();
  }

  // Every version in `families` that is waiting for review, with its time or null.
  function items(families) {
    const out = [];
    for (const fam of families) {
      if (fam.archivedAt) continue;
      for (const v of (fam.versions || [])) {
        if (v.state === 'needs_review') out.push({ family: fam, version: v, when: when(v) });
      }
    }
    return out;
  }

  // The one to open first: the soonest time still ahead; failing that the most
  // overdue; failing that one with no time yet. Ties keep the campaign's order.
  function next(list) {
    const dated = list.filter((x) => x.when).sort((a, b) => a.when - b.when);
    return dated.find((x) => !passed(x.version, x.when)) || dated[0] || list[0] || null;
  }

  function _tz() {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    return cfg.user_timezone || undefined;
  }
  function _fmt(d) {
    try {
      return new Intl.DateTimeFormat(undefined, { timeZone: _tz(), weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }).format(d);
    } catch (e) { return d.toISOString(); }
  }

  function openReview(versionId) {
    const fam = state().families.find((f) => (f.versions || []).some((v) => v.id === versionId));
    if (!fam) return;
    if (window.DeskV1CalendarDetail) window.DeskV1CalendarDetail.close();
    if (window.DeskV1CalendarPreview) window.DeskV1CalendarPreview.hide();
    // The When stop is a panel of the campaign route, so one push puts Back on When.
    if (fam.campaignId) window.deskV1Nav('review', { campaignId: fam.campaignId, versionId });
    else window.DeskV1Composer.open(null, fam);
  }

  function html(families) {
    const list = items(families);
    if (!list.length) return '';
    const first = next(list);
    const late = first.when && passed(first.version, first.when);
    const due = !first.when ? 'no time set' : (late ? `time passed ${_fmt(first.when)}` : `next due ${_fmt(first.when)}`);
    return `<div class="desk-v1-cal-attn" data-cal-attn role="region" aria-label="Posts waiting for review">
      <span class="desk-v1-cal-attn-glyph" aria-hidden="true">✋</span>
      <span class="desk-v1-cal-attn-text"><strong data-cal-attn-count>${list.length} to review</strong>
        <span class="desk-v1-cal-attn-due" data-cal-attn-due>${esc(due)}</span></span>
      <button type="button" class="desk-v1-cal-attn-next" data-cal-review-next data-version-id="${esc(first.version.id)}"
          title="${esc(first.family.title)}">Review next: <span class="desk-v1-cal-attn-next-title">${esc(first.family.title)}</span> ›</button>
    </div>`;
  }

  function bind(el) {
    const btn = el.querySelector('[data-cal-review-next]');
    if (btn) btn.onclick = () => openReview(btn.dataset.versionId);
  }

  window.DeskV1CalendarAttention = { html, bind, items, next, passed, openReview };
})();
