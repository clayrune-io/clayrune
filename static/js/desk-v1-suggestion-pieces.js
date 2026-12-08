// A suggestion is a proposal, never a placed version or an invented saved id.
(function () {
  const pending = new WeakMap();
  async function ensure(fam) {
    if (!fam || !window.DeskV1Store.live()) return fam;
    let proposal = fam.suggestion;
    if (!proposal && String(fam.id).startsWith('fam-suggest-')) {
      const camp = window.DeskV1Store.state().campaigns.find((c) => c.id === fam.campaignId);
      proposal = ((camp && camp.how && camp.how.suggested && camp.how.suggested.what) || []).find((s) => s.title === fam.title);
    }
    if (!proposal) return fam;
    if (pending.has(fam)) return pending.get(fam);
    const promise = window.DeskV1Store.api('POST', '/api/desk/campaigns/' + encodeURIComponent(fam.campaignId) + '/materialize',
      { title: proposal.title, channel_id: proposal.channelId,
        suggestion_id: fam.id.startsWith('suggest-') ? fam.id : undefined }).then((saved) => {
      // The server returns the saved draft and any dated destination.
      Object.assign(fam, saved);
      delete fam.suggestion;
      return fam;
    }).finally(() => pending.delete(fam));
    pending.set(fam, promise);
    return promise;
  }
  async function act(fam, fn) {
    try { await ensure(fam); return await fn(); }
    catch (e) { window.DeskV1Kit.toast('Could not save this piece: ' + e.message); return false; }
  }
  window.DeskV1SuggestionPieces = { ensure, act };
})();
