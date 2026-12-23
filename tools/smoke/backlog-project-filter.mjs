#!/usr/bin/env node
/**
 * All Backlog Items: the project filter, alone and with the ticket number sort,
 * across a poll, and on a phone. Real page, stubbed API, no running server.
 *
 * RUN: node tools/smoke/backlog-project-filter.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const rd = (p) => readFileSync(resolve(ROOT, p), 'utf8');
const MIME = { '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.svg': 'image/svg+xml' };
const BASE = JSON.parse(rd('tools/smoke/fixtures/projects.json'));

const item = (id, num, priority, status = 'open') => ({ id, key: `T-${num}`, num, text: id, status, priority,
  source: 'dashboard', links: [], notes: [], attachments: [] });
const items = {
  smoke_alpha: [item('a-low', 9, 'low'), item('a-high', 2, 'high'), item('a-done', 11, 'high', 'done')],
  smoke_beta: [item('b-high', 5, 'high'), item('b-normal', 7, 'normal')],
};
const projects = () => BASE.map((p) => {
  const own = items[p.id] || [];
  const done = own.filter((i) => i.status === 'done').length;
  return { ...p, backlog: [], backlog_total_count: own.length, backlog_done_count: done,
    backlog_open_count: own.length - done, backlog_seq: 20 };
});
// Listed by the server, but with no items: it must not be offered.
const EMPTY = { ...BASE[0], id: 'smoke_empty', name: 'Smoke Test Empty', backlog: [], backlog_total_count: 0 };

function handle(route) {
  const path = new URL(route.request().url()).pathname;
  const send = (contentType, body) => route.fulfill({ status: 200, contentType, body });
  const json = (body) => send('application/json', JSON.stringify(body));
  if (path === '/' || path === '/index.html') return send('text/html; charset=utf-8', rd('static/index.html'));
  const ext = path.slice(path.lastIndexOf('.'));
  if (path.startsWith('/static/') && !path.includes('..') && MIME[ext]) {
    try { return send(MIME[ext], rd(path.slice(1))); } catch { return route.abort(); }
  }
  if (path === '/api/projects') return json([...projects(), EMPTY]);
  if (path === '/api/config') return json({});
  const m = path.match(/^\/api\/project\/([^/]+)\/backlog$/);
  if (m) return json(items[m[1]] || []);
  if (/\/(agent|terminal)\/status$/.test(path)) return json({ sessions: [] });
  return route.abort();
}

let bad = 0;
const check = (cond, what, got) => {
  if (cond) console.log('  ✓ ' + what);
  else { console.error(`  ✗ ${what}: ${JSON.stringify(got)}`); bad++; }
};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const browser = await chromium.launch();
try {
  for (const viewport of [{ width: 1400, height: 900 }, { width: 390, height: 844 }]) {
    console.log(`${viewport.width}px`);
    const page = await (await browser.newContext({ viewport })).newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message || String(e)));
    await page.route('**/*', handle);
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.length >= 3
      && window.openAllBacklog, null, { timeout: 20000 });
    await page.evaluate(() => window.openAllBacklog());
    await page.waitForFunction(() => document.querySelectorAll('#abl-list .backlog-item').length === 4,
      null, { timeout: 20000 }).catch(() => {});
    const rows = () => page.$$eval('#abl-list .backlog-num', (n) => n.map((e) => e.textContent));
    const expectRows = async (want, what) => { const got = await rows(); check(same(got, want), what, got); };

    await expectRows(['T-2', 'T-5', 'T-7', 'T-9'], 'all projects: every open item');
    const options = await page.$$eval('#abl-project option', (n) => n.map((e) => e.textContent));
    check(same(options, ['All projects', 'Smoke Test Alpha', 'Smoke Test Beta']),
      'the filter offers the projects that have items', options);

    await page.selectOption('#abl-project', 'smoke_alpha');
    await expectRows(['T-2', 'T-9'], 'one project: only its items');
    const count = await page.textContent('#abl-count');
    check(count === '2 items', 'the count follows the filter', count);
    await page.selectOption('#abl-sort', 'num_desc');
    await expectRows(['T-9', 'T-2'], 'with the ticket number sort, newest first');
    await page.selectOption('#abl-status', 'all');
    await expectRows(['T-11', 'T-9', 'T-2'], 'with the status filter');

    // A poll re-renders the view. The choice stays and the options are not rebuilt.
    const after = await page.evaluate(async () => {
      document.querySelector('#abl-project option').dataset.mark = '1';
      await window.fetchProjects();
      window.renderAllBacklog();
      return { value: document.getElementById('abl-project').value,
        kept: !!document.querySelector('#abl-project option[data-mark]') };
    });
    check(after.value === 'smoke_alpha' && after.kept, 'a poll keeps the choice and an open dropdown', after);
    await expectRows(['T-11', 'T-9', 'T-2'], 'a poll keeps the filtered rows');

    await page.selectOption('#abl-project', 'all');
    await page.selectOption('#abl-status', 'open');
    await expectRows(['T-9', 'T-7', 'T-5', 'T-2'], 'back to all projects, sorted by number');

    const box = await page.locator('#abl-project').boundingBox();
    check(box && box.x >= 0 && box.x + box.width <= viewport.width, 'the filter is fully on screen', box);
    const uncaught = errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    check(uncaught.length === 0, 'no uncaught JS error', uncaught);
    await page.close();
  }
} finally {
  await browser.close();
}
console.log(bad ? `\nFAILED (${bad})` : '\nALL PASS');
process.exit(bad ? 1 : 0);
