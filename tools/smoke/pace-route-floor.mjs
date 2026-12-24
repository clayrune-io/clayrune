#!/usr/bin/env node
// MC-1071: the real worktree SPA and Floor, fed figures built by the real
// server code. A rerouted chat says who was asked for, who took it and why;
// a normal chat says nothing. Checked at 1440 px and 390 px.
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '../..');
const assets = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const projects = readFileSync(resolve(root, 'tools/smoke/fixtures/projects.json'), 'utf8');
const made = spawnSync(process.env.PYTHON || 'python', [resolve(here, '_pace_route_floor_fixture.py')],
  { cwd: root, encoding: 'utf8', timeout: 60000 });
if (made.status !== 0) throw new Error(`fixture failed: ${made.error || made.stderr}`);
const figures = JSON.parse(made.stdout.trim().split('\n').at(-1));
const board = { rooms: [{ id: 'smoke_alpha', name: 'Test project', figures }], quiet: [], bench: [],
  counts: { figures: 2, rooms: 1 }, poll_seconds: 60 };
const expected = 'Asked for Tobin, moved to Sol_Tobin: Claude weekly usage 60% is ahead of '
  + '42.9% elapsed by more than 5 points';
const shots = resolve(root, '_scratch/pace-route-floor');
mkdirSync(shots, { recursive: true });

const browser = await chromium.launch();
try {
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    const page = await browser.newPage({ viewport: { width, height } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
      if (url.origin !== 'http://pace-route.smoke') return route.abort();
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (assets[url.pathname]) {
        const [contentType, body] = assets[url.pathname];
        return route.fulfill({ contentType, body });
      }
      if (url.pathname === '/api/projects') return route.fulfill({ contentType: 'application/json', body: projects });
      if (url.pathname === '/api/config') return json({});
      if (url.pathname === '/api/floor') return json(board);
      return route.abort();
    });
    await page.goto('http://pace-route.smoke/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openFloor === 'function');
    await page.waitForLoadState('load');
    await page.waitForTimeout(1500);
    await page.evaluate(() => window.openFloor());
    await page.waitForSelector('.fl-fig');
    assert.equal(await page.locator('.fl-fig').count(), 2);
    const lines = page.locator('.fl-pace');
    assert.equal(await lines.count(), 1, 'only the rerouted figure gets a line');
    assert.equal(await lines.innerText(), expected);
    assert.ok(await lines.isVisible());
    const fit = await lines.evaluate(el => {
      const card = el.closest('.fl-fig').getBoundingClientRect(), box = el.getBoundingClientRect();
      return { scroll: el.scrollWidth - el.clientWidth, left: box.left - card.left,
        right: card.right - box.right, screen: window.innerWidth - box.right,
        styled: getComputedStyle(el).borderLeftWidth };
    });
    assert.ok(fit.scroll <= 1 && fit.left >= 0 && fit.right >= 0 && fit.screen >= 0, JSON.stringify(fit));
    assert.equal(fit.styled, '2px', 'stylesheet is loaded');
    assert.deepEqual(errors, []);
    const path = resolve(shots, `floor-${width}.png`);
    await page.locator('[data-fl-room="smoke_alpha"]').screenshot({ path });
    console.log(`PASS ${width}px: one line on the rerouted figure, none on the normal one`);
    console.log(`  ${path}`);
    await page.close();
  }
  console.log('ALL PASS');
} finally {
  await browser.close();
}
