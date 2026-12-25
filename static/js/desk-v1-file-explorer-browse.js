// The "Add from your computer" half of an open library folder. It folds away so
// the folder's own files get the whole window (Ron 2026-12-24: the computer's
// folders took over and could not be reduced). A folder that already holds files
// opens with it folded; an empty one opens with it out. The computer is first
// read when the half is first shown.
(function () {
  function barHTML() {
    return `<button type="button" class="desk-fe-browse-bar" data-fe-browse aria-expanded="true" aria-controls="desk-fe-workspace">
      <span class="desk-fe-browse-mark" aria-hidden="true"></span><span>Add from your computer</span><span class="desk-fe-browse-hint" data-fe-browse-hint></span></button>`;
  }

  function attach({ el, open, load }) {
    const box = el.querySelector('.desk-fe');
    const bar = el.querySelector('[data-fe-browse]');
    let read = false;
    const set = (on) => {
      box.classList.toggle('desk-fe-browse-off', !on);
      bar.setAttribute('aria-expanded', String(on));
      bar.querySelector('[data-fe-browse-hint]').textContent = on ? 'Hide' : 'Show';
      if (!on) el.querySelector('[data-fe-saved-box]').open = true;
      if (on && !read) { read = true; load(); }
    };
    bar.onclick = () => set(box.classList.contains('desk-fe-browse-off'));
    set(open);
  }

  window.DeskV1FileExplorerBrowse = { barHTML, attach };
})();
