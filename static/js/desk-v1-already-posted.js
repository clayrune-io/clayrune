// Desk v1: this account already has this post. The same film or the same words can sit
// in two posts (a copy made for another campaign, say), and each post only knows its
// own history, so nothing stopped the second one from going out again. This compares a
// post with everything the Desk has recorded as sent on the same account.
// It warns and turns the send buttons off until the person says to post it again; it
// never decides for them. Window-bridged module, no `import` (ground rule 1).
(function () {
  const store = () => window.DeskV1Store;
  const esc = (value) => window.esc(String(value ?? ''));
  const DONE = ['verified_published', 'you_reported'];
  const MAYBE = ['sending', 'submitted', 'unknown_outcome'];
  const again = new Set(); // versions the person chose to post again, until reload

  // A picture is often reused on purpose (a logo, a card); a film is the post itself.
  const films = (family) => (family.assets || []).filter((asset) => asset.kind === 'video')
    .map((asset) => asset.path || asset.src).filter(Boolean);
  const words = (family, version) => String(version.body || family.body || '').trim();

  // → { version, what, sure } or null: the latest matching post on the same account.
  function find(family, version) {
    if (!store()?.live() || !version.channelId || again.has(version.id)) return null;
    const mine = new Set(films(family));
    const text = words(family, version);
    const hits = [];
    for (const other of store().state().families || []) {
      for (const sent of other.versions || []) {
        const sure = DONE.includes(sent.state);
        if (sent.id === version.id || sent.channelId !== version.channelId || sent.deleted || !(sure || MAYBE.includes(sent.state))) continue;
        const what = films(other).some((path) => mine.has(path)) ? 'video'
          : text && String(sent.receipt?.body || words(other, sent)).trim() === text ? 'text' : '';
        if (what) hits.push({ version: sent, what, sure });
      }
    }
    return hits.sort((a, b) => b.sure - a.sure
      || String(b.version.publishedAt || '').localeCompare(String(a.version.publishedAt || '')))[0] || null;
  }

  function line(hit, channel) {
    const at = new Date(hit.version.publishedAt || NaN);
    const day = Number.isNaN(at.getTime()) ? '' : ` on ${at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
    const name = channel?.label || channel?.identity || 'this account';
    return hit.sure ? `This ${hit.what} was already posted to ${name}${day}.`
      : `This ${hit.what} may already be on ${name}. Check the account first.`;
  }

  // Why the send buttons are off; '' when nothing matches.
  function reason(family, version) {
    const hit = find(family, version);
    return !hit ? '' : hit.sure ? 'Already posted to this account' : 'This may already be on this account';
  }

  function html(family, version, channel) {
    const hit = find(family, version);
    if (!hit) return '';
    const link = hit.version.receipt?.permalink || '';
    return `<section class="desk-v1-review-notext" data-already-posted role="status">
      <strong>${esc(line(hit, channel))}</strong>
      <span>If you don't want it there twice, archive this one.</span>
      ${/^https?:\/\//i.test(link) ? `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer" data-already-posted-link>See the post</a>` : ''}
      <button type="button" class="btn-secondary" data-already-posted-again>Post it again anyway</button>
    </section>`;
  }

  // `onAgain` redraws the buttons this was holding back.
  function bind(root, version, onAgain) {
    const button = root.querySelector('[data-already-posted-again]');
    if (button) button.onclick = () => {
      again.add(version.id);
      root.querySelector('[data-already-posted]').remove();
      onAgain();
    };
  }

  // The review queue's one-line reason for not approving from the card.
  function blocker(family, version, channel) {
    const hit = find(family, version);
    return hit ? `${line(hit, channel)} Open Review to post it again or archive it.` : '';
  }

  window.DeskV1AlreadyPosted = { find, reason, html, bind, blocker };
})();
