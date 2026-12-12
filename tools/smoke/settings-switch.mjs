#!/usr/bin/env node
// Floor defaults: the on/off controls must be real, visible switches (>=18px),
// with a clear checked/unchecked state, at desktop and phone width.
// Regression: `.floor-preferences-body input{min-width:0}` let the flex row squeeze
// a bare checkbox to ~6px, and the <=960px rule made it 6x44.
import assert from 'node:assert/strict';
import {readFileSync, mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {dirname, resolve} from 'node:path';
import {chromium} from 'playwright';
import {loadStaticJsCss} from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const STATIC = loadStaticJsCss(ROOT);
const SHOTS = resolve(ROOT, '_scratch/settings-switch');
mkdirSync(SHOTS, {recursive: true});
const KEYS = ['browser_unattended_operate_enabled', 'test_run_progress_enabled', 'masked_test_verdict_enabled', 'agent_emojis_enabled'];
const browser = await chromium.launch();
const shots = [];
try {
  for (const width of [1440, 390]) {
    const errors = [];
    const ctx = await browser.newContext({viewport: {width, height: 900}});
    const page = await ctx.newPage();
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    page.on('pageerror', e => errors.push(e.message));
    const config = {setup_completed: true, default_provider: 'claude', user_name: 'Example user',
      agent_name: 'Helper', agent_avatar: '', agent_max_turns: 0, agent_permission_mode: '',
      browser_unattended_operate_enabled: true, test_run_progress_enabled: false,
      masked_test_verdict_enabled: true, agent_emojis_enabled: false, test_run_retention_days: 14, quick_replies: []};
    await page.route('**/*', route => {
      const path = new URL(route.request().url()).pathname;
      const json = d => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(d)});
      if (path === '/') return route.fulfill({status: 200, contentType: 'text/html', body: readFileSync(resolve(ROOT, 'static/index.html'), 'utf8')});
      if (STATIC[path]) return route.fulfill({status: 200, contentType: STATIC[path][0], body: STATIC[path][1]});
      if (path === '/api/projects') return json([]);
      if (path === '/api/config') return json(config);
      if (path === '/api/avatars') return json({figures: []});
      return json({});
    });
    await page.goto('http://mc.smoke.test/', {waitUntil: 'domcontentloaded'});
    await page.waitForFunction(() => typeof window.openFloorPreferences === 'function');
    await page.evaluate(() => window.openFloorPreferences());
    await page.waitForSelector('#floor-pref-agent_emojis_enabled');
    const measure = () => page.evaluate(keys => keys.map(k => {
      const el = document.getElementById('floor-pref-' + k), r = el.getBoundingClientRect();
      return {k, w: r.width, h: r.height, checked: el.checked, bg: getComputedStyle(el).backgroundColor};
    }), KEYS);
    const before = await measure();
    for (const m of before) {
      assert.ok(m.w >= 18 && m.h >= 18, `${width}px: ${m.k} is ${m.w}x${m.h}`);
    }
    assert.deepEqual(before.map(m => m.checked), [true, false, true, false]);
    assert.notEqual(before[0].bg, before[1].bg, 'checked and unchecked look the same');
    for (const [name, key] of [['checked', KEYS[0]], ['unchecked', KEYS[1]]]) {
      await page.locator('#floor-pref-' + key).scrollIntoViewIfNeeded();
      const file = resolve(SHOTS, `floor-defaults-${width}-${name}.png`);
      await page.screenshot({path: file}); shots.push(file);
    }
    // Both states in one frame is the real test: scroll so rows 1-4 are all visible where they fit.
    await page.locator('#floor-pref-agent_emojis_enabled').scrollIntoViewIfNeeded();
    const mixed = resolve(SHOTS, `floor-defaults-${width}-bottom.png`);
    await page.screenshot({path: mixed}); shots.push(mixed);
    // el.checked keeps working: click the label text, and click the switch itself.
    await page.click('label[for="floor-pref-agent_emojis_enabled"]');
    assert.equal(await page.$eval('#floor-pref-agent_emojis_enabled', e => e.checked), true, 'label click toggles');
    await page.locator('#floor-pref-test_run_progress_enabled').scrollIntoViewIfNeeded();
    await page.click('#floor-pref-test_run_progress_enabled');
    assert.equal(await page.$eval('#floor-pref-test_run_progress_enabled', e => e.checked), true, 'switch click toggles');
    const after = resolve(SHOTS, `floor-defaults-${width}-toggled.png`);
    await page.screenshot({path: after}); shots.push(after);
    // Keyboard focus is visible.
    await page.focus('#floor-pref-masked_test_verdict_enabled');
    await page.keyboard.press('Tab'); await page.keyboard.press('Shift+Tab');
    const outline = await page.$eval('#floor-pref-masked_test_verdict_enabled', e => getComputedStyle(e).outlineStyle);
    assert.notEqual(outline, 'none', 'no focus ring');
    assert.deepEqual(errors, [], 'page errors: ' + errors.join('; '));
    await ctx.close();
  }
  console.log('settings-switch: ok');
  for (const s of shots) console.log(s);
} finally { await browser.close(); }
