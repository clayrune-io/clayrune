// Desk v1 Review — when a video piece can be reviewed, and what its review body shows.
// One rule, one file (desk-v1-review.js calls it at its three render-gate sites).
// Window-bridged module, no `import` (ground rule 1).
//
//   window.DeskV1ReviewVideo.film(family)            the attached film to show, or null:
//                                                    the first asset of kind 'video' that has a `play` URL
//   window.DeskV1ReviewVideo.ready(family, version)  true when the piece can be approved on the video side:
//                                                    a Studio render that is ready AT THIS REVISION, or an
//                                                    attached film that can play
//   window.DeskV1ReviewVideo.bodyHTML(family, version, channel)
//                                                    the post as it will be published (the shared post
//                                                    preview, large: real player with controls + the
//                                                    version's text for that account), or '' when the
//                                                    piece has no playable film
//
// A Studio render (`family.render`) carries {jobId, status, revision} and no file URL, so a
// piece that has only a render keeps the placeholder box in desk-v1-review.js. A video piece
// with neither a render at this revision nor a playable film stays blocked there, unchanged.
// This module decides nothing about WHO may approve: the passcode route is untouched.
(function () {
  function film(family) {
    const a = ((family && family.assets) || []).find((x) => x && x.kind === 'video' && x.play);
    return a || null;
  }

  function ready(family, version) {
    const r = family && family.render;
    if (r && r.status === 'ready' && version && r.revision === version.revision) return true;
    return !!film(family);
  }

  function bodyHTML(family, version, channel) {
    if (!film(family) || !window.DeskV1PostPreview) return '';
    return `<div class="desk-v1-review-film" data-review-film>${window.DeskV1PostPreview.render(family, version, channel, { large: true, literal: true })}</div>`;
  }

  window.DeskV1ReviewVideo = { film, ready, bodyHTML };
})();
