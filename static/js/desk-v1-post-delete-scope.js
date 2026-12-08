// Delete from a calendar card, when the post has more than one entry there: ask
// whether to remove this entry or all of them (Ron, 2026-12-08). An entry is the
// post on one day, or its undated part. A version that was sent stays as history.
//
// Removing some versions archives them, as taking an account off a post does.
// Removing every entry of a post nothing was sent from is the post's own Delete.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const dates = () => window.DeskV1CalendarDates;
  const sent = (version) => window.DeskV1ComposerChannels.sent(version);
  const day = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
  // Approval is never restored by Undo; every other earlier state is.
  const undone = (state) => (['drafting', 'needs_review', 'planned'].includes(state) ? state : 'needs_review');

  // The days the calendar shows, including a campaign slot that carries a version's date.
  function whenOf(family, version) {
    const own = dates().versionWhen(version);
    if (own) return own;
    const campaign = store().state().campaigns.find((item) => item.id === family.campaignId);
    const slot = campaign && window.DeskV1Slots.list(campaign)
      .find((item) => !item.channelId && item.filled?.versionId === version.id);
    return slot ? window.DeskV1Slots.date(slot) : null;
  }

  function entries(family) {
    const out = new Map();
    for (const version of window.DeskV1ComposerChannels.versions(family)) {
      let at = whenOf(family, version);
      if (!at && !family.versions.some((item) => whenOf(family, item))) {
        at = window.DeskV1CalendarPlannedDraft.when(family);
      }
      const key = at ? dates().dayKey(at) : '';
      if (!out.has(key)) out.set(key, []);
      out.get(key).push(version);
    }
    return out;
  }

  // The versions on the card the menu was opened from.
  function onCard(trigger, all) {
    const versions = [...all.values()].flat();
    // A To review card is one account; an Unscheduled card is the undated ones.
    const queued = trigger.closest('[data-rq-card]');
    if (queued) return versions.filter((version) => version.id === queued.dataset.rqCard);
    const card = trigger.closest('[data-cal-preview-version]');
    if (!card) return all.get('') || [];
    const listed = (card.dataset.entryVersions || '').split(' ').filter(Boolean);
    if (listed.length) return versions.filter((version) => listed.includes(version.id));
    const first = card.querySelector('[data-chip-version]')?.dataset.chipVersion;
    return [...all.values()].find((group) => group.some((version) => version.id === first)) || [];
  }

  function account(version) {
    const channel = store().state().channels.find((item) => item.id === version.channelId);
    return channel?.label || channel?.identity || channel?.platform || 'Account';
  }
  const names = (versions) => versions.map(account).join(', ');
  const dayWord = (key) => (key ? day.format(new Date(key + 'T12:00:00')) : 'Unscheduled');

  function remove(family, versions, repaint) {
    const ids = versions.map((version) => version.id);
    const before = new Map(versions.map((version) => [version.id, { state: version.state, approved: version.approved }]));
    const row = (id) => family.versions.find((version) => version.id === id);
    const url = (id) => `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(id)}`;
    const write = async (id, state) => {
      const saved = await store().api('PATCH', url(id), { state });
      Object.assign(row(id), saved.versions.find((version) => version.id === id));
      repaint();
    };
    const back = async (list) => {
      for (const id of list) await write(id, undone(before.get(id).state));
    };
    return window.deskV1QueuePiece(family.id, () => store().write({
      label: `Deleted ${versions.length === 1 ? 'one account' : `${versions.length} accounts`} of “${family.title}”`,
      destructive: true, repaint,
      apply: () => { ids.forEach((id) => Object.assign(row(id), { state: 'archived', approved: null })); repaint(); },
      unapply: () => { ids.forEach((id) => Object.assign(row(id), before.get(id))); },
      request: async () => {
        const done = [];
        try {
          for (const id of ids) { await write(id, 'archived'); done.push(id); }
        } catch (error) {
          await back(done); // All or none: what was already removed goes back.
          // The rollback that follows must not redraw an approval the server dropped.
          done.forEach((id) => before.set(id, { state: row(id).state, approved: row(id).approved }));
          throw error;
        }
      },
      undoRequest: () => window.deskV1QueuePiece(family.id, () => back(ids)),
    }));
  }

  function option(key, label, detail, disabled) {
    return `<button type="button" data-delete-scope="${key}" ${disabled ? 'disabled' : ''}>
      <strong>${esc(label)}</strong>${detail}</button>`;
  }

  // False when there is nothing to choose, so the caller deletes as it always has.
  function ask(trigger, family, repaint) {
    const all = entries(family);
    if (all.size < 2) return false;
    const card = onCard(trigger, all);
    const cardKey = [...all].find(([, group]) => group.some((version) => card.includes(version)))?.[0] || '';
    const mine = card.filter((version) => !sent(version));
    const unsent = [...all].map(([key, group]) => [key, group.filter((version) => !sent(version))])
      .filter(([, group]) => group.length).sort(([a], [b]) => !a - !b || a.localeCompare(b)); // Unscheduled last.
    const anySent = (family.versions || []).some(sent);
    const stays = anySent ? '<p>Published entries stay on the calendar as history.</p>' : '';
    const count = unsent.length;
    const dialog = window.DeskV1CalendarSheet.open(trigger, 'delete-scope', esc(`Delete “${family.title}”?`), `
      <p>This post has ${all.size} entries on the calendar.</p>
      <div class="dc-delete-scope">
        ${option('one', 'Only this one', mine.length
          ? `<span>${esc(dayWord(cardKey))}: ${esc(names(mine))}</span><span>The other entries stay as they are.</span>`
          : '<span>This entry was already sent, so it stays.</span>', !mine.length)}
        ${option('all', anySent ? `All ${count} unsent ${count === 1 ? 'entry' : 'entries'} of this post` : `All ${count} entries of this post`,
          unsent.map(([key, group]) => `<span>${esc(dayWord(key))}: ${esc(names(group))}</span>`).join('')
            || '<span>Every entry was already sent.</span>', !count)}
      </div>${stays}
      <button type="button" data-delete-cancel>Cancel</button>`);
    dialog.querySelector('[data-delete-cancel]').onclick = () => dialog.close();
    dialog.querySelectorAll('[data-delete-scope]').forEach((button) => {
      button.onclick = () => {
        const whole = button.dataset.deleteScope === 'all';
        dialog.close();
        if (whole && !anySent) window.DeskV1PieceLifecycle.remove(family, repaint);
        else remove(family, whole ? unsent.flatMap(([, group]) => group) : mine, repaint);
      };
    });
    dialog.querySelector('[data-delete-cancel]').focus();
    return true;
  }

  window.DeskV1PostDeleteScope = { ask };
})();
