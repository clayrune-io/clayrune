/** Hermetic Settings click-through. Set SHOT_DIR to save the row at both widths. */
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const assets = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const shotDir = process.env.SHOT_DIR;
if (shotDir) mkdirSync(shotDir, { recursive: true });

const key = 'agent_survive_restart_enabled';
const passcode = 'synthetic-smoke-passcode';
const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 900 } });
    const page = await context.newPage();
    const config = { setup_completed: true };
    const puts = [], errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    await page.route('**/*', route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({
        status, contentType: 'application/json', body: JSON.stringify(body),
      });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
      if (path === '/api/projects') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/agent/providers') return json({ providers: [], default: 'claude' });
      if (path === '/api/config') {
        if (request.method() === 'PUT') {
          const body = request.postDataJSON();
          puts.push(body);
          if (body.passcode !== passcode) return json({ error: 'bad_passcode' }, 403);
          config[key] = body[key];
          return json({ ok: true });
        }
        return json(config);
      }
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/');
    await page.waitForFunction(() => typeof window.openSettings === 'function');

    const modal = page.locator('[data-modal-id="__settings"]');
    const row = modal.locator('.settings-row').filter({ hasText: 'Pick chats back up after a restart' });
    const toggle = row.locator(`[onclick*="${key}"]`);
    const isOn = () => toggle.evaluate(element => element.classList.contains('on'));
    const openRuntime = async () => {
      await page.evaluate(() => window.openSettings());
      await modal.getByRole('button', { name: /^System\b/ }).click();
      await modal.getByRole('button', { name: 'Runtime and availability' }).click();
      await toggle.waitFor({ state: 'visible' });
    };
    const closeSettings = async () => {
      await page.evaluate(() => window.closeModalById('__settings'));
      await modal.waitFor({ state: 'detached' });
      // On mobile, closing a drilled-in modal also unwinds browser history.
      await page.waitForTimeout(250);
    };

    await openRuntime();
    assert.equal(await isOn(), false, 'unset reads as off');
    assert.match(await row.innerText(), /you may lose its reply/);
    if (shotDir) {
      await row.scrollIntoViewIfNeeded();
      await page.screenshot({ path: resolve(shotDir, `settings-restart-pickup-${width}.png`) });
    }

    for (const value of [true, false]) {
      await toggle.click();
      const proof = page.locator('[data-modal-id^="__human-proof-"]');
      await proof.locator('input[id^="hp-passcode-"]').fill(passcode);
      assert.equal(puts.length, value ? 0 : 1, 'no write before confirmation');
      await proof.getByRole('button', { name: 'Confirm', exact: true }).click();
      await proof.waitFor({ state: 'detached' });
      await page.waitForFunction(() => /Setting saved/.test(document.body.innerText));
      assert.deepEqual(puts.at(-1), { [key]: value, passcode });
      assert.equal(await isOn(), value);
      await closeSettings();
      await openRuntime();
      assert.equal(await isOn(), value, 'saved value survives reopening Settings');
    }

    await closeSettings();
    await page.evaluate(() => window.openSettings());
    await modal.locator('#settings-search').fill('restart');
    await toggle.waitFor({ state: 'visible' });
    assert.deepEqual(errors, []);
    assert.equal(puts.length, 2);
    console.log(`PASS ${width}px: off by default, passcode-gated save on/off, reopen, restart search`);
    await context.close();
  }
} finally {
  await browser.close();
}
