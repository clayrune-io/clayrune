// The "Now on:" lines of the Desk agent window: one over each run of turns sent
// from the same place, and a last one for where the person is now.
// Window-bridged, no `import`.
(function () {
  function line(label) {
    const divider = document.createElement('p');
    divider.className = 'desk-v1-agent-window-place';
    divider.textContent = `Now on: ${label}`;
    return divider;
  }

  // A different scene of the same storyboard is the same place. Board fields by
  // name: the server's saved copy orders its keys its own way.
  const keyOf = (p) => JSON.stringify([p.surface, p.campaign_id, p.piece_id, p.board?.kind, p.board?.id, p.article]);

  // One repaint of the thread. `label(place)` names a place.
  function start(label, here) {
    const now = here ? label(here) : '';
    let lastKey, lastLabel;
    return {
      // What changes the drawn thread without changing its turns.
      stamp: `${window.DeskV1AgentPlaces.drawn()}\n${now}`,
      before(fragment, turn) {
        if (!turn.place || keyOf(turn.place) === lastKey) return;
        lastKey = keyOf(turn.place);
        lastLabel = label(turn.place);
        fragment.append(line(lastLabel));
      },
      // The thread's children. With nothing said yet in an open conversation, the
      // current place sits over `empty`.
      finish(fragment, open, empty) {
        if (!fragment.childNodes.length) return [...(open && now ? [line(now)] : []), empty];
        if (now && now !== lastLabel) fragment.append(line(now));
        return [fragment];
      },
    };
  }

  window.DeskV1AgentNowOn = { start };
})();
