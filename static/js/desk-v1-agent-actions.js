// What the Desk agent did to the person's posts, shown under its reply (the browser
// side of mc/desk_agent_act/). Receipts are `turn.acts.items` on the saved turn:
// one line each, with an Undo on the ones that were done. Window-bridged, no `import`.
//
//   receive(state, response)   after a send: reload the Desk once if anything changed,
//                              and warn a composer open on a post the agent changed
//   appendTurn(message, state, turn)   the receipt lines for one reply
(function () {
  const sentence = (text) => (text ? text[0].toUpperCase() + text.slice(1) : '');
  const done = (rec) => (rec?.items || []).filter((item) => item.status === 'applied');

  function reload() {
    const store = window.DeskV1Store;
    if (!store?.load) return;
    store.load({ force: true }).then(() => window.deskV1Render?.()).catch(() => {});
  }

  // A composer already open on a post the agent changed would otherwise save over it.
  function warnComposers(items) {
    for (const id of new Set(items.map((item) => item.target?.piece_id).filter(Boolean))) {
      const root = document.querySelector(`[data-composer-family="${CSS.escape(id)}"]`);
      if (!root || root.querySelector('[data-agent-changed]')) continue;
      const note = document.createElement('p');
      note.dataset.agentChanged = '';
      note.setAttribute('role', 'status');
      note.textContent = 'The Desk agent changed this post. Close and reopen it before saving, or you may save over the change.';
      root.prepend(note);
    }
  }

  function receive(state, response) {
    const turn = response?.turns?.at(-1);
    const items = done(turn?.acts);
    if (!items.length) return;
    reload();
    warnComposers(items);
  }

  async function undo(state, turn, item, line) {
    for (const button of line.querySelectorAll('button')) button.disabled = true;
    try {
      const answer = await window.DeskV1Store.api('POST',
        `${state.url}/${encodeURIComponent(turn.id)}/acts/${encodeURIComponent(item.id)}/undo`, { agent_ref: state.ref });
      turn.acts = answer.acts;
      state.turns = state.turns.slice();   // the window repaints when the thread changes
      reload();
    } catch (error) {
      for (const button of line.querySelectorAll('button')) button.disabled = false;
      const why = error?.message || 'Could not undo that.';
      let note = line.querySelector('[data-act-error]');
      if (!note) {
        note = document.createElement('span');
        note.dataset.actError = '';
        line.append(note);
      }
      note.textContent = ` ${why}`;
    }
  }

  function line(state, turn, item) {
    const row = document.createElement('small');
    row.dataset.agentAct = item.status;
    const text = document.createElement('span');
    if (item.status === 'applied') text.textContent = `Done: ${sentence(item.summary)}.`;
    else if (item.status === 'undone') text.textContent = `Undone: ${sentence(item.summary)}.`;
    else text.textContent = `Not done: ${item.summary}${item.note ? ` (${item.note})` : ''}.`;
    row.append(text);
    if (item.status === 'applied') {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.agentActUndo = item.id;
      button.textContent = 'Undo';
      button.onclick = () => undo(state, turn, item, row);
      row.append(' ', button);
    }
    return row;
  }

  function appendTurn(message, state, turn) {
    const rec = turn?.acts;
    if (!rec || !Array.isArray(rec.items)) return;
    const box = document.createElement('span');
    box.dataset.agentActs = '';
    for (const item of rec.items) box.append(line(state, turn, item));
    if (rec.unknown?.length) {
      const row = document.createElement('small');
      row.dataset.agentAct = 'failed';
      row.textContent = `Not done, no such action: ${rec.unknown.join(', ')}.`;
      box.append(row);
    }
    if (rec.not_run) {
      const row = document.createElement('small');
      row.dataset.agentAct = 'failed';
      row.textContent = `${rec.not_run} more ${rec.not_run === 1 ? 'was' : 'were'} not run: the limit is 8 changes a message. Ask again for the rest.`;
      box.append(row);
    }
    message.append(box);
  }

  window.DeskV1AgentActions = { receive, appendTurn };
})();
