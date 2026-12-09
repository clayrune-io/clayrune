#!/usr/bin/env node
// C5: read-only placement overview; account selection, bounds, Undo and previews stay.
// Retired positive message-add/version-move/source-drag assertions are replaced
// by no-drag/no-menu invariants plus click/keyboard account-bound checks.
import { readFileSync, readdirSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';
import { createFromSheet } from './_desk-new-label.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const ASSETS_DIR = resolve(REPO_ROOT, 'assets');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = resolve(REPO_ROOT, '_scratch', process.env.COMPOSER_SHOTS || 'composer_c5');
mkdirSync(SHOT_DIR, { recursive: true });

const MIME = { '.webp': 'image/webp', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml' };
const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));
for (const f of readdirSync(ASSETS_DIR)) {
  const ext = f.slice(f.lastIndexOf('.'));
  if (MIME[ext]) STATIC[`/assets/${f}`] = [MIME[ext], readFileSync(resolve(ASSETS_DIR, f))];
}

const PID = 'smoke_deskv1where';
const PROJECTS = [{
  id: PID, name: 'Desk v1 where smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-09-09T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3,
  distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
  distiller_max_explorations_per_session: 3, distiller_min_turns: 5,
  distiller_skip_errors: true, roster: [],
}];

const TONES = [
  { name: 'default/dark', ls: {} },
  { name: 'tone-warm', ls: { mc_tone: 'warm' } },
  { name: 'tone-editorial', ls: { mc_tone: 'editorial' } },
];

// The one place that knows the current fixture's numbers (see header).
const RETRO = 'Undo anything: restore points in Clayrune 2.1'; // frame 7b's `Retro` piece
const POST = '30 Windows testers wanted'; // frame 7b's `Post` piece
const EXPECT = {
  messages: { 'Undo anything: restore points in Clayrune 2.1': 2, 'Install in two minutes': 3, '30 Windows testers wanted': 2, 'Agent live run': 1, 'Home status table': 2, 'Where board': 1 },
  columns: { 'ch-x-ron': 5, 'ch-li-page': 4, 'ch-blog': 2 },
  sources: ['ch-x-ron', 'ch-li-page', 'ch-blog', 'ch-x-clayrune', 'ch-reddit'],
  offSources: ['ch-reddit'],
};

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, badMsg) => (cond ? ok(good) : fail(badMsg));

async function fulfillOrAbort(route) {
  const req = route.request();
  const path = new URL(req.url()).pathname;
  const J = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
  const hit = STATIC[path];
  if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
  if (path === '/api/projects') return J(PROJECTS);
  if (path === '/api/config') return J({ desk_v1: true, user_timezone: 'UTC' });
  if (path === '/api/characters') return J([]);
  if (path === '/api/floor') return J({ bench: [] });
  return route.abort();
}

async function newBootedPage(browser, tone, viewport) {
  const ctx = await browser.newContext({ viewport: viewport || { width: 1440, height: 950 } });
  const page = await ctx.newPage();
  await page.addInitScript((ls) => {
    try { for (const k of Object.keys(ls)) localStorage.setItem(k, ls[k]); } catch (e) {}
  }, (tone && tone.ls) || {});
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', fulfillOrAbort);

  await seedDeskV1Fixtures(page);
  await page.addInitScript(() => { const ch = window.DeskV1Fixtures.channels.find(c => c.id === 'ch-reddit'); ch.preview = false; ch.userAdded = true; });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.evaluate(() => window.deskV1Nav('campaigns'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors };
}

function reportUncaught(pageErrors, tag) {
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  uncaught.forEach((e) => fail(`${tag} uncaught page error: ${e}`));
}

async function gotoWhere(page, campaignId) {
  await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'where' }), campaignId || 'camp-1');
  await page.waitForSelector('.desk-v1-where[data-where]', { timeout: 6000 });
}

