// Writing a campaign's limits and Autopilot grant when the answer may not arrive.
// One limit save is out at a time per campaign, and a write whose reply is lost is
// settled by reading the campaign again: the page never guesses what the server did.
(function () {
  // How long one queued limit write, or one re-read, may take. When it passes the
  // outcome is unknown: the request may still reach the server, so nothing later
  // is sent on the strength of it.
  const DEADLINE_MS = 20000;
  // A write that ran out its time; and one that was never sent because of it.
  const UNCERTAIN = 'uncertain';
  const UNSENT = 'unsent';
  // An edit made while a write that ran out its time is still out: not sent, and
  // saving again cannot work until that write has settled.
  const HELD = 'held';
  // campaign id -> its line of writes: { tail, open, hung, halted, last }.
  const lines = new Map();
  const store = () => window.DeskV1Store;
  const marks = () => window.DeskV1AutopilotMarks;
  const copy = (value) => (value === undefined ? value : JSON.parse(JSON.stringify(value)));
  const limits = { DEADLINE_MS };
  const TIMED_OUT = Symbol('timed out');

  // `promise`, unless `ms` pass first: then `late`. A rejection passes through.
  const within = (promise, ms, late) => {
    let timer;
    const clock = new Promise((resolve) => { timer = setTimeout(() => resolve(late), ms); });
    return Promise.race([promise, clock]).finally(() => clearTimeout(timer));
  };

  function drained(campaignId, line) {
    if (!line.open && !line.hung && lines.get(campaignId) === line) lines.delete(campaignId);
  }

  // One job's turn. `turn.fresh`: the job comes from a different workspace than the
  // one before it, so what its campaign object holds may be older than the server's.
  // `turn.expired` flips when the deadline passes: the job must then touch nothing.
  async function take(campaignId, line, job, turn, onLate, held) {
    if (line.halted) return held ? HELD : UNSENT;
    const running = Promise.resolve().then(() => job(turn));
    const settled = running.then((value) => ({ value }), (error) => ({ error }));
    const first = await within(settled, limits.DEADLINE_MS, null);
    if (first === null) {
      turn.expired = true;
      line.halted = true;
      line.hung += 1;
      // The request may still land. The line stays shut to later edits until it has
      // settled, and the campaign is read again when it does.
      settled.then(() => {
        line.hung -= 1;
        drained(campaignId, line);
        if (onLate) onLate();
      });
      return UNCERTAIN;
    }
    if (first.error) console.warn('[desk] a limit save failed:', first.error?.message || first.error);
    return first.error ? undefined : first.value;
  }

  // Runs `job` after every earlier job for this campaign has settled. With none out,
  // it starts now. `owner` is the campaign object the job was made from. Resolves
  // what the job returns, UNCERTAIN when it did not finish in time, UNSENT when an
  // earlier one did not and this one was dropped without being run, or HELD when it
  // was made after that and the earlier write is still out.
  function queue(campaignId, job, owner, onLate) {
    let line = lines.get(campaignId);
    if (!line) {
      line = { tail: Promise.resolve(), open: 0, hung: 0, halted: false, last: undefined };
      lines.set(campaignId, line);
    }
    const held = line.hung > 0;
    const turn = { fresh: line.last !== undefined && line.last !== owner, expired: false };
    line.last = owner;
    line.open += 1;
    const run = line.tail.then(() => take(campaignId, line, job, turn, onLate, held));
    line.tail = run;
    const mine = line;
    run.then(() => { mine.open -= 1; drained(campaignId, mine); });
    return run;
  }
  const busy = (campaignId) => lines.has(campaignId);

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
      const workspace = await within(store().api('GET', '/api/desk/workspace'), limits.DEADLINE_MS, TIMED_OUT);
      if (workspace === TIMED_OUT) throw new Error('the server did not answer in time');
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

  window.DeskV1LimitSave = { queue, busy, snapshot, restore, adopt, reread, settle, refused, copy, limits, UNCERTAIN, UNSENT, HELD };
})();
