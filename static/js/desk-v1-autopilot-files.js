// What the Autopilot block says about pictures and video: which files a listed
// post carries, and which go out when Autopilot is switched on. The server
// decides (mc/desk_autopilot_media.py); this only words its answer.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const names = (media) => media.map((file) => file.name).join(', ');

  function words(media) {
    if (!media?.length) return '';
    const kind = media.every((file) => file.kind === 'image') ? 'picture'
      : media.every((file) => file.kind === 'video') ? 'video' : 'file';
    return `With ${media.length === 1 ? `a ${kind}` : `${media.length} ${kind}s`}: ${names(media)}`;
  }

  // The line under a listed post.
  const rowHTML = (media) => (media?.length
    ? `<span class="dc-ap-row-files" data-ap-row-files>${esc(words(media))}</span>` : '');

  // One file a person is agreeing to: what it looks like and its real file name.
  // A video shows its first frame where the browser can read one, over a tile.
  function fileHTML(file) {
    const picture = file.kind === 'image' && file.src ? `<img src="${esc(file.src)}" alt="" loading="eager">` : '';
    const frame = file.kind === 'video' && file.play
      ? `<video src="${esc(file.play)}#t=0.1" preload="metadata" muted playsinline tabindex="-1"></video>` : '';
    const mark = file.kind === 'video' ? '▶' : picture ? '' : 'File';
    return `<li data-ap-file data-kind="${esc(file.kind)}">
      <span class="dc-ap-thumb" aria-hidden="true">${picture}${frame}<span>${mark}</span></span>
      <span class="dc-ap-file-name">${esc(file.name)}${file.readable === false
    ? '<small>Cannot be read, so it will not be sent.</small>' : ''}</span></li>`;
  }

  // The part of the Confirm sheet about files.
  function confirmHTML(preview, include) {
    const carried = Object.entries(include ? preview.waiting_media || {} : {});
    const rows = new Map(preview.versions.map((row) => [row.version_id, row]));
    const group = (test) => carried.filter(([id]) => test(rows.get(id)));
    const goes = group((row) => row?.status === 'will_send');
    const waits = group((row) => row && row.status !== 'will_send');
    const later = group((row) => !row);
    const files = (list) => names(list.flatMap(([, media]) => media));
    const agreed = include ? preview.files || [] : [];
    const count = (list) => `${list.length} waiting ${list.length === 1 ? 'post' : 'posts'} with pictures or video`;
    return `<p data-ap-confirm-files>A post’s pictures and video go out with it. New pictures or video wait for you once: only files you have approved go out by themselves. If an account cannot send them, the post waits for you.</p>
      ${agreed.length ? `<div data-ap-confirm-files-go><p>Confirming approves ${agreed.length === 1 ? 'this file' : `these ${agreed.length} files`} on the waiting posts:</p>
        <ul class="dc-ap-files" tabindex="0" aria-label="Files you are approving">${agreed.map(fileHTML).join('')}</ul></div>` : ''}
      ${waits.length ? `<p data-ap-confirm-files-wait>${count(waits)} still ${waits.length === 1 ? 'waits' : 'wait'} for you: ${esc(files(waits))}.</p>` : ''}
      ${later.length ? `<p data-ap-confirm-files-later>${count(later)} ${later.length === 1 ? 'is' : 'are'} dated after this preview, so not checked here: ${esc(files(later))}.</p>` : ''}`;
  }

  // Said while Autopilot is on under a switch-on that covered text only.
  const textOnlyHTML = (state) => (state.media === false
    ? '<p class="dc-ap-note" data-ap-text-only role="status">This was switched on when Autopilot sent text only, so posts with pictures or video wait for you. Turn it off and on again to include them.</p>' : '');

  window.DeskV1AutopilotFiles = { words, rowHTML, confirmHTML, textOnlyHTML };
})();
