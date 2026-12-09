#!/usr/bin/env node
/**
 * Studio article writer and the one Desk conversation (Ron 2026-12-08: "single agent
 * that walks with the user everywhere"). The writer has no chat of its own; a person
 * asks in the Desk agent window, and a proposed rewrite waits there for Accept.
 * A fake server stands in for /api/desk/* (the server half is pinned by
 * tests/test_desk_agent_place_article.py).
 *
 *   1. No panel  -> no thread or message box beside the draft; the Model row stays.
 *   2. Question  -> POSTs {place: article + id, context: tab text}; changes nothing.
 *   3. Proposal  -> shown under the reply; the draft changes only on Accept; Undo restores it.
 *   4. Stale     -> a draft edited since the proposal is not replaced.
 *   5. Refused   -> a save the server refuses leaves the draft as it was; while a
 *                   failing save is pending the draft is locked and no text is lost.
 *   6. Elsewhere -> a proposal cannot be accepted while another article is open.
 *   7. Failed    -> the text is back in the box and nothing changed.
 *   8. Reload    -> the proposal is still on its reply and can still be accepted.
 *
 * RUN   cd tools/smoke && node desk-v1-article-chat.mjs
 */
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { agentWindow, boot, root } from './_desk-one-agent.mjs';

const shots = resolve(root, '_scratch/article-chat');
mkdirSync(shots, { recursive: true });
const ORIGINAL = 'Original text with [[image:example.png|A real screenshot]]';
const PROPOSED = 'Local tools keep the work close.\nA proposed opening, ready for your review.';

