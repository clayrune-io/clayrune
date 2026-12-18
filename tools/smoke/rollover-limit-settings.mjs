#!/usr/bin/env node
/**
 * MC-1178 -- Settings > Providers > Per-character rollover limits, at 1440 and
 * 390 px. Pins:
 *   1. saved limits are listed; one below floor+min carries a warning naming the
 *      floor and the lowest working value, one with no floor says it cannot be
 *      checked, one high enough says nothing,
 *   2. a non-number and a value under the minimum are refused with no PUT,
 *   3. add / change / remove each PUT only context_rollover_by_character
 *      (+ passcode), through the passcode modal,
 *   4. no horizontal overflow, no uncaught page errors.
 *
 * Hermetic like plan-stall-settings.mjs: page + static assets from THIS
 * checkout, /api/* canned, everything else aborted.
 *
 * RUN: node tools/smoke/rollover-limit-settings.mjs
 */
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join, normalize } from 'node:path';
import { chromium } from 'playwright';

const __dirname = dirname(fileURLToPath(import.meta.url));
const STATIC_ROOT = resolve(__dirname, '..', '..', 'static');
const ORIGIN = 'http://mc.smoke.test';
const KEY = 'context_rollover_by_character';

const ok = (m) => console.log('  ✓ ' + m);
let bad = 0;
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, badMsg) => (cond ? ok(good) : fail(badMsg));

const browser = await chromium.launch();

