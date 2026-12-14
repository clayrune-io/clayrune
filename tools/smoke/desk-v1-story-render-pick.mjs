#!/usr/bin/env node
/**
 * "Why won't this render?" asked of the Desk agent beside a storyboard (Ron
 * 2026-12-13). A fake server stands in for /api/desk/* (the server half is pinned
 * by tests/test_desk_story_render_panel.py); what is under test is what the page
 * sends of the render panel and what a `render_pick` reply does to it.
 *
 *   1. Panel  -> the message carries the pick, the selected scene ids and the words
 *                of the refused price check.
 *   2. Pick   -> the reply's model lands in the panel, which reprices; no render is
 *                ever posted; the line under the reply says the price.
 *   3. Cannot -> a pick the panel does not have is reported failed; nothing moves.
 *
 * RUN   cd tools/smoke && node desk-v1-story-render-pick.mjs
 */
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { agentWindow, boot } from './_desk-one-agent.mjs';

const NOTAKE = 'scene 2 (Scene 2) cannot use this picture: Higgsfield has not supplied a usable picture contract for this model';
const model = (id, label) => ({ model_id: id, label, kind: 'video', inputs: {}, aspect_ratios: ['16:9', '9:16'] });
const ENGINES = [
  { id: 'higgsfield_mcp', label: 'Higgsfield', currency: 'credits', connected: { ready: true }, models: [model('seedance_2_5', 'Seedance 2.5')] },
  { id: 'google', label: 'Google', currency: 'usd', connected: { ready: true }, models: [model('veo-fast', 'Veo 3.1 Fast')] },
];
const scenes = [1, 2, 3].map((n) => ({ id: `s${n}`, label: `Scene ${n}`, line: `Line ${n}.`, duration_sec: 8, picture: null, edited: false }));
const LINE = 'Render model set to Google: Veo 3.1 Fast. Price for 2 scenes: $1.60. You confirm it when you press Render; nothing has been rendered or spent.';

async function run(browser, viewport) {
  const seen = { estimates: [], renders: 0, boards: {} };
  const { context, page, srv } = await boot(browser, {
    viewport,
    routes(request, path, json) {
      const method = request.method();
      if (path === '/api/desk/studio/storyboards') return json({ storyboards: [] });
      if (path === '/api/desk/storyboard/generate') return json({ agent: null, mode: 'board', scenes });
      if (path === '/api/desk/engines') return json({ engines: ENGINES });
      if (path === '/api/desk/engines/render/estimate') {
        const body = request.postDataJSON();
        seen.estimates.push(body);
        if (body.engine_id === 'higgsfield_mcp') return json({ error: NOTAKE, code: 'invalid_input', problems: [NOTAKE] }, 400);
        return json({ estimate: { usd: 0.8 * (body.scene_ids?.length || 3) }, plan: { clips: 3 }, refusal: null });
      }
      if (path === '/api/desk/engines/renders') {
        if (method === 'POST') { seen.renders += 1; return json({ error: 'the agent must never start a render' }, 500); }
        return json({ render: null });
      }
      const board = path.match(/^\/api\/desk\/(pieces|studio)\/([^/]+)\/storyboard$/);
      if (board) {
        const key = `${board[1]}:${board[2]}`;
        seen.boards[key] ||= { rev: 0, scenes: [], pending_edits: [], title: '', story: '' };
        if (method === 'PUT') seen.boards[key] = { ...seen.boards[key], ...request.postDataJSON(), rev: seen.boards[key].rev + 1 };
        return json(seen.boards[key]);
      }
      return undefined;
    },
  });
  try {
    await page.evaluate(() => window.deskV1Nav('studio-create', { kind: 'video' }));
    await page.waitForSelector('[data-sb-story]:not([disabled])');
    await page.fill('[data-sb-story]', 'A developer day.');
    await page.waitForTimeout(900);
    await page.locator('[data-story-make]').click();
    await page.waitForSelector('[data-storyboard] [data-scene-id="s3"]');
    await page.locator('.desk-v1-agent-bar [data-bar-project]').selectOption('clayrune');
    const engineSelect = page.locator('[data-eng-panel] [data-eng-engine]');
    const modelSelect = page.locator('[data-eng-panel] [data-eng-model]');
    await engineSelect.selectOption('higgsfield_mcp');
    await page.waitForSelector('[data-eng-estimate][data-state="refused"]');
    await page.locator('[data-scene-id="s2"] [data-scene-render-select]').check();
    await page.locator('[data-scene-id="s3"] [data-scene-render-select]').check();
    await page.waitForFunction(() => document.querySelector('[data-scene-render-toolbar]')?.textContent.includes('usable picture'));
    const chat = agentWindow(page, srv);
    const note = chat.win.locator('[data-place-note]').last();

    // 1 + 2. The question carries the panel; the reply moves the pick.
    srv.reply = () => ({
      reply: 'Scene 2 has a picture Seedance cannot take. Veo Fast can render it.',
      turn: { outcome: { kind: 'change', status: 'proposed', summary: LINE } },
      fields: { render_pick: { engine_id: 'google', model_id: 'veo-fast' }, outcome: { kind: 'change', status: 'proposed', summary: LINE } },
    });
    const sent = await chat.send("why won't this render? use whatever can");
    assert.equal(sent.context.render.engine_id, 'higgsfield_mcp');
    assert.equal(sent.context.render.model_id, 'seedance_2_5');
    assert.deepEqual(sent.context.render.selected, ['s2', 's3']);
    assert.match(sent.context.render.shown, /usable picture contract/);
    await note.filter({ hasText: 'Price for 2 scenes: $1.60' }).waitFor();
    assert.equal(await engineSelect.inputValue(), 'google');
    assert.equal(await modelSelect.inputValue(), 'veo-fast');
    await page.waitForSelector('[data-eng-estimate][data-state="ok"]');
    assert.equal(seen.estimates.at(-1).model_id, 'veo-fast', 'the panel priced the new pick');
    assert.equal(srv.thread.at(-1).outcome.status, 'applied');

    // 3. A model the panel does not have is not applied, and says so.
    srv.reply = () => ({
      reply: 'Switching.',
      turn: { outcome: { kind: 'change', status: 'proposed', summary: 'x' } },
      fields: { render_pick: { engine_id: 'google', model_id: 'nope' }, outcome: { kind: 'change', status: 'proposed', summary: 'x' } },
    });
    await chat.send('use the other one');
    await note.filter({ hasText: 'cannot take that model' }).waitFor();
    assert.equal(await modelSelect.inputValue(), 'veo-fast');
    assert.equal(srv.thread.at(-1).outcome.status, 'failed');

    assert.equal(seen.renders, 0, 'nothing was ever rendered');
    assert.deepEqual(srv.errors, []);
    console.log(`PASS ${viewport.width}`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) await run(browser, viewport);
} finally {
  await browser.close();
}
