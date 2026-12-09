#!/usr/bin/env node
/**
 * Desk campaign and the one Desk conversation (Ron 2026-12-08: "single agent that
 * walks with the user everywhere"). The campaign has no chat of its own any more;
 * what its box did is done in the Desk agent window. The server half (context,
 * saved suggestions, handoffs) is tests/test_desk_agent_chat.py.
 *
 *   1. No box     -> the live campaign has no conversation section, thread or field.
 *   2. Question   -> POSTs {place: campaign}; the field empties; nothing changes.
 *   3. Suggest    -> saved suggestions reach the page's copy, with the server's own line.
 *   4. Refused    -> the text is back in the field with the reason.
 *   5. Account    -> a saved account suggestion still reads on the campaign, with Connect;
 *                    a turn typed over the drawer replaces it and the drawer shows it.
 *   6. Sample     -> the demo campaign keeps its own box and sends nothing to a server.
 *   7. Materials  -> the campaign still says what its agent reads, and follows Add/Remove.
 *   8. Handoffs   -> a card for work handed on shows while the answer is out, after a
 *                    failed turn and after a reload; its result arrives by itself.
 *
 * RUN   cd tools/smoke && node desk-v1-campaign-chat.mjs
 */
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { agentFields, agentWindow, boot } from './_desk-one-agent.mjs';

const CAMPAIGN = 'camp-1';
const openCampaign = async (page, id = CAMPAIGN) => {
  await page.evaluate((campaignId) => window.deskV1Nav('campaign', { campaignId }), id);
  await page.waitForSelector(`[data-campaign-drawer="${id}"]`);
};

async function live(browser, viewport) {
  const { context, page, srv } = await boot(browser, {
    viewport,
    setup(workspace) {
      const camp = workspace.campaigns.find((row) => row.id === CAMPAIGN);
      camp.how = { ...camp.how, suggested: { where: { label: 'Clayrune on LinkedIn' } } };
    },
  });
  try {
    const chat = agentWindow(page, srv);
    await openCampaign(page);

    // 1. No chat of its own.
    const drawer = page.locator('[data-campaign-drawer]');
    assert.equal(await drawer.locator('textarea.desk-v1-posy-input, [data-chat-thread], .desk-v1-posy-box, [data-campaign-section="conversation"]').count(), 0);
    assert.equal(await agentFields(page), 1, 'one field to type in');

    // 5. The saved account suggestion.
    const where = drawer.locator('[data-campaign-preview="where"]');
    assert.match(await where.textContent(), /Suggested account: Clayrune on LinkedIn\./);
    assert.equal(await where.locator('[data-suggestion-connect]').count(), 1);

    // 2. A question.
    srv.reply = () => ({ reply: 'Post two failed because the account was signed out.' });
    const asked = await chat.send('why did post 2 fail?');
    assert.equal(asked.place.surface, 'campaign');
    assert.equal(asked.place.campaign_id, CAMPAIGN);
    assert.equal(asked.place.piece_id, null);
    assert.equal(await chat.field.inputValue(), '');
    await chat.win.getByText('Post two failed because the account was signed out.').waitFor();
    assert.equal(await chat.win.locator('[data-chat-suggested]').count(), 0);

    // 3. Suggestions saved by the server.
    const slot = { id: 'slot-agent-1', at: '2027-01-05T09:00:00Z', origin: 'agent', state: 'suggested' };
    srv.reply = () => ({
      reply: 'Tuesday morning reads best.',
      turn: { suggested: { summary: 'Suggested 1 time. Suggested posts and times are on Calendar Home.' } },
      fields: { campaign: { how: { suggested: {} }, when: { slots: [slot] }, suggestBlocker: null } },
    });
    await chat.send('suggest a time');
    await chat.win.locator('[data-chat-suggested]').getByText('Suggested 1 time.', { exact: false }).waitFor();
    assert.deepEqual(await page.evaluate((id) => window.DeskV1Store.state().campaigns.find((c) => c.id === id).when.slots.map((s) => s.id), CAMPAIGN), ['slot-agent-1']);

    // 5b. A replacement recommendation: the page marks the turn as the drawer's.
    srv.reply = (body) => ({
      reply: 'The company page fits better.',
      turn: { suggested: { summary: 'Suggested a placement.' } },
      fields: { campaign: { how: { suggested: body.place.drawer ? { where: { label: 'Clayrune company page' } } : {} }, when: { slots: [slot] }, suggestBlocker: null } },
    });
    const replaced = await chat.send('which account instead?');
    assert.equal(replaced.place.drawer, true);
    await where.filter({ hasText: 'Suggested account: Clayrune company page.' }).waitFor();
    assert.doesNotMatch(await where.textContent(), /Clayrune on LinkedIn/);
    assert.equal(await where.locator('[data-suggestion-connect]').count(), 1);

    // 4. A failed send.
    srv.reply = () => ({ status: 503, error: 'The model is busy.' });
    await chat.send('and a second one');
    assert.equal(await chat.field.inputValue(), 'and a second one');
    await chat.win.locator('[role="status"]').getByText('The model is busy.', { exact: false }).waitFor();

    assert.deepEqual(srv.oldChat, [], 'the old campaign chat is never read or written');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    assert.deepEqual(srv.errors, []);
    console.log(`ok ${viewport.width}: the campaign talks through the one Desk conversation`);
  } finally {
    await context.close();
  }
}

