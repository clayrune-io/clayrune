#!/usr/bin/env node
/**
 * Open chats must not move when the windows around them refresh (2026-12-18).
 *
 * refreshModal rebuilds EVERY open window. The thread's scroll was restored
 * before the "Tobin is working in…" line above it came back, so each refresh
 * left the chat that many pixels short of the bottom, in all windows at once.
 *
 * At 1440 (CSS-sized thread) and 390 (measured thread):
 *   1. Read at the bottom, a refresh leaves it at the bottom, in every window.
 *   2. Read 30px or 400px above the bottom, a refresh does not move it.
 *   3. A child line appearing or leaving, and the message box growing, keep the
 *      last line in view.
 *   4. Scrolled up, none of that pulls the reader down.
 *   5. Control (1440): with chat-scroll-keeper.js emptied, (1) fails.
 *
 * Hermetic: page + static assets from THIS checkout, /api/* canned.
 * RUN: node tools/smoke/chat-scroll-keeper.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(here, '..', '..');
const ORIGIN = 'http://mc.smoke.test';
const KEEPER = '/static/js/chat-scroll-keeper.js';
const assets = loadStaticJsCss(ROOT);
const index = readFileSync(join(ROOT, 'static', 'index.html'), 'utf8');

let bad = 0;
const check = (cond, label, got) => {
  console.log(`  ${cond ? '✓' : '✗'} ${label}${cond ? '' : `  ${JSON.stringify(got)}`}`);
  if (!cond) bad++;
};

const base = JSON.parse(readFileSync(join(here, 'fixtures', 'projects.json'), 'utf8'))[0];
const PAIRS = [['csk_one', 'cskparent001'], ['csk_two', 'cskparent002']];
const PROJECTS = PAIRS.map(([id]) => ({ ...base, id, name: id, project_path: '/smoke/' + id, backlog: [] }));
const LINES = Array.from({ length: 80 }, (_, i) => (i % 8 ? `Line ${i} of a long chat.` : `> User: question ${i}`));
const CHILD = { session_id: 'cskchild0001', claude_session_id: 'csid-child', project_id: 'csk_two', project_name: 'Two',
  name: 'Tobin', state: 'working', started_at: new Date(Date.now() - 605000).toISOString(), steps: 94 };
const session = (sid) => ({ session_id: sid, claude_session_id: 'csid-' + sid, status: 'idle', task: 'smoke',
  log_lines: LINES, started_at: new Date().toISOString(), process_alive: true, mode: 'B', live_copies: [],
  cwd_moved_from: '', reports_waiting: [], children_running: [CHILD], active_subagents: [] });

const browser = await chromium.launch();

async function open(width, pairs, control = false) {
  const ctx = await browser.newContext({ viewport: { width, height: width > 960 ? 900 : 844 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => { if (!/cdn\.jsdelivr/.test(e.message || '')) errors.push(e.message || String(e)); });
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); localStorage.setItem('mc_walkthrough_done', '1'); });
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url()); const path = url.pathname;
    const json = (body) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    if (url.origin !== ORIGIN) return route.abort();
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: index });
    if (control && path === KEEPER) return route.fulfill({ contentType: 'text/javascript', body: '' });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (route.request().method() !== 'GET') return route.abort();
    if (path === '/api/projects') return json(PROJECTS);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/config') return json({});
    const hit = PAIRS.find(([id]) => path === `/api/project/${id}/agent/status`);
    if (hit) return json({ sessions: [session(hit[1])] });
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => ['openProjectModal', 'fetchAgentStatus', 'paintChildrenRunning', 'refreshModalById']
    .every((n) => typeof window[n] === 'function') && allProjects.length, null, { timeout: 20000 });
  for (const [pid, sid] of pairs) {
    await page.evaluate(async ({ pid, sid }) => {
      window.openProjectModal(pid);
      await window.fetchAgentStatus(pid);
      activeAgentTab[pid] = sid; refreshModalById(pid);
    }, { pid, sid });
    await page.waitForSelector(`#children-running-${sid}`, { state: 'attached' });
  }
  await page.waitForTimeout(400);
  return { ctx, page, errors };
}

const frames = (page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 60)))));
const gap = (page, sid) => page.evaluate((s) => { const o = document.getElementById(`agent-output-${s}`); return Math.round(o.scrollHeight - o.scrollTop - o.clientHeight); }, sid);
const scrollUp = async (page, sid, px) => {
  await page.evaluate(({ s, px }) => { const o = document.getElementById(`agent-output-${s}`); o.scrollTop = o.scrollHeight - o.clientHeight - px; }, { s: sid, px });
  await frames(page);
};
const top = (page, sid) => page.evaluate((s) => Math.round(document.getElementById(`agent-output-${s}`).scrollTop), sid);
const children = async (page, sid, list) => { await page.evaluate(({ s, list }) => window.paintChildrenRunning(s, list), { s: sid, list }); await frames(page); };

async function run(width) {
  const pairs = width > 960 ? PAIRS : PAIRS.slice(0, 1);   // a phone shows one window
  const { ctx, page, errors } = await open(width, pairs);
  const at = (m) => `${width}px: ${m}`;
  const [, sid] = pairs[0];
  for (const [, s] of pairs) await scrollUp(page, s, 0);
  for (let i = 0; i < 3; i++) { await page.evaluate(() => refreshModal()); await frames(page); }
  const gaps = await Promise.all(pairs.map(([, s]) => gap(page, s)));
  check(gaps.every((g) => g <= 2), at(`three refreshes leave ${pairs.length} open chat(s) at the bottom`), gaps);

  for (const px of [30, 400]) {
    await scrollUp(page, sid, px);
    const before = await top(page, sid);
    await page.evaluate(() => refreshModal()); await frames(page);
    check(Math.abs(await top(page, sid) - before) <= 1, at(`read ${px}px up, a refresh does not move it`), [before, await top(page, sid)]);
  }

  await scrollUp(page, sid, 0);
  await children(page, sid, []);
  check(await gap(page, sid) <= 2, at('a child line leaving keeps the last line in view'), await gap(page, sid));
  await children(page, sid, [CHILD]);
  check(await gap(page, sid) <= 2, at('a child line appearing keeps the last line in view'), await gap(page, sid));
  const box = page.locator(`#agent-followup-${sid}`);
  const h0 = (await box.boundingBox())?.height;
  await box.fill('one\ntwo\nthree\nfour\nfive'); await page.waitForTimeout(250);
  const h1 = (await box.boundingBox())?.height;
  check(await gap(page, sid) <= 2, at(`typing five lines (box ${h0} -> ${h1}) keeps the last line in view`), await gap(page, sid));

  await scrollUp(page, sid, 400);
  const held = await top(page, sid);
  await children(page, sid, []); await children(page, sid, [CHILD]);
  check(Math.abs(await top(page, sid) - held) <= 1, at('scrolled up, a child line does not pull the reader down'), [held, await top(page, sid)]);
  check(!errors.length, at('no uncaught page errors'), errors);
  await ctx.close();
}

async function control() {
  const { ctx, page } = await open(1440, PAIRS, true);
  for (const [, s] of PAIRS) await scrollUp(page, s, 0);
  await page.evaluate(() => refreshModal()); await frames(page);
  const gaps = await Promise.all(PAIRS.map(([, s]) => gap(page, s)));
  check(gaps.every((g) => g > 8), `control: without the keeper one refresh moves every chat (${gaps}px)`, gaps);
  await ctx.close();
}

const results = await Promise.allSettled([run(1440), run(390), control()]);
for (const r of results) if (r.status === 'rejected') check(false, 'smoke aborted', String(r.reason));
await browser.close();
console.log(bad ? `\nFAILED (${bad})` : '\nALL PASS');
process.exit(bad ? 1 : 0);
