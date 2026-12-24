#!/usr/bin/env node
// MC-1246: Release records approval of exactly the text on screen. Both lists
// that carry the button, at desktop and phone width, against the real routes
// (tools/smoke/_social_release_server.py, over a temporary folder).
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const venv = resolve(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.MC_PYTHON || (existsSync(venv) ? venv : 'python');
const server = spawn(python, [resolve(root, 'tools/smoke/_social_release_server.py')],
  { cwd: root, stdio: ['ignore', 'pipe', 'inherit'] });
const { port } = await new Promise((done, fail) => {
  createInterface({ input: server.stdout }).once('line', (line) => done(JSON.parse(line)));
  server.once('exit', (code) => fail(new Error(`fixture server exited ${code}`)));
});
const base = `http://127.0.0.1:${port}`;

const PLACES = {
  'project window': { pid: 'card', id: 'card-1', root: '[data-modal-id="card"]', open: async (page) => {
    await page.evaluate(() => { window.openProjectModal('card'); window.switchModalTab('card', 'social'); });
  } },
  'list across projects': { pid: 'cross', id: 'cross-1', root: '#asl-list', open: async (page) => {
    await page.evaluate(() => window.openAllSocial());
  } },
};

const stored = async (page, place) => (await (await page.request.get(
  `${base}/api/project/${place.pid}/social/queue`)).json()).find((item) => item.id === place.id);
const rewrite = (page, place, body) => page.request.patch(
  `${base}/api/project/${place.pid}/social/queue/${place.id}`, { data: { body } });
const row = (page, place) => page.locator(`${place.root} .social-item[data-item-id="${place.id}"]`);
const text = (page, place) => row(page, place).locator('.backlog-text');
const release = (page, place) => row(page, place).locator('.btn-social-release');
const approvals = (page) => {
  const seen = [];
  page.on('response', (res) => { if (res.url().endsWith('/approve')) seen.push(res.status()); });
  return seen;
};
const until = async (what, check) => {
  for (let i = 0; i < 100; i += 1) {
    if (await check()) return;
    await new Promise((done) => setTimeout(done, 50));
  }
  throw new Error(`timed out waiting until ${what}`);
};
const filesDrawn = (page, place) => page.waitForFunction((sel) => [...document.querySelectorAll(`${sel} .social-release-files img`)]
  .every((img) => img.complete && img.naturalWidth > 0), place.root);

const SCENARIOS = {
  async 'a stale list releases nothing, shows the new text, and the next press releases it'(page, place) {
    const seen = approvals(page);
    await rewrite(page, place, 'Rewritten behind the page.');
    assert.notEqual(await text(page, place).textContent(), 'Rewritten behind the page.');
    await release(page, place).click();
    await until('the new text is painted', async () => (await text(page, place).textContent()) === 'Rewritten behind the page.');
    assert.match(await page.locator('body').innerText(), /changed after the list was loaded/);
    await new Promise((done) => setTimeout(done, 400));
    assert.deepEqual(seen, [409], 'refused once and not retried');
    assert.equal((await stored(page, place)).status, 'pending');
    assert.equal((await stored(page, place)).decided_at, null);
    await filesDrawn(page, place);
    await release(page, place).click();
    await until('it is released', async () => (await stored(page, place)).status === 'approved');
    // The stored draft can be read before the browser hears the answer.
    await until('the second press is answered', async () => seen.length > 1);
    assert.deepEqual(seen, [409, 200]);
  },

  async 'pressing Release straight out of an edit releases nothing unread'(page, place) {
    const seen = approvals(page);
    await filesDrawn(page, place);
    await text(page, place).click();
    await page.keyboard.press('Control+A');
    await page.keyboard.type('Typed and not yet saved.');
    await release(page, place).click();
    await until('the edit is saved', async () => (await stored(page, place)).body === 'Typed and not yet saved.');
    await new Promise((done) => setTimeout(done, 600));
    assert.ok(!seen.includes(200), `released straight out of an edit: ${seen}`);
    assert.equal((await stored(page, place)).status, 'pending');
  },

  async 'what is released besides the text is on screen'(page, place) {
    await filesDrawn(page, place);
    assert.match(await row(page, place).textContent(), /Voice: personal/);
    const images = row(page, place).locator('.social-release-files img');
    assert.equal(await images.count(), place.pid === 'card' ? 1 : 0);
    if (place.pid === 'card') {
      const box = await images.boundingBox();
      assert.ok(box.width > 0 && box.x + box.width <= page.viewportSize().width, 'the picture fits the screen');
    }
    assert.ok(await release(page, place).isVisible());
    if (process.env.SHOTS) {
      await page.screenshot({ path: `${process.env.SHOTS}/${page.viewportSize().width}-${place.pid}.png` });
    }
  },
};

let failed = 0;
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    const browser = await chromium.launch();
    try {
      for (const [where, place] of Object.entries(PLACES)) {
        for (const [name, scenario] of Object.entries(SCENARIOS)) {
          const label = `${viewport.width}px, ${where}: ${name}`;
          await fetch(`${base}/__reset`, { method: 'POST', headers: { origin: base } });
          const phone = viewport.width < 700;
          const context = await browser.newContext({ viewport, isMobile: phone, hasTouch: phone });
          try {
            const page = await context.newPage();
            page.setDefaultTimeout(6000);
            const errors = [];
            page.on('pageerror', (error) => errors.push(error.message));
            await serveStaticFromDisk(page);
            await page.route((url) => url.host !== `127.0.0.1:${port}`, (route) => route.abort());
            // The project window imports the diagram library from a CDN; an
            // empty module keeps the check offline without a page error.
            await page.route('https://cdn.jsdelivr.net/npm/mermaid@11/**', (route) => route.fulfill({
              contentType: 'text/javascript', headers: { 'access-control-allow-origin': '*' },
              body: 'export default { initialize() {}, async render() { return { svg: "" }; } };',
            }));
            await page.goto(base, { waitUntil: 'domcontentloaded' });
            await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { state: 'attached' });
            await place.open(page);
            await release(page, place).waitFor();
            await scenario(page, place);
            assert.deepEqual(errors, []);
            console.log(`PASS ${label}`);
          } catch (error) {
            failed += 1;
            console.log(`FAIL ${label}\n  ${error.message.split('\n').slice(0, 30).join('\n  ')}`);
          } finally {
            await context.close();
          }
        }
      }
    } finally {
      await browser.close();
    }
  }
} finally {
  await fetch(`${base}/__shutdown`, { method: 'POST', headers: { origin: base } }).catch(() => {});
  server.kill();
}
console.log(failed ? `${failed} failed` : 'all passed');
process.exit(failed ? 1 : 0);
