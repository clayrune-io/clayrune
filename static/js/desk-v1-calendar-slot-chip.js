// Calendar Home placeholders use the same day, account and colour as posts.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const dates = window.DeskV1CalendarDates;
  const slots = window.DeskV1Slots;

  function byDay(workspace, state) {
    const result = new Map();
    for (const campaign of workspace.campaigns) {
      if (state.excludedCampaigns.has(campaign.id)) continue;
      for (const slot of slots.list(campaign)) {
        if (state.excludedAccounts.has(slots.accountId(slot))) continue;
        const when = slots.date(slot);
        if (isNaN(when)) continue;
        const day = dates.dayKey(when);
        const account = workspace.channels.find((channel) => channel.id === slots.accountId(slot));
        if (!result.has(day)) result.set(day, []);
        result.get(day).push({ slot, campaign, when, account });
      }
    }
    return result;
  }

  function html({ slot, campaign, when, account }, colors) {
    const name = campaign.plan?.title || 'Untitled campaign';
    const label = account?.label || account?.identity || slots.accountId(slot) || 'Any account';
    const time = dates.fmtTime(when);
    const proposed = slots.proposed(slot);
    const description = `${time} · ${label}`;
    return `<article class="dc-slot" data-home-slot="${esc(slot.id)}" data-slot-campaign="${esc(campaign.id)}"
      style="--dc-campaign:${colors.get(campaign.id)}">
      ${slot.filled ? `<strong>Filled slot</strong><span>${esc(description)}</span>`
        : proposed ? `<div class="dc-slot-title">Proposed slot</div><div>${esc(description)}</div>`
        : `<button type="button" data-slot-open aria-label="${esc(`Fill slot for ${name}, ${description}`)}">
            <strong>Open slot</strong><span>${esc(description)}</span></button>`}
      <small>${esc(name)}</small>
      ${window.DeskV1Kit.becauseChipsHTML(slot.because, campaign.projectId)}
      <div class="dc-slot-actions">${proposed ? '<button type="button" data-slot-accept>Accept</button>' : ''}
        <button type="button" data-slot-dismiss>${proposed ? 'Dismiss' : slot.filled ? 'Remove hold' : 'Remove'}</button></div>
    </article>`;
  }

  function bind(el, workspace, state, repaint) {
    el.querySelectorAll('[data-home-slot]').forEach((card) => {
      const campaign = workspace.campaigns.find((item) => item.id === card.dataset.slotCampaign);
      const id = card.dataset.homeSlot;
      window.DeskV1Kit.bindBecauseChips(card, campaign.projectId);
      const open = card.querySelector('[data-slot-open]');
      if (open) open.onclick = () => {
        const slot = slots.list(campaign).find((item) => item.id === id);
        if (!slot || slot.filled) return;
        window.DeskV1Composer.open(campaign, null, {
          calendarHome: state, day: dates.dayKey(slots.date(slot)), hour: slots.hour(slot),
          slotId: id, slotAt: slot.at, slotAccount: slots.accountId(slot),
        });
      };
      const accept = card.querySelector('[data-slot-accept]');
      if (accept) accept.onclick = () => slots.accept(campaign, id, repaint);
      const dismiss = card.querySelector('[data-slot-dismiss]');
      if (dismiss) dismiss.onclick = () => slots.remove(campaign, id, repaint);
    });
  }

  window.DeskV1CalendarSlotChip = { byDay, html, bind };
})();
