#!/usr/bin/env node
/**
 * The Learn window lists every lesson, and a person can scroll to the last one
 * and press its button. `.modal-content` clips its content, so without a
 * scrolling list the lessons past the fold could not be reached at all.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network).
 * Phone sizes use a real touch swipe, desktop the mouse wheel.
 *
 * RUN   cd tools/smoke && node learn-hub-scroll.mjs
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX_HTML = readFileSync(resolve(ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(ROOT);
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
const ORIGIN = 'http://mc.smoke.test';
const CASES = [
  { name: 'phone 412x820', width: 412, height: 820, touch: true },
  { name: 'phone 390x664', width: 390, height: 664, touch: true },
  { name: 'desktop 1440x900', width: 1440, height: 900, touch: false },
];

// Raw touch events: synthesizeScrollGesture sends no touchmove in headless.
async function swipeUp(page, cdp, x, height) {
  const send = (type, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] });
  const from = Math.round(height * 0.75), to = Math.round(height * 0.3);
  await send('touchStart', from);
  for (let y = from - 15; y >= to; y -= 15) { await send('touchMove', y); await page.waitForTimeout(16); }
  await send('touchEnd');
  await page.waitForTimeout(250);
}

async function runCase(browser, c) {
  const out = [];
  let bad = 0;
  const check = (cond, msg, detail = '') => { if (!cond) bad++; out.push(`  ${cond ? '✓' : '✗'} ${msg}${cond || !detail ? '' : ': ' + detail}`); };
  const ctx = await browser.newContext({ viewport: { width: c.width, height: c.height }, hasTouch: c.touch, isMobile: c.touch });
  try {
    await ctx.addInitScript(() => { if (location.protocol === 'http:') localStorage.setItem('walkthrough_done', '1'); });
    await ctx.route('**/*', (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      const hit = STATIC[path];
      if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
      if (path === '/api/projects') return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
      return route.abort();
    });
    const page = await ctx.newPage();
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openLearn === 'function', null, { timeout: 15000 });
    await page.evaluate(() => window.openLearn());
    await page.waitForSelector('.lrn-card');
    const look = () => page.evaluate(() => {
      const body = document.getElementById('lrn-hub-body').getBoundingClientRect();
      const cards = [...document.querySelectorAll('.lrn-card')];
      const btn = cards[cards.length - 1].querySelector('.lrn-card-go');
      const r = btn.getBoundingClientRect();
      const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      const boxes = cards.map((x) => x.getBoundingClientRect());
      return {
        count: cards.length, reachable: !!at && (at === btn || btn.contains(at)), x: body.left + body.width / 2, y: body.top + body.height / 2,
        gap: Math.min(...boxes.slice(1).map((b, i) => b.top - boxes[i].bottom)),
        last: btn.closest('.lrn-card').dataset.lesson, bottom: Math.round(r.bottom), headerTop: document.querySelector('[data-modal-id="__learn"] .modal-header, .modal-header')?.getBoundingClientRect().top,
      };
    });
    const before = await look();
    check(before.count >= 5 && !before.reachable, `${before.count} lessons, the last one starts below the fold`);
    check(before.gap >= 8, 'the cards do not touch each other', `gap ${before.gap}px`);
    const cdp = c.touch ? await ctx.newCDPSession(page) : null;
    for (let i = 0; i < 12 && !(await look()).reachable; i++) {
      if (cdp) await swipeUp(page, cdp, before.x, c.height);
      else { await page.mouse.move(before.x, before.y); await page.mouse.wheel(0, 300); await page.waitForTimeout(150); }
    }
    const after = await look();
    check(after.reachable, `${c.touch ? 'swiping' : 'the wheel'} reaches the last lesson (${after.last}) and its button`, `button bottom at ${after.bottom}px of ${c.height}`);
    check(after.headerTop === before.headerTop, 'the title and close button stay put');
    if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, `learn-hub-${c.width}.png`) });
  } catch (e) { bad++; out.push('  ✗ harness: ' + e.message); } finally { await ctx.close(); }
  return { name: c.name, out, bad };
}

const browser = await chromium.launch();
const results = await Promise.all(CASES.map((c) => runCase(browser, c)));
await browser.close();
for (const r of results) console.log(`== ${r.name}\n${r.out.join('\n')}`);
const bad = results.reduce((n, r) => n + r.bad, 0);
console.log(bad ? `FAIL: ${bad}` : 'PASS');
process.exit(bad ? 1 : 0);
