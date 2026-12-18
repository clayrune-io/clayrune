#!/usr/bin/env node
// The real Desk SPA against the B1 HTTP contract and the existing presence write.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const chatPath = '/api/desk/projects/clayrune/chat';
const presencePath = '/api/desk/presence/clayrune';
const bar = '.desk-v1-agent-bar';
const piece = 'fam-30-testers';
const characters = [
  { scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' },
  { scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' },
  { scope: 'global', name: 'unhired', agent_name: 'Unhired' },
];
const place = (surface, campaign_id = null, piece_id = null) => ({ surface, campaign_id, piece_id });

async function checkWidth(width, height) {
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: width === 390, hasTouch: width === 390,
  });
  try {
    const page = context.pages()[0];
    const workspace = workspaceFromFixtures();
    workspace.pieces.find((row) => row.id === piece).versions = [];
    const project = workspace.projects[0];
    const agent = () => {
      const ref = project.presence.desk_agent;
      return { ref, name: characters.find((rec) => `global:${rec.name}` === ref).agent_name };
    };
    const threads = new Map([['global:claydo', [
      { id: 'initial', role: 'agent', agent: 'Claydo', text: 'I can help plan your next campaign.', place: place('home') },
    ]], ['global:dave', [
      { id: 'dave-first', role: 'agent', agent: 'Dave', text: 'Dave’s earlier reply.', place: place('studio') },
    ]]]);
    const posts = [], picks = [], errors = [];
    let failure, refuseRead = false;
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/*', async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({ json: body, status });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      const avatar = path.match(/^\/api\/avatars\/(claydo|guard)$/)?.[1];
      if (avatar || path === '/assets/claydo-idle.webp') {
        const asset = avatar ? `assets/avatars/${avatar}.webp` : 'assets/claydo-idle.webp';
        return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, asset)) });
      }
      if (path === '/api/config') return json({ desk_v1_live: true });
      if (path === '/api/characters') return json(characters);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === presencePath && request.method() === 'PATCH') {
        const body = request.postDataJSON();
        picks.push(body);
        Object.assign(project.presence, body);
        return json(project.presence);
      }
      if (path === chatPath || path === `${chatPath}/read`) {
        const selected = agent();
        const thread = threads.get(selected.ref);
        if (path.endsWith('/read')) {
          assert.equal(request.method(), 'POST');
          if (refuseRead) return json({ error: 'human_only', message: 'Agent and unattended callers are refused.' }, 403);
          return json({ agent: selected, thread });
        }
        const body = request.postDataJSON();
        posts.push(body);
        assert.equal(body.agent_ref, selected.ref);
        await new Promise((resume) => setTimeout(resume, 175));
        if (failure) {
          const { status, error, saved } = failure;
          failure = null;
          if (saved) thread.push({ id: `user-${posts.length}`, role: 'user', text: body.message, place: body.place });
          return json({ error }, status);
        }
        const turns = [
          { id: `user-${posts.length}`, role: 'user', text: body.message, place: body.place },
          { id: `agent-${posts.length}`, role: 'agent', agent: selected.name,
            text: `Reply from ${selected.name} on ${body.place.surface}.`, place: body.place },
        ];
        thread.push(...turns);
        return json({ agent: selected, turns });
      }
      if (path === '/api/desk/library/folders') return json({ folders: [{ id: 'art', title: 'Product photos', files: 0, items: [] }] });
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const row = page.locator(bar);
    const latest = row.locator('[data-bar-latest]');
    const form = row.locator('form');
    const input = form.getByRole('textbox');
    const send = form.locator('[data-bar-send]');
    const status = row.getByRole('status');
    const nav = (route, params = {}) => page.evaluate(([key, args]) => window.deskV1Nav(key, args), [route, params]);
    const aboveBar = async (selector) => {
      const popup = page.locator(selector);
      await popup.waitFor({ state: 'visible' });
      await page.waitForFunction(([popupSelector, barSelector]) => {
        const panel = document.querySelector(popupSelector).getBoundingClientRect();
        const dock = document.querySelector(barSelector).getBoundingClientRect();
        return panel.bottom <= dock.top + 1;
      }, [selector, bar], { timeout: 3000 });
    };
    const shot = async (surface) => {
      if (!process.env.MC_DESK_BAR_SCREENSHOTS) return;
      const dir = resolve(root, 'docs/desk_v1/screens');
      mkdirSync(dir, { recursive: true });
      await page.screenshot({ path: resolve(dir, `agent-bar-${surface}-${width}.png`), animations: 'disabled' });
    };
    const type = async (message, byEnter = false) => {
      // On phones the field is not read-only during a send (MC-1273), it just ignores edits, so
      // fill() no longer waits for the send to finish on its own.
      await status.filter({ hasText: 'Sending…' }).waitFor({ state: 'detached' });
      await input.fill(message);
      if (byEnter) await input.press('Enter');
      else await send.click();
    };
    const reply = (surface, name = 'Claydo') => latest.filter({ hasText: `Reply from ${name} on ${surface}.` }).waitFor();

    await row.locator('[data-bar-project]').selectOption('engulfing_scanner');
    await row.getByRole('button', { name: 'Choose an agent' }).waitFor();
    assert.equal(await form.isVisible(), false);
    await row.locator('[data-bar-project]').selectOption('clayrune');
    await latest.filter({ hasText: 'I can help plan your next campaign.' }).waitFor();
    const box = await row.boundingBox();
    await page.waitForFunction(() => document.querySelector('[data-bar-face] img')?.naturalWidth > 0);
    await aboveBar('#desk-v1-body');
    if (width === 390) assert.ok(Math.abs(box.y + box.height - height) <= 1, JSON.stringify(box));
    await shot('home');
    await type('Plan a post');
    await status.filter({ hasText: 'Sending…' }).waitFor();
    await reply('home');
    assert.deepEqual(posts.at(-1), { agent_ref: 'global:claydo', message: 'Plan a post', place: place('home') });

    for (const [route, params, expected, rendered] of [
      ['home', {}, place('home'), '#desk-v1-body > .desk-v1-calendar-home'],
      // A message typed over the drawer says so: only that turn may save an account recommendation.
      ['campaign', { campaignId: 'camp-1' }, { ...place('campaign', 'camp-1'), drawer: true }, '[data-campaign-drawer]'],
      ['composer', { campaignId: 'camp-1', familyId: piece }, place('composer', 'camp-1', piece), '[data-composer]'],
      ['studio', {}, place('studio'), '.desk-v1-studio'],
    ]) {
      await nav(route, params);
      await page.locator(rendered).first().waitFor();
      await aboveBar('#desk-v1-body');
      const bounds = await row.boundingBox();
      assert.equal(bounds.x, box.x, route);
      assert.equal(bounds.width, box.width, route);
      assert.ok(Math.abs(bounds.y + bounds.height - box.y - box.height) <= 1, route + ' stays pinned');
      if (route === 'composer') {
        await aboveBar('[data-composer-review]');
        const addMedia = page.locator('[data-composer-add-media]');
        await addMedia.click();
        await aboveBar('dialog[data-composer-media-picker][open]');
        await page.locator('[data-cm-close]').click();
      }
      await type(`Question on ${route}`, route === 'composer');
      await reply(expected.surface);
      assert.deepEqual(posts.at(-1).place, expected);
      if (route === 'campaign') await shot('campaign');
    }

    assert.equal(await row.getByRole('region', { name: 'Conversation history', includeHidden: true }).count(), 0);

    await row.getByRole('button', { name: 'Change Desk agent' }).click();
    await aboveBar('.desk-v1-agent-bar-picker [role=listbox]');
    assert.equal(await page.getByRole('option', { name: 'Unhired' }).count(), 0);
    await page.getByRole('option', { name: 'Dave' }).click();
    await latest.filter({ hasText: 'Dave’s earlier reply.' }).waitFor();
    assert.deepEqual(picks, [{ desk_agent: 'global:dave' }]);

    failure = { status: 502, error: 'The engine is unavailable.' };
    await type('Try again');
    await status.filter({ hasText: 'Message failed. The engine is unavailable.' }).waitFor();
    await send.filter({ hasText: 'Retry' }).click();
    await reply('studio', 'Dave');
    assert.deepEqual(posts.at(-1), posts.at(-2));

    failure = { status: 502, error: 'Reply unavailable after dispatch.', saved: true };
    await type('Keep the recorded message');
    await status.filter({ hasText: 'Message failed. Reply unavailable after dispatch.' }).waitFor();
    const priorCount = posts.length;
    await send.filter({ hasText: 'Retry' }).click();
    await status.filter({ hasText: 'Your message was saved.' }).waitFor();
    assert.equal(posts.length, priorCount);

    failure = { status: 403, error: 'Only a human-typed Desk message can start a turn.' };
    await type('Refuse this');
    await status.filter({ hasText: 'Message refused. Only a human-typed Desk message' }).waitFor();
    assert.equal(await input.inputValue(), 'Refuse this');

    if (width === 390) {
      await input.focus();
      // Drive the same measured height that the app's mobile viewport bridge sets.
      await page.evaluate(() => document.documentElement.style.setProperty('--mc-app-vh', '470px'));
      await page.waitForFunction((selector) => document.querySelector(selector).getBoundingClientRect().bottom <= 471, bar);
      assert.equal(await input.evaluate((node) => document.activeElement === node), true);
      assert.ok((await send.boundingBox()).y < 470);
      await type('Question above the keyboard');
      await reply('studio', 'Dave');
      await page.evaluate((size) => document.documentElement.style.setProperty('--mc-app-vh', `${size}px`), height);
    }

    await page.locator('[data-lf-open]').click();
    await aboveBar('.desk-fe-overlay > .desk-v1-popup-window');
    await type('What belongs in this folder?');
    await reply('library', 'Dave');
    assert.deepEqual(posts.at(-1).place, place('library'));
    await page.locator('.desk-fe-overlay [data-studio-lib-back]').click();

    for (const [route, params, expected, rendered] of [
      ['piece', { campaignId: 'camp-1', familyId: piece }, place('piece', 'camp-1', piece), '.desk-v1-piece'],
      ['storyboard', { campaignId: 'camp-1', familyId: 'fam-install-video' },
        { ...place('storyboard', 'camp-1', 'fam-install-video'), board: { kind: 'piece', id: 'fam-install-video' }, scene: null }, '#desk-v1-crumb'],
      ['studio-create', { kind: 'article' }, place('article', 'camp-1'), '[data-sa-campaign]'],
      ['connections', {}, place('connections'), '#desk-v1-crumb'],
    ]) {
      await nav(route, params);
      await page.locator(rendered).first().waitFor();
      if (expected.surface === 'article') await page.locator('[data-sa-campaign]').selectOption('camp-1');
      await type(`Question on ${expected.surface}`);
      await reply(expected.surface, 'Dave');
      assert.deepEqual(posts.at(-1).place, expected);
    }

    refuseRead = true;
    await nav('home');
    await row.locator('[data-bar-project]').selectOption('engulfing_scanner');
    await row.locator('[data-bar-project]').selectOption('clayrune');
    const sentence = 'This conversation can only be opened from the Clayrune dashboard.';
    await status.filter({ hasText: sentence }).waitFor();
    assert.equal(await status.textContent(), sentence);
    assert.doesNotMatch(await row.innerText(), /human_only/);
    refuseRead = false;
    await row.locator('[data-bar-read]').click();
    await latest.filter({ hasText: 'Reply from Dave on connections.' }).waitFor();

    const fontBefore = await input.evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
    await page.evaluate(() => window.applyModalZoom(document.querySelector('[data-modal-id="__desk"]'), 19));
    const fontAfter = await input.evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
    assert.ok(Math.abs(fontAfter / fontBefore - 19 / 13) < 0.001);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: fixed shell row, popup clearance, B1 place and replies, picker, zoom, retry, refusal${width === 390 ? ', keyboard-height layout' : ''}.`);
  } finally {
    await context.close();
  }
}

await checkWidth(1440, 950);
await checkWidth(390, 844);
