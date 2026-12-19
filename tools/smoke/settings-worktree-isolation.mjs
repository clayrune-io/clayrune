/** Hermetic click-through of the install-wide worktree switch against this checkout's assets.
 *
 * Set SHOT_DIR to save a screenshot of the row at each width.
 */
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const assets = loadStaticJsCss(root);
const SHOT_DIR = process.env.SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const KEY = 'worktree_isolation_enabled';
const TOGGLE = `[onclick*="${KEY}"]`;
const PROOF = '[data-modal-id^="__human-proof-"]';

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 900 } });
    const page = await context.newPage();
    let config = {};               // a fresh install: the key is unset
    let refuse = false;
    const puts = [], errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    await page.route('**/*', route => {
      const request = route.request(), path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: readFileSync(root + 'static/index.html', 'utf8') });
      if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
      if (path === '/api/projects') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/agent/providers') return json({ providers: [], default: 'claude' });
      if (path === '/api/config') {
        if (request.method() === 'PUT') {
          const body = request.postDataJSON();
          puts.push(body);
          if (refuse) return json({ error: 'synthetic refusal' }, 400);
          const { passcode, ...settings } = body;
          config = { ...config, ...settings };
          return json({ ok: true });
        }
        return json(config);
      }
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/');
    await page.waitForFunction(() => typeof window.openSettings === 'function');

    const toggle = page.locator(TOGGLE);
    const isOn = async () => (await toggle.getAttribute('class')).split(' ').includes('on');
    const open = async () => {
      await page.evaluate(() => window.closeModalById('__settings'));
      // Closing on mobile unwinds history asynchronously; let popstate finish.
      await page.waitForTimeout(250);
      await page.evaluate(() => window.openSettings());
      await page.waitForSelector(TOGGLE, { state: 'attached' });
      await page.evaluate(() => {
        window.drillSettings('system');
        const sections = [...document.querySelectorAll('[data-cat="system"] .settings-section')];
        const index = sections.findIndex(s => s.querySelector('.settings-section-title')?.textContent.trim() === 'Runtime and availability');
        if (index < 0) throw new Error('Runtime and availability missing');
        window.drillSettingsSub(index);
      });
      await toggle.waitFor({ state: 'visible' });
    };
    const answer = async submit => {
      await page.waitForSelector(PROOF);
      await page.evaluate(submit => {
        const id = document.querySelector('[data-modal-id^="__human-proof-"]').dataset.modalId;
        if (!submit) return window.closeModalById(id);
        document.getElementById(`hp-passcode-${id}`).value = 'synthetic-smoke-passcode';
        window._hpSubmit(id);
      }, submit);
      await page.waitForSelector(PROOF, { state: 'detached' });
    };
    const waitState = on => page.waitForFunction(
      ([sel, on]) => document.querySelector(sel)?.classList.contains('on') === on, [TOGGLE, on]);

    await open();
    assert.equal(await isOn(), false, 'unset reads as off');
    assert.equal(puts.length, 0, 'opening Settings saves nothing');

    for (const value of [true, false]) {
      await toggle.click();
      await answer(true);
      await waitState(value);
      await page.waitForFunction(() => /Setting saved/.test(document.body.innerText));
      assert.equal(config[KEY], value);
      assert.deepEqual(Object.keys(puts.at(-1)).sort(), ['passcode', KEY]);
      await open();
      assert.equal(await isOn(), value, 'the saved value is read back');
    }

    config = { [KEY]: true };
    await open();
    assert.equal(await isOn(), true, 'a saved ON value is shown');

    refuse = true;
    await toggle.click();
    await answer(true);
    await page.waitForFunction(() => /synthetic refusal/.test(document.body.innerText));
    await waitState(true);
    assert.equal(config[KEY], true, 'a refused save changes nothing');
    refuse = false;

    const before = puts.length;
    await toggle.click();
    await answer(false);
    await waitState(true);
    assert.equal(puts.length, before, 'a cancelled passcode prompt sends nothing');

    if (SHOT_DIR) {
      await open();
      await page.waitForTimeout(3500);   // let the toasts leave
      await page.screenshot({ path: resolve(SHOT_DIR, `settings-worktree-isolation-${width}.png`) });
    }

    // The search box lives on the category list, which is where Settings opens.
    for (const query of ['worktree', 'own copy']) {
      await page.evaluate(() => window.closeModalById('__settings'));
      await page.waitForTimeout(250);
      await page.evaluate(() => window.openSettings());
      await page.fill('#settings-search', query);
      await toggle.waitFor({ state: 'visible', timeout: 5000 });
    }

    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: unset is off, save on/off, reload, refused and cancelled saves revert, search finds it`);
    await context.close();
  }
} finally {
  await browser.close();
}
