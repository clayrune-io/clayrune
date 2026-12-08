// Bring the source's content into the current composer, preserving its destinations.
(function () {
  async function mediaFile(asset) {
    const path = asset.play || asset.src;
    if (!path || !asset.path) throw new Error(`“${asset.title || 'Media'}” has no saved file.`);
    const url = new URL(path, location.href);
    if (url.origin !== location.origin || !['/api/serve-file', '/api/serve-image'].includes(url.pathname)) {
      throw new Error('The saved media URL is not a local library file.');
    }
    const response = await fetch(url.href);
    if (!response.ok) throw new Error(`Could not copy “${asset.title || 'Media'}” (${response.status}).`);
    const blob = await response.blob();
    return new File([blob], asset.path.replace(/\\/g, '/').split('/').pop(), { type: blob.type });
  }

  async function open(trigger, draft, copy) {
    const dialog = window.DeskV1CalendarSheet.open(trigger, 'existing-post', 'Start from an existing post',
      '<p>Replace this draft’s text and add the selected post’s media.</p><div data-existing-posts role="group" aria-label="Existing posts">Loading posts…</div>');
    const list = dialog.querySelector('[data-existing-posts]');
    const store = window.DeskV1Store;
    try {
      const all = store.live() ? await store.api('GET', '/api/desk/pieces') : store.state().families;
      if (!dialog.open) return;
      const posts = all.filter((item) => item.kind === 'post' && !item.suggestion && item.id !== draft.id && !item.archivedAt);
      list.replaceChildren();
      if (!posts.length) list.textContent = 'No existing posts yet.';
      for (const post of posts) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.existingPost = post.id;
        button.textContent = post.title;
        button.onclick = () => {
          dialog.close();
          copy(post);
        };
        list.appendChild(button);
      }
    } catch (error) {
      list.textContent = `Could not load posts: ${error.message}`;
    }
  }

  function bind(root, draft, input, media) {
    const trigger = root.querySelector('[data-composer-reuse]');
    trigger.onclick = () => open(trigger, draft, (source) => {
      if (draft.locked || draft.busy || draft.mediaBusy) return;
      input.value = source.body || '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      media.copy(source.assets || []);
    });
  }

  window.DeskV1WhatPostReuse = { bind, mediaFile };
})();
