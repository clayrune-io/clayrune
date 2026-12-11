#!/usr/bin/env node
// The Unscheduled tray on Calendar Home resizes by dragging its left border: a width
// between the old fixed width and half the Desk, remembered, desktop only.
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
const characters = [{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }];

async function run(W) {
  const context = await chromium.launchPersistentContext('', {
    viewport: { width: W, height: 1000 }, timezoneId: 'America/Los_Angeles',
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(8000);
    const workspace = workspaceFromFixtures();
    const campaign = workspace.campaigns[0];
    for (let i = 0; i < 6; i += 1) workspace.pieces.unshift({ id: `tray-${i}`, campaignId: campaign.id, kind: i % 2 ? 'video' : 'post',
      title: i === 0 ? 'A tray card with a title that is long enough to wrap in a narrow column' : `Idea ${i}`, body: '', assets: [], versions: [] });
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

    const tray = page.locator('.dc-tray');
    const handle = page.locator('.dc-tray-resize');
    const phone = W <= 960;
    const width = async () => (await tray.boundingBox()).width;
    const near = (a, b, what) => assert.ok(Math.abs(a - b) <= 2, `${what}: ${a} vs ${b}`);
    const dragBy = async (dx) => {
      const box = await handle.boundingBox();
      const x = box.x + box.width / 2, y = box.y + Math.min(60, box.height / 2);
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + dx / 2, y, { steps: 5 });
      await page.mouse.move(x + dx, y, { steps: 5 });
      await page.mouse.up();
    };

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.dc-tray-card').first().waitFor({ state: 'attached' });
    const em = await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector('.desk-v1-calendar-home')).fontSize));
    const body = await page.locator('.desk-v1-calendar-home').boundingBox();

    if (phone) {
      // The phone layout is a sheet: no handle, and no saved width reaches it.
      assert.equal(await handle.isVisible(), false);
      await page.evaluate(() => localStorage.setItem('desk-v1-calendar-tray-width', '500'));
      await page.reload({ waitUntil: 'domcontentloaded' });
      await deskLoaded(page);
      await page.evaluate(() => window.sidebarNav('social'));
      await page.waitForSelector('.dc-tray-chip');
      assert.ok(await page.locator('.dc-tray').evaluate((node) => node.getBoundingClientRect().width) <= 400);
      console.log('PASS phone: no resize handle, saved width ignored');
    } else {
      const start = await width();
      near(start, 16 * em, 'default tray width is 16em');
      assert.equal(await handle.isVisible(), true);
      const copy0 = (await page.locator('.dc-tray-copy').first().boundingBox()).width;

      // Drag the border left: the tray widens by the distance and its cards reflow.
      await dragBy(-160);
      near(await width(), start + 160, 'tray widened by the drag');
      assert.ok((await page.locator('.dc-tray-copy').first().boundingBox()).width > copy0 + 20, 'card text gets the room');
      assert.equal(await page.evaluate(() => localStorage.getItem('desk-v1-calendar-tray-width')), String(Math.round(start + 160)));

      // The width survives a repaint (month view) and a reload.
      await page.locator('[data-home-view="month"]').click();
      near(await width(), start + 160, 'width after a repaint');
      await page.reload({ waitUntil: 'domcontentloaded' });
      await deskLoaded(page);
      await page.evaluate(() => window.sidebarNav('social'));
      await page.locator('.dc-tray-card').first().waitFor();
      near(await width(), start + 160, 'width after a reload');
      await page.screenshot({ path: resolve(root, '_scratch/tray-wide.png') });

      // Capped at about half the Desk, and never narrower than it was.
      await dragBy(-2000);
      near(await width(), body.width / 2, 'capped at half the Desk');
      await dragBy(2000);
      near(await width(), start, 'floor is the old width');

      // The keyboard does the same.
      await handle.focus();
      await page.keyboard.press('ArrowLeft');
      near(await width(), start + 24, 'ArrowLeft widens');
      await page.keyboard.press('ArrowRight');
      near(await width(), start, 'ArrowRight narrows');

      // Collapsed: a narrow strip and no handle.
      await page.locator('[data-home-tray-collapse]').click();
      assert.equal(await handle.isVisible(), false);
      assert.ok(await width() < 6 * em, 'collapsed tray stays a strip');
      console.log('PASS tray resize: drag, floor and half-Desk cap, remembered across repaint and reload, keyboard, collapsed strip');
    }
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

await run(1600);
await run(390);
