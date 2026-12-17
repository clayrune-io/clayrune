#!/usr/bin/env node
/**
 * Desk v1 (MC-1205, half 2 / FE21) — the Desk is off the dashboard boot path.
 *
 *   1. BOOT       dashboard boot and idle time request no Desk modules or sheets.
 *   2. FIRST USE  opening the Desk loads its scripts and sheets exactly once.
 *   3. VERSIONED  direct and nested imports converge on each file's content URL.
 *   4. OPEN WARM  reopening the Desk requests no Desk file again.
 *   5. OPEN COLD   a click BEFORE the load is done (entry held back) shows the
 *                  home loading frame in the same JS turn, never a blank window;
 *                  a second click does not stack a second window; when the load
 *                  finishes the real Desk replaces it, one request per file.
 *   6. FAILURE     the load fails -> the window shows the error and Try again; a
 *                  working Try again opens the real Desk. No endless spinner.
 *   7. CALLERS     non-Desk callers of Desk code (secrets panel presets) work
 *                  without the Desk having been opened.
 *
 * Fails on the code before MC-1205 at check 1 (132+ desk-v1 requests at boot).
 *
 * RUN   cd tools/smoke && node desk-v1-lazy-load.mjs
 */
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const RAW_INDEX = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT, { lazyDesk: true });
const imports = Object.fromEntries(Object.entries(STATIC).map(([path, [, body]]) =>
  [path, path + '?v=h' + createHash('sha256').update(body).digest('hex').slice(0, 20)]));
const INDEX_HTML = RAW_INDEX.replace(/(src|href)="(\/static\/[^"?]+\.(?:js|css))"/g,
  (tag, attr, path) => imports[path] ? attr + '="' + imports[path] + '"' : tag)
  .replace('<!-- DASHBOARD_ASSETS -->',
    '<script type="importmap" id="dashboard-assets">' + JSON.stringify({ imports }) + '</script>');
const ENTRY_PATH = '/static/js/desk-v1-entry.js';

const PID = 'smoke_lazy_load';
const PROJECTS = [{
  id: PID, name: 'Lazy load smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-09-09T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3,
  distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
  distiller_max_explorations_per_session: 3, distiller_min_turns: 5,
  distiller_skip_errors: true, roster: [],
}];
const DRAFT = JSON.parse(JSON.stringify(loadFixtures().campaigns.find((c) => c.id === 'camp-1')));
Object.assign(DRAFT, { id: 'll-draft', projectId: PID, state: 'draft' });
DRAFT.plan.title = 'Lazy load draft'; delete DRAFT.map; delete DRAFT.subject;
const WORKSPACE = {
  projects: [{ id: PID, name: 'Server Project Lumen', state: 'active', roster: [],
    presence: { replies: 'drafts', desk_agent: null, state: 'active' } }],
  campaigns: [DRAFT], accounts: [], pieces: [],
};

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const isDeskFile = (url) => /\/static\/(js|css)\/desk-v1-/.test(url) && !/desk-v1-loading\./.test(url);

// `entry` is a handler for the entry file's request: hold it, fail it, or pass it.
async function newPage(browser, { entry } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  const reqs = [];          // every Desk file request, in order
  await page.route('**/*', async (route) => {
    const req = route.request();
    const u = new URL(req.url());
    const path = u.pathname;
    if (isDeskFile(req.url())) reqs.push(u.pathname + u.search);
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (path === ENTRY_PATH && entry) return entry(route, () => route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] }));
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return J(PROJECTS);
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (path === '/api/characters') return J([]);
    if (path === '/api/desk/workspace') return J(WORKSPACE);
    if (path === '/api/desk/engagement') return J({ conversations: [] });
    if (path === '/api/desk/engines') return J({ engines: [] });
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card', { timeout: 15000 });
  return { ctx, page, pageErrors, reqs };
}

const settle = (page, pred, arg, timeout = 15000) => page.waitForFunction(pred, arg, { timeout });
const clickDesk = (page) => page.evaluate(() => {
  document.querySelector('.sidebar-item[data-nav="social"]').click();
  return {
    realShell: !!document.querySelector('.desk-v1-shell'),
    windows: document.querySelectorAll('.modal-window[data-modal-id="__desk"]').length,
    rows: document.querySelectorAll('.desk-v1-loading-day').length,
    text: (document.querySelector('.modal-window[data-modal-id="__desk"]') || { innerText: '' }).innerText,
  };
});

