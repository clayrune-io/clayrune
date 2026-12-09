// What one message of the Desk conversation carries: the place it is sent from,
// what a retry of it targets, and what the page does with the answer. The agent
// bar owns the thread and the request; screens register with
// desk-v1-agent-places.js. `route(stack)` is the bar's own reading of the page.
// Window-bridged, no `import`.
(function () {
  const places = () => window.DeskV1AgentPlaces;
  const library = '.desk-fe-overlay, .desk-v1-lp-overlay, .desk-v1-lv-overlay';

  // An Ask button's context wins, then an open material library; neither lets the
  // screen underneath add anything.
  const base = (stack, about, route) => about?.place || (document.querySelector(library)
    ? { surface: 'library', campaign_id: null, piece_id: null } : route(stack).place);
  const screenNow = (stack, about) => (about || document.querySelector(library) ? null : places().screen(stack));

  // Where the next message would be sent from.
  const here = (stack, about, route) => stack && { ...base(stack, about, route), ...screenNow(stack, about)?.place };
  // What the conversation is about, and clearing a selection the screen made.
  const topic = (stack, about) => about || places().screen(stack)?.about;
  const clear = (stack) => places().screen(stack)?.clear?.();

  // One send, or the retry of one: `retry` is what `failed` kept last time.
  function outgoing(stack, about, route, retry) {
    const screen = retry ? places().again(stack, retry.screen) : screenNow(stack, about);
    const from = retry?.place || base(stack, about, route);
    let release;
    return {
      place: screen ? { ...from, ...screen.place } : from,
      context: screen?.context,
      // Holds the screen until `release`. Throws when the screen cannot take a turn.
      hold() { release = screen?.begin(); },
      release() { release?.(); },
      // Whether the saved thread already has this retry's message.
      saved: (thread, message) => thread.some((turn) => turn.role === 'user' && turn.text === message
        && !retry.known.has(turn.id) && places().same(turn.place, retry.place)),
      // Applies what the answer asked of the screen; returns the status line.
      async receive(st, response, closed) {
        const unapplied = screen && !closed ? await places().receive(st, response, screen) : '';
        return response.turns.findLast((turn) => turn.suggest_error)?.suggest_error || unapplied;
      },
      // Keeps what a retry needs, and reads any hand-off the failed turn made.
      async failed(st, place, { refused, prepared, known }) {
        st.retry = refused || !prepared ? null : { place, screen, known: retry?.known || known };
        if (!refused) await window.DeskV1AgentDispatch.recover(st, place);
      },
    };
  }

  // Safe on every repaint: brings results from other agents into the shown thread.
  const follow = (st, active, paint) => window.DeskV1AgentDispatch.follow(st, () => active(st), paint);

  window.DeskV1AgentDelivery = { here, topic, clear, outgoing, follow };
})();
