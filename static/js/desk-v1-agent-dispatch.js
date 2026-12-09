// Work the Desk agent handed to other agents: the receipt and result cards in the
// one window (the card is desk-v1-dispatch.js's), and the poll that brings a
// result into the open conversation. Reads the saved thread, never calls a model.
// Window-bridged, no `import`.
(function () {
  const polling = new WeakSet();

  function waiting(st) {
    const done = new Set(st.turns.filter((t) => t.role === 'dispatch_result' && t.dispatch?.status !== 'waiting_for_answer')
      .map((t) => t.dispatch?.session_id));
    return st.turns.some((t) => t.role === 'dispatch' && t.dispatch && !done.has(t.dispatch.session_id));
  }

  // True when the turn is a card, so the window writes no plain line for it.
  function appendTurn(message, turn) {
    if (!turn.dispatch) return false;
    message.innerHTML = window.DeskV1Dispatch.card(turn);
    return true;
  }

  // Brings saved turns the window does not have. While a message is still out only
  // the cards: that message's own two turns arrive with its answer.
  async function collect(st) {
    const answer = await window.DeskV1Store.api('POST', `${st.url}/read`, {});
    const known = new Set(st.turns.map((t) => t.id));
    const extra = (answer.thread || []).filter((t) => !known.has(t.id) && (!st.sending || t.dispatch));
    if (extra.length) st.turns = st.turns.concat(extra);
    return extra.length > 0;
  }

  // Which messages can hand work on: a campaign's, a storyboard's or an article's.
  const canHandOn = (p) => !!(p && !p.revise && (p.campaign_id || p.board || p.article));
  const out = (st) => !!(st.sending && canHandOn(st.pending?.place));

  // A turn can fail after it handed work on. Never throws.
  async function recover(st, place) {
    if (!canHandOn(place)) return;
    try { await collect(st); } catch (error) { st.notice += ` Saved handoffs could not be read: ${error.message}`; }
  }

  // Safe to call on every repaint. `alive` says the thread is still the one shown.
  function follow(st, alive, paint) {
    if (!st || polling.has(st) || !(out(st) || waiting(st)) || !alive()) return;
    polling.add(st);
    setTimeout(async () => {
      let changed = false;
      try {
        if (alive()) changed = await collect(st);
      } catch (error) {
        const notice = `Results from other agents could not be read: ${error.message}`;
        changed = st.notice !== notice;
        st.notice = notice;
      } finally {
        polling.delete(st);
        if (alive()) { if (changed) paint(); follow(st, alive, paint); }
      }
    }, 3000);
  }

  window.DeskV1AgentDispatch = { appendTurn, follow, recover };
})();