const browser = await chromium.launch();
try {
  // Boot, first use, content URLs and a warm open.
  {
    const { ctx, page, pageErrors, reqs } = await newPage(browser);
    await settle(page, () => (window.__mcBootTimeline || []).some((m) => m.stage === 'boot continuation done'), null, 20000)
      .catch(() => fail('the dashboard never reported "boot continuation done"'));
    // Longer than the previous loader's 4 s idle timeout.
    await page.waitForTimeout(4500);
    reqs.length === 0 ? ok('zero Desk script/stylesheet requests through boot and idle')
      : fail(reqs.length + ' Desk requests before first use (first: ' + reqs[0] + ')');
    await clickDesk(page);
    await settle(page, () => window.DeskLoad?.isLoaded(), null, 30000);
    await settle(page, () => /Lazy load draft/.test(document.querySelector('.desk-v1-calendar-home')?.innerText || ''));
    const js = reqs.filter((r) => /\/js\//.test(r));
    const css = reqs.filter((r) => /\/css\//.test(r));
    (js.length >= 134 && css.length >= 84) ? ok(`first use loaded the Desk (${js.length} scripts, ${css.length} stylesheets)`)
      : fail(`first load incomplete: ${js.length} scripts, ${css.length} stylesheets`);
    const paths = reqs.map((r) => r.split('?')[0]);
    const dups = paths.filter((r, i) => paths.indexOf(r) !== i);
    dups.length === 0 ? ok('every Desk file was requested exactly once') : fail('requested more than once: ' + dups.slice(0, 4).join(', '));

    const stray = reqs.filter((url) => imports[url.split('?')[0]] !== url);
    stray.length === 0 ? ok('every Desk script and sheet uses its content URL')
      : fail('Desk files fetched outside the import map: ' + stray.slice(0, 5).join(', '));

    await page.evaluate(() => closeModalById('__desk'));
    const before = reqs.length;
    const warm = await clickDesk(page);
    (warm.realShell && warm.windows === 1) ? ok('a warm open is the real Desk in the same JS turn') : fail('warm open: ' + JSON.stringify(warm));
    await settle(page, () => /Lazy load draft/.test(document.querySelector('.desk-v1-calendar-home')?.innerText || ''));
    ok('the home page fills in with the workspace');
    reqs.length === before ? ok('opening the Desk made no further Desk file request (no second load)') : fail(`${reqs.length - before} Desk requests on a warm open`);
    pageErrors.length ? fail('page errors: ' + pageErrors.join(' | ')) : ok('zero page errors');
    await ctx.close();
  }

  // ── 5: cold open, entry held back ──────────────────────────────────────────
  {
    let release; const gate = new Promise((r) => { release = r; });
    const { ctx, page, pageErrors, reqs } = await newPage(browser, { entry: async (route, pass) => { await gate; return pass(); } });
    const cold = await clickDesk(page);
    (!cold.realShell && cold.windows === 1 && cold.rows === 7) ? ok('cold open: a Desk window with the home loading frame is up in the same JS turn')
      : fail('cold open: ' + JSON.stringify({ ...cold, text: cold.text.slice(0, 60) }));
    /Week · Month · List/.test(cold.text) ? ok('cold open: the calendar controls are there') : fail('cold open has no headings: ' + cold.text.slice(0, 80));
    const again = await clickDesk(page);
    again.windows === 1 ? ok('a second click does not stack a second window') : fail('second click made ' + again.windows + ' windows');
    release();
    await settle(page, () => !!document.querySelector('.desk-v1-shell') && /Lazy load draft/.test(document.querySelector('.desk-v1-calendar-home')?.innerText || ''));
    const after = await page.evaluate(() => ({ windows: document.querySelectorAll('.modal-window[data-modal-id="__desk"]').length, preload: !!document.getElementById('desk-v1-preload') }));
    (after.windows === 1 && !after.preload) ? ok('when the load finishes the real Desk replaces the loading window') : fail('after the swap: ' + JSON.stringify(after));
    const paths = reqs.map((r) => r.split('?')[0]);
    const dups = paths.filter((r, i) => paths.indexOf(r) !== i);
    dups.length === 0 ? ok('a click before the load did not start a second load') : fail('requested twice: ' + dups.slice(0, 4).join(', '));
    pageErrors.length ? fail('page errors: ' + pageErrors.join(' | ')) : ok('zero page errors');
    await ctx.close();
  }

  // ── 6: the load fails, then Try again ──────────────────────────────────────
  {
    let failing = true;
    const { ctx, page, pageErrors } = await newPage(browser, {
      entry: async (route, pass) => (failing ? route.fulfill({ status: 500, contentType: 'text/plain', body: 'boom' }) : pass()),
    });
    await clickDesk(page);
    await settle(page, () => !!document.querySelector('#desk-v1-preload [data-store-gate="error"]'), null, 20000);
    const err = await page.evaluate(() => ({ text: document.getElementById('desk-v1-preload').innerText, retry: !!document.querySelector('#desk-v1-preload [data-store-retry]'), rows: document.querySelectorAll('.desk-v1-loading-day').length }));
    (/could not be loaded/i.test(err.text) && err.retry && err.rows === 0) ? ok('a failed load shows its own error with Try again, not a spinner') : fail('failure state: ' + JSON.stringify(err));
    failing = false;
    await page.click('#desk-v1-preload [data-store-retry]');
    await settle(page, () => !!document.querySelector('.desk-v1-shell') && /Lazy load draft/.test(document.querySelector('.desk-v1-calendar-home')?.innerText || ''), null, 30000);
    ok('Try again loads the Desk and opens it');
    pageErrors.filter((m) => !/Failed to fetch dynamically imported module|boom/.test(m)).length
      ? fail('page errors: ' + pageErrors.join(' | ')) : ok('no unexpected page errors');
    await ctx.close();
  }

  // ── 7: a non-Desk caller that needs Desk code ──────────────────────────────
  {
    const { ctx, page } = await newPage(browser);
    const viaLoad = await page.evaluate(async () => {
      const before = !!window.DeskV1Engines;
      await window.DeskLoad.ready();
      return { before, after: !!window.DeskV1Engines && typeof window.DeskV1Engines.list === 'function' };
    });
    viaLoad.after ? ok(`DeskLoad.ready() makes Desk code available to non-Desk callers (before: ${viaLoad.before})`) : fail('DeskLoad.ready() did not provide DeskV1Engines');
    await ctx.close();
  }
} finally {
  await browser.close();
}
if (bad) { console.error(`\n${bad} check(s) failed`); process.exit(1); }
console.log('\nall checks passed');