// ── reads ────────────────────────────────────────────────────────────────
async function readBoard(page) {
  return page.evaluate(() => {
    const txt = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
    const messages = [...document.querySelectorAll('[data-where-message]')].map((m) => ({
      familyId: m.dataset.familyId,
      title: txt(m.querySelector('.desk-v1-where-msg-title')),
      pill: txt(m.querySelector('[data-where-pill]')),
    }));
    const columns = [...document.querySelectorAll('.desk-v1-where-col')].map((c) => ({
      channelId: c.dataset.channelId,
      handle: txt(c.querySelector('.desk-v1-where-handle')),
      platform: txt(c.querySelector('.desk-v1-where-plat')),
      hasBadge: !!c.querySelector('[data-svc-icon]'),
      hasRemove: !!c.querySelector('[data-where-remove]'),
      preview: !!c.querySelector('[data-preview]'),
      empty: txt(c.querySelector('[data-where-colempty]')),
      posts: Number(c.querySelector('[data-where-post-count]')?.dataset.wherePostCount),
      versions: [...c.querySelectorAll('[data-where-version]')].map((v) => ({
        versionId: v.dataset.versionId,
        familyId: v.dataset.familyId,
        title: txt(v.querySelector('.desk-v1-where-vtitle')),
        format: txt(v.querySelector('.desk-v1-where-vformat')),
        text: txt(v),
        timeEls: v.querySelectorAll('.desk-v1-where-vtime, .desk-v1-where-vplat, .desk-v1-where-notime').length,
      })),
    }));
    const sources = [...document.querySelectorAll('[data-where-source]')].map((s) => ({
      channelId: s.dataset.channelId,
      handle: txt(s.querySelector('.desk-v1-where-source-handle')),
      preview: !!s.querySelector('[data-preview]'),
    }));
    const off = [...document.querySelectorAll('[data-where-source-off]')].map((s) => ({
      channelId: s.dataset.channelId,
      text: txt(s),
      connect: !!s.querySelector('[data-where-connect]'),
      draggable: s.hasAttribute('tabindex'),
    }));
    return { messages, columns, sources, off, rule: txt(document.querySelector('[data-where-rule]')), nocols: !!document.querySelector('[data-where-nocols]') };
  });
}

async function versionTotal(page, campaignId) {
  return page.evaluate((id) => window.DeskV1Fixtures.families
    .filter((f) => f.campaignId === id)
    .reduce((n, f) => n + f.versions.filter((v) => v.channelId && v.state !== 'archived' && v.state !== 'skipped').length, 0), campaignId);
}

async function launchStatus(page) {
  await page.click('[data-stop="launch"]');
  // The Autopilot block replaced the Launch status and Approve: widening an
  // approved campaign leaves no approval control, only the switch's own state.
  await page.waitForSelector('[data-ap] [data-ap-state]', { timeout: 4000 });
  return {
    state: await page.getAttribute('[data-ap] [data-ap-state]', 'data-ap-state'),
    approveButtons: await page.locator('[data-approve-bounds], [data-map-start-btn]').count(),
    widened: await page.evaluate(() => window.DeskV1LimitsDiff.raised(window.DeskV1Fixtures.campaigns.find((c) => c.id === 'camp-1')).length),
  };
}

async function backToWhere(page) {
  await page.click('[data-stop="where"]');
  await page.waitForSelector('.desk-v1-where[data-where]', { timeout: 4000 });
}

const col = (b, id) => b.columns.find((c) => c.channelId === id);
const msg = (b, title) => b.messages.find((m) => m.title === title);

// ── 1. render, every tone ────────────────────────────────────────────────
async function runRender(browser, tone) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, tone);
  await gotoWhere(page);
  const board = await readBoard(page);
  check(board.columns.length === 3, 'Three campaign accounts', 'Missing campaign accounts');
  check(board.columns.every((column) => column.hasRemove && column.handle),
    'Each account has its identity and Remove control', 'An account control is missing');
  check(board.messages.length === 0 && board.columns.every((column) => !column.versions.length),
    'Post assignments are absent from the campaign accounts panel', 'Old post assignments still render');
  check(board.sources.some((source) => source.channelId === 'ch-x-clayrune'),
    'Source accounts remain available', 'A configured source is missing');
  await page.locator('[data-where-voice][data-channel-id="ch-blog"]').fill('Direct and specific');
  await page.locator('[data-where-voice][data-channel-id="ch-blog"]').press('Tab');
  check(await page.evaluate(() => window.DeskV1Fixtures.campaigns[0].plan.voices['ch-blog']) === 'Direct and specific',
    'An account voice saves to the campaign', 'Account voice did not save');
  reportUncaught(pageErrors, tone.name);
  await ctx.close();
}

