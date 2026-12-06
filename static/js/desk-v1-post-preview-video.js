// Desk v1 — video behaviour for the shared post preview (desk-v1-post-preview.js).
// One unit, one file: the preview draws the <video>; everything a video DOES in a
// preview lives here, wired once on `document`, so the Posts list, composer, calendar
// and Where all get it with no per-consumer code.
//
//   * A frame worth looking at. The promo films open dark (frame 0 is luma ~30 of 255)
//     and stay dark for the first 60-75% of their length, then cut to a bright end card
//     that carries the message (measured 2026-12-06 on all 12 films in the library,
//     7 samples each: luma 25-42 until the cut, 228-234 after; every film is bright
//     at 85%). The preview box is black, so the opening frame reads as an empty box.
//     On loadedmetadata the video seeks to 85% of its length. A seek after metadata
//     paints a frame in Chrome, Android WebView and iOS Safari alike; a `#t=` fragment
//     is a fixed second that cannot follow a film's length, and a canvas poster costs
//     a second decode. A film with no end card just shows a late frame: still a frame.
//   * Play from the small card. A real <button data-pv-video-toggle> covers the video:
//     tap plays (sound on, it is a user gesture), tap again pauses. The large card
//     keeps the browser's own controls.
//   * Failure in words. A source that cannot be loaded says so inside the box.
//
// Any other <video data-pv-still> (the What card's lead, the piece-media thumbs) gets
// the same late frame and nothing else: no toggle, no failure box, no playback here.
// Those open the library viewer on click, exactly as before.
//
// Clicks on the toggle are stopped before they reach the popup, whose own click opens
// the larger view; tapping anywhere else on the popup still does that.
(function () {
  const MEDIA = '.desk-v1-pv-media';
  const FRAME_FRACTION = 0.85;
  const isPreviewVideo = (el) => el && el.tagName === 'VIDEO' && el.matches(MEDIA + ' video');
  const isStill = (el) => el && el.tagName === 'VIDEO' && el.hasAttribute('data-pv-still');
  const toggleFor = (v) => { const m = v.closest('.desk-v1-pv-m'); return m ? m.querySelector('[data-pv-video-toggle]') : null; };

  function sync(v) {
    const b = toggleFor(v);
    if (!b) return;
    const on = !v.paused && !v.ended;
    b.classList.toggle('is-playing', on);
    b.setAttribute('aria-label', on ? 'Pause video' : 'Play video');
  }

  function fail(v) {
    const m = v.closest('.desk-v1-pv-m');
    if (!m || m.querySelector('.desk-v1-pv-vfail')) return;
    const note = document.createElement('div');
    note.className = 'desk-v1-pv-vfail';
    note.setAttribute('role', 'status');
    note.textContent = 'This video could not be loaded';
    m.appendChild(note);
    m.classList.add('is-failed');
    const b = toggleFor(v);
    if (b) b.hidden = true;
  }

  // Media events do not bubble, so listen in the capture phase on document.
  document.addEventListener('loadedmetadata', (e) => {
    const v = e.target;
    if (!(isPreviewVideo(v) || isStill(v)) || !v.paused || v.currentTime > 0.01 || !isFinite(v.duration) || v.duration < 1) return;
    v.dataset.pvFrame = '1';
    try { v.currentTime = v.duration * FRAME_FRACTION; } catch (_) { delete v.dataset.pvFrame; }
  }, true);

  document.addEventListener('error', (e) => { if (isPreviewVideo(e.target)) fail(e.target); }, true);

  document.addEventListener('play', (e) => {
    const v = e.target;
    if (!isPreviewVideo(v)) return;
    // The chosen frame was only a still: playing starts from the beginning.
    if (v.dataset.pvFrame) { delete v.dataset.pvFrame; v.currentTime = 0; }
    // One film at a time across every preview on the page.
    document.querySelectorAll(MEDIA + ' video').forEach((o) => { if (o !== v && !o.paused) o.pause(); });
    sync(v);
  }, true);
  ['pause', 'ended'].forEach((n) => document.addEventListener(n, (e) => { if (isPreviewVideo(e.target)) sync(e.target); }, true));

  function toggle(btn) {
    const v = btn.closest('.desk-v1-pv-m').querySelector('video');
    if (!v) return;
    if (!v.paused && !v.ended) { v.pause(); return; }
    v.muted = false; // a tap is the user gesture that lets a film have sound
    const p = v.play();
    if (p && p.catch) p.catch(() => { v.muted = true; v.play().catch(() => fail(v)); });
  }

  document.addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('[data-pv-video-toggle]') : null;
    if (!btn) return;
    e.stopPropagation(); // not "open the larger view"
    toggle(btn);
  }, true);
  // The popup opens its larger view on Enter/Space: a focused toggle must keep those keys.
  document.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.closest && e.target.closest('[data-pv-video-toggle]')) e.stopPropagation();
  }, true);

  window.DeskV1PostPreviewVideo = { toggle };
})();
