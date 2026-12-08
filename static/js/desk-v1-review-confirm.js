// The Approve all confirm: every post it would approve, in full, with its account,
// time, campaign and attachments. It sends nothing. The To review queue hands it
// the posts as its cards painted them and gets back the ones the person saw.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const kit = () => window.DeskV1Kit;
  let showing = null; // { sheet, posts }

  const head = (post, detail) => `<strong>${esc(post.account)}</strong> <span>${esc(detail)}</span>
    <span class="dc-card-campaign" data-rq-confirm-campaign>${esc(post.campaign)}</span>`;

  // `left` is [{ post, why }]. `onConfirm` gets [{ post, unseen }].
  function open({ posts, left, warning, total, more, onConfirm }) {
    const rows = [];
    const sheet = kit().openConfirmSheet({
      title: `Approve ${posts.length} ${posts.length === 1 ? 'post' : 'posts'}`,
      bodyHTML: `
        ${warning ? `<p class="dc-rq-warn" data-rq-now>${esc(warning)}</p>` : ''}
        <ul class="dc-rq-list">${posts.map((post) => `<li data-rq-confirm="${esc(post.versionId)}">${head(post, post.when)}
          <span class="dc-rq-line" data-rq-confirm-text>${esc(post.text)}</span>${post.mediaHTML}</li>`).join('')}</ul>
        ${total ? `<p data-rq-total>${esc(total)}</p>` : ''}
        ${more ? `<p data-rq-more>${esc(more)}</p>` : ''}
        ${left.length ? `<p data-rq-left>Not included:</p><ul class="dc-rq-list">${left.map(({ post, why }) => `
          <li data-rq-left-out="${esc(post.versionId)}">${head(post, why)}<span class="dc-rq-line">${esc(post.title)}</span></li>`).join('')}</ul>` : ''}`,
      confirmLabel: `Approve ${posts.length}`,
      onDecline: () => { showing = null; },
      onConfirm: () => {
        showing = null;
        onConfirm(posts.map((post, i) => ({ post, unseen: window.DeskV1ApprovalMedia.unseen(rows[i], post.assets) })));
      },
    });
    // Held here because the sheet leaves the page before onConfirm runs.
    rows.push(...document.querySelectorAll('[data-rq-confirm]'));
    showing = { sheet, posts };
  }

  // The queue painted again. If anything the open sheet lists is not what the
  // cards now show, the sheet closes and nothing is approved.
  function repainted(current) {
    if (!showing) return;
    const now = new Map(current.map((post) => [post.versionId, post.key]));
    if (showing.posts.every((post) => now.get(post.versionId) === post.key)) return;
    showing.sheet.close();
    kit().toast('This post changed, read it again.');
  }

  window.DeskV1ReviewConfirm = { open, repainted };
})();
