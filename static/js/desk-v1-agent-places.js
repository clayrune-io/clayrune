// The screens that give the one Desk conversation more to work with (the browser
// side of mc/desk_agent_places.py). One module per screen registers here; the agent
// bar asks this list what the screen on top adds, and never knows which screen it is.
// Window-bridged, no `import`.
//
//   register(handler)   handler(stack) -> null, or what its screen adds:
//     key      which item it is: a retry on the same item reads the screen again
//     place    merged over the bar's own place
//     context  what the page shows right now, sent with the message
//     about    {title} when part of the screen is selected, with clear()
//     begin()  holds the screen for one turn; returns release(). Throws when it cannot
//     receive(response) -> null, or {ok, text}: what the page did with the answer. It may
//                          add `detail` (proposed text) and `action` {label, run} for a
//                          change that waits for the person; run() returns the next note
//
// `receive` runs the screen's own applier. What it says is written under that reply,
// because the reply itself was written before anything was applied.
(function () {
  const handlers = [];
  const notes = new WeakMap(); // thread state -> turn id -> {ok, text}

  function screen(stack) {
    if (!stack) return null;
    for (const handler of handlers) {
      const here = handler(stack);
      if (here) return here;
    }
    return null;
  }

  // A retry reads the same item again; if the person has left it, it sends what it sent.
  function again(stack, was) {
    if (!was) return null;
    const here = screen(stack);
    return here?.key === was.key ? here : was;
  }

  // Returns the line for the status row: only a change that did not happen needs one.
  async function receive(state, response, here) {
    const note = await here.receive(response);
    const turn = response.turns.at(-1);
    if (!note || !turn) return '';
    let records = notes.get(state);
    if (!records) notes.set(state, records = new Map());
    records.set(turn.id, note);
    if (records.size > 100) records.delete(records.keys().next().value);
    state.turns = state.turns.slice(); // the window may have drawn this reply while the change was being applied
    return note.ok ? '' : note.text;
  }

  function appendTurn(message, state, turn) {
    // What the server saved from this reply, in its own words.
    if (turn.suggested?.summary) {
      const saved = document.createElement('small');
      saved.dataset.placeNote = 'ok';
      saved.dataset.chatSuggested = '';
      saved.textContent = turn.suggested.summary;
      message.append(saved);
    }
    const note = notes.get(state)?.get(turn.id);
    if (!note) return;
    const line = document.createElement('small');
    line.dataset.placeNote = note.ok ? 'ok' : 'error';
    line.textContent = note.text;
    message.append(line);
    if (note.detail) {
      const more = document.createElement('details');
      more.open = !!note.action;
      const head = document.createElement('summary');
      head.textContent = 'Read proposed text';
      const text = document.createElement('div');
      text.dataset.placeDetail = '';
      text.textContent = note.detail;
      more.append(head, text);
      message.append(more);
    }
    if (note.action) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.placeAction = '';
      button.textContent = note.action.label;
      button.onclick = async () => {
        button.disabled = true;
        notes.get(state).set(turn.id, await note.action.run());
        state.turns = state.turns.slice(); // the window redraws a thread it has not seen
        window.dispatchEvent(new Event('desk-agent-place-changed'));
      };
      message.append(button);
    }
  }

  window.DeskV1AgentPlaces = {
    register: (handler) => { handlers.push(handler); },
    // The bar repaints what the conversation is about.
    changed: () => window.dispatchEvent(new Event('desk-agent-place-changed')),
    screen, again, receive, appendTurn,
  };
})();
