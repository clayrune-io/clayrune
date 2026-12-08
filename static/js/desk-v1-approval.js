// What an approve request names.
//
// Every version the server lists carries `approvalDigest`: its text, account,
// time, campaign and media as one hash. Each Approve button sends the digest of
// the version it painted, and the server refuses when the stored one differs.
//
// `absorb` is for a person's own save: the version on screen takes the server's
// new digest, and only when everything the digest covers is what the screen now
// shows. Anyone else's change leaves the old digest, so Approve is refused.
(function () {
  const time = (iso) => (iso ? new Date(iso).getTime() : null);
  const text = (family, version) => String(version.body || family.body || '').trim();
  const assets = (family) => (family.assets || []).map((asset) => asset.id).join('|');

  // `media`: this save was the person adding or removing an attachment.
  function absorb(piece, { media = false } = {}) {
    if (!piece?.id || !Array.isArray(piece.versions)) return;
    const family = window.DeskV1Store.state()?.families?.find((row) => row.id === piece.id);
    if (!family) return;
    for (const fresh of piece.versions) {
      const local = (family.versions || []).find((row) => row.id === fresh.id);
      if (!local || !fresh.approvalDigest) continue;
      const same = text(family, local) === text(piece, fresh)
        && local.channelId === fresh.channelId
        && time(local.publishAt) === time(fresh.publishAt)
        && (family.campaignId || null) === (piece.campaignId || null)
        && assets(family) === assets(piece)
        // A version made on this page has no media key yet.
        && (media || local.mediaKey === undefined || local.mediaKey === fresh.mediaKey);
      if (same) {
        Object.assign(local, { approvalDigest: fresh.approvalDigest, mediaKey: fresh.mediaKey, xPostPrice: fresh.xPostPrice });
      }
    }
  }

  // Why a version that had been approved is waiting again, or ''.
  function backInReview(version) {
    if (version?.state !== 'needs_review' || version.failure?.code !== 'changed_after_approval') return '';
    return `Back in review: ${version.failure.reason}`;
  }

  window.DeskV1Approval = { absorb, backInReview };
})();
