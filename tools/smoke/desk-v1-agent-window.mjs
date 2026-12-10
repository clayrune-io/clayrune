#!/usr/bin/env node
// Real Desk routes against an isolated workspace and the B1 HTTP contract.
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
const ask = '.desk-v1-agent-button';
const chat = '.desk-v1-agent-window';
const bar = '.desk-v1-agent-bar';
const title = 'A morning on the Floor';
const characters = [
  { scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' },
  { scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' },
  { scope: 'project', name: 'quill', agent_name: 'Quill', avatar: 'fig:guard' },
];
const place = (surface, campaign_id = null, piece_id = null) => ({ surface, campaign_id, piece_id });

async function run(width, height) {
  const phone = width === 390;
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: phone, hasTouch: phone, timezoneId: 'America/Los_Angeles',
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(8000);
    const workspace = workspaceFromFixtures();
    const localProject = workspace.projects.find((row) => row.id === 'engulfing_scanner');
    localProject.roster = ['project:quill'];
    const campaign = workspace.campaigns.find((row) => row.id === 'camp-1');
    campaign.plan.end = { date: '2026-12-31' };
    campaign.startedAt = '2026-11-08T12:00:00-08:00';
    campaign.approval = null;
    const post = { id: 'b3-post', campaignId: campaign.id, kind: 'post', title, body: 'A morning on the Floor.', assets: [],
      versions: [
        { id: 'b3-review', channelId: 'ch-x-ron', state: 'needs_review', publishAt: '2026-12-07T12:00:00-08:00', body: 'A morning on the Floor.', revision: 1 },
        { id: 'b3-held', channelId: 'ch-blog', state: 'held', publishAt: '2026-12-07T12:00:00-08:00', body: 'A morning on the Floor.', revision: 1 },
      ] };
    const late = { ...post, id: 'b3-late', title: 'A calendar card with a title that is long enough to wrap several times',
      versions: [{ ...post.versions[0], id: 'b3-time-passed', state: 'drafting', publishAt: '2026-12-06T12:00:00-08:00' }] };
    const undated = { ...post, id: 'b3-undated', title: 'An idea for next week', versions: [] };
    workspace.pieces.unshift(post, late, undated);
    const threads = {
      'global:claydo': [
        { id: 'initial', role: 'agent', agent: 'Claydo', text: 'I can help plan your next campaign.', place: place('home') },
        { id: 'studio', role: 'agent', agent: 'Claydo', text: 'We can work on the video here.', place: place('studio') },
      ],
      'global:dave': [{ id: 'dave', role: 'agent', agent: 'Dave', text: 'What would you like to plan?', place: place('home') }],
      'project:quill': [],
    };
    const posts = [], errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    await page.route('**/*', (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      const avatar = path.match(/^\/api\/avatars\/(claydo|guard)$/)?.[1];
      if (avatar || path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp',
        body: readFileSync(resolve(root, avatar ? `assets/avatars/${avatar}.webp` : 'assets/claydo-idle.webp')) });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/characters') return json(characters.filter((entry) =>
        entry.scope === 'global' || url.searchParams.get('project_id') === localProject.id));
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      const presenceId = path.match(/^\/api\/desk\/presence\/([^/]+)$/)?.[1];
      const chatId = path.match(/^\/api\/desk\/projects\/([^/]+)\/chat(?:\/read)?$/)?.[1];
      const project = workspace.projects.find((entry) => entry.id === (chatId || presenceId));
      if (presenceId && request.method() === 'PATCH') return json(Object.assign(project.presence ||= {}, request.postDataJSON()));
      if (chatId) {
        const ref = project.presence.desk_agent;
        const agent = { ref, name: characters.find((entry) => `${entry.scope}:${entry.name}` === ref).agent_name };
        const thread = threads[ref];
        if (path.endsWith('/read')) return json({ agent, thread });
        const body = request.postDataJSON();
        posts.push(body);
        assert.equal(body.agent_ref, ref);
        const turns = [
          { id: `user-${posts.length}`, role: 'user', text: body.message, place: body.place },
          { id: `reply-${posts.length}`, role: 'agent', agent: agent.name, text: `Reply to ${body.message}`, place: body.place },
        ];
        thread.push(...turns);
        return json({ agent, turns });
      }
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    const popup = page.locator(chat);
    const row = page.locator(bar);
    const header = page.locator(`[data-modal-id="__desk"] > .modal-content > .modal-header > ${ask}`);
    const message = popup.locator('[data-chat-input]');
    const latest = row.locator('[data-bar-latest]');
    const history = popup.getByRole('region', { name: 'Conversation history' });
    const nav = (route, params = {}) => page.evaluate(([key, args]) => window.deskV1Nav(key, args), [route, params]);
    const close = async () => {
      await popup.getByRole('button', { name: 'Close Desk chat' }).click();
      await popup.waitFor({ state: 'hidden' });
      assert.equal(await row.isVisible(), true);
    };
    const bounds = async ({ attached = true, action = '' } = {}) => {
      const valid = ({ chat, bar, attached, action }) => {
        const rect = document.querySelector(chat)?.getBoundingClientRect();
        const dock = document.querySelector(bar)?.getBoundingClientRect();
        if (!rect?.height || rect.left < -1 || rect.right > innerWidth + 1 || rect.top < -1 || rect.bottom > dock.top + 1
          || (attached && Math.abs(rect.bottom - dock.top) > 1)) return false;
        return [...document.querySelectorAll(action || ':not(*)')].every((node) => {
          const r = node.getBoundingClientRect();
          return !r.width || rect.right <= r.left || rect.left >= r.right || rect.bottom <= r.top || rect.top >= r.bottom;
        });
      };
      try {
        await page.waitForFunction(valid, { chat, bar, attached, action }, { timeout: 3000 });
      } catch (error) {
        console.dir(await page.evaluate(({ chat, bar, action }) => [chat, bar, '#desk-v1-body', action].filter(Boolean)
          .map((selector) => [selector, [...document.querySelectorAll(selector)].map((node) => node.getBoundingClientRect().toJSON())]),
        { chat, bar, action }), { depth: 4 });
        throw error;
      }
    };
    const open = async (button, name = 'Claydo') => {
      await page.mouse.move(0, 0);
      await button.waitFor();
      assert.equal(await button.getAttribute('aria-label'), `Ask ${name}`);
      assert.equal(await button.locator('.desk-v1-agent-button-face img').count(), 1);
      assert.match(await button.evaluate((node) => getComputedStyle(node).backgroundColor),
        /^rgb\(114, 84, 168\)$|^color\(srgb 0\.388941 0\.286588 0\.573177\)$/);
      const count = posts.length;
      await button.click();
      await popup.waitFor();
      await bounds();
      assert.equal(posts.length, count);
    };
    // One Ask per screen: any other visible one sits on an item and names it.
    const oneAsk = async (where) => {
      await header.waitFor();
      assert.deepEqual(await page.locator(`${ask}:not([data-ask-surface])`).filter({ visible: true })
        .evaluateAll((nodes) => nodes.map((node) => node.parentElement.classList.contains('modal-header'))), [true], where);
    };
    const shot = (surface) => page.screenshot({
      path: resolve(root, `docs/desk_v1/screens/agent-window-${surface}-${width}.png`), animations: 'disabled',
    });

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await header.click();
    await page.getByRole('listbox', { name: 'Project for this conversation' }).waitFor();
    await page.keyboard.press('Escape');
    await row.locator('[data-bar-project]').selectOption('engulfing_scanner');
    assert.equal(await header.getAttribute('aria-label'), 'Ask the Desk agent');
    await header.click();
    await page.getByRole('listbox', { name: 'Desk agent' }).waitFor();
    await page.getByRole('option', { name: 'Quill' }).click();
    await popup.getByText('Quill', { exact: true }).waitFor();
    assert.equal(await header.getAttribute('aria-label'), 'Ask Quill');
    await close();
    await row.locator('[data-bar-project]').selectOption('clayrune');
    await latest.filter({ hasText: 'We can work on the video here.' }).waitFor();
    await oneAsk('home');
    await open(header);
    const box = await popup.boundingBox();
    assert.equal(box.width, phone ? width : 420);
    assert.ok(Math.abs(box.height - height * (phone ? .55 : .58)) <= 1);
    assert.equal(await popup.locator('.desk-v1-agent-window-content').evaluate((node) => getComputedStyle(node).animationDuration), '0.2s');
    await history.getByText('Now on: Studio', { exact: true }).waitFor();
    // The saved places, then a closing line for the screen the person is on now.
    assert.deepEqual(await history.locator('.desk-v1-agent-window-place').allTextContents(),
      ['Now on: Desk', 'Now on: Studio', 'Now on: Desk']);
    assert.equal(await row.locator('form').isVisible(), false);
    assert.equal(await message.evaluate((node) => node === document.activeElement), true);
    await bounds({ action: '[data-home-new-post=""]' });
    await shot('home');
    await close();

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await latest.click();
    await popup.waitFor();
    assert.equal(await popup.locator('.desk-v1-agent-window-content').evaluate((node) => getComputedStyle(node).animationName), 'none');
    await close();
    await row.locator('[data-bar-face]').click();
    await bounds();
    await close();
    await row.locator('[data-bar-message]').fill('Plan a post from the bar');
    await row.locator('[data-bar-send]').click();
    await latest.filter({ hasText: 'Reply to Plan a post from the bar' }).waitFor();
    await open(header);
    await history.getByText(/Plan a post from the bar/).first().waitFor();
    await close();

    const card = page.locator(`[data-home-post="${post.id}"] ${ask}`).first();
    await open(card);
    await popup.getByText(`About: ${title}`, { exact: true }).waitFor();
    await message.fill('Tell me about this post');
    await message.press('Enter');
    await history.getByText('Reply to Tell me about this post', { exact: false }).waitFor();
    // On a phone the bar's row steps aside while the chat is open (no two agent rows); the line is still updated.
    await latest.filter({ hasText: 'Reply to Tell me about this post' }).waitFor({ state: phone ? 'attached' : 'visible' });
    assert.deepEqual(posts.at(-1).place, place('piece', campaign.id, post.id));
    assert.equal(await popup.locator('[data-chat-about]').isVisible(), false);
    await close();
    if (phone) await page.locator('[data-home-tray-sheet]').click();
    await oneAsk('unscheduled tray');
    await open(page.locator(`[data-home-tray-post="${undated.id}"] ${ask}`));
    await popup.getByText(`About: ${undated.title}`, { exact: true }).waitFor();
    await popup.getByRole('button', { name: 'Clear message context' }).click();
    assert.equal(await popup.locator('[data-chat-about]').isVisible(), false);
    await close();
    if (phone) await page.locator('[data-home-tray-close]').click();

    if (!phone) {
      const compact = async () => page.locator(`[data-home-post="${late.id}"]`).evaluate((node) => {
        const day = node.closest('.dc-day');
        const time = node.querySelector('.desk-v1-cal-chip-time');
        const status = node.querySelector('.dc-status');
        const text = node.querySelector('.desk-v1-cal-chip-title');
        const campaign = node.querySelector('.dc-card-campaign');
        return { col: day.getBoundingClientRect().width, time: getComputedStyle(time).whiteSpace,
          status: getComputedStyle(status).whiteSpace, clamp: getComputedStyle(text).webkitLineClamp,
          campaign: getComputedStyle(campaign).display, clipped: status.scrollWidth > status.clientWidth };
      });
      const expanded = await compact();
      assert.ok(expanded.col >= 80 && expanded.col <= 98, JSON.stringify(expanded));
      assert.deepEqual([expanded.time, expanded.status, expanded.clamp, expanded.campaign], ['nowrap', 'nowrap', '2', 'none']);
      assert.equal(expanded.clipped, false, JSON.stringify(expanded));
      const marks = await page.locator(`[data-home-post="${post.id}"] .dc-account-marks`).evaluate((node) =>
        ({ width: node.clientWidth, overflow: node.scrollWidth, wrap: getComputedStyle(node.parentElement).flexWrap }));
      assert.ok(marks.width > 0 && marks.overflow <= marks.width && marks.wrap === 'nowrap', JSON.stringify(marks));
      await page.locator('[data-home-tray-collapse]').click();
      const collapsed = await compact();
      assert.ok(collapsed.col > expanded.col);
      assert.deepEqual([collapsed.time, collapsed.status, collapsed.clamp], ['nowrap', 'nowrap', '2']);
      await page.locator('[data-home-tray-collapse]').click();
    }

    await nav('campaigns');
    await open(page.locator(`.desk-v1-home-row[data-campaign-id="${campaign.id}"] ${ask}`));
    await popup.getByText(`About: ${campaign.plan.title}`, { exact: true }).waitFor();
    await popup.getByRole('button', { name: 'Clear message context' }).click();
    await close();
    await nav('campaign', { campaignId: campaign.id, panel: 'what' });
    await oneAsk('campaign');
    await open(header);
    await page.locator('[data-campaign-only]').scrollIntoViewIfNeeded();
    await bounds({ action: '[data-campaign-only]' });
    await popup.getByRole('button', { name: 'Change Desk agent' }).click();
    // The picker's layer covers the screen; on a PC it must not paint over the Desk.
    if (!phone) assert.equal(await page.locator('.desk-v1-agent-bar-picker').evaluate((layer) =>
      getComputedStyle(layer).backgroundColor), 'rgba(0, 0, 0, 0)', 'the agent picker layer is see-through on a PC');
    await page.getByRole('option', { name: 'Dave' }).click();
    await history.getByText(/What would you like to plan/).waitFor();
    assert.equal(await history.getByText(/Plan a post from the bar/).count(), 0);
    assert.equal(await header.getAttribute('aria-label'), 'Ask Dave');
    await close();

    await nav('composer', { campaignId: campaign.id, familyId: post.id });
    await oneAsk('composer');
    await open(header, 'Dave');
    await bounds({ action: '[data-composer-review], [data-composer-save]' });
    await shot('composer');
    if (phone) {
      await page.evaluate(() => document.documentElement.style.setProperty('--mc-app-vh', '550px'));
      await page.waitForFunction((selector) => document.querySelector(selector).getBoundingClientRect().height <= 122, chat);
      await bounds({ action: '[data-composer-review], [data-composer-save]' });
      await page.evaluate((size) => document.documentElement.style.setProperty('--mc-app-vh', `${size}px`), height);
      await bounds({ action: '[data-composer-review], [data-composer-save]' });
    }
    const font = await message.evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
    await popup.getByRole('button', { name: 'Zoom in' }).click({ clickCount: phone ? 4 : 1 });
    await page.waitForFunction(({ chat, font }) => parseFloat(getComputedStyle(document.querySelector(chat + ' [data-chat-input]')).fontSize) > font, { chat, font });
    await bounds({ action: '[data-composer-review], [data-composer-save]' });
    await close();
    await page.locator('[data-composer-add-media]').click();
    const media = page.locator('dialog[data-composer-media-picker][open]');
    await open(media.locator(ask), 'Dave');
    await popup.getByRole('button', { name: 'Change Desk agent' }).click();
    await page.getByRole('option', { name: 'Claydo' }).click();
    await history.getByText(/Tell me about this post/).first().waitFor();
    await bounds();
    await close();
    if (await media.isVisible()) await media.locator('[data-cm-close]').click();
    await row.locator('[data-bar-change]').click();
    await page.getByRole('option', { name: 'Dave' }).click();

    await nav('review', { campaignId: campaign.id, versionId: 'b3-held' });
    await open(page.locator(`[data-review-held] ${ask}`), 'Dave');
    await bounds({ action: '[data-act-primary]' });
    await popup.getByText(`About: ${title}`, { exact: true }).waitFor();
    await popup.getByRole('button', { name: 'Clear message context' }).click();
    await close();
    await nav('review', { campaignId: campaign.id, versionId: 'b3-review' });
    await page.locator('[data-act-primary]').scrollIntoViewIfNeeded();
    await oneAsk('review');
    await open(header, 'Dave');
    await bounds({ action: '[data-act-primary]' });
    await close();

    // The screen in the report: one Ask button and one message field with the chat open.
    await nav('storyboard', { campaignId: campaign.id, familyId: 'fam-install-video' });
    await page.locator('#desk-v1-crumb').getByText('Storyboard').waitFor();
    await oneAsk('storyboard');
    await open(header, 'Dave');
    assert.equal(await row.locator('form').isVisible(), false);
    assert.equal(await page.locator('[aria-label="Message the Desk agent"]').filter({ visible: true }).count(), 1);
    await close();

    await nav('home');
    await open(header, 'Dave');
    const before = await popup.boundingBox();
    const handle = await popup.locator('.mc-resize-n').boundingBox();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2, handle.y - 66, { steps: 6 });
    await page.mouse.up();
    await bounds();
    if (phone) await page.waitForFunction(({ chat, bar }) => {
      const height = Number(localStorage.getItem('desk-agent-chat-phone-height'));
      const edge = document.querySelector(bar).getBoundingClientRect().top;
      return !!height && Math.abs(document.querySelector(chat).getBoundingClientRect().height - Math.min(height, edge)) <= 1;
    }, { chat, bar });
    const resized = await popup.boundingBox();
    assert.ok(resized.height > before.height + 20, JSON.stringify({ before, resized }));
    if (!phone) {
      await page.mouse.move(resized.x + 220, resized.y + 18);
      await page.mouse.down();
      await page.mouse.move(2, resized.y - 62, { steps: 8 });
      await page.mouse.up();
      await bounds({ attached: false, action: '[data-home-new-post=""]' });
      const moved = await popup.boundingBox();
      assert.ok(moved.x <= 1 && moved.y < resized.y, JSON.stringify({ moved, resized }));
      await close();
      await header.click();
      await bounds({ attached: false });
      assert.deepEqual(await popup.boundingBox(), moved);
    } else {
      await close();
      await open(header, 'Dave');
      assert.equal((await popup.boundingBox()).height, resized.height);
    }
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: Ask surfaces and picker, shared thread and About, rise and reduced motion, action clearance, window controls, Close, no page errors`);
  } finally {
    await context.close();
  }
}

await run(1440, 900);
await run(390, 844);