async function runRemove(browser) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, { ls: {} });
  await gotoWhere(page);
  const pendingBefore = await page.evaluate(() => window.DeskV1Fixtures.families.filter((f) => f.campaignId === 'camp-1')
    .flatMap((f) => f.versions).filter((v) => v.channelId === 'ch-blog' && v.state !== 'archived').length);
  await page.click('[data-where-remove][data-channel-id="ch-blog"]');
  await page.waitForTimeout(80);
  let b = await readBoard(page);
  check(!col(b, 'ch-blog') && b.columns.length === 2,
    '✕ removes the Clayrune blog column (2 left); the source card stays in SOURCES', `✕ did not remove the column: ${JSON.stringify(b.columns.map((c) => c.channelId))}`);
  check(b.sources.some((s) => s.channelId === 'ch-blog'), '✕: the account is still offered in SOURCES', '✕: the source card vanished');
  const status = await launchStatus(page);
  check(status.widened === 0 && status.approveButtons === 0, '✕ on an Active campaign is narrowing: no limit counts as raised', `✕ counted as widening: ${JSON.stringify(status)}`);
  await backToWhere(page);
  // Undo (the header's; Ron 2026-10-02 removed the popup) restores the column and every archived version.
  await page.click('#desk-v1-undo');
  await page.waitForTimeout(100);
  b = await readBoard(page);
  const pendingAfter = await page.evaluate(() => window.DeskV1Fixtures.families.filter((f) => f.campaignId === 'camp-1')
    .flatMap((f) => f.versions).filter((v) => v.channelId === 'ch-blog' && v.state !== 'archived').length);
  check(!!col(b, 'ch-blog') && pendingAfter === pendingBefore,
    `Undo brings the column back with its ${pendingAfter} version(s)`, `Undo wrong: column=${!!col(b, 'ch-blog')} versions ${pendingBefore} → ${pendingAfter}`);
  reportUncaught(pageErrors, '[remove]');
  await ctx.close();
}

// ── 4. keyboard equivalents ───────────────────────────────────────────────
async function runKeyboard(browser) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, { ls: {} });
  await gotoWhere(page);

  // Source: focus + Enter adds the column (and keeps focus on that source).
  await page.focus('[data-where-source][data-channel-id="ch-x-clayrune"]');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(100);
  let b = await readBoard(page);
  check(!!col(b, 'ch-x-clayrune'), 'keyboard: Enter on a source card adds its column', 'keyboard: Enter on a source added nothing');
  const focused = await page.evaluate(() => document.activeElement && document.activeElement.dataset && document.activeElement.dataset.channelId);
  check(focused === 'ch-x-clayrune', 'keyboard: focus stays on that source card after the add', `keyboard: focus lost (${focused})`);

  check(await page.locator('[data-where-version]').count() === 0, 'account selection has no post cards', 'post cards leaked into account selection');
  // The "Awaiting approval" notice went with the Approve button: only Autopilot
  // holds a grant now, and desk-v1-autopilot.mjs covers a raise while it is on.
  check(!(await page.$('[data-where-awaiting]')), 'no leftover approval notice on Where', 'a removed approval notice still renders');
  const status = await launchStatus(page);
  check(status.widened > 0 && status.state === 'off' && status.approveButtons === 0,
    'the expanded accounts count as raised and Autopilot stays off', `expanded bounds: ${JSON.stringify(status)}`);
  reportUncaught(pageErrors, '[keyboard]');
  await ctx.close();
}

