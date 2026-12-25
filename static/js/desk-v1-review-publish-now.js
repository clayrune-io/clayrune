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
  function reason({ live, channel, versionState, byHand, claimBlocked, rendered, stop }) {
    if (byHand) return null;
    if (stop) return stop;
    if (live) {
      if (!channel) return 'The account is not in the workspace';
      if (channel.preview) return 'Choose an available publishing account.';
      if (versionState === 'unknown_outcome') return 'Check the account before confirming the post.';
      return '';
    }
    if (channel && channel.health === 'held') return 'Reconnect the destination first';
    if (!live && claimBlocked) return 'Resolve the blocked claim first';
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

  function approvalReasons(channel, live) {
    return live && channel?.account_kind === 'own_website' && channel.publish?.ready !== false
      ? ['Use Publish now to release this website post.'] : [];
  }

  function failedHeading(channel, where) {
    return channel?.account_kind === 'own_website' ? `Publication could not be confirmed on ${where}.`
      : `Publish failed. Nothing was posted to ${where}.`;
  }

  function fixHTML(code, channel) {
    return window.DeskV1PublishRepair.button(code, channel);
  }

  function bindFix(el, family, version, callbacks) {
    const button = el.querySelector('[data-publish-fix]');
    if (button) button.onclick = () => {
      if (!callbacks) {
        window.deskV1Nav('review', { campaignId: family.campaignId, versionId: version.id });
        return;
      }
      window.DeskV1PublishRepair.open(el, button, family, version, callbacks);
    };
  }

  // Observe the stored receipt only. A delivery waiting on verification must
  // never cause another create request, even after reloading the dashboard.
  function watchReceipt(panel, family, version, update) {
    const signature = v => JSON.stringify([v.state, v.receipt, v.failure, v.approvalDigest]);
    async function read() {
      if (!panel.isConnected) return;
      try {
        const rows = await window.DeskV1Store.api('GET', '/api/desk/pieces' + (family.campaignId ? '?campaign_id=' + encodeURIComponent(family.campaignId) : ''));
        if (!panel.isConnected) return;
        const piece = rows.find(p => p.id === family.id);
        const fresh = piece?.versions.find(v => v.id === version.id);
        if (fresh && signature(fresh) !== signature(version)) { update(piece); return; }
      } catch (e) {
        const status = panel.querySelector('[data-receipt-status]');
        if (status) status.textContent = 'Could not refresh confirmation. Checking again shortly.';
      }
      if (panel.isConnected) setTimeout(read, 5000);
    }
    setTimeout(read, 5000);
  }

  window.DeskV1PublishNow = { reason, buttonHTML, reasonHTML, approvalReasons, failedHeading, fixHTML, bindFix, watchReceipt };
})();
