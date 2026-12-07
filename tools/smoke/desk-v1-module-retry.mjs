#!/usr/bin/env node
/**
 * Desk v1 — one failed module fetch must not leave the Desk "loaded" with a
 * global missing (backlog 7bb9e33b).
 *
 *   1. ONCE      a module's first fetch fails -> it is asked for again under a new
 *                URL and its global exists when DeskLoad.ready() resolves.
 *   2. CORE      the same for a core module: no load error, no Try again needed.
 *   3. GONE      a file that keeps failing is asked for twice, then skipped; the
 *                rest of the Desk loads.
 *   4. THREW     a module that fetched fine and threw while running is NOT run a
 *                second time.
 *
 * Fails on desk-v1-entry.js before the retry at checks 1, 2 and 3.
 *
 * RUN   cd tools/smoke && node desk-v1-module-retry.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(REPO_ROOT, { lazyDesk: true });
const ORIGIN = 'http://mc.smoke.test';

let bad = 0;
const check = (cond, msg) => { if (cond) console.log('  ✓ ' + msg); else { console.error('  ✗ ' + msg); bad++; } };

const browser = await chromium.launch();

// Boots the dashboard with `fault(route, path, nthRequest)` deciding what happens
// to one Desk module, then waits for the Desk load to settle.
async function load(moduleName, fault) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const path = `/static/js/${moduleName}.js`;
  let requests = 0;
  await page.route('**/*', (route) => {
    const u = new URL(route.request().url());
    const serve = () => route.fulfill({ status: 200, contentType: STATIC[u.pathname][0], body: STATIC[u.pathname][1] });
    if (u.pathname === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (u.pathname === path) return fault(route, serve, ++requests);
    if (STATIC[u.pathname]) return serve();
    if (u.pathname === '/api/projects' || u.pathname === '/api/characters') return route.fulfill({ json: [] });
    if (u.pathname === '/api/config') return route.fulfill({ json: { desk_v1: true, desk_v1_live: true } });
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => !!window.DeskLoad);
  const error = await page.evaluate(() => window.DeskLoad.ready().then(() => null, (e) => String(e)));
  return { ctx, page, error, requests: () => requests };
}

const dropFirst = (route, serve, n) => (n === 1 ? route.abort('connectionfailed') : serve());

try {
  {
    const r = await load('desk-v1-product-materials', dropFirst);
    check(r.error === null && await r.page.evaluate(() => !!window.DeskV1ProductMaterials),
      `one failed fetch of a module: its global is there after the load (requests: ${r.requests()})`);
    await r.ctx.close();
  }
  {
    const r = await load('desk-v1-kit', dropFirst);
    check(r.error === null && await r.page.evaluate(() => !!window.DeskV1Kit),
      `one failed fetch of a core module: the Desk loads (error: ${r.error})`);
    await r.ctx.close();
  }
  {
    const r = await load('desk-v1-product-materials', (route) => route.abort('connectionfailed'));
    check(r.requests() === 2, `a file that keeps failing is asked for twice, no more (requests: ${r.requests()})`);
    check(r.error === null && await r.page.evaluate(() => !window.DeskV1ProductMaterials && !!window.DeskV1Composer),
      'it is skipped and the modules after it still load');
    await r.ctx.close();
  }
  {
    const r = await load('desk-v1-product-materials', (route) => route.fulfill({
      contentType: 'text/javascript', body: "window.__runs = (window.__runs || 0) + 1; throw new TypeError('broken module');",
    }));
    const runs = await r.page.evaluate(() => window.__runs);
    check(r.error === null && runs === 1 && r.requests() === 1,
      `a module that threw while running is not run again (runs: ${runs}, requests: ${r.requests()})`);
    await r.ctx.close();
  }
} finally {
  await browser.close();
}
if (bad) { console.error(`\n${bad} check(s) failed`); process.exit(1); }
console.log('\nall checks passed');
