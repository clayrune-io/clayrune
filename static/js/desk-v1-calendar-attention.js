// Calendar attention rules and review navigation.
(function () {
  const state = () => window.DeskV1Store.state();
  const live = () => !!(window.DeskV1Store && window.DeskV1Store.live());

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

  function openReview(versionId) {
    const fam = state().families.find((f) => (f.versions || []).some((v) => v.id === versionId));
    if (!fam) return;
    if (window.DeskV1CalendarDetail) window.DeskV1CalendarDetail.close();
    if (window.DeskV1CalendarPreview) window.DeskV1CalendarPreview.hide();
    if (fam.campaignId) window.deskV1Nav('review', { campaignId: fam.campaignId, versionId });
    else window.DeskV1Composer.open(null, fam);
  }

  window.DeskV1CalendarAttention = { passed, openReview };
})();
