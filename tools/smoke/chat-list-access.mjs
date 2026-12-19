#!/usr/bin/env node
/**
 * The project window's chat list without a pointer, and the phone's way back
 * (MC-1288, 2026-12-18).
 *
 * At 1440 and 390:
 *   1. The list is one Tab stop: the current row, then that row's own buttons,
 *      then out. Arrows / Home / End move between rows, past 200 of them too.
 *   2. Focus draws a ring round the row; the row has a name; the open chat's
 *      row is marked current.
 *   3. Enter and Space open a chat. A row's own button does not.
 *   4. A refresh, a search and a hide keep focus and the Tab stop on a row.
 *   5. Channel people and Topics rows work the same way.
 * At 390 (and 360):
 *   6. An open chat has a Back button of 44px or more, header collapsed or
 *      not, that lands where device Back does and leaves no stale history.
 * Also: desktop keeps its 32px window controls; a popped-out window has no back.
 *
 * Hermetic: page + static assets from THIS checkout, /api/* canned.
 * RUN: node tools/smoke/chat-list-access.mjs
 *      SHOTS=<dir> to save screenshots.
 */
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(here, '..', '..');
const ORIGIN = 'http://mc.smoke.test';
const SHOTS = process.env.SHOTS;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const assets = loadStaticJsCss(ROOT);
const index = readFileSync(join(ROOT, 'static', 'index.html'), 'utf8');

let bad = 0;
const check = (cond, label, got) => {
  console.log(`  ${cond ? '✓' : '✗'} ${label}${cond ? '' : `  ${JSON.stringify(got)}`}`);
  if (!cond) bad++;
};

const PID = 'acc';
const base = JSON.parse(readFileSync(join(here, 'fixtures', 'projects.json'), 'utf8'))[0];
const PROJECT = { ...base, id: PID, name: 'Chat list access', project_path: '/smoke/acc', backlog: [] };
const TOBIN = { name: 'builder', scope: 'global', display_name: 'builder', agent_name: 'Tobin', avatar: 'fig:smith' };
const conv = (i) => ({
  claude_session_id: 'csid' + i, mc_session_id: 'mc' + i, mtime: 10000 - i, ts_relative: i + 'm ago',
  status: 'completed', turns: 2, label: 'Chat number ' + i, first_user: 'Chat number ' + i, last_user: 'Chat number ' + i,
  character: TOBIN, identity: { key: 'global:builder', name: 'Tobin', avatar: TOBIN.avatar },
});
const session = (i) => ({
  session_id: 'mc' + i, claude_session_id: 'csid' + i, status: 'idle', task: 'Chat number ' + i,
  log_lines: ['> hi', 'hello'], started_at: new Date().toISOString(), process_alive: true, mode: 'B',
  live_copies: [], reports_waiting: [], children_running: [], active_subagents: [], character: TOBIN,
});
const TOPICS = [{ id: 't1', title: 'First subject', gist: 'g', chat_count: 1, chat_csids: ['csid1'], chats: [] },
  { id: 't2', title: 'Second subject', gist: 'g', chat_count: 1, chat_csids: ['csid2'], chats: [] }];

const browser = await chromium.launch();

async function open(width, { count = 6, url = '/', height } = {}) {
  const phone = width <= 960;
  const ctx = await browser.newContext({ viewport: { width, height: height || (phone ? 844 : 900) }, hasTouch: phone, isMobile: phone });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => { if (!/cdn\.jsdelivr/.test(e.message || '')) errors.push(e.message || String(e)); });
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); localStorage.setItem('mc_walkthrough_done', '1'); });
  const convs = Array.from({ length: count }, (_, i) => conv(i + 1));
  await page.route('**/*', (route) => {
    const u = new URL(route.request().url()); const path = u.pathname;
    const json = (body) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    if (u.origin !== ORIGIN) return route.abort();
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: index });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path.startsWith('/api/popout/')) return json({ ok: true });
    if (route.request().method() !== 'GET') return route.abort();
    if (path === '/api/projects') return json([PROJECT]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/config') return json({});
    if (path === `/api/project/${PID}/conversations`) return json(convs);
    if (path === `/api/project/${PID}/agent/log`) return json([]);
    if (path === `/api/project/${PID}/topics`) return json({ topics: TOPICS });
    if (path === `/api/project/${PID}/agent/status`) return json({ sessions: [session(1), session(2), session(3)] });
    return route.abort();
  });
  await page.goto(ORIGIN + url, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.openProjectModal === 'function' && allProjects.length, null, { timeout: 20000 });
  if (url === '/') {
    await page.evaluate((pid) => window.openProjectModal(pid), PID);
    await page.waitForSelector('.conv-row[data-csid="csid2"]');
    await page.waitForTimeout(700);
  }
  return { ctx, page, errors, phone };
}

