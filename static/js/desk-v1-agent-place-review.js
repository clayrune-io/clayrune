// The version under review as a place of the one Desk conversation (server side:
// mc/desk_agent_place_review.py). A message carries the version on screen. When the
// person asks for a change, the reply holds an instruction for the writer; nothing
// is sent until they press the button, which uses the review's own revise request.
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

  function note(r) {
    return {
      ok: true,
      text: `Instruction for the writer: “${r.note}” Nothing is sent until you press the button.`,
      action: { label: 'Send to the writer', run: () => send(r) },
    };
  }

  async function send(r) {
    if (here()?.version.id !== r.version_id) {
      return { ...note(r), ok: false, text: `Open that version to send this: “${r.note}”` };
    }
    if (!(await window.DeskV1Review.revise(r.note))) {
      return { ...note(r), ok: false, text: `Not sent: “${r.note}”` };
    }
    return { ok: true, text: 'Sent. The revision lands on this version for you to review.' };
  }

  places().register(screen);
  places().registerTurn((turn) => (turn.revise ? note(turn.revise) : null));
})();