async function materials(browser, viewport) {
  let research = { web: true, project_read: true, toolless: false, label: 'Can search the web and read the project folder (read-only)' };
  const { context, page, srv } = await boot(browser, {
    viewport,
    setup(workspace) {
      Object.assign(workspace.projects.find((row) => row.id === 'clayrune').presence, { product_docs: null, product_materials: ['README.md'] });
    },
    routes(request, path, json, server) {
      if (path === '/api/desk/research-capabilities') return json(research);
      if (path === '/api/desk/presence/clayrune' && request.method() === 'PATCH') {
        const body = request.postDataJSON();
        if (body.product_docs?.some((p) => p.includes('..'))) return json({ error: 'use a path relative to the project folder, without ..' }, 400);
        const presence = server.workspace.projects.find((row) => row.id === 'clayrune').presence;
        return json(Object.assign(presence, body, { product_materials: body.product_docs ?? ['README.md'], product_materials_note: null }));
      }
      return undefined;
    },
  });
  try {
    const reads = page.locator('[data-campaign-drawer] [data-product-reads]');
    const says = (pattern) => reads.filter({ hasText: pattern }).waitFor();
    const open = async () => {
      await openCampaign(page);
      await page.locator('[data-campaign-drawer] [data-stop="how"]').click();
      await page.locator('[data-product-add]').waitFor({ state: 'attached' });
    };
    await open();
    await says(/^Reads: README\.md\. Can search the web/);
    await page.locator('.desk-v1-product-materials summary').click();
    const add = async (path) => {
      await page.locator('[data-product-path]').fill(path);
      await page.locator('[data-product-add] button').click();
    };
    await add('docs/LAUNCH_COPY.md');
    await says(/LAUNCH_COPY/);
    await add('../outside.md');
    await page.locator('[data-product-error]').filter({ hasText: /without/ }).waitFor();
    assert.match(await reads.textContent(), /LAUNCH_COPY/);
    await page.locator('[data-product-remove="1"]').click();
    await says(/^Reads: README\.md\. Can search/);
    await page.locator('[data-product-remove="0"]').click();
    await says(/No starting product materials/);
    research = { web: false, project_read: false, toolless: true, label: 'Toolless: qwen has no certified Desk read-only tool boundary' };
    await page.evaluate(() => window.deskV1Back());
    await open();
    await says(/Toolless: qwen/);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    assert.deepEqual(srv.errors, []);
    console.log(`ok ${viewport.width}: the campaign still says what its agent reads`);
  } finally {
    await context.close();
  }
}

async function handoffs(browser, viewport) {
  const { context, page, srv } = await boot(browser, { viewport });
  try {
    const chat = agentWindow(page, srv);
    await openCampaign(page);
    const card = (id) => chat.win.locator(`[data-dispatch-card="${id}"]`);
    const handed = (id, text) => ({ id: `d-${id}`, role: 'dispatch', agent: 'Dave', text,
      dispatch: { session_id: id, project_id: 'clayrune', agent: 'global:dave', status: 'dispatched', model: 'claude-haiku-5-5', effort: 'high' } });

    let release;
    srv.gate = new Promise((done) => { release = done; });
    srv.reply = () => ({ reply: 'Dave is reviewing the campaign.' });
    await chat.open();
    await chat.field.fill('Ask Dave to review this campaign');
    await chat.field.press('Enter');
    await chat.win.locator('[data-pending]').waitFor();
    srv.thread.push(handed('child-1', '<script>unsafe</script> Review the campaign'));
    await card('child-1').waitFor();                       // while the answer is still out
    assert.equal(await card('child-1').locator('a').getAttribute('href'), '?project=clayrune&session=child-1');
    assert.equal(await card('child-1').locator('small').textContent(), 'claude-haiku-5-5 · high effort');
    assert.equal(await card('child-1').locator('script').count(), 0);
    release();
    srv.gate = null;
    await chat.settled();
    assert.equal(await chat.win.locator('p[data-role="user"]').count(), 1, 'the sent message shows once');
    srv.later.push({ id: 'r-1', role: 'dispatch_result', agent: 'Dave', text: 'Review complete: clarify the audience.',
      dispatch: { session_id: 'child-1', project_id: 'clayrune', status: 'completed' } });
    await chat.win.getByText('Review complete: clarify the audience.').waitFor();
    assert.equal(srv.posts.length, 1, 'the result needed no second message');

    srv.reply = () => ({ status: 502, error: 'model failed after launch' });
    srv.thread.push(handed('child-2', 'Retained after model failure'));
    await chat.send('Start a second review');
    await card('child-2').waitFor();
    assert.equal(await chat.field.inputValue(), 'Start a second review');
    // The window's own resize handles stick out on purpose, so the cards are measured.
    assert.equal(await chat.win.evaluate((el) => [...el.querySelectorAll('[data-dispatch-card]')]
      .every((card) => card.getBoundingClientRect().right <= el.getBoundingClientRect().right && card.scrollWidth <= card.clientWidth + 1)), true, 'cards fit the window');

    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.waitForFunction(() => window.DeskV1Store?.state().campaigns.length > 0);
    await openCampaign(page);
    await chat.open();
    await card('child-2').waitFor();
    assert.equal(await card('child-1').count(), 2, 'receipt and result survive a reload');
    assert.deepEqual(srv.errors, []);
    console.log(`ok ${viewport.width}: handoff cards live in the Desk window`);
  } finally {
    await context.close();
  }
}

async function sample(browser) {
  const { context, page, srv } = await boot(browser, { live: false });
  try {
    await openCampaign(page);
    await page.waitForSelector('[data-campaign-drawer] .desk-v1-posy-box');
    assert.equal(srv.desk.length, 0, 'the sample Desk makes no /api/desk request');
    assert.deepEqual(srv.errors, []);
    console.log('ok sample: the demo campaign keeps its box');
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try {
  await live(browser, { width: 1440, height: 900 });
  await live(browser, { width: 390, height: 844 });
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    await materials(browser, viewport);
    await handoffs(browser, viewport);
  }
  await sample(browser);
} finally {
  await browser.close();
}
