// One ordered line of limit edits per campaign. The Limits editor (desk-v1-how.js)
// and the Autopilot block (desk-v1-autopilot.js) both write a campaign's limits by
// sending its whole plan, so two writes that overlap can land in either order and
// the older one wins. Both go through `edit` here instead: an edit says what it
// changes, and is applied to whatever the campaign holds when its turn comes,
// after every earlier edit has settled.
//
// A write whose reply was lost is settled by reading the campaign again
// (desk-v1-limit-save.js) before the next edit is accepted; when even that read
// fails, the next edit is dropped rather than built on a guess.
(function () {
  const saves = () => window.DeskV1LimitSave;
  const marks = () => window.DeskV1AutopilotMarks;
  const toast = (message) => window.DeskV1Kit.toast(message);
  const SKIPPED = 'skipped';
  const NOT_READ = 'Not saved: the campaign could not be read from the server first. Reload.';

  // Runs `job` after every earlier edit of this campaign has settled. Resolves
  // what the job returns, or SKIPPED when the campaign's saved state is unknown.
  function edit(camp, job) {
    return saves().queue(camp.id, async () => {
      if (marks().unconfirmed(camp.id) && !(await saves().reread(camp))) return SKIPPED;
      return job();
    });
  }

  // The campaign as it would be if `apply` ran, without touching the real one.
  function preview(camp, apply) {
    const copy = { ...camp, plan: saves().copy(camp.plan) || {}, how: saves().copy(camp.how) };
    if (copy.how) copy.plan.how = copy.how;
    apply(copy);
    return copy;
  }

  // The limits the person is asking for, written when their turn comes. `apply(c)`
  // changes the campaign it is given. Raising a limit while Autopilot is on asks
  // first, against the limits saved at this moment, not as they were when the
  // field was typed in. Nothing on screen changes until the server has answered:
  // `repaint` then draws what the campaign holds.
  function limit(camp, { label, apply, repaint }) {
    return edit(camp, async () => {
      const saved = saves().copy(window.deskV1CampaignBounds(camp));
      const next = preview(camp, apply);
      const rows = camp.autopilot?.enabled
        ? window.DeskV1LimitsDiff.diff(saved, window.deskV1CampaignBounds(next)) : [];
      if (!rows.length) { await write(camp, { label, apply, repaint }); return undefined; }
      window.DeskV1LimitsDiff.guard(camp, next, () => {
        edit(camp, () => write(camp, { label, apply, repaint }));
      }, repaint, saved);
      return undefined;
    }).then((result) => {
      if (result === SKIPPED) { toast(NOT_READ); repaint(); }
    });
  }

  async function write(camp, { label, apply, repaint }) {
    const snap = saves().snapshot(camp);
    apply(camp);
    if (camp.how && camp.plan) camp.plan.how = camp.how;
    // The demo store has no server: the edit stays on the client, as it always did.
    if (!window.DeskV1Store.live()) { repaint(); return; }
    try {
      await window.deskV1PatchCampaign(camp, ['plan', 'how']);
      marks().wrote(camp.id);
    } catch (e) {
      const outcome = await saves().settle(camp, snap, e);
      if (outcome === 'refused') toast(`${label} was not saved: ${e && e.message ? e.message : e}`);
      else if (outcome === 'read') toast(`${label}: the reply was lost. This is what the server has saved.`);
      else toast(`${label}: could not confirm what the server saved. Reload.`);
    }
    repaint();
  }

  window.DeskV1LimitEdits = { edit, limit, SKIPPED, NOT_READ };
})();
