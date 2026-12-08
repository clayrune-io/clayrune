// Drag a dated version to change its day or move it to Unscheduled. A published
// post is copied instead (desk-v1-calendar-resubmit.js).
(function () {
  const dates = window.DeskV1CalendarDates;
  let drag;

  function bind(root, repaint) {
    const targetAt = (x, y) => {
      const node = document.elementFromPoint(x, y)?.closest('[data-home-day], [data-home-day-pick], .dc-tray');
      return root.contains(node) ? node : null;
    };
    const clear = () => root.querySelectorAll('.pd-drop-hover').forEach((node) => node.classList.remove('pd-drop-hover'));
    root.querySelectorAll('.dc-days [data-chip-version]').forEach((chip) => chip.onpointerdown = (event) => {
      if (event.pointerType === 'touch') return;
      const id = chip.dataset.chipVersion;
      const found = window.DeskV1CalendarCard.findVersion(id);
      const when = found && dates.versionWhen(found.version);
      const published = !!found && window.DeskV1CalendarResubmit.published(found.family, found.version);
      if (!when || (!published && window.DeskV1ComposerChannels.sent(found.version))) return;
      window.PointerDrag.begin(chip, event, {
        isDragActive: () => !!drag,
        getDragState: () => drag,
        setDragState: (value) => { drag = value; },
        data: { id },
        draggingClass: 'desk-v1-cal-chip-dragging',
        ghostClass: 'pd-ghost desk-v1-cal-chip-ghost',
        ghostHTML: () => chip.innerHTML,
        onActivate: () => chip.classList.add('desk-v1-cal-drag-suppress-click'),
        onMove: (_state, x, y) => { clear(); targetAt(x, y)?.classList.add('pd-drop-hover'); },
        onDrop: (_state, x, y) => targetAt(x, y),
        onTeardown: clear,
        afterDrop: (_state, target) => {
          if (!target) return;
          if (target.matches('.dc-tray')) {
            if (!published) window.DeskV1CalendarUnschedule.clear(id, repaint);
            return;
          }
          const day = target.dataset.dayKey;
          if (day === dates.dayKey(when)) return;
          const hour = window.DeskV1Slots.hour({ at: when });
          const at = dates.timeOn(day, hour);
          if (!window.DeskV1CalendarResubmit.drop(found, chip, at, repaint)) window.deskV1CalendarRescheduleVersion(id, at, repaint);
        },
      });
    });
  }

  window.DeskV1CalendarHomeDrag = { bind };
})();
