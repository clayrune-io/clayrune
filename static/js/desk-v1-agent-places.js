// The screens that give the one Desk conversation more to work with (the browser
// side of mc/desk_agent_places.py). One module per screen registers here; the agent
// bar asks this list what the screen on top adds, and never knows which screen it is.
// Window-bridged, no `import`.
//
//   register(handler)   handler(stack, want) -> null, or what its screen adds:
//     key      which target it is: the item, and the part of it the message is about
//     target   handed back as `want` on a retry, so the screen reads THAT part
//              again whatever is selected now
//     place    merged over the bar's own place
//     context  what the page shows right now, sent with the message
//     about    {title} when part of the screen is selected, with clear()
//     begin()  holds the screen for one turn; returns release(). Throws when it cannot
//     receive(response, report) -> null, or {ok, text}: what the page did with the answer.
//              report(status, why) saves that on the reply (mc/desk_agent_turn_outcome.py)
//
// `receive` runs the screen's own applier. What it says is written under that reply,
// because the reply itself was written before anything was applied.
//
//   registerTurn(fn)    fn(turn) -> null, or the note for a change saved on a reply
//                       that waits for the person: {ok, text}, plus `detail` (the
//                       proposed text) and `action` {label, run}. run(report, turn) returns the
//                       next note, or null to read the note from the turn again; `turn` is
//                       {agent_ref, turn_id}, the reply the action belongs to
(function () {
  const handlers = [];
  const savedNotes = [];
  const notes = new WeakMap(); // thread state -> turn id -> {ok, text}
  let drawnAt = 0;             // moves when a note changed under an unchanged thread

  function keep(state, id, note) {
    let records = notes.get(state);
    if (!records) notes.set(state, records = new Map());
    if (!note) { records.delete(id); return; }
    records.set(id, note);
    if (records.size > 100) records.delete(records.keys().next().value);
  }

  const changed = () => window.dispatchEvent(new Event('desk-agent-place-changed'));
  const redraw = () => { drawnAt++; changed(); };

  function screen(stack, want) {
    if (!stack) return null;
    for (const handler of handlers) {
      const here = handler(stack, want);
      if (here) return here;
    }
    return null;
  }

  // A retry reads the same target again; if it is not on screen, it sends what it sent.
  function again(stack, was) {
    if (!was) return null;
    const here = screen(stack, was.target);
    return here?.key === was.key ? here : was;
  }

  // Whether a saved turn was sent from this place, down to the scene, tab, version or drawer.
  const targetOf = (p) => JSON.stringify([p?.surface, p?.campaign_id, p?.piece_id, p?.board?.kind, p?.board?.id,
    p?.scene, p?.article, p?.tab, p?.revise, p?.drawer].map((value) => value ?? null));
  const same = (a, b) => targetOf(a) === targetOf(b);

  // Saves on the reply what became of its change, so a reload says the same. The
  // line on screen is already true if this fails; the reply then reads unconfirmed.
  const reporter = (state, turn) => async (status, why) => {
    try {
      const answer = await window.DeskV1Store.api('POST', `${state.url}/outcome`,
        { agent_ref: state.ref, turn_id: turn.id, status, note: why || '' });
      turn.outcome = answer.outcome;
    } catch (error) {
      console.warn('[desk] the result of a change was not saved:', error.message);
    }
  };

  // Returns the line for the status row: only a change that did not happen needs one.
  async function receive(state, response, here) {
    const turn = response.turns.at(-1);
    const note = await here.receive(response, reporter(state, turn));
    if (!note || !turn) return '';
    keep(state, turn.id, note);
    state.turns = state.turns.slice(); // the window may have drawn this reply while the change was being applied
    return note.ok ? '' : note.text;
  }

  function appendTurn(message, state, turn) {
    // What the reply asked for and the server did not do.
    if (turn.refused) {
      const refused = document.createElement('small');
      refused.dataset.placeNote = 'error';
      refused.dataset.placeRefused = '';
      refused.textContent = turn.refused;
      message.append(refused);
    }
    // What the server saved from this reply, in its own words.
    if (turn.suggested?.summary) {
      const saved = document.createElement('small');
      saved.dataset.placeNote = 'ok';
      saved.dataset.chatSuggested = '';
      saved.textContent = turn.suggested.summary;
      message.append(saved);
    }
    const note = notes.get(state)?.get(turn.id) || savedNotes.map((fn) => fn(turn)).find(Boolean);
    if (!note) return;
    const line = document.createElement('small');
    line.dataset.placeNote = note.ok ? 'ok' : 'error';
    line.textContent = note.text;
    // `lead`: a refusal goes ABOVE the reply, whose prose may claim the change happened.
    const speaker = note.lead && !note.ok ? message.querySelector(':scope > strong') : null;
    if (speaker) { line.dataset.placeNoteLead = ''; speaker.after(line); } else message.append(line);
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
        keep(state, turn.id, await note.action.run(reporter(state, turn), { agent_ref: state.ref, turn_id: turn.id }));
        redraw();
      };
      message.append(button);
    }
  }

  window.DeskV1AgentPlaces = {
    register: (handler) => { handlers.push(handler); },
    registerTurn: (fn) => { savedNotes.push(fn); },
    // The bar repaints what the conversation is about; `redraw` repaints the thread too.
    changed, redraw, drawn: () => drawnAt,
    screen, again, same, receive, appendTurn,
  };
})();
