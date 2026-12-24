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

  // The part of the Confirm sheet about files.
  function confirmHTML(preview, include) {
    const carried = Object.entries(include ? preview.waiting_media || {} : {});
    const rows = new Map(preview.versions.map((row) => [row.version_id, row]));
    const group = (test) => carried.filter(([id]) => test(rows.get(id)));
    const goes = group((row) => row?.status === 'will_send');
    const waits = group((row) => row && row.status !== 'will_send');
    const later = group((row) => !row);
    const files = (list) => names(list.flatMap(([, media]) => media));
    const count = (list) => `${list.length} waiting ${list.length === 1 ? 'post' : 'posts'} with pictures or video`;
    return `<p data-ap-confirm-files>A post’s pictures and video go out with it, including posts drafted from now on. If an account cannot send them, the post waits for you.</p>
      ${goes.length ? `<p data-ap-confirm-files-go>Files going out with waiting posts: ${esc(files(goes))}.</p>` : ''}
      ${waits.length ? `<p data-ap-confirm-files-wait>${count(waits)} still ${waits.length === 1 ? 'waits' : 'wait'} for you: ${esc(files(waits))}.</p>` : ''}
      ${later.length ? `<p data-ap-confirm-files-later>${count(later)} ${later.length === 1 ? 'is' : 'are'} dated after this preview, so not checked here: ${esc(files(later))}.</p>` : ''}`;
  }

  // Said while Autopilot is on under a switch-on that covered text only.
  const textOnlyHTML = (state) => (state.media === false
    ? '<p class="dc-ap-note" data-ap-text-only role="status">This was switched on when Autopilot sent text only, so posts with pictures or video wait for you. Turn it off and on again to include them.</p>' : '');

  window.DeskV1AutopilotFiles = { words, rowHTML, confirmHTML, textOnlyHTML };
})();
