#!/usr/bin/env node
/**
 * MC-1258: the project window drifts right on the phone and stays there.
 *
 * ROOT CAUSE: interactions.js modalDragStart let a touch on .modal-header drag
 * any managed window, phone sheets included. The empty strip between the title
 * and the header buttons is a drag handle there, the position is clamped to >= 0,
 * so the sheet could only leave through the right/bottom edge.
 *
 * Reproduced first on a real Android WebView (window at 23,58 after one swipe).
 *
 * RUN   node tools/smoke/mobile-modal-no-drift.mjs
 * Exit  0 = fixed; 1 = regression.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_no_drift';
const STATIC = loadStaticJsCss(REPO_ROOT);
const ANDROID_UA = 'Mozilla/5.0 (Linux; Android 14; SM-F956B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36';

const PROJECT = {
  id: PID, name: 'No Drift Smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-09-02T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true, roster: [],
};

let bad = 0;
const check = (cond, pass, failMsg) => {
  if (cond) console.log('  ✓ ' + pass);
  else { console.error('  ✗ ' + (failMsg || pass)); bad++; }
};

async function withModal(options, run) {
  const browser = await chromium.launch();
  try {
    const ctx = await browser.newContext(options);
    const page = await ctx.newPage();
    await page.addInitScript(() => {
      localStorage.setItem('walkthrough_done', '1');
      window.__ts = [];
      window.addEventListener('touchstart', (e) => window.__ts.push(e.defaultPrevented), { passive: true });
    });
    await page.route('**/*', (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      const hit = STATIC[path];
      if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
      const json = (o) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(o) });
      if (path === '/api/projects') return json([PROJECT]);
      if (path === '/api/config') return json({});
      if (path === '/api/characters') return json([]);
      return route.abort();
    });
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
    await page.evaluate((pid) => openProjectModal(pid), PID);
    await page.waitForSelector(`.modal-window[data-modal-id="${PID}"] .modal-header`);
    await page.waitForTimeout(300);
    await run(page, ctx);
  } finally {
    await browser.close();
  }
}

const position = (page) => page.evaluate((pid) => {
  const r = document.querySelector(`.modal-window[data-modal-id="${pid}"]`).getBoundingClientRect();
  return { left: Math.round(r.left), top: Math.round(r.top) };
}, PID);

// A header point with no control under the finger: what a drag can start on.
const headerGap = (page) => page.evaluate((pid) => {
  const header = document.querySelector(`.modal-window[data-modal-id="${pid}"] .modal-header`);
  const r = header.getBoundingClientRect();
  const controls = 'input, button, select, textarea, a, label, summary, [role="button"], [contenteditable]';
  for (let y = r.top + r.height / 2; y < r.bottom; y += 3) {
    for (let x = r.left + 20; x < r.right - 20; x += 5) {
      // Clear on both sides too: a touch rounds onto a control one pixel away.
      const clear = [-12, 0, 12].every((dx) => {
        const el = document.elementFromPoint(x + dx, y);
        return el && header.contains(el) && !el.closest(controls);
      });
      if (clear) return { x, y };
    }
  }
  return null;
}, PID);

async function touchDrag(ctx, page, from, dx, dy) {
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] });
  for (let i = 1; i <= 6; i++) {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: from.x + (dx * i) / 6, y: from.y + (dy * i) / 6 }] });
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await page.waitForTimeout(150);
  await cdp.detach();
}

async function mouseDrag(page, from, dx, dy) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + dx, from.y + dy, { steps: 6 });
  await page.mouse.up();
  await page.waitForTimeout(150);
}

async function staysPut(label, options) {
  console.log(label);
  await withModal(options, async (page, ctx) => {
    const start = await position(page);
    const gap = await headerGap(page);
    check(!!gap, 'premise: the header has a control-free spot');
    const unmoved = async (how) => {
      const now = await position(page);
      check(now.left === start.left && now.top === start.top,
        `${how}: window stays at ${start.left},${start.top}`,
        `${how}: window moved from ${start.left},${start.top} to ${now.left},${now.top}`);
    };
    await page.evaluate(() => { window.__ts.length = 0; });
    await touchDrag(ctx, page, gap, 40, 60);
    await unmoved('touch drag on the header');
    const prevented = await page.evaluate(() => window.__ts.slice());
    check(prevented.length > 0 && prevented.every((p) => !p), 'the header touch is not preventDefault()ed, so a tap there still clicks');
    await mouseDrag(page, gap, 40, 60);
    await unmoved('mouse drag on the header');
  });
}

await staysPut('phone (412x883)', { viewport: { width: 412, height: 883 }, hasTouch: true });
await staysPut('phone in landscape, wider than 960 (1000x460, Android UA)', { viewport: { width: 1000, height: 460 }, hasTouch: true, userAgent: ANDROID_UA });

console.log('inline offset from any source on the phone layout');
await withModal({ viewport: { width: 1280, height: 800 } }, async (page) => {
  // Desktop placement leaves inline left/top; the window then narrows.
  const desktop = await position(page);
  check(desktop.left > 0, `premise: desktop placement is offset (left ${desktop.left})`);
  await page.setViewportSize({ width: 700, height: 800 });
  await page.waitForTimeout(300);
  const narrow = await position(page);
  check(narrow.left === 0 && narrow.top === 0, 'narrowed window: the sheet sits at 0,0',
    `narrowed window: the sheet sits at ${narrow.left},${narrow.top}`);
});

console.log('desktop (1280x800) keeps window dragging');
await withModal({ viewport: { width: 1280, height: 800 } }, async (page) => {
  const start = await position(page);
  await mouseDrag(page, await headerGap(page), 60, 40);
  const now = await position(page);
  check(now.left === start.left + 60 && now.top === start.top + 40, 'mouse drag on the header moves the window',
    `desktop drag went from ${start.left},${start.top} to ${now.left},${now.top}`);
});

console.log(bad ? `\n${bad} check(s) failed` : '\nall checks passed');
process.exit(bad ? 1 : 0);
