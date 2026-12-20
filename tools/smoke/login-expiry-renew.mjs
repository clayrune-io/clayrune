#!/usr/bin/env node
/**
 * "Your Claude sign-in ends on ..." row on the home screen: Renew works on every
 * device (the page is served from a host that is not localhost), and the link
 * comes with a place to paste the code, on desktop and phone width.
 *
 * The server is stubbed (page.route). RUN: cd tools/smoke && node login-expiry-renew.mjs
 * LER_SHOTS=<dir> saves pictures.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..', '..');
const INDEX_HTML = readFileSync(resolve(ROOT, 'static', 'index.html'), 'utf8');
const PROJECTS = readFileSync(resolve(HERE, 'fixtures', 'projects.json'), 'utf8');
const STATIC = loadStaticJsCss(ROOT);
const ORIGIN = 'http://mc.smoke.test';
const URL_OUT = 'https://claude.example/oauth/authorize?code=true&client_id=00000000-0000-0000-0000-000000000000&state=' + 'x'.repeat(120);
const NOTICE = { expires_at: '2027-01-07T07:40:50.000Z', expired: false, days_left: 9,
  text: 'Your Claude sign-in ends on 2027-01-07 07:40 UTC. Press Renew in Clayrune to sign in again.' };

async function run(width, height, how) {
  const label = `${width}px, ${how}`;
  let bad = 0;
  const check = (c, m) => { console.log(`  ${c ? 'ok  ' : 'FAIL'} [${label}] ${m}`); if (!c) bad++; };
  let notice = NOTICE, dateReads = 0;
  const posts = [], dialogs = [], errs = [];
  const browser = await chromium.launch();
  try {
    const page = await (await browser.newContext({ viewport: { width, height } })).newPage();
    page.on('pageerror', (e) => errs.push(e.message || String(e)));
    page.on('dialog', (d) => { dialogs.push(d.type() + ': ' + d.message()); d.dismiss(); });
    await page.route('**/*', (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = (o) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(o) });
      if (path === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
      if (req.method() === 'POST') posts.push([path, req.postData() || '']);
      if (path === '/api/projects') return json(JSON.parse(PROJECTS));
      if (path === '/api/config') return json({});
      if (path === '/api/agent/claude/auth-status') return json({ ok: true, reason: null, last_probe_at: 'x', login_expiry: notice });
      if (path === '/api/claude/auth-probe') return json({ ok: true });
      if (path === '/api/agent/provider/claude/auth') { dateReads++; return json({ name: 'claude' }); }
      if (path === '/api/agent/claude/auth-login-remote') return json({ ok: true, remote_capable: true, status: 'url_ready', url: URL_OUT });
      if (path === '/api/agent/claude/auth-login-remote/code') { notice = null; return json({ ok: true, output_tail: 'Login successful.' }); }
      return route.abort();
    });
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.refreshAuthStatus === 'function' && typeof window.renderWaitingOnYou === 'function');
    await page.evaluate(() => window.refreshAuthStatus());
    const row = page.locator('.woy-row[data-project-id="__login_expiry__"]');
    await row.waitFor({ timeout: 8000 });
    check(await row.count() === 1, 'one row');
    check(await row.locator('button').innerText() === 'Renew', 'the button says Renew');
    const fits = (b) => b && b.x >= 0 && b.x + b.width <= width && b.y >= 0 && b.y + b.height <= height;
    check(fits(await row.locator('button').boundingBox()), 'the button is on the screen');
    if (process.env.LER_SHOTS) await page.screenshot({ path: `${process.env.LER_SHOTS}/renew_${width}_row.png` });

    if (how === 'settings box present') {  // a box in a Settings row must not take the link
      await page.evaluate(() => {
        const d = document.createElement('div');
        d.innerHTML = '<div data-remote-login-anchor="claude"></div><div id="settings-remote-login-claude">old</div>';
        d.style.display = 'none'; document.body.appendChild(d);
      });
    }
    await row.locator('button').click();
    const win = page.locator('[data-modal-id="__remote-login-claude"]');
    await win.waitFor({ timeout: 8000 });
    const code = win.locator('#settings-remote-code-claude');
    check(await code.isVisible(), 'the dialog has a box for the code');
    check(await win.locator(`a[href="${URL_OUT}"]`).isVisible(), 'the dialog shows the link');
    check(await page.locator('#settings-remote-login-claude').count() === 1, 'one sign-in box in the page');
    const content = await win.locator('.modal-content').boundingBox();
    check(fits(content), 'the dialog fits the screen: ' + JSON.stringify(content));
    await code.fill('abc#def');
    await page.evaluate(() => window.renderWaitingOnYou());  // the home screen redraws every few seconds
    check(await code.inputValue() === 'abc#def', 'a redraw of the home screen keeps the typed code');
    if (process.env.LER_SHOTS) await page.screenshot({ path: `${process.env.LER_SHOTS}/renew_${width}_dialog.png` });
    await win.locator('button', { hasText: 'Submit' }).click();
    await win.waitFor({ state: 'detached', timeout: 8000 });
    await row.waitFor({ state: 'detached', timeout: 8000 });
    check(dateReads >= 1, 'the end date is read again after the code');
    check(posts.some(([p, b]) => p.endsWith('/auth-login-remote/code') && JSON.parse(b).code === 'abc#def'), 'the code went to the sign-in');
    check(!posts.some(([p]) => p.includes('login-launch')), 'no terminal was opened on the host');
    check(!dialogs.length, 'no browser prompt: ' + dialogs.join(' | '));
    const real = errs.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    check(!real.length, 'no page errors: ' + real.join(' | '));
  } catch (e) {
    console.error(`  FAIL [${label}]`, e.stack || e, posts.map((p) => p[0]), dialogs, errs); bad++;
  } finally { await browser.close().catch(() => {}); }
  return bad;
}

const bad = (await Promise.all([
  run(1440, 900, 'plain'), run(390, 844, 'plain'), run(1440, 900, 'settings box present'),
])).reduce((a, b) => a + b, 0);
console.log(bad ? 'FAILED' : 'ALL PASS');
process.exit(bad ? 1 : 0);
