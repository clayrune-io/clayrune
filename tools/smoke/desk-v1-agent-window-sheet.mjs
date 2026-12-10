#!/usr/bin/env node
// The Desk chat window on a phone / fold: a long agent reply can be read. Expand opens a
// full-height sheet that scrolls, Collapse returns, the bar's row steps aside while the
// window is open, and the reply's markdown renders (no literal ** in the thread).
// Desktop keeps its window and the bar, and gets the markdown too.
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
const paragraph = 'Nothing is published until you confirm with the passcode. If a piece fails the checks I will tell you which field and why, so you can fix it in place instead of starting over.';
const reply = ['I can get everything ready for you, but I can\'t move any of it myself.', '',
  '- **Approval.** Use **Submit for review** and then your passcode for each piece.',
  '- **Scheduling.** Pieces keep their times; `Move it` only changes the date.', '',
  ...Array.from({ length: 24 }, (_, i) => `${paragraph} (${i + 1})\n`)].join('\n');
const shot = (page, name) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}-${name}.png` }) : null);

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
    const threads = { 'global:claydo': [
      { id: 'a', role: 'user', text: 'Can you move these for me?', place: { surface: 'home', campaign_id: null, piece_id: null } },
      { id: 'b', role: 'agent', agent: 'Dave', text: reply, place: { surface: 'home', campaign_id: null, piece_id: null } }] };
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    // A phone that once dragged the window small: the report's two-line state.
    if (phone) await page.addInitScript(() => localStorage.setItem('desk-agent-chat-phone-height', '140'));
    await page.route('**/*', (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      const avatar = path.match(/^\/api\/avatars\/(claydo|guard)$/)?.[1];
      if (avatar || path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp',
        body: readFileSync(resolve(root, avatar ? `assets/avatars/${avatar}.webp` : 'assets/claydo-idle.webp')) });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/characters') return json(characters);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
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
    const expand = chat.locator('[data-chat-expand]');
    await bar.locator('[data-bar-project]').selectOption('clayrune');
    await bar.locator('[data-bar-latest]').filter({ hasText: 'I can get everything' }).waitFor();
    const metrics = () => page.evaluate(() => {
      const c = document.querySelector('.desk-v1-agent-window');
      const t = c.querySelector('.desk-v1-agent-window-thread');
      const r = c.getBoundingClientRect();
      const b = document.querySelector('.desk-v1-agent-bar').getBoundingClientRect();
      return { top: r.top, bottom: r.bottom, height: r.height, left: r.left, right: r.right, barTop: b.top,
        scroll: [t.clientHeight, t.scrollHeight], rowShown: !!document.querySelector('.desk-v1-agent-bar-row').getClientRects().length };
    });

    await page.locator('[data-modal-id="__desk"] > .modal-content > .modal-header .desk-v1-agent-button').click();
    await chat.waitFor();
    await thread.locator('.desk-v1-agent-window-md').first().waitFor();
    // Markdown rendered with the shared renderer: bold and code elements, no literal markers.
    assert.ok(await thread.locator('.hl-bold').count() >= 2, 'bold spans');
    assert.ok(await thread.locator('.hl-code').count() >= 1, 'code span');
    assert.equal(/\*\*/.test(await thread.innerText()), false, 'no literal ** in the thread');
    // The person's own line stays plain text.
    assert.equal(await thread.locator('p[data-role="user"] .desk-v1-agent-window-md').count(), 0);

    if (!phone) {
      assert.equal(await expand.isVisible(), false, 'no Expand on a PC');
      const m = await metrics();
      assert.equal(m.rowShown, true, 'the bar row stays on a PC');
      assert.equal(m.height > 200, true);
      assert.deepEqual(errors, []);
      await shot(page, `${width}`);
      console.log(`PASS ${width}px: markdown renders, no Expand button, bar row kept, no page errors`);
      return;
    }

    // Compact: the clipped state in the report.
    const compact = await metrics();
    assert.ok(compact.height <= 150, `compact ${compact.height}`);
    assert.equal(compact.rowShown, false, 'only one agent row: the bar row steps aside while the chat is open');
    assert.equal(await expand.isVisible(), true);
    assert.equal(await expand.innerText(), 'Expand');
    assert.equal(await expand.getAttribute('aria-pressed'), 'false');
    const box = await expand.boundingBox();
    assert.ok(box.height >= 34 && box.width >= 34, 'touch target');
    assert.ok(box.x >= 0 && box.x + box.width <= width, 'Expand is inside the screen');
    await shot(page, `${width}-compact`);

    await expand.click();
    await page.waitForFunction(() => document.querySelector('.desk-v1-agent-window').dataset.deskChatSheet === 'true');
    await page.waitForFunction((h) => document.querySelector('.desk-v1-agent-window').getBoundingClientRect().height > h + 300, compact.height);
    const full = await metrics();
    assert.ok(full.top >= 0 && full.top <= 12, `sheet starts at the top: ${full.top}`);
    assert.ok(Math.abs(full.bottom - full.barTop) <= 1, 'sheet sits on the bar edge ' + JSON.stringify(full));
    assert.ok(full.height >= height - 80, `full height ${full.height}`);
    assert.ok(full.left >= 0 && full.right <= width + 1);
    assert.ok(full.scroll[1] > full.scroll[0], `long reply scrolls: ${full.scroll}`);
    assert.equal(await expand.innerText(), 'Collapse');
    assert.equal(await expand.getAttribute('aria-pressed'), 'true');
    assert.equal(await chat.locator('.mc-resize-n').isVisible(), false, 'no drag grip on the sheet');
    // The last paragraph can be reached by scrolling the reply area.
    await thread.evaluate((node) => { node.scrollTop = node.scrollHeight; });
    assert.ok(await thread.getByText('(24)', { exact: false }).last().isVisible());
    // One message field on screen; the field and Send are inside the screen.
    assert.equal(await page.locator('[aria-label="Message the Desk agent"]').filter({ visible: true }).count(), 1);
    const send = await chat.locator('[data-chat-send]').boundingBox();
    assert.ok(send.y + send.height <= height);
    await shot(page, `${width}-expanded`);

    await expand.click();
    await page.waitForFunction((h) => Math.abs(document.querySelector('.desk-v1-agent-window').getBoundingClientRect().height - h) <= 1, compact.height);
    assert.equal(await expand.getAttribute('aria-pressed'), 'false');

    // Close, then tapping the bar's preview line opens the sheet straight away.
    await chat.getByRole('button', { name: 'Close Desk chat' }).click();
    await chat.waitFor({ state: 'hidden' });
    assert.equal((await metrics().catch(() => ({ rowShown: true }))).rowShown, true, 'the bar row is back after Close');
    await bar.locator('[data-bar-latest]').click();
    await chat.waitFor();
    await page.waitForFunction(() => document.querySelector('.desk-v1-agent-window').dataset.deskChatSheet === 'true');
    // The bar's row steps aside as the sheet opens, so it settles a frame later.
    await page.waitForFunction((h) => document.querySelector('.desk-v1-agent-window').getBoundingClientRect().height >= h - 80, height);
    await page.keyboard.press('Escape');
    await chat.waitFor({ state: 'hidden' });
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: markdown renders, Expand opens a scrolling full-height sheet, Collapse returns, one agent row, preview tap opens the sheet, no page errors`);
  } finally {
    await context.close();
  }
}

await run(1440, 900);
await run(900, 1000);
await run(390, 844);
