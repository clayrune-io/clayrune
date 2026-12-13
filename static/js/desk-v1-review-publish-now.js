// Review's "Publish now" button, in the action row beside Approve
// (desk-v1-review.js paints the row and owns the click). It only decides when the
// button is off, why, and how it looks: the passcode step and every server check
// are on the click path it does not touch.
(function () {
  const esc = (s) => window.esc(String(s == null ? '' : s));

  // null = no button at all: a by-hand account is never posted to, and the "you
  // publish this one" notice already says so. '' = enabled. Otherwise the first
  // reason it is off, shown as text under the row (a hover title never reaches a
  // phone).
  function reason({ live, channel, versionState, byHand, claimBlocked, rendered }) {
    if (byHand) return null;
    if (live) {
      if (!channel) return 'The account is not in the workspace';
      if (channel.publish && !channel.publish.ready) return `${channel.label || channel.identity} cannot publish: ${channel.publish.reason || 'not connected'}`;
      if (versionState === 'unknown_outcome') return 'This may already be live: check the account first';
    }
    if (channel && channel.health === 'held') return 'Reconnect the destination first';
    if (claimBlocked) return 'Resolve the blocked claim first';
    if (!rendered) return 'Render this version first';
    return '';
  }

  // `leads`: the scheduled time has passed, so this is the way forward.
  function buttonHTML(off, leads) {
    if (off === null) return '';
    const cls = 'desk-v1-review-pubnow' + (leads && !off ? ' desk-v1-review-pubnow-leads' : '');
    return `<button type="button" class="${cls}" data-publish-now ${off ? 'disabled' : ''}>Publish now…</button>`;
  }

  // Not repeated when the line above (Approve's reason) already says the same words.
  function reasonHTML(off, approveReason) {
    return off && off !== approveReason
      ? `<div class="desk-v1-review-pubnow-reason" data-publish-now-reason>Publish now: ${esc(off)}</div>` : '';
  }

  window.DeskV1PublishNow = { reason, buttonHTML, reasonHTML };
})();
