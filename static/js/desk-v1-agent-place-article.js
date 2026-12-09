// A Studio article as a place of the one Desk conversation (server side:
// mc/desk_agent_place_article.py). While the writer is on screen, a message carries
// the draft and the text it shows. A proposed rewrite is saved on the reply and
// waits there: only Accept puts it in the draft, through the writer's own save, and
// the page's Undo takes it back. Neither replaces text that has changed since.
// Window-bridged, no `import`.
(function () {
  const writer = () => window.DeskV1StudioArticle;
  const places = () => window.DeskV1AgentPlaces;
  const tabOf = (article, id) => article?.draft.tabs.find((t) => t.id === id);

  function screen(stack) {
    if (stack.at(-1).route !== 'studio-create' || !window.DeskV1Store.live()) return null;
    const open = writer()?.writing();
    if (!open) return null;
    const tab = open.tab();
    return {
      key: `article:${open.article.id}`,
      place: { article: open.article.id },
      context: { tab_id: tab.id, body: tab.body },
      begin: () => () => {},
      receive: () => null,
    };
  }

  // Swaps one tab's text from `from` to `to` and saves it. Throws, changing nothing,
  // when the draft no longer reads `from` or the save is refused.
  async function replace(p, from, to) {
    const article = writer().find(p.article_id);
    const tab = tabOf(article, p.tab_id);
    if (!tab || tab.body !== from) throw new Error('The draft changed. Nothing was replaced; ask for a new proposal.');
    tab.body = to;
    writer().repaint(article.id); // before the save, so typing lands on the new text
    if (!(await writer().save(article))) {
      tab.body = from;
      writer().repaint(article.id);
      throw new Error('Nothing was replaced: the article could not be saved.');
    }
  }

  async function undo(p) {
    try {
      await replace(p, p.body, p.before);
      window.DeskV1Kit.toast('Restored the previous draft.');
    } catch (error) {
      window.DeskV1Kit.toast(error.message);
    }
    places().redraw();
  }

  async function accept(p) {
    try {
      if (writer().writing()?.article.id !== p.article_id) throw new Error('Open that article to accept this.');
      await replace(p, p.before, p.body);
      window.DeskV1Kit.commandBus.run({ label: 'Accepted proposed article draft', do: () => {}, undo: () => undo(p) });
      return null;
    } catch (error) {
      return { ...note(p), ok: false, text: error.message };
    }
  }

  function note(p) {
    if (tabOf(writer().find(p.article_id), p.tab_id)?.body === p.body) {
      return { ok: true, text: `This text is in ${p.label}.`, detail: p.body };
    }
    return {
      ok: true, text: `Proposed text for ${p.label}. The draft changes only when you accept it.`,
      detail: p.body, action: { label: 'Accept proposal', run: () => accept(p) },
    };
  }

  places().register(screen);
  places().registerTurn((turn) => (turn.proposal ? note(turn.proposal) : null));
})();
