// What an Unscheduled post looks like while a person drags it to a day: a small
// block (type, title, thumbnail, campaign colour) that follows the pointer and
// says where it would land, instead of a line of tilted text. Look only. What a
// drop does stays in desk-v1-calendar-placement.js; the drag mechanics stay in
// pointer-drag.js. wrap() takes the options placement.js hands to
// PointerDrag.begin and returns them with the ghost and its hooks swapped in.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const kinds = { post: 'Post', article: 'Article', image: 'Image', video: 'Video' };
  const DRAGGING = 'desk-v1-tray-dragging';

  function dayName(key) {
    const day = new Date(String(key) + 'T12:00:00');
    return isNaN(day) ? key : day.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  }

  // The caption under the block: where the pointer is, and what dropping does.
  function caption(cell) {
    if (!cell) return 'Drop on a day to schedule';
    if (cell.classList.contains('desk-v1-cal-target-refused')) return cell.title || 'Cannot go here';
    return 'Schedule for ' + dayName(cell.dataset.dayKey);
  }

  function ghostHTML(fam, colour) {
    const image = (fam.assets || []).find((asset) => asset.kind === 'image' && asset.src);
    return `<div class="dtd-line"><span class="dtd-type" data-tray-drag-type>${esc(kinds[fam.kind] || 'Post')}</span></div>
      <div class="dtd-title" data-tray-drag-title>${esc(fam.title)}</div>
      ${image ? `<img class="dtd-thumb" src="${esc(image.src)}" alt="" draggable="false">` : ''}
      <div class="dtd-where" data-tray-drag-where>${esc(caption(null))}</div>`;
  }

  function wrap(source, fam, opts) {
    const card = source.closest('.dc-tray-card') || source;
    const style = getComputedStyle(card);
    const colour = style.getPropertyValue('--dc-campaign').trim();
    const { onActivate, onMove, onTeardown } = opts;
    return {
      ...opts,
      ghostClass: 'pd-ghost desk-v1-tray-drag-ghost',
      ghostHTML: () => ghostHTML(fam, colour),
      ghostRotationDeg: -2, ghostOffsetX: 0, ghostOffsetY: 0,
      onActivate: (st, x, y) => {
        document.body.classList.add(DRAGGING);
        getSelection()?.removeAllRanges();
        const ghost = st.ghost;
        // The ghost lives on <body>, outside the Desk's zoomed text size.
        ghost.style.fontSize = style.fontSize;
        if (colour) ghost.style.setProperty('--dtd-campaign', colour);
        ghost.dataset.trayDragBlock = fam.id;
        onActivate?.(st, x, y);
      },
      onMove: (st, x, y) => {
        onMove?.(st, x, y);
        const where = st.ghost?.querySelector('[data-tray-drag-where]');
        if (!where) return;
        const cell = document.elementFromPoint(x, y)?.closest('.pd-drop-hover');
        where.textContent = caption(cell);
        st.ghost.dataset.target = !cell ? 'none' : cell.classList.contains('desk-v1-cal-target-refused') ? 'refused' : 'ok';
      },
      onTeardown: (st, wasDrag) => {
        document.body.classList.remove(DRAGGING);
        onTeardown?.(st, wasDrag);
      },
    };
  }

  // After a long press the finger's next move would scroll the tray and cancel
  // the drag (only the Place button opted out with touch-action: none). Once a
  // tray drag is active, the move belongs to the drag. Scrolling before the
  // press fires is untouched.
  document.addEventListener('touchmove', (event) => {
    if (event.cancelable && document.body.classList.contains(DRAGGING)) event.preventDefault();
  }, { passive: false });

  window.DeskV1TrayDragLook = { wrap };
})();