async function run(browser, width) {
  const articles = {};
  let refuseSave = false;
  let puts = 0; // writes of a whole article record
  const applies = [];
  const routes = (request, path, json, srv) => {
    if (path === '/api/desk/studio/storyboards') return json({ storyboards: [] });
    if (path === '/api/desk/studio/articles') return json({ articles: Object.values(articles) });
    // mc/desk_article_chat.py apply_proposal: its revision, text and status guards.
    const apply = path.match(/^\/api\/desk\/studio\/articles\/([^/]+)\/chat\/([^/]+)$/);
    if (apply) {
      const [, id, turnId] = apply;
      const { action, rev } = request.postDataJSON();
      applies.push(action);
      const turn = srv.thread.find((t) => t.id === turnId);
      const p = turn.proposal;
      const tab = articles[id].tabs.find((t) => t.id === p.tab_id);
      const [from, to] = action === 'undo' ? [p.body, p.before] : [p.before, p.body];
      if ((p.status || 'proposed') !== (action === 'undo' ? 'applied' : 'proposed')) return json({ error: 'already changed' }, 409);
      if (rev !== articles[id].rev || tab.body !== from) return json({ error: 'the draft changed' }, 409);
      tab.body = to;
      articles[id].rev += 1;
      p.status = action === 'undo' ? 'undone' : 'applied';
      return json({ article: articles[id], turn });
    }
    const match = path.match(/^\/api\/desk\/studio\/articles\/([^/]+)$/);
    if (!match) return undefined;
    const id = match[1];
    const saved = articles[id];
    if (request.method() === 'GET') return json(saved || { error: 'not found' }, saved ? 200 : 404);
    const body = request.postDataJSON();
    puts += 1;
    if (refuseSave) return json({ error: 'test newer revision' }, 409);
    if (saved && saved.rev !== body.rev) return json({ error: 'stale revision' }, 409);
    articles[id] = { ...body, id, rev: body.rev + 1, attached: false };
    return json(articles[id]);
  };
  const { context, page, srv } = await boot(browser, { viewport: { width, height: 900 }, routes });
  try {
    const agent = agentWindow(page, srv);
    const editor = page.locator('[data-writer-body]');
    const accept = agent.win.locator('[data-place-action]');
    const note = agent.win.locator('[data-place-note]').last();
    const saved = () => page.waitForFunction(() => document.querySelector('[data-sa-status]').textContent === 'Saved');
    const pickProject = () => page.locator('.desk-v1-agent-bar [data-bar-project]').selectOption('clayrune');
    const create = async (title) => {
      await agent.close();
      await page.evaluate(() => window.deskV1Nav('studio-create', { kind: 'article' }));
      await page.fill('[data-sa-topic]', title);
      await page.click('[data-sa-start]');
      await editor.waitFor();
      return page.getAttribute('[data-view="writer"]', 'data-item-id');
    };
    const open = async (id) => {
      await agent.close();
      await page.evaluate((itemId) => window.deskV1Nav('studio-create', { itemId }), id);
      await page.waitForSelector(`[data-view="writer"][data-item-id="${id}"]`);
    };
    const type = async (text) => {
      await agent.close();
      await editor.fill(text);
      await saved();
    };
    // A save is waiting (text just typed, its debounce running) without the text changing.
    const arm = () => page.evaluate(() => {
      document.querySelector('[data-writer-body]').dispatchEvent(new Event('input', { bubbles: true }));
    });
    const propose = (id) => (body) => {
      const proposal = { article_id: id, tab_id: body.context.tab_id, label: 'Draft', before: body.context.body, body: PROPOSED, status: 'proposed' };
      return { reply: 'Here is a proposed opening.', turn: { proposal }, fields: { proposal } };
    };

    const id = await create('Why local tools matter');
    await pickProject();

    // 1. No chat of its own.
    assert.equal(await page.locator('[data-sa-agent] textarea, [data-sa-agent] [data-chat-thread]').count(), 0);
    assert.equal(await page.locator('[data-sa-agent] [data-studio-model-host]').count(), 1, 'the Model row stays');

    // 2. A question changes nothing.
    await type(ORIGINAL);
    srv.reply = () => ({ reply: 'The opening is clear.' });
    const asked = await agent.send('is the opening clear?');
    assert.equal(asked.place.surface, 'article');
    assert.equal(asked.place.article, id);
    assert.deepEqual(asked.context, { tab_id: 'tab-draft', body: ORIGINAL });
    assert.equal(await accept.count(), 0);
    assert.equal(articles[id].tabs[0].body, ORIGINAL);

    // 3. A proposal waits for Accept, then Undo takes it back.
    srv.reply = propose(id);
    await agent.send('rewrite the opening');
    await accept.waitFor();
    assert.equal(await editor.textContent(), ORIGINAL, 'nothing changes before Accept');
    assert.equal(await agent.win.locator('[data-place-detail]').textContent(), PROPOSED);
    await page.screenshot({ path: resolve(shots, `proposal_${width}.png`) });
    const putsBefore = puts;
    await accept.click();
    await note.filter({ hasText: 'This text is in Draft.' }).waitFor();
    assert.equal(articles[id].tabs[0].body, PROPOSED);
    assert.equal(puts, putsBefore, 'Accept with nothing typed writes no article record back');
    assert.equal(await accept.count(), 0);
    await agent.close();
    await page.locator('#desk-v1-undo').click();
    await page.waitForFunction(() => document.querySelector('[data-writer-body]').textContent.startsWith('Original'));
    await saved();
    assert.equal(articles[id].tabs[0].body, ORIGINAL);
    assert.deepEqual(applies, ['accept', 'undo'], 'both went through the article applier');
    await agent.open();
    await note.filter({ hasText: 'Undone. Draft got its previous text back.' }).waitFor();
    assert.equal(await accept.count(), 0, 'an undone proposal is not offered again');

    // 4. Edited since: refused.
    await agent.send('rewrite the opening once more');
    await accept.waitFor();
    await type('Manual edits after asking');
    await agent.open();
    await accept.click();
    await note.filter({ hasText: 'The draft changed. Nothing was replaced' }).waitFor();
    assert.equal(await editor.textContent(), 'Manual edits after asking');

    // 5. The server refuses the save: the draft stays.
    await agent.send('rewrite it again');
    await accept.last().waitFor();
    refuseSave = true;
    await arm();
    await accept.last().click();
    await note.filter({ hasText: 'could not be saved' }).waitFor();
    refuseSave = false;
    assert.equal(await editor.textContent(), 'Manual edits after asking');
    assert.equal(articles[id].tabs[0].body, 'Manual edits after asking');

    // 5a. Storage recovers: pressing Accept again saves again, then applies. The failed
    // save left work unsaved, and that is tracked apart from the last request's result.
    const putsRefused = puts;
    await accept.last().click();
    await note.filter({ hasText: 'This text is in Draft.' }).waitFor();
    assert.ok(puts > putsRefused, 'Accept after a failed save sent the save again');
    assert.equal(articles[id].tabs[0].body, PROPOSED, 'and the proposal was applied');

    // 5b. A failing save still pending: the draft is locked, and text that reaches
    // the editor meanwhile is never thrown away.
    const SENTENCE = 'Manual edits after asking. A sentence typed while saving.';
    for (const failing of ['save', 'applier']) {
      await type('Manual edits after asking');
      await agent.send(`rewrite for a failing ${failing}`);
      await accept.last().waitFor();
      let release;
      const before = applies.length;
      // Hold the flush PUT, or let it through and hold the applier; then refuse it.
      const url = failing === 'save' ? `**/api/desk/studio/articles/${id}` : '**/api/desk/studio/articles/*/chat/*';
      if (failing === 'save') await arm();
      await page.route(url, async (route) => {
        await new Promise((r) => { release = r; });
        await route.fulfill({ status: 409, json: { error: `test ${failing} refused` } });
      }, { times: 1 });
      await accept.last().click();
      await page.waitForFunction(() => document.querySelector('[data-writer-body]').contentEditable === 'false');
      assert.equal(await page.locator('[data-writer-save]').isDisabled(), true);
      // Locked: keystrokes do not land. What gets past the lock stays.
      await page.evaluate((text) => {
        const el = document.querySelector('[data-writer-body]');
        el.textContent = text;
        el.dispatchEvent(new Event('input', { bubbles: true }));
      }, SENTENCE);
      while (!release) await page.waitForTimeout(20);
      release();
      await note.filter({ hasText: 'Nothing was replaced' }).waitFor();
      assert.equal(await editor.textContent(), SENTENCE, `${failing}: the sentence survives`);
      assert.equal(await editor.getAttribute('contenteditable'), 'true', 'unlocked once it settled');
      // The writer's own debounced save then stores it (a few tries: it runs 800 ms later).
      for (let i = 0; i < 100 && articles[id].tabs[0].body !== SENTENCE; i++) await page.waitForTimeout(50);
      assert.equal(articles[id].tabs[0].body, SENTENCE);
      await saved();
      assert.equal(applies.length, before, 'nothing was applied');
    }

    // 6. Another article is open: nothing to accept into.
    const other = await create('An unrelated draft');
    await agent.open();
    await accept.last().click();
    await note.filter({ hasText: 'Open that article to accept this.' }).waitFor();
    assert.equal(articles[other]?.tabs[0].body || '', '');

    // 7. A failed send keeps the text.
    await open(id);
    srv.reply = () => ({ status: 502, error: 'test model unavailable' });
    await agent.send('a request that fails');
    assert.equal(await agent.field.inputValue(), 'a request that fails');
    assert.equal(await editor.textContent(), SENTENCE);
    await agent.field.fill('');

    // 7b. Retry keeps the tab it was first sent from, and a saved message with the
    // same words from another tab does not swallow it.
    await page.evaluate((itemId) => {
      window.DeskV1StudioArticle.find(itemId).draft.tabs.push({ id: 'tab-two', label: 'Two', body: 'Second tab text.' });
      window.DeskV1StudioArticle.repaint(itemId);
    }, id);
    const first = await agent.send('tighten this');
    assert.equal(first.context.tab_id, 'tab-draft');
    await agent.close();
    await page.locator('[data-writer-tab]', { hasText: 'Two' }).click();
    srv.thread.push({ id: 'elsewhere-1', role: 'user', text: 'tighten this', place: { ...first.place, tab: 'tab-two' } });
    srv.reply = () => ({ reply: 'Tight already.' });
    await agent.open();
    const sentBefore = srv.posts.length;
    await agent.win.locator('[data-chat-send]', { hasText: 'Retry' }).click();
    await agent.win.locator('.desk-v1-agent-window-thread', { hasText: 'Tight already.' }).waitFor();
    assert.equal(srv.posts.length, sentBefore + 1, 'the retry was sent');
    assert.deepEqual(srv.posts.at(-1).context, { tab_id: 'tab-draft', body: SENTENCE });
    assert.equal(srv.posts.at(-1).place.tab, 'tab-draft');
    await agent.close();
    await page.locator('[data-writer-tab]', { hasText: 'Draft' }).click();

    // 8. After a reload the proposal is still there.
    srv.reply = propose(id);
    await agent.send('one more rewrite');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0);
    await page.evaluate(() => window.DeskV1StudioArticle.load());
    await open(id);
    await pickProject();
    await agent.open();
    await accept.last().waitFor();
    await accept.last().click();
    await note.filter({ hasText: 'This text is in Draft.' }).waitFor();
    assert.equal(articles[id].tabs[0].body, PROPOSED);
    assert.equal(applies.at(-1), 'accept');

    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    await page.screenshot({ path: resolve(shots, `accepted_${width}.png`) });
    assert.deepEqual(srv.oldChat, [], 'the old article chat is not called');
    assert.deepEqual(srv.errors.filter((m) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(m)), []);
    console.log(`PASS ${width}: no panel, question, proposal, Accept/Undo, stale, refused save, other article, failed send, reload`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try { await run(browser, 1440); await run(browser, 390); }
finally { await browser.close(); }
