// Calendar attention rules and review navigation.
(function () {
  const esc = (value) => window.esc(String(value));
  const state = () => window.DeskV1Store.state();
  const live = () => !!(window.DeskV1Store && window.DeskV1Store.live());

  // A version a platform already has, or one nobody will post any more: its time
  // is history, not a lapse. Same list the calendar and the review screen use.
  const SENT = ['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'not_posted', 'failed'];
  const DONE = SENT.concat(['archived', 'skipped']);

  // Demo mode: the fixtures' dates are not tied to the clock (the review screen
  // says the same: "Demo: any time counts"), so only a live Desk can have a
  // time that has passed.
  function passed(version, at) {
    if (!live() || !at || DONE.includes(version.state)) return false;
    return at.getTime() < Date.now();
  }

  function openReview(versionId) {
    const fam = state().families.find((f) => (f.versions || []).some((v) => v.id === versionId));
    if (!fam) return;
    if (window.DeskV1CalendarDetail) window.DeskV1CalendarDetail.close();
    if (window.DeskV1CalendarPreview) window.DeskV1CalendarPreview.hide();
    // The composer writes posts and videos only: an article is reviewed on the review screen.
    if (fam.campaignId || !['post', 'video'].includes(fam.kind)) window.deskV1Nav('review', { campaignId: fam.campaignId, versionId });
    else window.DeskV1Composer.open(null, fam);
  }

  function formatDue(when) {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    try {
      return new Intl.DateTimeFormat(undefined, { timeZone: cfg.user_timezone || undefined,
        weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }).format(when);
    } catch {
      return when.toISOString();
    }
  }

  function html(items, postCount) {
    if (!items.length) return '';
    // Items are ordered by date, with undated versions last. Prefer a time
    // still ahead, then the oldest missed time, then an undated version.
    const next = items.find((item) => item.when && !passed(item.version, item.when)) || items[0];
    const due = next.when ? `${passed(next.version, next.when) ? 'time passed' : 'next due'} ${formatDue(next.when)}` : 'no time set';
    return `<div class="desk-v1-cal-attn" data-cal-attn role="region" aria-label="Posts waiting for review">
      <span class="desk-v1-cal-attn-text"><strong data-cal-attn-count>${postCount} to review</strong>
        <span class="desk-v1-cal-attn-due" data-cal-attn-due>${esc(due)}</span></span>
      <button type="button" class="desk-v1-cal-attn-next" data-cal-review-next="${esc(next.version.id)}">
        Review next: <span class="desk-v1-cal-attn-next-title">${esc(next.family.title)}</span> ›</button>
    </div>`;
  }

  // "Review next" does what the named row's own button does: Review for a post
  // the review screen lists, Open for one it does not (a scheduled post a budget
  // holds, a draft). The screen is never asked for a post it will not show.
  function bind(root) {
    const button = root.querySelector('[data-cal-review-next]');
    if (!button) return;
    button.onclick = () => {
      const id = button.dataset.calReviewNext;
      const row = root.querySelector(`[data-rq-card="${CSS.escape(id)}"] .dc-rq-actions button`);
      if (row) row.click();
    };
  }

  window.DeskV1CalendarAttention = { passed, openReview, html, bind };
})();
