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
//
// An edit is applied to the campaign the store holds when its turn comes, never to
// the object it was made from: closing and reopening the Desk replaces every
// campaign object, and an object that was loaded before an earlier write landed
// would send that write's old values back. A write that does not finish within the
// deadline has an unknown outcome: the campaign is read again, and the edits still
// waiting behind it are not sent.
(function () {
  const saves = () => window.DeskV1LimitSave;
  const marks = () => window.DeskV1AutopilotMarks;
  const toast = (message) => window.DeskV1Kit.toast(message);
  const SKIPPED = 'skipped';
  const NOT_READ = 'Not saved: the campaign could not be read from the server first. Reload.';
  const TOOK_TOO_LONG = 'The server did not confirm the save in time. The fields show what it has saved; enter the change again if it is missing.';
  const NOT_SENT = 'Not saved: an earlier change was not confirmed, so this one was not sent. Save it again.';
  const STILL_OUT = 'Not saved: an earlier save is still not confirmed. Wait a moment and save again, or reload the Desk.';
  const current = (camp) => window.DeskV1Store.state().campaigns.find((row) => row.id === camp.id) || null;

  // Runs `job(campaign, turn)` after every earlier edit of this campaign has settled,
  // on the campaign the store holds then. Resolves what the job returns; SKIPPED when
  // the campaign's saved state is unknown; saves().UNCERTAIN when the job did not
  // finish in time (the campaign has been read again by then); saves().UNSENT when it
  // was not run because an earlier one did not finish, or was made from a workspace
  // that has since been replaced; saves().HELD when an earlier one is still out. `repaint` draws the editor again when a write
  // that ran out its time finally settles.
  function edit(camp, job, { repaint } = {}) {
    const reread = () => { const now = current(camp); return now ? saves().reread(now) : Promise.resolve(false); };
    return saves().queue(camp.id, async (turn) => {
      const now = window.DeskV1Store.live() ? current(camp) : camp;
      if (now !== camp) {
        // Made from a workspace that has been reloaded since: nothing is sent from it.
        if (now) await saves().reread(now);
        return saves().UNSENT;
      }
      if ((turn.fresh || marks().unconfirmed(camp.id)) && !(await saves().reread(now))) return SKIPPED;
      return job(now, turn);
    }, camp, () => reread().then(() => repaint?.())).then(async (result) => {
      if (result === saves().UNCERTAIN) await reread();
      return result;
    });
  }

  // The campaign as it would be if `apply` ran, without touching the real one.
  function preview(camp, apply) {
    const copy = { ...camp, plan: saves().copy(camp.plan) || {}, how: saves().copy(camp.how) };
    if (copy.how) copy.plan.how = copy.how;
    apply(copy);
    return copy;
  }

  // What the person is told when an edit did not finish or was not sent.
  function report(result, label, repaint) {
    if (result === SKIPPED) toast(NOT_READ);
    else if (result === saves().UNCERTAIN) toast(`${label}: ${TOOK_TOO_LONG}`);
    else if (result === saves().UNSENT) toast(`${label}: ${NOT_SENT}`);
    else if (result === saves().HELD) toast(`${label}: ${STILL_OUT}`);
    else return;
    repaint();
  }

  // The limits the person is asking for, written when their turn comes. `apply(c)`
  // changes the campaign it is given. Raising a limit while Autopilot is on asks
  // first, against the limits saved at this moment, not as they were when the
  // field was typed in. Nothing on screen changes until the server has answered:
  // `repaint` then draws what the campaign holds.
  function limit(camp, { label, apply, repaint }) {
    return edit(camp, async (now, turn) => {
      const saved = saves().copy(window.deskV1CampaignBounds(now));
      const next = preview(now, apply);
      const rows = now.autopilot?.enabled
        ? window.DeskV1LimitsDiff.diff(saved, window.deskV1CampaignBounds(next)) : [];
      if (!rows.length) { await write(now, turn, { label, apply, repaint }); return undefined; }
      window.DeskV1LimitsDiff.guard(now, next, () => {
        edit(now, (latest, again) => write(latest, again, { label, apply, repaint }), { repaint })
          .then((result) => report(result, label, repaint));
      }, repaint, saved);
      return undefined;
    }, { repaint }).then((result) => report(result, label, repaint));
  }

  async function write(camp, turn, { label, apply, repaint }) {
    const snap = saves().snapshot(camp);
    apply(camp);
    if (camp.how && camp.plan) camp.plan.how = camp.how;
    // The demo store has no server: the edit stays on the client, as it always did.
    if (!window.DeskV1Store.live()) { repaint(); return; }
    try {
      await window.deskV1PatchCampaign(camp, ['plan', 'how']);
      if (turn.expired) return;
      marks().wrote(camp.id);
    } catch (e) {
      // Past its deadline this write belongs to the re-read that followed it.
      if (turn.expired) return;
      const outcome = await saves().settle(camp, snap, e);
      if (turn.expired) return;
      if (outcome === 'refused') toast(`${label} was not saved: ${e && e.message ? e.message : e}`);
      else if (outcome === 'read') toast(`${label}: the reply was lost. This is what the server has saved.`);
      else toast(`${label}: could not confirm what the server saved. Reload.`);
    }
    repaint();
  }

  window.DeskV1LimitEdits = { edit, limit, SKIPPED, NOT_READ, TOOK_TOO_LONG, NOT_SENT, STILL_OUT };
})();
