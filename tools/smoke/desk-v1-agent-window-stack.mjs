#!/usr/bin/env node
// The Desk chat stays open when another dashboard window takes focus (Ron, 2026-12-12):
// the clicked window is in front, the chat keeps its draft and spot, and clicking the chat
// raises it. Real mouse clicks, real modal-manager. Phone keeps hiding it (full-screen sheets).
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
const desk = '[data-modal-id="__desk"]';
const other = '[data-modal-id="clayrune"]';

async function run(width, height) {
  const phone = width === 390;
  const context = await chromium.launchPersistentContext('', { viewport: { width, height }, isMobile: phone, hasTouch: phone });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(8000);
    const workspace = workspaceFromFixtures();
    const errors = [];
    // The harness aborts CDN requests; a diagram library that fails to load is not this test.
    page.on('pageerror', (error) => { if (!error.message.includes('cdn.jsdelivr.net')) errors.push(error.message); });
    await page.route('**/*', (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/config') return json({ desk_v1_live: true });
      if (path === '/api/characters') return json([{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }]);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      if (/^\/api\/desk\/projects\/[^/]+\/chat\/read$/.test(path)) return json({ agent: { ref: 'global:claydo', name: 'Claydo' },
        thread: Array.from({ length: 30 }, (_, i) => ({ id: `t${i}`, role: 'agent', agent: 'Claydo', text: `Earlier line ${i}`, place: { surface: 'home' } })) });
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    const popup = page.locator(chat);
    const input = popup.locator('[data-chat-input]');
    const history = popup.getByRole('region', { name: 'Conversation history' });
    const box = () => popup.boundingBox();
    // What is painted on top at a point: 'chat', 'other', 'desk' or ''.
    const topAt = (x, y) => page.evaluate(([px, py]) => {
      const el = document.elementFromPoint(px, py);
      return el?.closest('.desk-v1-agent-window') ? 'chat' : el?.closest('[data-modal-id="clayrune"]') ? 'other'
        : el?.closest('[data-modal-id="__desk"]') ? 'desk' : '';
    }, [x, y]);
    const focused = (id) => page.waitForFunction((modal) => document.querySelector(`[data-modal-id="${modal}"]`)?.classList.contains('focused'), id);
    const settle = () => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    const openOther = async () => { await page.evaluate(() => window.openProjectModal('clayrune')); await focused('clayrune'); await settle(); };
    const clickDesk = async () => {
      const header = await page.locator(`${desk} > .modal-content > .modal-header`).boundingBox();
      await page.mouse.click(header.x + 40, header.y + 12);
      await focused('__desk');
      await settle();
    };

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-agent-bar [data-bar-project]').selectOption('clayrune');
    await page.locator('.desk-v1-agent-bar [data-bar-latest]').filter({ hasText: 'Earlier line 29' }).waitFor();
    const open = async () => { await page.locator('.desk-v1-agent-bar [data-bar-latest]').click(); await popup.waitFor(); await settle(); };
    await open();
    await input.fill('unsent draft');

    if (phone) {
      // Unchanged: a full-screen window over the Desk takes the chat away, and the Desk brings it back.
      await openOther();
      assert.equal(await popup.isVisible(), false, 'phone: chat stays hidden under another full-screen window');
      await page.evaluate(() => window.focusModal('__desk'));
      await popup.waitFor();
      assert.equal(await input.inputValue(), 'unsent draft');
      assert.deepEqual(errors, []);
      console.log('phone: hidden under another window as before, back with its draft');
      return;
    }

    await history.evaluate((node) => { node.scrollTop = 100; });
    const docked = await box();
    await openOther();
    assert.equal(await popup.isVisible(), true, 'chat disappeared when another window took focus');
    assert.deepEqual(await box(), docked, 'chat moved');
    assert.equal(await input.inputValue(), 'unsent draft');
    assert.equal(await history.evaluate((node) => node.scrollTop), 100, 'conversation scroll lost');
    const front = await page.locator(`${other} > .modal-content`).boundingBox();
    const overlap = { x: Math.max(front.x, docked.x) + 8, y: Math.max(front.y, docked.y) + 8 };
    assert.ok(overlap.x < docked.x + docked.width && overlap.y < docked.y + docked.height, 'windows must overlap for this check');
    assert.equal(await topAt(overlap.x, overlap.y), 'other', 'the clicked window is in front of the chat');
    await page.screenshot({ path: resolve(root, '_scratch/stack-other-front.png') });

    // Move the other window aside so the chat's free edge can be clicked: side by side.
    const clearOf = await page.evaluate(([x]) => {
      const win = document.querySelector('[data-modal-id="clayrune"]');
      win.style.left = `${Math.max(0, x - win.offsetWidth + 120)}px`;
      return win.getBoundingClientRect().right;
    }, [docked.x]);
    assert.ok(clearOf < docked.x + docked.width - 20);
    await settle();
    await page.mouse.click(docked.x + docked.width - 30, docked.y + docked.height / 2);
    await settle();
    assert.equal(await topAt(docked.x + 8, docked.y + docked.height / 2), 'chat', 'clicking the chat raises it');
    await input.click();
    await input.pressSequentially('!');
    assert.equal(await input.inputValue(), 'unsent draft!', 'typing works while the Desk is behind');
    await page.screenshot({ path: resolve(root, '_scratch/stack-chat-front.png') });

    // Ron's words: click the other window again - it comes forward, the chat stays.
    const title = await page.locator(`${other} > .modal-content`).boundingBox();
    await page.mouse.click(title.x + 30, title.y + 120);
    await settle();
    assert.equal(await popup.isVisible(), true);
    assert.equal(await topAt(docked.x + 8, docked.y + docked.height / 2), 'other', 'the clicked window is in front again');
    console.log('another window: chat stays, keeps draft/scroll/spot, clicked window in front');

    await clickDesk();
    assert.equal(await popup.evaluate((node) => node.matches(':popover-open')), true, 'back on the top layer with the Desk');
    assert.deepEqual(await box(), docked);
    assert.equal(await popup.locator('.desk-v1-agent-window-content').evaluate((node) => getComputedStyle(node).animationName), 'none',
      'no replay of the rise animation');
    console.log('Desk focused again: chat on top of it, same spot, no re-animation');

    // Close paths while behind: the close button, Escape, minimising and closing the Desk.
    const behind = async () => {
      await openOther();
      await page.evaluate(([x]) => { document.querySelector('[data-modal-id="clayrune"]').style.left = `${x}px`; }, [0]);
      await page.evaluate(() => { document.querySelector('[data-modal-id="clayrune"] > .modal-content').style.width = '300px'; });
      await settle();
    };
    await behind();
    await popup.getByRole('button', { name: 'Close Desk chat' }).click();
    await popup.waitFor({ state: 'detached' });
    await clickDesk();
    await open();
    assert.equal(await input.inputValue(), 'unsent draft!');
    await behind();
    await input.click();
    await input.press('Escape');
    await popup.waitFor({ state: 'detached' });
    assert.equal(await page.locator(other).count(), 1, 'Escape closed the chat only');
    console.log('close button and Escape still close it');

    await clickDesk();
    await open();
    await behind();
    // Minimising already closed the chat before this change (desk-v1-agent-bar.js); it still does.
    await page.evaluate(() => window.minimizeModal('__desk'));
    await popup.waitFor({ state: 'detached' });
    await page.evaluate(() => window.restoreModal('__desk'));
    await focused('__desk');
    await open();
    await behind();
    await page.evaluate(() => window.closeModalById('__desk'));
    await popup.waitFor({ state: 'detached' });
    assert.deepEqual(errors, []);
    console.log('minimising or closing the Desk still closes it');
  } finally {
    await context.close();
  }
}

await run(1440, 900);
await run(390, 844);
console.log('PASS desk-v1-agent-window-stack');