const frames = (page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 80)))));
// What holds focus, in words a check can compare.
const focus = (page) => page.evaluate(() => {
  const el = document.activeElement;
  const row = el?.closest('.conv-row, .rail-topic');
  if (!row) return { where: el?.tagName === 'BODY' ? 'body' : 'outside', id: el?.id || el?.className || '' };
  const ring = (n) => getComputedStyle(n).outlineStyle !== 'none' && parseFloat(getComputedStyle(n).outlineWidth) >= 2;
  return {
    where: el.tagName === 'BUTTON' ? 'button' : 'row', cls: el.classList[0] || '',
    title: (row.querySelector('.conv-name, .rail-topic-title')?.textContent || '').trim(),
    name: el.getAttribute('aria-label') || '', role: el.getAttribute('role') || '', ring: ring(el) || ring(row),
  };
});
const press = async (page, key) => { await page.keyboard.press(key); await frames(page); return focus(page); };
const stops = (page) => page.evaluate(() => document.querySelectorAll('.conv-row [tabindex="0"]:not(button)').length);
const listShown = (page, phone) => page.evaluate((p) => p ? !!document.querySelector('.conv-list-scroll') : true, phone);
const openChat = (page) => page.evaluate((pid) => activeAgentTab[pid] || null, PID);
// Tab from the search box into the list.
async function enterList(page) {
  await page.locator(`#rail-search-${PID}, #mconv-search-${PID}`).first().focus();
  let f;
  for (let i = 0; i < 6; i++) { f = await press(page, 'Tab'); if (f.where === 'row') return f; }
  return f;
}
async function toList(page, phone) {
  if (!phone) return;
  await page.goBack(); await page.waitForSelector('.conv-list-scroll .conv-row'); await frames(page);
}

