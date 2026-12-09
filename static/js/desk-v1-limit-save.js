// Writing a campaign's limits and Autopilot grant when the answer may not arrive.
// One limit save is out at a time per campaign, and a write whose reply is lost is
// settled by reading the campaign again: the page never guesses what the server did.
(function () {
  const tails = new Map();
  const store = () => window.DeskV1Store;
  const marks = () => window.DeskV1AutopilotMarks;
  const copy = (value) => (value === undefined ? value : JSON.parse(JSON.stringify(value)));

  // Runs `job` after every earlier job for this campaign has settled. With none
  // out, it starts now.
  function queue(campaignId, job) {
    const earlier = tails.get(campaignId);
    const run = earlier ? earlier.then(job) : Promise.resolve(job());
    const tail = run.catch((e) => console.warn('[desk] a limit save failed:', e?.message || e));
    tails.set(campaignId, tail);
    tail.then(() => { if (tails.get(campaignId) === tail) tails.delete(campaignId); });
    return tail;
  }
  const busy = (campaignId) => tails.has(campaignId);

  // The plan and brief as they stand, to put back if this save is refused.
  const snapshot = (camp) => ({ plan: copy(camp.plan), how: copy(camp.how) });
  function restore(camp, before) {
    camp.plan = before.plan;
    camp.how = before.how;
    if (camp.how && camp.plan) camp.plan.how = camp.how;
  }

  // The server's campaign, copied onto the object the screens already hold.
  function adopt(camp, server) {
    ['state', 'plan', 'how', 'approval', 'approvals', 'autopilot', 'log', 'term', 'terms'].forEach((key) => {
      if (server?.[key] !== undefined) camp[key] = server[key];
    });
    if (camp.how && camp.plan) camp.plan.how = camp.how;
    marks().wrote(camp.id);
  }

  // Reads the campaign again. False when even that fails: the campaign is then
  // marked unconfirmed until a read gets through.
  async function reread(camp) {
    marks().doubt(camp.id);
    try {
      const workspace = await store().api('GET', '/api/desk/workspace');
      const server = (workspace?.campaigns || []).find((row) => row.id === camp.id);
      if (!server) throw new Error('the campaign is not in the workspace');
      adopt(camp, server);
      return true;
    } catch (e) {
      console.warn('[desk] the campaign could not be read again:', e?.message || e);
      return false;
    }
  }

  // A 4xx is the server saying no. Anything else leaves the outcome open.
  const refused = (error) => error?.status >= 400 && error.status < 500;

  // What became of a save that threw: 'refused' (put back as it was), 'read'
  // (the server's campaign is now on screen) or 'unknown'.
  async function settle(camp, before, error) {
    if (refused(error)) { restore(camp, before); return 'refused'; }
    return (await reread(camp)) ? 'read' : 'unknown';
  }

  window.DeskV1LimitSave = { queue, busy, snapshot, restore, adopt, reread, settle, refused, copy };
})();