// ── 5. a new campaign: Messages + 0 columns; Connect › ─────────────────────
async function runNewCampaign(browser) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, { ls: {} });
  await page.click('.desk-v1-home-block-name[data-project-id="clayrune"]');
  await page.waitForSelector('.desk-v1-project', { timeout: 4000 });
  await page.click('.desk-v1-project-newcamp-btn');
  const id = await createFromSheet(page);
  await page.click(`.desk-v1-project-camp-card[data-campaign-id="${id}"]`);
  await page.waitForSelector('[data-campaign-drawer]', { timeout: 4000 });
  await page.click('[data-stop="where"]');
  await page.waitForSelector('.desk-v1-where[data-where]', { timeout: 4000 });
  const b = await readBoard(page);
  check(b.columns.length === 0 && b.nocols, `new campaign (${id}): Where shows 0 account columns + the empty-board line`, `new campaign: ${b.columns.length} columns`);
  check(!(await page.$('[data-where-messages]')), 'new campaign: no duplicate post list', 'new campaign still shows Messages');
  check(b.sources.length === EXPECT.sources.length, `new campaign: SOURCES offers the project's ${b.sources.length} connected accounts`, `new campaign: ${b.sources.length} sources`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_10_where_empty_1440.png') });

  // Source → board on a DRAFT adds the column without any approval state.
  await page.click('[data-where-source][data-channel-id="ch-x-ron"]');
  const b2 = await readBoard(page);
  check(b2.columns.length === 1 && b2.columns[0].channelId === 'ch-x-ron' && !(await page.$('[data-where-awaiting]')),
    'draft: a source selected adds a column and never shows Awaiting approval', `draft: ${JSON.stringify(b2.columns.map((c) => c.channelId))}`);

  // Connect › → the Connections screen (the one place accounts are connected).
  await page.click('[data-where-connect]');
  await page.waitForSelector('[data-connections] [data-conn-tile="ch-reddit"]', { timeout: 4000 });
  ok('Connect › on the not-connected card lands on the Connections screen');
  reportUncaught(pageErrors, '[new-campaign]');
  await ctx.close();
}

// ── 6. phone ─────────────────────────────────────────────────────────────
async function runPhone(browser) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, { ls: {} }, { width: 390, height: 844 });
  await gotoWhere(page);
  const m = await page.evaluate(() => {
    const board = document.querySelector('[data-where-board]');
    const rm = document.querySelector('[data-where-remove]');
    const cn = document.querySelector('[data-where-connect]');
    return {
      // MC-977 WH-1: on phone the board STACKS (Messages above full-width columns)
      // instead of scrolling sideways, so nothing may overflow it horizontally.
      boardStacks: board.scrollWidth <= board.clientWidth + 4,
      pageOverflow: document.documentElement.scrollWidth > window.innerWidth + 2,
      removeH: Math.round(rm.getBoundingClientRect().height),
      connectH: Math.round(cn.getBoundingClientRect().height),
    };
  });
  check(m.boardStacks && !m.pageOverflow, `phone: the board stacks (no sideways scroll), the page does not scroll sideways (${JSON.stringify(m)})`, `phone: overflow wrong ${JSON.stringify(m)}`);
  check(m.removeH >= 44 && m.connectH >= 44, `phone: ✕ ${m.removeH}px and Connect › ${m.connectH}px tall (≥ 44)`, `phone: tap targets too small ${JSON.stringify(m)}`);
  await page.waitForTimeout(80);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_10_where_phone_390.png') });
  ok('phone screenshot saved: r2_10_where_phone_390.png');
  reportUncaught(pageErrors, '[phone]');
  await ctx.close();
}

async function captureDesktop(browser) {
  const { ctx, page } = await newBootedPage(browser, { ls: {} });
  await gotoWhere(page);
  await page.waitForTimeout(80);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_10_where_1440.png') });
  ok('desktop screenshot saved: r2_10_where_1440.png');
  await ctx.close();
}

let browser, exitCode = 1;
try {
  browser = await chromium.launch();
  for (const tone of TONES) await runRender(browser, tone);
  await runRemove(browser);
  await runKeyboard(browser);
  await runNewCampaign(browser);
  await runPhone(browser);
  await captureDesktop(browser);
  if (bad) { console.error(`\n${bad} check(s) failed.`); exitCode = 1; } else { console.log('\nAll checks passed.'); exitCode = 0; }
} catch (e) {
  console.error('HARNESS ERROR:', e);
  exitCode = 1;
} finally {
  if (browser) await browser.close();
}
process.exit(exitCode);
