// The storyboard as a place of the one Desk conversation (server side:
// mc/desk_agent_place_story.py). While a storyboard is on screen, a message carries
// the board, the selected scene and what the page shows now. A proposed change is
// applied as ONE undoable scene command through the appliers in DeskV1Story.ask;
// a question changes nothing. Window-bridged, no `import`.
(function () {
  const ROUTES = ['video', 'storyboard', 'studio-create'];

  // The change was written for the board as sent, so it only lands on that board.
  async function apply(change, board, sent) {
    const A = window.DeskV1Story.ask;
    const { bridge, root } = board;
    if (!bridge.token() || !root.isConnected) throw new Error('you left the storyboard before the answer arrived');
    const scenes = bridge.ctx().detail.scenes;
    if (change.mode === 'scene') {
      if (!scenes.includes(sent.scene)) throw new Error('that scene was removed while the agent was working');
      A.done(await A.applyScene(bridge, sent.scene, change.scene, sent.n));
      return;
    }
    const now = scenes.filter((s) => !s.placeholder).map((s) => s.id).join('|');
    if (now !== sent.real.map((s) => s.id).join('|')) throw new Error('the storyboard changed while the agent was working');
    A.done(await A.applyRevision(bridge, sent.real, change.scenes));
  }

  function screen(stack, want) {
    if (!ROUTES.includes(stack.at(-1).route)) return null;
    // Null for the sample storyboard too: it has no agent behind it. A board that
    // could not be loaded adds nothing, so the conversation still works there.
    const board = window.DeskV1Studio?.board?.();
    if (!board || board.error) return null;
    const A = window.DeskV1Story.ask;
    const { bridge } = board;
    const sent = A.target(bridge, want?.sceneId);
    if (!sent) return null;
    const owner = bridge.owner();
    const piece = owner.kind === 'piece';
    const engine = bridge.engine();
    return {
      key: `storyboard:${owner.kind}:${owner.id}:${sent.scene?.id || ''}`,
      target: { sceneId: sent.scene?.id || null },
      place: {
        surface: 'storyboard', piece_id: piece ? owner.id : null,
        ...(piece ? {} : { campaign_id: null }),
        board: owner, scene: sent.scene ? sent.n : null,
      },
      context: {
        story: sent.ctx.detail.story || '',
        scenes: sent.real.map((s) => ({ id: s.id, label: s.label, line: s.line, duration_sec: s.durationSec })),
        ...(engine ? { engine } : {}),
      },
      about: sent.scene ? { title: `scene ${sent.n}` } : null,
      clear: bridge.deselect,
      begin() {
        if (board.loading) throw new Error('The storyboard is still loading.');
        if (A.isBusy()) throw new Error('The storyboard is already being written. Send this when it is done.');
        A.setBusy(true);
        return () => A.setBusy(false);
      },
      async receive(response) {
        const change = response.change;
        if (!change) return null;
        try {
          await apply(change, board, sent);
          return { ok: true, text: `${change.summary} Undo takes it back.` };
        } catch (error) {
          return { ok: false, text: `The change was not applied: ${error.message}.` };
        }
      },
    };
  }

  window.DeskV1AgentPlaces.register(screen);
})();