async function keyboard(width) {
  const at = (m) => `${width}px: ${m}`;
  const { ctx, page, errors, phone } = await open(width);

  let f = await enterList(page);
  check(f.where === 'row' && f.title === 'Chat number 1', at('Tab reaches the first row'), f);
  check(f.role === 'button' && /Chat number 1, Tobin, 1m ago/.test(f.name), at('the row has a role and a name'), f);
  check(f.ring, at('keyboard focus draws a ring'), f);
  check(await stops(page) === 1, at('one row in the list is a Tab stop'), await stops(page));
  if (SHOTS) await page.screenshot({ path: join(SHOTS, `${width}-list-focus.png`) });

  const walked = [];
  for (let i = 0; i < 6; i++) { const g = await press(page, 'Tab'); walked.push(g); if (g.where === 'outside') break; }
  const buttons = walked.filter((g) => g.where === 'button');
  check(buttons.length >= 2 && buttons.every((g) => g.title === 'Chat number 1' && g.ring),
    at('Tab then visits that row\'s own buttons'), walked);
  check(!walked.some((g) => g.where === 'row'), at('Tab never walks into the next row'), walked);

  await enterList(page);
  f = await press(page, 'ArrowDown');
  check(f.where === 'row' && f.title === 'Chat number 2', at('ArrowDown moves to the next row'), f);
  f = await press(page, 'End');
  check(f.title === 'Chat number 6', at('End goes to the last row'), f);
  f = await press(page, 'Home');
  check(f.title === 'Chat number 1', at('Home goes to the first row'), f);

  await press(page, 'ArrowDown');
  await page.evaluate(() => refreshModal()); await frames(page);
  f = await focus(page);
  check(f.where === 'row' && f.title === 'Chat number 2', at('a refresh keeps focus on the same row'), f);

  await press(page, 'Enter'); await page.waitForTimeout(400);
  check(await openChat(page) === 'mc2', at('Enter opens the chat'), await openChat(page));
  if (!phone) {
    const current = await page.$$eval('.conv-row [aria-current="true"]', (els) => els.map((e) => e.getAttribute('aria-label')));
    check(current.length === 1 && /Chat number 2/.test(current[0]), at('the open chat\'s row is marked current'), current);
  }
  await toList(page, phone);
  await enterList(page); await press(page, 'Home'); await press(page, 'ArrowDown'); await press(page, 'ArrowDown');
  await press(page, 'Space'); await page.waitForTimeout(400);
  check(await openChat(page) === 'mc3', at('Space opens the chat'), await openChat(page));
  await toList(page, phone);

  // A row's own button: does its job, opens nothing, and focus stays in the list.
  await enterList(page); await press(page, 'Home'); await press(page, 'End');
  for (let i = 0; i < 4; i++) { f = await press(page, 'Tab'); if (f.cls === 'conv-hide') break; }
  const openBefore = await openChat(page);
  f = await press(page, 'Enter'); await page.waitForTimeout(300); f = await focus(page);
  check(await page.locator('.conv-row[data-csid="csid6"]').count() === 0 && await openChat(page) === openBefore && await listShown(page, phone),
    at('Enter on the hide button hides the row and opens nothing'), [await openChat(page), openBefore]);
  check(f.where === 'row' && f.title === 'Chat number 5', at('focus moves to the row now in that place'), f);

  await page.locator(`#rail-search-${PID}, #mconv-search-${PID}`).first().fill('number 4'); await frames(page);
  f = await enterList(page);
  check(f.where === 'row' && f.title === 'Chat number 4', at('after a search, Tab reaches the row that is shown'), f);
  await page.locator(`#rail-search-${PID}, #mconv-search-${PID}`).first().fill(''); await frames(page);

  // Channel people, then topics.
  await page.evaluate((pid) => setRailMode(pid, 'channel'), PID); await frames(page);
  await enterList(page); f = await press(page, 'Home');
  check(f.where === 'row' && f.title === 'Tobin' && f.ring && f.role === 'button', at('a Channel person takes focus'), f);
  const expanded = () => page.$eval('.channel-row .conv-name', (e) => e.getAttribute('aria-expanded'));
  // Clicking a person toggles their chats, and opening them also opens the newest one.
  if (await expanded() === 'true') { await press(page, 'Enter'); await page.waitForTimeout(400); }
  check(await expanded() === 'false' && (await focus(page)).title === 'Tobin', at('Enter collapses the person and keeps focus'), await focus(page));
  await press(page, 'Enter'); await page.waitForTimeout(500);
  await toList(page, phone); await page.waitForTimeout(300);
  check(await expanded() === 'true', at('Enter expands the person'), await expanded());
  await enterList(page); await press(page, 'Home'); f = await press(page, 'ArrowDown');
  check(/^Chat number/.test(f.title || ''), at('ArrowDown goes into the person\'s chats'), f);
  await page.evaluate((pid) => setRailMode(pid, 'topics'), PID); await page.waitForSelector('.rail-topic'); await frames(page);
  await page.locator(`#rail-search-${PID}, #mconv-search-${PID}`).first().focus();
  for (let i = 0; i < 6; i++) { f = await press(page, 'Tab'); if (f.where === 'row') break; }
  check(f.where === 'row' && /subject/.test(f.title) && f.ring && f.role === 'button', at('a topic row takes focus'), f);
  await page.evaluate((pid) => setRailMode(pid, 'chats'), PID);

  check(!errors.length, at('no page errors'), errors);
  await ctx.close();
}

async function longList(width) {
  const { ctx, page } = await open(width, { count: 200 });
  await enterList(page);
  let f = await press(page, 'End');
  check(await stops(page) === 1 && f.title === 'Chat number 200', `${width}px: 200 rows are still one Tab stop`, [await stops(page), f.title]);
  const tabbable = await page.$$eval('.conv-row button', (els) => els.filter((e) => e.tabIndex >= 0).length);
  check(tabbable <= 4, `${width}px: only the current row's buttons are in the Tab order`, tabbable);
  await ctx.close();
}

