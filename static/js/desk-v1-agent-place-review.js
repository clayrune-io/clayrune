// The version under review as a place of the one Desk conversation (server side:
// mc/desk_agent_place_review.py). A message carries the version on screen. When the
// person asks for a change, the reply holds an instruction for the writer; nothing
// is sent until they press the button, which uses the review's own revise request
// and names the reply: the server records the send, so a repeat press, or a page that
// lost its report, cannot send the same instruction twice.
// Window-bridged, no `import`.
(function () {
  const here = () => window.DeskV1Review?.reviewing();
  const places = () => window.DeskV1AgentPlaces;

  function screen(stack) {
    if (stack.at(-1).route !== 'review' || !window.DeskV1Store.live()) return null;
    const open = here();
    if (!open) return null;
    const campaignId = open.family.campaignId || null;
    return {
      key: `review:${open.version.id}`,
      place: {
        revise: open.version.id, piece_id: open.family.id, campaign_id: campaignId,
        surface: campaignId ? 'campaign' : 'piece', // a post with no campaign is reviewed too
      },
      begin: () => () => {},
      receive: () => null,
    };
  }

  const SENT = { ok: true, text: 'Sent. The revision lands on this version for you to review.' };

  // `record` is what the saved reply says became of the instruction. `failed`: the writer
  // did not start. `launching`: the first send may have started one and nothing shows it
  // did not, so a person decides (the server refuses a plain repeat until they press).
  function note(r, record) {
    if (record?.status === 'sent') return SENT;
    const failed = record?.status === 'failed';
    const unconfirmed = record?.status === 'launching' || record?.status === 'sending';
    const sendAgain = failed || unconfirmed;
    return {
      ok: !(failed || unconfirmed),
      text: failed ? `Not sent: “${r.note}”`
        : unconfirmed ? `The first send could not be confirmed, so a writer may already have it: “${r.note}” Check before you send again.`
        : `Instruction for the writer: “${r.note}” Nothing is sent until you press the button.`,
      action: {
        label: sendAgain ? 'Send again' : 'Send to the writer',
        run: (report, reply) => send(r, report, unconfirmed ? { ...reply, again: true } : reply),
      },
    };
  }

  async function send(r, report, reply) {
    if (here()?.version.id !== r.version_id) {
      return { ...note(r), ok: false, text: `Open that version to send this: “${r.note}”` };
    }
    if (!(await window.DeskV1Review.revise(r.note, reply))) {
      await report('failed');   // the server keeps what it knows (failed, or still unconfirmed) and says so back
      return null;              // read the note from the reply again
    }
    return SENT;
  }

  places().register(screen);
  places().registerTurn((turn) => (turn.revise ? note(turn.revise, turn.outcome) : null));
})();
