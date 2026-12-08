// The pictures and videos a person sees before approving, each with its file name,
// and whether they have actually been drawn. An approval covers the files, so a
// screen that could not draw one does not approve the post.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const nameOf = (asset) => asset.title || asset.kind || 'file';

  // The key changes when a file is replaced in place, so the browser loads it again.
  const keyed = (url, key) => (!key || !url.startsWith('/') ? url
    : `${url}${url.includes('?') ? '&' : '?'}k=${encodeURIComponent(key)}`);

  function visual(asset, key) {
    // `#t=` makes the browser draw a frame as the poster. The controls are for a
    // browser that waits for a press before it loads any picture.
    if (asset.kind === 'video' && asset.play) {
      return `<video data-am-file src="${esc(keyed(asset.play, key))}#t=0.1" preload="metadata" controls muted playsinline></video>`;
    }
    if (asset.src) return `<img data-am-file src="${esc(keyed(asset.src, key))}" alt="">`;
    return '<span class="dc-am-none" data-am-file>No picture of it here</span>';
  }

  function html(family, version) {
    const assets = family.assets || [];
    if (!assets.length) return '';
    return `<ul class="dc-am" aria-label="Attached to this post">${assets.map((asset) => `
      <li data-am="${esc(asset.id)}">${visual(asset, version.mediaKey)}<span data-am-name>${esc(nameOf(asset))}</span></li>`).join('')}</ul>`;
  }

  function drawn(node) {
    if (node?.tagName === 'IMG') return node.complete && node.naturalWidth > 0;
    if (node?.tagName === 'VIDEO') return !node.error && node.readyState >= 2 && node.videoWidth > 0;
    return false;
  }

  // '' when every one of `assets` is drawn under `root` (and outside demo mode,
  // which has no files), else why the approval waits.
  function unseen(root, assets) {
    if (!window.DeskV1Store.live()) return '';
    for (const asset of assets || []) {
      const node = root?.querySelector(`[data-am="${CSS.escape(asset.id)}"] [data-am-file]`);
      if (drawn(node)) continue;
      const next = asset.kind === 'video' ? 'Press play on it, then approve.' : 'Wait for it to load, then approve.';
      return `“${nameOf(asset)}” has not shown here, so you have not seen it. ${next}`;
    }
    return '';
  }

  window.DeskV1ApprovalMedia = { html, unseen };
})();
