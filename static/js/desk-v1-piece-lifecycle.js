// Whole-post archive/restore and reversible delete.
(function () {
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const url = (fam, action) => '/api/desk/pieces/' + encodeURIComponent(fam.id) + '/' + action;
  const sent = new Set(['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'failed']);
  const demoSnapshots = new WeakMap();
  function reopenSkipped(versions) {
    for (const version of versions || []) {
      if (version.state === 'skipped') Object.assign(version, {
        state: 'needs_review', publishAt: null, scheduledAt: null, approved: null, slotId: null,
      });
    }
  }
  function archive(fam, restore, repaint) {
    return window.DeskV1SuggestionPieces.act(fam, () => window.deskV1QueuePiece(fam.id, () => {
      const hidden = fam.archivedAt || window.DeskV1PostActions.skipped(fam);
      if (Boolean(hidden) !== restore || !window.DeskV1Store.state().families.includes(fam)) return;
      const before = Object.assign({ archivedAt: null }, copy(fam));
      let snapshot = demoSnapshots.get(fam);
      if (!restore && !window.DeskV1Store.live()) { snapshot = copy(fam.versions || []); demoSnapshots.set(fam, snapshot); }
      const restoreSkip = restore && !fam.archivedAt;
      const adopt = (saved) => { if (saved) Object.assign(fam, saved); repaint(); return saved; };
      return window.DeskV1Store.write({
        label: `${restore ? 'Restored' : 'Archived'} “${fam.title}”`, destructive: !restore,
        apply: () => {
          fam.archivedAt = restore ? null : new Date().toISOString();
          if (!restore) (fam.versions || []).forEach((v) => { if (!sent.has(v.state)) v.state = 'archived'; });
          else if (restoreSkip) reopenSkipped(fam.versions);
          else if (snapshot) fam.versions = copy(snapshot);
          repaint();
        },
        unapply: () => { Object.assign(fam, copy(before)); }, repaint,
        request: () => window.DeskV1Store.api('POST', url(fam, restore ? 'unarchive' : 'archive')).then(adopt),
        undoRequest: () => window.deskV1QueuePiece(fam.id, () => window.DeskV1Store.api('POST', url(fam, restore ? 'archive' : 'unarchive')).then(adopt)),
        irreversible: restoreSkip,
      });
    }));
  }
  function remove(fam, repaint) {
    return window.DeskV1SuggestionPieces.act(fam, () => window.deskV1QueuePiece(fam.id, () => {
      const list = window.DeskV1Store.state().families;
      const index = list.indexOf(fam);
      if (index < 0) return;
      return window.DeskV1Store.write({
        label: `Deleted “${fam.title}”`, destructive: true,
        apply: () => { const i = list.indexOf(fam); if (i >= 0) list.splice(i, 1); repaint(); },
        unapply: () => { if (!list.includes(fam)) list.splice(Math.min(index, list.length), 0, fam); }, repaint,
        request: () => window.DeskV1Store.api('POST', url(fam, 'trash')),
        undoRequest: (result) => window.DeskV1Store.api('POST', '/api/desk/studio/trash/' + encodeURIComponent(result.token) + '/restore')
          .then(() => window.DeskV1Store.api('GET', '/api/desk/pieces' + (fam.campaignId ? '?campaign_id=' + encodeURIComponent(fam.campaignId) : '')))
          .then((rows) => { const saved = rows.find((r) => r.id === fam.id); if (saved) Object.assign(fam, saved); repaint(); }),
      });
    }));
  }
  window.DeskV1PieceLifecycle = { archive, remove };
})();
