#!/usr/bin/env node
// What the Desk agent did to the person's posts, under its reply: one line per action,
// Undo only on a done one, a failed or unknown or over-limit action named in words, and
// Undo calls the server once, repaints the line as undone and reloads the Desk. A composer
// already open on a changed post is warned. Desktop, tablet and a 390px phone.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const characters = [{ scope: 'global', name: 'claydo', agent_name: 'Dave', avatar: 'fig:guard' }];
const place = { surface: 'home', campaign_id: null, piece_id: null };
const shot = (page, name) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}-${name}.png` }) : null);
const acts = () => ({
  items: [
    { id: 'a1', verb: 'create_piece', status: 'applied', summary: 'started post "Friday launch"', target: { piece_id: 'p1' } },
    { id: 'a2', verb: 'set_time', status: 'applied', summary: 'set the time of "Friday launch"', target: { piece_id: 'p1' } },
    { id: 'a3', verb: 'set_text', status: 'failed', summary: 'set text', note: 'this post is approved or scheduled' },
    { id: 'a4', verb: 'set_title', status: 'undone', summary: 'renamed "Old"', target: { piece_id: 'p2' } },
    { id: 'a5', verb: 'create_campaign', status: 'applied', summary: 'started the campaign "Spring push" as a draft', target: { campaign_id: 'camp-new' } },
  ],
  unknown: ['publish'], not_run: 2,
});

async function run(width, height) {
  const phone = width <= 960;
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: phone, hasTouch: phone, timezoneId: 'America/Los_Angeles',
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(8000);
    const workspace = workspaceFromFixtures();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const undoCalls = [];
    let workspaceLoads = 0;
    const turn = { id: 'b', role: 'agent', agent: 'Dave', text: 'Started it for Friday.', place, acts: acts() };
    const threads = { 'global:claydo': [{ id: 'a', role: 'user', text: 'Add a post for Friday', place }, turn] };
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    await page.route('**/*', (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({ json: body, status });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      const avatar = path.match(/^\/api\/avatars\/(claydo|guard)$/)?.[1];
      if (avatar || path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp',
        body: readFileSync(resolve(root, avatar ? `assets/avatars/${avatar}.webp` : 'assets/claydo-idle.webp')) });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/characters') return json(characters);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') { workspaceLoads += 1; return json(workspace); }
      const undo = path.match(/^\/api\/desk\/projects\/clayrune\/chat\/b\/acts\/(a\d)\/undo$/);
      if (undo && request.method() === 'POST') {
        undoCalls.push({ act: undo[1], body: request.postDataJSON() });
        if (undo[1] === 'a2') return json({ error: 'this post changed since; undo the later changes first' }, 409);
        const item = turn.acts.items.find((i) => i.id === undo[1]);
        item.status = 'undone';
        return json({ acts: turn.acts, undone: item });
      }
      const presenceId = path.match(/^\/api\/desk\/presence\/([^/]+)$/)?.[1];
      const chatId = path.match(/^\/api\/desk\/projects\/([^/]+)\/chat(?:\/read)?$/)?.[1];
      const project = workspace.projects.find((entry) => entry.id === (chatId || presenceId));
      if (presenceId && request.method() === 'PATCH') return json(Object.assign(project.presence ||= {}, request.postDataJSON()));
      if (chatId) { const ref = project.presence.desk_agent; return json({ agent: { ref, name: 'Dave' }, thread: threads[ref] || [] }); }
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const bar = page.locator('.desk-v1-agent-bar');
    const chat = page.locator('.desk-v1-agent-window');
    const thread = chat.locator('.desk-v1-agent-window-thread');
    await bar.locator('[data-bar-project]').selectOption('clayrune');
    await bar.locator('[data-bar-latest]').filter({ hasText: 'Started it' }).waitFor();
    await page.locator('[data-modal-id="__desk"] > .modal-content > .modal-header .desk-v1-agent-button').click();
    await chat.waitFor();
    if (phone) {
      await chat.locator('[data-chat-expand]').click();
      await page.waitForFunction(() => document.querySelector('.desk-v1-agent-window').dataset.deskChatSheet === 'true');
    }

    const rows = thread.locator('[data-agent-act]');
    await rows.first().waitFor();
    assert.equal(await rows.count(), 7, 'five receipts, the unknown action and the over-limit line');
    const text = await thread.innerText();
    assert.match(text, /Done: Started post "Friday launch"\./);
    assert.match(text, /Not done: set text \(this post is approved or scheduled\)\./);
    assert.match(text, /Undone: Renamed "Old"\./);
    assert.match(text, /Done: Started the campaign "Spring push" as a draft\./);
    assert.match(text, /Not done, no such action: publish\./);
    assert.match(text, /2 more were not run: the limit is 8 changes a message/);
    assert.equal(await thread.locator('[data-agent-act-undo]').count(), 3, 'Undo only on the three that were done');
    const undoButton = thread.locator('[data-agent-act-undo="a1"]');
    const box = await undoButton.boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= width, 'Undo is inside the screen');
    if (phone) assert.ok(box.height >= 44, `Undo touch target ${box.height}`);

    await shot(page, `${width}`);
    // A refused undo says why and keeps the button.
    const before = workspaceLoads;
    await thread.locator('[data-agent-act-undo="a2"]').click();
    await thread.locator('[data-act-error]').waitFor();
    assert.match(await thread.locator('[data-act-error]').innerText(), /changed since/);
    assert.equal(await thread.locator('[data-agent-act-undo="a2"]').isEnabled(), true);
    assert.equal(workspaceLoads, before, 'a refused undo reloads nothing');

    // A good undo: the line reads Undone, its button goes, the Desk is reloaded once.
    await undoButton.click();
    await thread.locator('[data-agent-act="undone"]').nth(1).waitFor();
    assert.equal(await thread.locator('[data-agent-act-undo="a1"]').count(), 0);
    assert.deepEqual(undoCalls.map((c) => c.act), ['a2', 'a1']);
    assert.deepEqual(undoCalls[1].body, { agent_ref: 'global:claydo' });
    await page.waitForTimeout(300);
    assert.equal(workspaceLoads, before + 1, 'the Desk was reloaded once after the undo');

    // A campaign receipt undoes the same way: the line reads Undone, no button, one reload.
    const campaignUndo = thread.locator('[data-agent-act-undo="a5"]');
    const campaignBox = await campaignUndo.boundingBox();
    assert.ok(campaignBox.x >= 0 && campaignBox.x + campaignBox.width <= width, 'the campaign Undo is inside the screen');
    if (phone) assert.ok(campaignBox.height >= 44, `campaign Undo touch target ${campaignBox.height}`);
    await campaignUndo.click();
    await thread.locator('[data-agent-act="undone"]').nth(2).waitFor();
    assert.equal(await thread.locator('[data-agent-act-undo="a5"]').count(), 0);
    assert.match(await thread.innerText(), /Undone: Started the campaign "Spring push" as a draft\./);
    assert.deepEqual(undoCalls.map((c) => c.act), ['a2', 'a1', 'a5']);
    assert.deepEqual(undoCalls[2].body, { agent_ref: 'global:claydo' });
    await page.waitForTimeout(300);
    assert.equal(workspaceLoads, before + 2, 'the Desk was reloaded once after the campaign undo');

    // A composer open on a changed post is warned, once.
    const reloads = workspaceLoads;
    await page.evaluate(() => {
      const root = document.createElement('section');
      root.dataset.composerFamily = 'p1';
      document.body.append(root);
      const response = { turns: [{ role: 'agent', acts: { items: [{ id: 'a1', status: 'applied', summary: 'x', target: { piece_id: 'p1' } }] } }] };
      window.DeskV1AgentActions.receive({}, response);
      window.DeskV1AgentActions.receive({}, response);
    });
    assert.equal(await page.locator('[data-composer-family="p1"] [data-agent-changed]').count(), 1);
    await page.waitForTimeout(300);
    assert.ok(workspaceLoads > reloads, 'a changed post reloads the Desk');
    // A campaign-only receipt reloads the Desk and warns no composer (it names no post).
    const campaignReloads = workspaceLoads;
    await page.evaluate(() => window.DeskV1AgentActions.receive({}, { turns: [{ role: 'agent', acts: { items: [{ id: 'a1', status: 'applied', summary: 'x', target: { campaign_id: 'camp-new' } }] } }] }));
    await page.waitForTimeout(300);
    assert.ok(workspaceLoads > campaignReloads, 'a changed campaign reloads the Desk');
    assert.equal(await page.locator('[data-composer-family="p1"] [data-agent-changed]').count(), 1, 'no second warning');
    // A reply with nothing done reloads nothing and warns nothing.
    const quiet = workspaceLoads;
    await page.evaluate(() => window.DeskV1AgentActions.receive({}, { turns: [{ role: 'agent', acts: { items: [{ id: 'a1', status: 'failed', summary: 'x' }] } }] }));
    await page.waitForTimeout(200);
    assert.equal(workspaceLoads, quiet);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: receipts, Undo only on done ones (post and campaign), refusal shown, undo repaints and reloads once, composer warned, no page errors`);
  } finally {
    await context.close();
  }
}

await run(1440, 900);
await run(900, 1000);
await run(390, 844);
