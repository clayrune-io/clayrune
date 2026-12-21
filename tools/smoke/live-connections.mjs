#!/usr/bin/env node
// Two connections always stay free, whatever is live, and a button does not say
// it worked when the server never heard it (static/js/live-connections.js,
// static/js/server-answer.js).
//
// Over HTTP/1.1 the browser opens six connections to one server, all windows
// together. Real Chromium against a real server on this computer.
//
//   node tools/smoke/live-connections.mjs
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { networkInterfaces } from 'node:os';
import { chromium } from 'playwright';
import { liveServer, until } from './_live_server.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
let passed = 0, failed = 0;
const steps = [];
const step = (name, fn) => steps.push(() => run(name, fn));
async function run(name, fn) {
  try { await fn(); passed++; console.log(`PASS ${name}`); }
  catch (e) { failed++; console.log(`FAIL ${name}\n  ${String(e.message || e).split('\n').join('\n  ')}`); }
}
const check = (cond, msg) => { if (!cond) throw new Error(msg); };
const SIZES = [['1280px', { viewport: { width: 1280, height: 860 } }], ['390px', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }]];

const browser = await chromium.launch();

async function world(fn, { chats = 5, size = SIZES[0][1], host } = {}) {
  const srv = await liveServer(root, { chats, host });
  const ctx = await browser.newContext(size);
  const errors = [];
  ctx.on('page', p => p.on('pageerror', e => errors.push(e.message)));
  const load = async () => {
    const page = await ctx.newPage();
    await page.goto(`http://${host || '127.0.0.1'}:${srv.port}/`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    return page;
  };
  try {
    const page = await load();
    check(await until(() => srv.live.size === 4, 15000), `the page opened ${srv.live.size} streams at start, expected 4`);
    await fn({ srv, ctx, page, load });
    check(!errors.length, 'page errors: ' + errors.join(' | '));
  } finally { await ctx.close(); srv.close(); }
}
const answers = async (page, where) => {
  const ms = await page.evaluate(async () => {
    const t = performance.now();
    try { await (await fetch('/api/projects?probe', { signal: AbortSignal.timeout(4000) })).json(); return performance.now() - t; } catch { return -1; }
  });
  check(ms >= 0 && ms < 1000, `${where}: ${ms < 0 ? 'no answer in 4 s' : Math.round(ms) + ' ms'}`);
};
const popOut = async (ctx, page, i) => {
  const [w] = await Promise.all([ctx.waitForEvent('page'), page.evaluate(k => { popOutChat('p' + k, 's' + k); }, i)]);
  await w.waitForSelector('#agent-followup-s' + i);
  return w;
};
const chat = i => 'agent/stream s' + i;
const count = (srv, name) => srv.names().filter(n => n === name).length;
const settled = async srv => { await until(() => srv.live.size <= 4, 3000); await new Promise(r => setTimeout(r, 500)); };

for (const popouts of [1, 2, 4]) {
  step(`${popouts} popped-out chat${popouts > 1 ? 's' : ''}: at most 4 live, each popped-out chat is live once, every window is answered`, () => world(async ({ srv, ctx, page }) => {
    const wins = [];
    for (let i = 0; i < popouts; i++) wins.push(await popOut(ctx, page, i));
    await settled(srv);
    check(srv.live.size === 4, `${srv.live.size} live: ${srv.names().join(', ')}`);
    for (let i = 0; i < popouts; i++) check(await until(() => count(srv, chat(i)) === 1, 5000), `s${i} has ${count(srv, chat(i))} streams: ${srv.names().join(', ')}`);
    await answers(page, 'main window');
    for (const w of wins) await answers(w, 'popped-out window');
    // closing one gives its place back
    const before = srv.names().join();
    await wins[0].close({ runBeforeUnload: true });
    check(await until(() => srv.live.size === 4 && srv.names().join() !== before || count(srv, chat(0)) === 0, 20000), 'nothing changed after the window closed');
    check(await until(() => srv.live.size === 4, 20000), `${srv.live.size} live 20 s after a window closed`);
  }));
}

step('a terminal and the browser pane: at most 4 live, both have theirs, requests are answered', () => world(async ({ srv, page }) => {
  await page.evaluate(async () => {
    openTerminalPopout('p0', 't1', 'npm run dev', true);
    const m = await import(window.mcStaticUrl('/static/js/browser-pane-stream.js'));
    window.pane = m.openStream('bp1', () => {});
  });
  check(await until(() => count(srv, 'browser/frames') === 1 && count(srv, 'terminal/stream t1') === 1, 15000), srv.names().join(', '));
  await settled(srv);
  check(srv.live.size === 4, srv.names().join(', '));
  await answers(page, 'main window');
  // and a chat opened now is live, with its text on screen
  await page.evaluate(() => openProjectModal('p4'));
  check(await until(() => count(srv, chat(4)) === 1, 5000), 'the chat that was opened has no stream: ' + srv.names().join(', '));
  check(await until(() => page.evaluate(() => /working 0/.test(document.getElementById('agent-output-s4')?.innerText || '')), 5000), 'its text is not on screen');
  await settled(srv);
  check(srv.live.size === 4, srv.names().join(', '));
  await page.evaluate(() => pane.close());
  check(await until(() => count(srv, 'browser/frames') === 0 && srv.live.size === 4, 20000), 'the closed pane kept its place: ' + srv.names().join(', '));
}));

step('five terminals: the one that gave way goes on where it was when it is clicked', () => world(async ({ srv, page }) => {
  for (let i = 0; i < 5; i++) {
    await page.evaluate(k => openTerminalPopout('p0', 't' + k, 'x', true), i);
    check(await until(() => count(srv, 'terminal/stream t' + i) === 1, 15000), `terminal ${i} has no stream`);
  }
  await settled(srv);
  check(srv.live.size === 4 && count(srv, 'terminal/stream t0') === 0, srv.names().join(', '));
  await page.evaluate(() => { terminalOutputCount.t0 = 7; focusModal('__terminal_t0'); });
  await page.keyboard.press('Shift');
  check(await until(() => count(srv, 'terminal/stream t0') === 1, 7000), 'the clicked terminal got no stream');
  await settled(srv);
  check(srv.live.size === 4, srv.names().join(', '));
}));

step('a second full window: still 4 in all, and both are answered', () => world(async ({ srv, page, load }) => {
  // the page refuses a second dashboard tab until it is told to go on; a stream budget has to hold either way
  const two = await load();
  await two.waitForTimeout(3000);
  await settled(srv);
  check(srv.live.size <= 4, srv.names().join(', '));
  await answers(page, 'first'); await answers(two, 'second');
}));

step('a window that crashed gives its place back', () => world(async ({ srv, ctx, page }) => {
  // a crash leaves the list of the window behind and nobody to answer for it
  await page.evaluate(() => localStorage.setItem('mc_live_v1:dead', JSON.stringify({
    at: Date.now(), pop: '', waiting: [], held: [['chat:a', 0, Date.now() + 1e6, 1], ['chat:b', 1, 9e15, 1], ['chat:c', 1, 9e15, 1]] })));
  check(await until(() => srv.live.size === 0 || srv.live.size === 1, 8000), `${srv.live.size} live next to 3 held elsewhere`);
  check(await until(() => srv.live.size === 4, 40000), `${srv.live.size} live 40 s after the crash`);
}));

const lan = Object.values(networkInterfaces()).flat().find(a => a.family === 'IPv4' && !a.internal)?.address;
if (lan) step('on the LAN address, where navigator.locks is missing: the same', () => world(async ({ srv, ctx, page }) => {
  check(await page.evaluate(() => !navigator.locks), 'navigator.locks exists here, so this proves nothing');
  const wins = [await popOut(ctx, page, 0), await popOut(ctx, page, 1)];
  await settled(srv);
  check(srv.live.size === 4, srv.names().join(', '));
  await answers(page, 'main window'); await answers(wins[1], 'popped-out window');
}, { host: lan }));
else console.log('SKIP LAN address: this computer has none');

for (const [name, size] of SIZES) {
  step(`${name}: Stop that gets no answer, or an error, says so and can be tried again`, () => world(async ({ srv, page }) => {
    await page.evaluate(() => openProjectAtSession('p0', 's0'));
    await page.waitForSelector('#agent-followup-s0');
    srv.refuse.path = '/agent/stop';
    await page.evaluate(() => stopAgent('p0', 's0'));
    const notice = page.locator('.toast-action', { hasText: 'Stop did not get through' });
    check(/it broke/.test(await notice.innerText()), await notice.innerText());
    srv.refuse.path = null; srv.mute.path = '/agent/stop';
    await notice.getByRole('button', { name: 'Try again' }).click();
    await page.locator('.toast-action', { hasText: 'did not answer within 8 seconds' }).waitFor({ timeout: 12000 });
    check(!/Stop sent/.test(await page.locator('#toast-container').innerText()), 'it still says "Stop sent"');
    srv.mute.path = null;
    const n = srv.got.filter(g => g.what.endsWith('/agent/stop')).length;
    await page.locator('.toast-action').getByRole('button', { name: 'Try again' }).click();
    check(await until(() => srv.got.filter(g => g.what.endsWith('/agent/stop')).length === n + 1, 3000), 'Try again sent nothing');
    await page.waitForTimeout(600);
    check(await page.locator('.toast-action:not(.toast-out)').count() === 0, 'a Stop that worked left a notice');
  }, { size }));
}

// Every step has its own server and its own browser context, so its own connections.
await Promise.all([1, 2, 3, 4].map(async () => { while (steps.length) await steps.shift()(); }));
await browser.close();
console.log(`\nlive-connections: ${passed} passed, ${failed} failed`);
if (failed) process.exitCode = 1;
