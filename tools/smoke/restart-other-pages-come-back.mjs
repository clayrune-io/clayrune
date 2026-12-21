// After a server restart, every open page comes back by itself, not only the one
// that pressed Restart; and the overlay never says "Start the server manually"
// while a server answers. Real SPA files, faked API, stepped clock (no waiting).
//
// RUN: node tools/smoke/restart-other-pages-come-back.mjs
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const project = {
  id: 'p1', name: 'P', status: 'active', domain: 'general', emoji: '', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, activity_log: [], backlog: [],
  project_path: '/x/p1', last_updated: '2026-12-21T00:00:00Z', display_order: 0, provider: 'claude',
};
const OLD = { json: { ok: true, started_at: '2026-12-21T10:00:00+00:00', pid: 111 } };
const NEW = { json: { ok: true, started_at: '2026-12-21T10:05:00+00:00', pid: 222 } };
const DOWN = null;
const BROKEN = { status: 500, body: 'boom' };
const DESKTOP = { width: 1280, height: 860 }, PHONE = { width: 390, height: 844 };

const browser = await chromium.launch();
let failed = 0;
const ok = (name, pass, detail = '') => {
  if (!pass) failed++;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ' :: ' + detail}`);
};

// pressed: this page presses Restart. beats: [[second, answer], ...] what the
// heartbeat says from that second on.
async function run(name, viewport, { pressed, beats, seconds }, expect) {
  const ctx = await browser.newContext({ viewport, hasTouch: viewport.width <= 960 });
  const page = await ctx.newPage();
  let beat = OLD, loads = 0;
  await page.clock.install({ time: new Date('2026-12-21T10:00:00Z') });
  await page.route('**/*', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/') { loads++; return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html }); }
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/system/heartbeat') return beat ? route.fulfill(beat) : route.abort('connectionrefused');
    if (path === '/api/system/restart') return route.fulfill({ status: 202, json: { ok: true } });
    if (path === '/api/projects') return route.fulfill({ json: [project] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true } });
    if (path === '/api/characters' || path.endsWith('/conversations') || path.endsWith('/agent/log')) return route.fulfill({ json: [] });
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  const heard = page.waitForResponse('**/api/system/heartbeat');
  await page.clock.runFor(2000);                 // the page notes who the server is
  await heard;
  await page.waitForTimeout(150);
  if (pressed) await page.evaluate(() => window.performRestart(false));
  const texts = [];
  let s = 0;
  for (; s < seconds && loads < 2; s++) {
    for (const [at, answer] of beats) if (at === s) beat = answer;
    await page.clock.runFor(1000).catch(() => {});
    await page.waitForTimeout(25);               // let the faked answers land
    const t = await page.evaluate(() => document.getElementById('mc-restart-overlay-status')?.textContent || '').catch(() => '');
    if (t && t !== texts.at(-1)) texts.push(t);
  }
  expect({ name, back: loads > 1, s, last: texts.at(-1) || '', texts });
  await ctx.close();
}

const comesBack = r => ok(`${r.name}: comes back by itself`, r.back, JSON.stringify(r));
const says = (re, not) => r => {
  ok(`${r.name}: does not reload`, !r.back, JSON.stringify(r));
  ok(`${r.name}: says ${re}`, re.test(r.last) && !(not && r.texts.some(t => not.test(t))), JSON.stringify(r.texts));
};
const manual = /Start the server manually/;

await Promise.all([
  run('desktop, did not press', DESKTOP, { beats: [[0, DOWN], [3, NEW]], seconds: 70 }, comesBack),
  run('phone, did not press', PHONE, { beats: [[0, DOWN], [3, NEW]], seconds: 70 }, comesBack),
  run('desktop, pressed Restart', DESKTOP, { pressed: true, beats: [[2, DOWN], [6, NEW]], seconds: 70 }, comesBack),
  run('phone, pressed Restart', PHONE, { pressed: true, beats: [[2, DOWN], [6, NEW]], seconds: 70 }, comesBack),
  run('pressed, old server never left', DESKTOP, { pressed: true, beats: [], seconds: 60 }, says(/old server is still running/, manual)),
  run('pressed, server answers with an error', DESKTOP, { pressed: true, beats: [[2, BROKEN]], seconds: 60 }, says(/server is answering/, manual)),
  run('pressed, nothing answers', DESKTOP, { pressed: true, beats: [[2, DOWN]], seconds: 60 }, says(manual)),
]);
await browser.close();
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('restart-other-pages-come-back: all passed');
