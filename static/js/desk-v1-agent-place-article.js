// A Studio article as a place of the one Desk conversation (server side:
// mc/desk_agent_place_article.py). While the writer is on screen, a message carries
// the draft and the text it shows. A proposed rewrite is saved on the reply and
// waits there: only Accept puts it in the draft, through the server's article
// applier, and the page's Undo takes it back the same way.
// Window-bridged, no `import`.
(function () {
  const writer = () => window.DeskV1StudioArticle;
  const places = () => window.DeskV1AgentPlaces;
  const tabOf = (article, id) => article?.draft.tabs.find((t) => t.id === id);
  const applied = new Map(); // turn id -> the status the applier last returned
  const statusOf = (turn) => applied.get(turn.id) || turn.proposal.status;

  function screen(stack, want) {
    if (stack.at(-1).route !== 'studio-create' || !window.DeskV1Store.live()) return null;
    const open = writer()?.writing();
    if (!open) return null;
    const tab = tabOf(open.article, want?.tabId) || open.tab();
    return {
      key: `article:${open.article.id}:${tab.id}`,
      target: { tabId: tab.id },
      place: { article: open.article.id, tab: tab.id },
      context: { tab_id: tab.id, body: tab.body },
      begin: () => () => {},
      receive: () => null,
    };
  }

  // Accept or Undo through the server's applier, which compares the revision, the
  // text and the proposal's status. The writer takes no typing until it settles,
  // and the draft on screen changes only to what the server returns.
  async function change(turn, action) {
    const p = turn.proposal;
    const article = writer().find(p.article_id);
    if (tabOf(article, p.tab_id)?.body !== (action === 'undo' ? p.body : p.before) || writer().locked(article.id)) {
      throw new Error('The draft changed. Nothing was replaced; ask for a new proposal.');
    }
    writer().lock(article.id, true);
    try {
      if (!(await writer().save(article))) throw new Error('Nothing was replaced: the article could not be saved.');
      const path = `/api/desk/studio/articles/${encodeURIComponent(article.id)}/chat/${encodeURIComponent(turn.id)}`;
      let answer;
      try {
        answer = await window.DeskV1Store.api('POST', path, { action, rev: article.rev });
      } catch (error) {
        throw new Error(`Nothing was replaced: ${error.message}`);
      }
      applied.set(turn.id, answer.turn.proposal.status);
      writer().adopt(answer.article);
    } finally {
      writer().lock(article.id, false);
    }
  }

  async function undo(turn) {
    try {
      await change(turn, 'undo');
      window.DeskV1Kit.toast('Restored the previous draft.');
    } catch (error) {
      window.DeskV1Kit.toast(error.message);
    }
    places().redraw();
  }

  async function accept(turn) {
    try {
      if (writer().writing()?.article.id !== turn.proposal.article_id) throw new Error('Open that article to accept this.');
      await change(turn, 'accept');
      window.DeskV1Kit.commandBus.run({ label: 'Accepted proposed article draft', do: () => {}, undo: () => undo(turn) });
      return null;
    } catch (error) {
      return { ...note(turn), ok: false, text: error.message };
    }
  }

  function note(turn) {
    const p = turn.proposal;
    const status = statusOf(turn);
    const shown = tabOf(writer().find(p.article_id), p.tab_id)?.body;
    const said = (text) => ({ ok: true, text, detail: p.body });
    if (status === 'undone') return said(`Undone. ${p.label} got its previous text back.`);
    if (shown === p.body) return said(`This text is in ${p.label}.`);
    if (status === 'applied') return said(`Accepted into ${p.label}. The draft has changed since.`);
    return {
      ...said(`Proposed text for ${p.label}. The draft changes only when you accept it.`),
      action: { label: 'Accept proposal', run: () => accept(turn) },
    };
  }

  places().register(screen);
  places().registerTurn((turn) => (turn.proposal ? note(turn) : null));
})();
