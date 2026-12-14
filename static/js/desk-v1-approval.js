// What an approve request names.
//
// Every version the server lists carries `approvalDigest`: its text, account,
// sign-in, time, campaign and media as one hash. A digest is only sent for what
// was on screen, and the server refuses when the stored one differs.
//
// `absorb` is for a person's own save: the version on screen takes the server's
// new digest, and only when everything else the digest covers is what the screen
// already shows. Anyone else's change leaves the old digest, so Approve is
// refused. Their own attach or remove brings the saved files and their key along
// with the digest, so the next paint draws those files. A screen painted before
// that must paint again before it sends anything.
(function () {
  const time = (iso) => (iso ? new Date(iso).getTime() : null);
  const text = (family, version) => String(version.body || family.body || '').trim();
  const assets = (family) => (family.assets || []).map((asset) => asset.id).join('|');

  const unchanged = (local, fresh, key) => local[key] === undefined || local[key] === fresh[key];

  // Publish now replaces the scheduled time. A stale page may have an old
  // digest for the same post. Only take the new digest if everything that
  // will actually be published still matches the version on that page.
  async function digestForNow(family, version) {
    const original = version.approvalDigest || '';
    if (!version.mediaKey || !version.signInKey) return original;
    const { channelId, signInKey, mediaKey } = version;
    const { campaignId } = family;
    const body = version.body || family.body || '';
    const scope = campaignId ? '?campaign_id=' + encodeURIComponent(campaignId) : '';
    let rows;
    try { rows = await window.DeskV1Store.api('GET', '/api/desk/pieces' + scope); }
    catch (e) { console.warn('[desk] Could not refresh the approval digest', e); return original; }
    const piece = rows.find((p) => p.id === family.id);
    const fresh = piece?.versions.find((v) => v.id === version.id);
    if (fresh && fresh.channelId === channelId && fresh.signInKey === signInKey
        && fresh.mediaKey === mediaKey && piece.campaignId === campaignId
        && (fresh.body || piece.body || '') === body) return fresh.approvalDigest;
    return original;
  }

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
        // A version made on this page has neither key yet.
        && unchanged(local, fresh, 'signInKey')
        && (media || unchanged(local, fresh, 'mediaKey'));
      if (same) {
        // In place: the composer holds these objects.
        if (media) (family.assets || []).forEach((asset) => Object.assign(asset, piece.assets.find((row) => row.id === asset.id)));
        Object.assign(local, { approvalDigest: fresh.approvalDigest, mediaKey: fresh.mediaKey,
          signInKey: fresh.signInKey, xPostPrice: fresh.xPostPrice });
      }
    }
  }

  // Why a version that had been approved is waiting again, or ''.
  function backInReview(version) {
    if (version?.state !== 'needs_review' || version.failure?.code !== 'changed_after_approval') return '';
    return `Back in review: ${version.failure.reason}`;
  }

  window.DeskV1Approval = { absorb, backInReview, digestForNow };
})();