async function run(width) {
  console.log(`\n${width}px`);
  let config = { default_provider: 'claude', [KEY]: {
    'global:dave': 100000, 'global:builder': 180000, 'global:fresh': 120000 } };
  const puts = [];
  const ctx = await browser.newContext({ viewport: { width, height: 900 } });
  const page = await ctx.newPage();
  await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));

  await page.route('**/*', (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html')
      return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8',
        body: readFileSync(resolve(STATIC_ROOT, 'index.html'), 'utf8') });
    if (path.startsWith('/static/')) {
      const file = normalize(join(STATIC_ROOT, path.slice('/static/'.length)));
      if (file.startsWith(STATIC_ROOT) && existsSync(file)) {
        const type = file.endsWith('.js') ? 'text/javascript; charset=utf-8'
          : file.endsWith('.css') ? 'text/css; charset=utf-8' : 'application/octet-stream';
        return route.fulfill({ status: 200, contentType: type, body: readFileSync(file, 'utf8') });
      }
      return route.abort();
    }
    if (path === '/api/projects') return json([{ id: 'p1', name: 'Project One' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/config' && req.method() === 'PUT') {
      const body = JSON.parse(req.postData() || '{}');
      puts.push(body);
      const { passcode, ...rest } = body;
      config = { ...config, ...rest };
      return json({ ok: true });
    }
    if (path === '/api/config') return json(config);
    if (path === '/api/agent/providers') return json({ providers: [], default: 'claude' });
    if (path === '/api/characters') {
      const globals = ['dave', 'builder', 'fresh', 'wren'].map(name => ({ name, scope: 'global' }));
      return json(url.searchParams.get('project_id')
        ? [{ name: 'qa', scope: 'project' }, ...globals] : globals);
    }
    if (path === '/api/rollover/character-floors') return json({ min_threshold: 60000, floors: {
      'global:dave': { low: 85000, high: 89000, count: 4 },
      'global:builder': { low: 74000, high: 75000, count: 3 } } });
    return route.abort();
  });

  const humanProof = async () => {
    await page.waitForSelector('[data-modal-id^="__human-proof-"]', { timeout: 5000 });
    await page.evaluate(() => {
      const win = document.querySelector('[data-modal-id^="__human-proof-"]');
      const id = win.dataset.modalId;
      document.getElementById('hp-passcode-' + id).value = 'smoke-dash-passcode';
      window._hpSubmit(id);
    });
  };
  const section = '#rollover-limit-section';
  const row = (ref) => `${section} .rollover-limit-row[data-ref="${ref}"]`;
  const note = async (ref) => (await page.locator(row(ref) + ' .rollover-limit-note').allTextContents()).join('');
  const status = () => page.locator('#rollover-limit-status').textContent();
  const settled = (text) => page.waitForFunction((t) =>
    document.getElementById('rollover-limit-status').textContent === t, text, { timeout: 5000 });

  try {
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openSettings === 'function', { timeout: 20000 });
    await page.waitForTimeout(500);
    await page.evaluate(() => window.openSettings());
    await page.waitForSelector(section, { state: 'attached', timeout: 10000 });
    await page.evaluate(() => {
      window.drillSettings('providers');
      const idx = [...document.querySelectorAll('[data-cat="providers"] .settings-section-title')]
        .findIndex(t => t.textContent.trim() === 'Per-character rollover limits');
      window.drillSettingsSub(idx);
    });
    await page.waitForSelector(row('global:dave'), { state: 'visible', timeout: 5000 });
    await page.waitForFunction(() =>
      document.querySelector('#rollover-limit-section option[value="project:qa"]'), { timeout: 5000 });

    const dave = await note('global:dave');
    check(dave.startsWith('This limit is ignored.') && dave.includes('85,000 to 89,000')
        && dave.includes('Lowest value that works: 149,000'),
      'limit below every recent floor: warning names the floors and 149,000', 'dave note: ' + dave);
    check(await note('global:builder') === '', 'limit above floor+60,000: no warning',
      'builder note: ' + await note('global:builder'));
    const fresh = await note('global:fresh');
    check(fresh.startsWith('Cannot check this yet'), 'no floor: says it cannot be checked', 'fresh note: ' + fresh);

    const add = `${section} .rollover-limit-add`;
    for (const [value, expected] of [
      ['12.5', 'Not saved: enter a whole number of tokens.'],
      ['lots', 'Not saved: enter a whole number of tokens.'],
      ['', 'Not saved: enter a whole number of tokens.'],
      ['59999', 'Not saved: a limit must be at least 60,000 tokens.'],
    ]) {
      await page.selectOption(add + ' select', 'global:wren');
      await page.fill(add + ' input', value);
      await page.click(add + ' button');
      check(await status() === expected && puts.length === 0,
        `refuses "${value}" before saving`, `"${value}": status=${await status()} puts=${puts.length}`);
    }

    const savedExactly = (expected, label) => {
      const last = puts.at(-1) || {};
      check(Object.keys(last).sort().join() === `${KEY},passcode`
          && JSON.stringify(Object.entries(last[KEY]).sort()) === JSON.stringify(Object.entries(expected).sort()),
        label, 'PUT bodies: ' + JSON.stringify(puts));
    };

    await page.selectOption(add + ' select', 'project:qa');
    await page.fill(add + ' input', '210,000');
    await page.click(add + ' button');
    await humanProof();
    await settled('Saved.');
    savedExactly({ 'global:dave': 100000, 'global:builder': 180000, 'global:fresh': 120000, 'project:qa': 210000 },
      'add PUTs only the map (+ passcode)');
    check(await page.locator(row('project:qa')).count() === 1, 'added row is listed', 'added row missing');

    await page.fill(row('global:dave') + ' input', '149000');
    await page.click(row('global:dave') + ' button[data-act="change"]');
    await humanProof();
    await page.waitForFunction(() => !document.querySelector(
      '.rollover-limit-row[data-ref="global:dave"] .rollover-limit-note'), { timeout: 5000 });
    check(config[KEY]['global:dave'] === 149000, 'change saves and the warning clears at floor+60,000',
      'dave=' + config[KEY]['global:dave']);

    await page.click(row('global:builder') + ' button[data-act="remove"]');
    await humanProof();
    await settled('Removed.');
    savedExactly({ 'global:dave': 149000, 'global:fresh': 120000, 'project:qa': 210000 },
      'remove PUTs the map without that character');
    check(await page.locator(row('global:builder')).count() === 0, 'removed row is gone', 'row still there');

    const overflow = await page.evaluate(() => {
      const box = document.getElementById('rollover-limit-section').getBoundingClientRect();
      return [...document.querySelectorAll('#rollover-limit-section input, #rollover-limit-section select, #rollover-limit-section button')]
        .filter(el => { const r = el.getBoundingClientRect(); return r.right > box.right + 1 || r.left < box.left - 1; })
        .length + (box.right > innerWidth ? 1 : 0);
    });
    check(overflow === 0, 'controls stay inside the section', overflow + ' overflowing');
    await page.screenshot({ path: resolve(__dirname, '..', '..', '_scratch', `rollover-limits-${width}.png`) });

    pageErrors.length === 0 ? ok('no uncaught page errors throughout')
      : pageErrors.forEach(e => fail('uncaught: ' + e));
  } finally {
    await ctx.close();
  }
}

try {
  await run(1440);
  await run(390);
} finally {
  await browser.close();
}

console.log(bad ? '\nFAILED (' + bad + ')' : '\nALL PASS');
process.exit(bad ? 1 : 0);
