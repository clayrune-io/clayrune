// A draft with a time will not post by itself: the publisher only sends what a person
// approved. Said where the time is set (the reschedule sheet and the piece page), with
// the missing step: send it to review. An article has no composer, so this is also its
// only way into review.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const DRAFT = ['drafting', 'planned'];
  const SEND = 'Send to review';
  const pending = new Set();

  const draft = (version) => DRAFT.includes(version.state);

  // An Autopilot campaign sends its drafts without a click, so the warning would be wrong
  // there.
  function waits(family, version) {
    if (!store().live() || family.archivedAt) return false;
    const campaign = store().state().campaigns.find((row) => row.id === family.campaignId);
    return draft(version) && !(version.state === 'drafting' && window.DeskV1AutopilotMarks?.on(campaign));
  }

  function reason(version) {
    const when = window.deskV1CalendarVersionWhen(version);
    const late = when && window.DeskV1CalendarAttention.passed(version, when);
    return late ? 'Nothing was posted at this time: this is still a draft, and you have not approved it.'
      : 'This is still a draft. It will not post until you approve it, even with a time set.';
  }

  // The sheet and the piece page have their own way into a review that is already open.
  const html = (family, version) => (waits(family, version)
    ? `<div class="desk-v1-draft-review" data-draft-review><p>${esc(reason(version))}</p>
      <button type="button" class="btn-secondary" data-draft-to-review="${esc(version.id)}">${SEND}</button></div>` : '');

  async function send(familyId, versionId) {
    // Looked up at the click: a workspace reload replaces both objects.
    const family = store().state().families.find((row) => row.id === familyId);
    const version = family?.versions.find((row) => row.id === versionId);
    if (!version || pending.has(version.id)) return;
    if (!draft(version)) { window.deskV1Nav('review', { campaignId: family.campaignId, versionId }); return; }
    pending.add(version.id);
    try {
      await window.deskV1QueuePiece(family.id, async () => {
        const saved = await store().api('PATCH', '/api/desk/pieces/' + encodeURIComponent(family.id)
          + '/versions/' + encodeURIComponent(version.id), { state: 'needs_review' });
        const mine = saved?.versions?.find((row) => row.id === version.id);
        Object.assign(version, mine || { state: 'needs_review' });
      });
      window.DeskV1CalendarDetail?.close();
      window.deskV1Nav('review', { campaignId: family.campaignId, versionId: version.id });
    } catch (e) {
      window.DeskV1Kit.toast(`Not sent to review: ${e.message || e}`);
    } finally { pending.delete(version.id); }
  }

  function bind(root, family) {
    root.querySelectorAll('[data-draft-to-review]').forEach((button) => {
      const version = family.versions.find((row) => row.id === button.dataset.draftToReview);
      if (version) button.onclick = () => send(family.id, version.id);
    });
  }

  // After a person set a time by hand. A drag on the calendar stays quiet: that is planning.
  function timeSet(family, version) {
    if (!waits(family, version)) return;
    // The phone shows one short line of this: the point goes first.
    const text = 'Still a draft: it will not post yet. The time is saved, but you have to approve it first.';
    window.DeskV1Kit.announce(text);
    window.showActionToast?.(esc(text), [{ label: SEND, primary: true, onclick: () => send(family.id, version.id) }],
      { dismissOnAction: true, key: 'desk-v1-draft-time', autoDismissMs: 15000 });
  }

  window.DeskV1DraftReview = { html, bind, timeSet };
})();
