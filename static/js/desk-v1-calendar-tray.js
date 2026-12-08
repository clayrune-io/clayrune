// One unscheduled card per family. Destination creation is the composer's sync
// command, bounded by this family's campaign; timing is the calendar command.
(function () {
  const esc = (s) => window.esc(String(s == null ? '' : s));
  const state = () => window.DeskV1Store.state();
  const versions = (fam) => window.DeskV1ComposerChannels.versions(fam);
  const when = (v) => window.deskV1CalendarVersionWhen(v);
  function items(families) {
    return families.filter((f) => !f.archivedAt && (!versions(f).length || versions(f).some((v) => !when(v) && !window.DeskV1ComposerChannels.sent(v))));
  }
  function html(families) {
    return `<div class="desk-v1-cal-unscheduled pd-drop-target" data-cal-unschedule-tray>
      <div class="desk-v1-cal-unscheduled-label">Unscheduled · drag a scheduled chip here to remove its time</div>
      <div class="desk-v1-cal-unscheduled-tray">${items(families).map((fam) => {
        const first = versions(fam).find((v) => !when(v));
        return `<div class="desk-v1-cal-family-card" data-cal-preview-family="${esc(fam.id)}">
          <button type="button" class="desk-v1-cal-unscheduled-card" data-unsched-family="${esc(fam.id)}" ${first ? `data-unsched-version="${esc(first.id)}"` : ''} aria-label="Schedule ${esc(fam.title)}">
          <span>${esc(fam.title)}</span><span class="desk-v1-cal-badges">${versions(fam).map((v) => {
            const ch = state().channels.find((c) => c.id === v.channelId);
            return ch ? window.DeskV1Kit.channelBadge(ch) : '';
          }).join('') || 'No destinations yet'}</span></button>${window.DeskV1CalendarPreview.button(fam.title)}</div>`;
      }).join('') || '<span class="desk-v1-composer-hint">All posts have a time.</span>'}</div></div>`;
  }
  function bind(el, repaint) {
    window.DeskV1CalendarPlacement.bind(el, repaint, {
      targetSelector: '.desk-v1-cal-cell[data-channel-id]',
      channelFor: (fam, cell) => cell.dataset.channelId,
    });
  }
  window.DeskV1CalendarTray = { html, bind, items, reason: window.DeskV1CalendarPlacement.reason };
})();
