// Campaign planning creates reservations. Calendar Home renders and fills them.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const dates = window.DeskV1CalendarDates;
  const slots = window.DeskV1Slots;
  const accountName = (account) => account.label || account.identity || account.id;

  function render(el, campaign) {
    if (!el.isConnected) return;
    const workspace = window.DeskV1Store.state();
    const accounts = window.DeskV1ComposerChannels.accounts(campaign);
    const at = (slot) => `${dates.dayKey(slots.date(slot))} · ${dates.fmtTime(slots.date(slot))}`;
    const rows = [...slots.list(campaign)].sort((a, b) => slots.date(a) - slots.date(b)).map((slot) => {
      const id = slots.accountId(slot);
      const account = workspace.channels.find((channel) => channel.id === id);
      const label = account ? accountName(account) : id || 'Any account';
      const status = slot.filled ? 'Filled' : slots.proposed(slot) ? 'Proposed' : 'Open';
      return `<li data-campaign-slot="${esc(slot.id)}">
        <span><strong>${esc(at(slot))}</strong> · ${esc(label)} · ${status}
          ${window.DeskV1Kit.becauseChipsHTML(slot.because, campaign.projectId)}</span>
        <span class="dc-slot-actions">${status === 'Proposed' ? '<button type="button" data-campaign-slot-accept>Accept</button>' : ''}
          <button type="button" data-campaign-slot-remove aria-label="${esc(`Remove slot ${at(slot)}`)}">Remove</button></span>
      </li>`;
    });
    el.innerHTML = `<div class="dc-campaign-section-head"><h4>Slots</h4>
      <button type="button" data-campaign-slot-new aria-expanded="false">+ New slot</button></div>
      <form data-campaign-slot-form hidden>
        <label>Date <input type="date" name="day" required value="${dates.dayKey(new Date())}"></label>
        <label>Time <input type="time" name="hour" required value="14:00"></label>
        <label>Account <select name="account"><option value="">Any account</option>
          ${accounts.map((account) => `<option value="${esc(account.id)}">${esc(accountName(account))}</option>`).join('')}
        </select></label>
        <button type="submit">Save slot</button>
      </form>
      ${rows.length ? `<ul class="dc-campaign-slots">${rows.join('')}</ul>` : ''}`;
    const repaint = () => render(el, campaign);
    const form = el.querySelector('form');
    const add = el.querySelector('[data-campaign-slot-new]');
    add.onclick = () => {
      form.hidden = !form.hidden;
      add.setAttribute('aria-expanded', String(!form.hidden));
      if (!form.hidden) form.elements.day.focus();
    };
    form.onsubmit = async (event) => {
      event.preventDefault();
      const submit = form.querySelector('button');
      submit.disabled = true;
      try {
        await slots.create(campaign, dates.timeOn(form.elements.day.value, form.elements.hour.value),
          form.elements.account.value, repaint);
        el.querySelector('[data-campaign-slot-new]')?.focus({ preventScroll: true });
      } finally {
        submit.disabled = false;
      }
    };
    el.querySelectorAll('[data-campaign-slot]').forEach((row) => {
      const id = row.dataset.campaignSlot;
      const accept = row.querySelector('[data-campaign-slot-accept]');
      if (accept) accept.onclick = () => slots.accept(campaign, id, repaint);
      row.querySelector('[data-campaign-slot-remove]').onclick = () => slots.remove(campaign, id, repaint);
    });
    window.DeskV1Kit.bindBecauseChips(el, campaign.projectId);
  }

  window.DeskV1CampaignSlotList = { render };
})();
