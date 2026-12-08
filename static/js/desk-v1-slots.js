// Saved reservations share the same campaign.when PATCH from both surfaces.
(function () {
  const dates = window.DeskV1CalendarDates;
  const queues = new Map();
  const list = (campaign) => campaign.when?.slots || [];
  const proposed = (slot) => slot.origin === 'agent' && slot.state === 'suggested';
  const accountId = (slot) => slot.channelId || slot.filled?.channelId;
  const date = (slot) => new Date(slot.at);
  const hour = (slot) => new Intl.DateTimeFormat('en-GB', {
    timeZone: dates.userTz(), hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(date(slot));

  function weekKey(instant) {
    const day = new Date(dates.dayKey(instant) + 'T12:00:00Z');
    day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
    return day.toISOString().slice(0, 10);
  }

  function refusal(at, campaign) {
    const project = window.DeskV1Store.state().projects.find((item) => item.id === campaign.projectId);
    const limits = window.DeskV1Kit.validatePlan(campaign.plan, project).effective || {};
    const slots = list(campaign).filter((slot) => slot.origin === 'user');
    const cap = limits.cadence_per_week;
    if (cap != null && slots.filter((slot) => weekKey(date(slot)) === weekKey(at)).length >= cap) {
      return `This week already has ${cap} reserved slots.`;
    }
    const gap = Number(campaign.plan?.cadence?.min_gap_h) || 0;
    if (gap > 0 && slots.some((slot) => Math.abs(date(slot) - at) < gap * 3600000)) {
      return `Choose a time at least ${gap} hours from another slot.`;
    }
    return '';
  }

  function change(campaign, label, edit, repaint = () => {}) {
    const id = campaign.id;
    const previous = queues.get(id) || Promise.resolve();
    const next = previous.then(async () => {
      const old = campaign.when;
      const updated = edit(list(campaign));
      if (typeof updated === 'string') {
        window.DeskV1Kit.toast(updated);
        return { ok: false, error: updated };
      }
      const request = async () => {
        await window.deskV1AfterCampaignSaved(id);
        return window.DeskV1Store.api('PATCH', '/api/desk/campaigns/' + encodeURIComponent(id) + '?shape=v1',
          { when: campaign.when || { slots: [] } });
      };
      return window.DeskV1Store.write({
        label, apply: () => { campaign.when = { slots: updated }; repaint(); },
        unapply: () => { campaign.when = old; }, repaint, request, undoRequest: request,
      });
    });
    const settled = next.catch(() => {});
    queues.set(id, settled);
    settled.then(() => { if (queues.get(id) === settled) queues.delete(id); });
    return next;
  }

  function create(campaign, at, channelId, repaint) {
    const slot = { id: 'slot-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2),
      at: at.toISOString(), origin: 'user' };
    if (channelId) slot.channelId = channelId;
    return change(campaign, 'Added a slot', (slots) => refusal(at, campaign) || [...slots, slot], repaint);
  }

  function editSlot(campaign, id, label, edit, repaint) {
    return change(campaign, label, (slots) => {
      const slot = slots.find((item) => item.id === id);
      if (!slot) return 'This slot is no longer available.';
      const updated = edit(slot);
      if (typeof updated === 'string') return updated;
      return slots.flatMap((item) => item !== slot ? [item] : updated ? [updated] : []);
    }, repaint);
  }

  function accept(campaign, id, repaint) {
    return editSlot(campaign, id, 'Accepted the suggested slot', (slot) => {
      if (!proposed(slot)) return 'This slot is already open.';
      return refusal(date(slot), campaign) || { ...slot, state: 'accepted' };
    }, repaint);
  }

  function remove(campaign, id, repaint) {
    return editSlot(campaign, id, 'Removed the slot', () => null, repaint);
  }

  function fill(campaign, id, family, version) {
    return editSlot(campaign, id, 'Filled the slot', (slot) => {
      if (slot.filled?.versionId === version.id) return slot;
      if (slot.filled || proposed(slot)) return 'This slot is no longer open.';
      const channel = window.DeskV1Store.state().channels.find((item) => item.id === version.channelId);
      return { ...slot, channelId: slot.channelId || version.channelId, filled: { title: family.title, platform: channel?.platform || '',
        channelId: version.channelId, versionId: version.id } };
    });
  }

  window.DeskV1Slots = { list, proposed, accountId, date, hour, create, accept, remove, fill };
})();
