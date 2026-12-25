// A notice's link to one Desk post: `/?desk_post=<version id>` (or `all`), written by mc/desk_due_notice.py
// (MC-1301). Loaded at boot, not with the Desk family: a push tap or an Inbox row can arrive before the Desk has
// ever been opened. It opens the Desk on that post's review screen; it changes nothing.
(function () {
  const SHOWN_AS_RESULT = new Set(['approved', 'scheduled', 'sending', 'submitted', 'unknown_outcome',
    'verified_published', 'you_reported', 'not_posted']);
  const SET_ASIDE = new Set(['skipped', 'archived']);

  function idFrom(rawUrl) {
    try { return new URL(rawUrl, window.location.origin).searchParams.get('desk_post') || ''; }
    catch (_) { return ''; }
  }

  // A refresh must not send the person back here again.
  function _cleanLocation() {
    try {
      const here = new URL(window.location.href);
      if (!here.searchParams.has('desk_post')) return;
      here.searchParams.delete('desk_post');
      here.searchParams.delete('project');
      history.replaceState(history.state, '', here.pathname + here.search + here.hash);
    } catch (_) {}
  }

  function _find(store, versionId) {
    for (const family of (store.families || [])) {
      const version = (family.versions || []).find((v) => v.id === versionId);
      if (version) return { family, version };
    }
    return null;
  }

  function _show(versionId) {
    const found = _find(window.DeskV1Store.state(), versionId);
    if (!found || found.version.deleted || found.family.archivedAt || SET_ASIDE.has(found.version.state)) {
      window.DeskV1Kit?.toast('That post is no longer waiting.');
      return;
    }
    const { family, version } = found;
    const params = { campaignId: family.campaignId || null, versionId, projectId: family.projectId || null };
    // What a person does next is on the answer view for these; a post that is due for release, on hold or
    // refused is on the review view, where the buttons that resolve it are.
    if (SHOWN_AS_RESULT.has(version.state)) params.resultVersionId = versionId;
    window.deskV1Nav('review', params);
  }

  async function open(rawUrl) {
    const versionId = idFrom(rawUrl);
    if (!versionId) return;
    _cleanLocation();
    await window.DeskLoad.open();
    const store = window.DeskV1Store;
    if (versionId === 'all' || !store?.live()) return;
    // Forced: a Desk that was already open may not know the post became due.
    const gate = await store.load({ force: true });
    if (gate) return;              // the Desk is showing why it could not load, with Try again
    if (!document.querySelector('.desk-v1-shell')) return;      // closed while it was loading
    _show(versionId);
  }

  window.DeskPostLink = Object.freeze({ open, idFrom });
})();
