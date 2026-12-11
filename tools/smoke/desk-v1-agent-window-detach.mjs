#!/usr/bin/env node
// A Desk chat the person has dragged is a free window: placed against the viewport,
// draggable below the Desk's own bar, not moved when the Desk moves, and remembered.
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
const chat = '.desk-v1-agent-window';
const characters = [{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }];

const context = await chromium.launchPersistentContext('', {
  viewport: { width: 1600, height: 1000 }, timezoneId: 'America/Los_Angeles',
});
try {
  const page = context.pages()[0];
  page.setDefaultTimeout(8000);
  const workspace = workspaceFromFixtures();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.emulateMedia({ reducedMotion: 'reduce' }); // no rise animation clipping the first hit test
  await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
  await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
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
    if (presenceId && request.method() === 'PATCH') {
      const project = workspace.projects.find((entry) => entry.id === presenceId);
      return json(Object.assign(project.presence ||= {}, request.postDataJSON()));
    }
    if (/^\/api\/desk\/projects\/[^/]+\/chat(?:\/read)?$/.test(path)) {
      return json({ agent: { ref: 'global:claydo', name: 'Claydo' }, thread: [] });
    }
    if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
    return route.abort();
  });

  const popup = page.locator(chat);
  const bar = page.locator('.desk-v1-agent-bar');
  const desk = page.locator('[data-modal-id="__desk"]');
  const ask = page.locator('[data-modal-id="__desk"] > .modal-content > .modal-header > .desk-v1-agent-button');
  const rect = (locator) => locator.evaluate((node) => node.getBoundingClientRect().toJSON());
  const near = (a, b, what) => assert.ok(Math.abs(a - b) <= 1.5, `${what}: ${a} vs ${b}`);
  const dragBy = async (from, dx, dy) => {
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x + dx / 2, from.y + dy / 2, { steps: 4 });
    await page.mouse.move(from.x + dx, from.y + dy, { steps: 4 });
    await page.mouse.up();
  };

  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  await ask.click();
  await page.getByRole('listbox', { name: 'Project for this conversation' }).waitFor();
  await page.keyboard.press('Escape');
  await bar.locator('[data-bar-project]').selectOption('clayrune');
  await ask.click();
  await popup.waitFor();
  await page.waitForFunction((selector) => document.querySelector(selector).getBoundingClientRect().height > 0, chat);

  // Docked until it is dragged: it sits on the bar and follows the bar.
  const docked = await rect(popup);
  near(docked.bottom, (await rect(bar)).top, 'docked chat sits on the bar');

  // 1. Drag it BELOW the bar's top edge (previously clamped to sit above the bar).
  const header = await rect(popup.locator('.desk-v1-agent-window-header'));
  const desk0 = await rect(desk);
  const targetTop = Math.min(900 - 40, desk0.bottom + 20);
  await dragBy({ x: header.left + 60, y: header.top + 12 }, -30, targetTop - docked.top);
  const placed = await rect(popup);
  assert.ok(placed.top > (await rect(bar)).top, `chat dragged below the Desk bar: ${JSON.stringify({ placed, bar: await rect(bar) })}`);
  near(placed.top, targetTop, 'chat top lands where it was dropped');

  // 2. Move the Desk: the chat stays where it was put.
  const deskTitle = await rect(desk.locator('> .modal-content > .modal-header'));
  await dragBy({ x: deskTitle.left + 120, y: deskTitle.top + 20 }, 140, -40);
  const movedDesk = await rect(desk);
  assert.ok(Math.abs(movedDesk.left - desk0.left) > 100, 'the Desk itself moved');
  const afterMove = await rect(popup);
  near(afterMove.left, placed.left, 'chat left after the Desk moved');
  near(afterMove.top, placed.top, 'chat top after the Desk moved');

  // 3. Resizing the Desk does not pull it either.
  await page.setViewportSize({ width: 1500, height: 1000 });
  await page.waitForTimeout(250);
  const afterViewport = await rect(popup);
  near(afterViewport.top, placed.top, 'chat top after a viewport resize that fits it');

  // 4. Drag it clear of the Desk, to the top-left of the screen: any point of the viewport is allowed.
  const free = await rect(popup.locator('.desk-v1-agent-window-header'));
  await dragBy({ x: free.left + 60, y: free.top + 12 }, -500, -(free.top - 8));
  const top = await rect(popup);
  assert.ok(top.top <= 10, `chat reaches the top of the screen: ${JSON.stringify(top)}`);
  assert.ok(top.left < afterMove.left - 400, `chat moved left: ${JSON.stringify({ top, afterMove })}`);
  const stored = await rect(popup);

  // 5. Position is remembered across close and reopen, and the Desk still does not drag it.
  await popup.getByRole('button', { name: 'Close Desk chat' }).click();
  await popup.waitFor({ state: 'hidden' });
  await ask.click();
  await popup.waitFor();
  await page.waitForFunction((selector) => document.querySelector(selector).getBoundingClientRect().height > 0, chat);
  const reopened = await rect(popup);
  near(reopened.left, stored.left, 'remembered left');
  near(reopened.top, stored.top, 'remembered top');
  const deskAgain = await rect(desk.locator('> .modal-content > .modal-header'));
  await dragBy({ x: deskAgain.left + 120, y: deskAgain.top + 20 }, -90, 60);
  const reopenedAfter = await rect(popup);
  near(reopenedAfter.left, stored.left, 'left after moving the Desk again');
  near(reopenedAfter.top, stored.top, 'top after moving the Desk again');

  assert.deepEqual(errors, []);
  console.log('PASS detached Desk chat: draggable below the bar and off the Desk, stays put when the Desk moves or the window resizes, position remembered, no page errors');
} finally {
  await context.close();
}