const box = (page, sel) => page.evaluate((s) => {
  const el = [...document.querySelectorAll(s)].find((e) => e.getClientRects().length);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { w: Math.round(r.width), h: Math.round(r.height), left: Math.round(r.left), right: Math.round(r.right) };
}, sel);
const place = (page) => page.evaluate((pid) => ({
  list: !!document.querySelector('.conv-list-scroll'), chat: activeAgentTab[pid] || null, windows: openModals.size,
}), PID);

async function phoneBack(width) {
  const at = (m) => `${width}px: ${m}`;
  const { ctx, page, errors } = await open(width);
  const tapRow = async () => {
    await page.locator('.conv-row[data-csid="csid2"] .conv-name').tap();
    await page.waitForSelector('#agent-output-mc2'); await page.waitForTimeout(400);
  };
  const LIST = { list: true, chat: null, windows: 1 };

  await tapRow();
  await page.goBack(); await page.waitForTimeout(400);
  check(JSON.stringify(await place(page)) === JSON.stringify(LIST), at('device Back returns to the list'), await place(page));

  for (const [state, sel] of [['collapsed', '.mch-bar .mch-back'], ['expanded', '.modal-header .modal-minimize']]) {
    await tapRow();
    await page.evaluate((v) => window.mobileChatHeader.set(v), state === 'expanded'); await frames(page);
    const b = await box(page, sel);
    check(b && b.w >= 44 && b.h >= 44, at(`header ${state}: Back is at least 44px`), b);
    const close = await box(page, state === 'expanded' ? '.modal-header .modal-close' : '.mch-bar .mch-close');
    check(b && close && b.right <= close.left && close.right <= width, at(`header ${state}: Back overlaps nothing and all fits`), [b, close]);
    const label = await page.locator(`${sel}:visible`).first().getAttribute('aria-label');
    check(label === 'Back', at(`header ${state}: it is named Back`), label);
    const overflow = await page.evaluate(() => { const h = [...document.querySelectorAll('.mch-bar, .modal-header')].find((e) => e.getClientRects().length); return h.scrollWidth - h.clientWidth; });
    check(overflow <= 0, at(`header ${state}: does not overflow`), overflow);
    if (SHOTS) await page.screenshot({ path: join(SHOTS, `${width}-chat-${state}.png`) });
    await page.locator(`${sel}:visible`).first().tap(); await page.waitForTimeout(400);
    check(JSON.stringify(await place(page)) === JSON.stringify(LIST), at(`header ${state}: Back returns to the list`), await place(page));
  }
  // No sentinel left behind: the next device Back leaves the window.
  await page.goBack(); await page.waitForTimeout(400);
  check((await place(page)).windows === 0, at('after on-screen Back, one device Back closes the window'), await place(page));
  check(!errors.length, at('no page errors'), errors);
  await ctx.close();
}

async function desktopControls() {
  const { ctx, page } = await open(1440);
  await page.locator('.conv-row[data-csid="csid2"] .conv-name').click(); await page.waitForSelector('#agent-output-mc2'); await frames(page);
  const min = await box(page, '.modal-header .modal-minimize');
  check(min && min.w === 32 && !(await box(page, '.mch-bar')), '1440px: window controls unchanged, no one-line bar', min);
  if (SHOTS) await page.screenshot({ path: join(SHOTS, '1440-chat.png') });
  await ctx.close();
}
async function poppedOut() {
  const { ctx, page } = await open(390, { url: `/?popout=1&p=${PID}&s=mc1` });
  await page.waitForSelector('#agent-output-mc1'); await page.waitForTimeout(600);
  const back = await box(page, '.mch-back, .modal-header .modal-minimize');
  check(!back, '390px popped out: no back control', back);
  await ctx.close();
}

// Independent contexts, so they run side by side. A section that throws is a
// failed check, not a lost run.
await Promise.all([
  () => keyboard(1440), () => keyboard(390), () => longList(1440),
  () => phoneBack(390), () => phoneBack(360), desktopControls, poppedOut,
].map((section, i) => section().catch((e) => check(false, `section ${i} did not finish`, e.message.split('\n')[0]))));

await browser.close();
console.log(bad ? `\n${bad} check(s) failed` : '\nchat-list-access: all checks passed');
process.exit(bad ? 1 : 0);
