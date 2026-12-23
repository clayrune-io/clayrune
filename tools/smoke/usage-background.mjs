#!/usr/bin/env node
/**
 * Usage report: "Unexplained use" and "Background calls" (dac7c0e5,
 * static/js/usage-background.js, GET /api/system/usage/background).
 * Real index.html and static files, no server, no network; the endpoint is a
 * fixture shaped like mc/run_ledger_report.report().
 *   cd tools/smoke && node usage-background.mjs [screenshot-dir]
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX = readFileSync(resolve(ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(ROOT);
const ORIGIN = 'http://mc.smoke.test';
const SHOTS = process.argv[2];
const json = (body, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) });

const group = (o) => ({ kind: 'text', uses_model: true, calls: 1, failed: 0, tokens_in: null, tokens_out: null,
  tokens_unknown: 0, last_at: '2026-12-23T10:00:00+00:00', wrapped: true, provider: 'claude', ...o });
const FULL = {
  days: 7, recorded_since: '2026-12-20T00:00:00+00:00',
  groups: [
    group({ feature: 'Memory: notes after a chat', calls: 12, failed: 1, tokens_in: 1234567, tokens_out: 4300, tokens_unknown: 2 }),
    group({ feature: '<img src=x onerror=window.__xss=1>', provider: 'codex', wrapped: false, tokens_unknown: 1 }),
    group({ feature: 'Codex usage meter read', provider: 'codex', kind: 'check', uses_model: false, calls: 300 }),
  ],
  recent: [{ run_id: 'a', feature: 'Memory: notes after a chat', provider: 'claude', model: 'haiku', project_id: 'demo',
    cause: 'session:ab12', started_at: '2026-12-23T10:00:00+00:00', ended_at: '2026-12-23T10:01:00+00:00',
    status: 'ok', tokens_in: 1200, tokens_out: null, incognito: 0 }],
  unexplained: [{ provider: 'codex', started_at: '2026-12-23T02:30:15+00:00', ended_at: '2026-12-23T17:04:48+00:00',
    from_points: 36, to_points: 80, rise_points: 44, recorded_minutes: 6.4, interval_minutes: 874.6,
    unexplained_points: 41.6, label: 'Not started by Clayrune, or not recorded', runs_without_end: 0 }],
};
const vday = (day, vendor, clayrune, state, o) => ({ day, vendor, clayrune, state, chats: clayrune, other: 0,
  without_tokens: 0, difference: vendor == null ? null : vendor - clayrune, provisional: false, ...o });
const VENDOR_DAYS = { provider: 'codex', label: 'Not started by Clayrune, or not recorded',
  read_at: '2026-12-23T20:00:00+00:00', error: null, days: [
    vday('2026-12-23', 1006800000, 64000000, 'gap', { provisional: true, without_tokens: 2 }),
    vday('2026-12-22', 160700000, 158200000, 'match'),
    vday('2026-12-21', null, 0, 'no_figure'),
    vday('2026-12-20', 221000000, 775600000, 'more_recorded'),
  ] };
FULL.vendor_days = VENDOR_DAYS;
const EMPTY = { days: 7, recorded_since: null, groups: [], recent: [], unexplained: [] };

const browser = await chromium.launch();
async function open(viewport, answer) {
  const page = await (await browser.newContext({ viewport })).newPage();
  const errors = [], calls = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    const hit = STATIC[url.pathname];
    if (url.pathname === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX });
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (url.pathname === '/api/system/usage/background') { calls.push(url.search); return route.fulfill(answer()); }
    if (['/api/projects', '/api/characters'].includes(url.pathname)) return route.fulfill(json([]));
    if (['/api/config', '/api/system/status', '/api/system/usage'].includes(url.pathname)) return route.fulfill(json({}));
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => window.openUsageReport && window.UsageBackground);
  await page.evaluate(() => window.openUsageReport());
  await page.waitForSelector('#usage-background-surface #ubg-refresh:not([disabled])', { state: 'attached' });
  return { page, errors, calls, surface: page.locator('#usage-background-surface') };
}

try {
  for (const [name, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 390, height: 844 }]]) {
    const { page, errors, calls, surface } = await open(viewport, () => json(FULL));
    const text = (await surface.innerText()).replace(/\s+/g, ' ');
    assert.match(text, /Codex: 41\.6 points of the weekly limit/);
    assert.match(text, /Not started by Clayrune, or not recorded\./);
    assert.match(text, /Meter 36% to 80%\. Clayrune recorded 6 minutes of work in 14\.6 hours/);
    assert.match(text, /1\.23M \+ 2 unknown/);
    assert.match(text, /\(start only\)/);
    const day = (n) => surface.locator('.uvd-day').nth(n).innerText().then(t => t.replace(/\s+/g, ' '));
    assert.match(await day(0), /1006\.8M 64\.0M \+942\.8M Not started by Clayrune, or not recorded\. 2 Clayrune run\(s\) have no token figure\. Today, still counting/);
    assert.doesNotMatch(await day(1), /Not started/, 'a small difference is not flagged');
    assert.match(await day(2), /no figure 0/);
    assert.match(await day(3), /-554\.6M Clayrune recorded more than OpenAI counted/);
    assert.equal(await surface.locator('.uvd-table').isVisible(), true);
    assert.equal(await page.evaluate(() => {
      const box = document.querySelector('#usage-background-surface').getBoundingClientRect();
      return [...document.querySelectorAll('.uvd-table td')].every(c => c.getBoundingClientRect().right <= box.right + 1);
    }), true, 'every day column is visible');
    assert.equal(await page.evaluate(() => window.__xss), undefined, 'names are escaped');
    const phone = name === 'phone';
    assert.equal(await surface.locator('.ub-cards').isVisible(), phone);
    assert.equal(await surface.locator('.ub-table-wrap').isVisible(), !phone);
    // The list stays open across a refresh.
    await surface.locator('.ubg-recent summary').click();
    await surface.locator('#ubg-refresh').click();
    await page.waitForSelector('#ubg-refresh:not([disabled])');
    assert.match(await surface.locator('.ubg-recent').innerText(), /because of session:ab12 · read 1\.2k, written unknown/);
    assert.equal(await page.evaluate(() => {
      const box = document.querySelector('#usage-background-surface');
      return box.scrollWidth <= box.clientWidth + 1;
    }), true, 'no sideways overflow');
    assert.equal(await page.evaluate(() => {
      const wrap = document.querySelector('#usage-background-surface .ub-table-wrap');
      return wrap.scrollWidth <= wrap.clientWidth + 1;
    }), true, 'every table column is visible');
    if (SHOTS) { await surface.scrollIntoViewIfNeeded(); await page.screenshot({ path: resolve(SHOTS, `usage-background-${name}.png`) }); }
    await surface.locator('#ubg-days').selectOption('30');
    await page.waitForFunction(() => !document.querySelector('#ubg-refresh').disabled);
    assert.deepEqual(calls, ['?days=7', '?days=7', '?days=30']);
    assert.deepEqual(errors, []);
    console.log(`ok ${name}: populated`);
  }
  for (const [name, vendor_days, expected] of [
    ['codex missing', { ...VENDOR_DAYS, read_at: null, error: 'Codex is not installed.', days: [] },
      /could not be read\. Codex is not installed\./],
    ['never read', { ...VENDOR_DAYS, read_at: null, days: [] }, /have not been read yet/],
  ]) {
    const { surface } = await open({ width: 390, height: 844 }, () => json({ ...EMPTY, vendor_days }));
    assert.match(await surface.innerText(), expected);
    assert.equal(await surface.locator('.uvd-table').count(), 0, 'no table of zeros');
    console.log(`ok ${name}`);
  }
  {
    const vendor_days = { ...VENDOR_DAYS, error: 'Codex did not answer.' };
    const { surface } = await open({ width: 390, height: 844 }, () => json({ ...EMPTY, vendor_days }));
    assert.match(await surface.innerText(), /The last read failed\. Codex did not answer\. These figures are from/);
    assert.equal(await surface.locator('.uvd-day').count(), 4);
    console.log('ok stale');
  }
  {
    const { surface } = await open({ width: 1440, height: 900 }, () => json(EMPTY));
    const text = await surface.innerText();
    assert.match(text, /No unexplained rise/);
    assert.match(text, /No background calls recorded/);
    assert.match(text, /Nothing recorded yet/);
    console.log('ok empty');
  }
  {
    const { surface } = await open({ width: 1440, height: 900 }, () => json({}, 500));
    assert.match(await surface.innerText(), /failed to load/);
    assert.doesNotMatch(await surface.innerText(), /No unexplained rise/, 'a failure is not "nothing found"');
    console.log('ok failure');
  }
  console.log('PASS usage-background');
} catch (e) {
  console.error('FAIL', e);
  process.exitCode = 1;
} finally {
  await browser.close();
}
