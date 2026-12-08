// A video post's media in the composer: the film, to watch. Nothing here adds,
// removes or renders media. The film is made and changed in the Studio.
export function mountFilm(el, draft) {
  const root = el.querySelector('[data-composer]');
  const host = document.createElement('div');
  host.className = 'desk-v1-composer-media desk-v1-composer-film';
  host.innerHTML = `<div class="desk-v1-cm-heading"><h2>3. Film</h2>
      <button type="button" class="btn-secondary" data-composer-storyboard>Open storyboard</button></div>
    <p class="desk-v1-composer-hint">The film is edited in the Studio.</p>
    <div class="desk-v1-cm-assets" data-composer-media-assets></div>`;
  root.querySelector('[data-composer-media-section]').appendChild(host);
  // Reusing a post brings its media along, which would change the film.
  root.querySelector('[data-composer-reuse]').hidden = true;
  host.querySelector('[data-composer-storyboard]').onclick = () => {
    if (!draft.busy) window.DeskV1VideoOpen.open(draft.fam, null);
  };
  const strip = host.querySelector('[data-composer-media-assets]');
  let previous;
  const paint = () => {
    const assets = draft.fam?.assets || [];
    const key = JSON.stringify(assets);
    if (key === previous) return;
    previous = key;
    if (!assets.length) { strip.textContent = 'No film yet. Make it in the storyboard.'; return; }
    strip.innerHTML = window.DeskV1PieceMedia.thumbsHTML(draft.fam);
    strip.querySelectorAll('[data-pmed-remove]').forEach((button) => button.remove());
    window.DeskV1PieceMedia.wire(strip, draft.fam, paint);
  };
  paint();
  return { paint, copy: () => {} };
}
