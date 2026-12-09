#!/usr/bin/env node
/**
 * Desk v1 (unit 14b), fix round 3, findings 1 and 2 (Fenn's third review, 2026-12-09)
 * against the REAL routes: the same Flask fixture as desk-v1-live-autopilot.mjs
 * (`_desk_autopilot_server.py`, real Desk store and Autopilot routes, fixture passcode,
 * nothing is ever sent to a platform). Finding 3 runs in desk-v1-autopilot-round3.mjs.
 *
 *   1. A save that never finishes. The block's first PATCH is held before it reaches
 *      the server and a second field is committed behind it. When the deadline passes
 *      the server keeps what it had, both panels show it, the second edit is shown as
 *      not saved, and nothing else is sent. Releasing the first request later lets it
 *      commit and reorders nothing: the second edit never goes out.
 *   2. Closing and reopening the Desk. A reduction (4 to 2 a week) is held in flight,
 *      the workspace is loaded again (new campaign objects, still showing 4 a week),
 *      and another limit is lowered. Once the first lands, the second is written on
 *      top of what the server holds: the reduction survives and Autopilot stays on.
 *   2b. An edit made from the old workspace, queued behind the held one, is not sent.
 *
 * Runs at 1440 and 390, each scenario against its own server.
 *
 * RUN   node tools/smoke/desk-v1-live-autopilot-round3.mjs
 */
import { spawn } from 'node:child_process';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
// The deadline is shortened in the page so a held request is past it in seconds.
const DEADLINE_MS = 1500;
let bad = 0;
const ok = (message) => console.log('  ✓ ' + message);
const fail = (message) => { console.error('  ✗ ' + message); bad++; };
const check = (condition, message) => (condition ? ok(message) : fail(message));

async function startServer() {
  const child = spawn('python', [resolve(ROOT, 'tools/smoke/_desk_autopilot_server.py')], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (data) => { stderr += data; });
  fetch('http://localhost:5199/api/processes/register', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pid: child.pid, name: 'Autopilot live smoke fixture (round 3)', project_id: 'mission_control',
      command: 'python tools/smoke/_desk_autopilot_server.py' }) }).catch(() => {});
  const info = await new Promise((resolveInfo, reject) => {
    let output = '';
    const timer = setTimeout(() => reject(new Error('fixture startup timeout: ' + stderr)), 20000);
    child.stdout.on('data', (data) => {
      output += data;
      if (output.includes('\n')) { clearTimeout(timer); try { resolveInfo(JSON.parse(output.split('\n')[0])); } catch (e) { reject(e); } }
    });
    child.once('exit', (code) => { clearTimeout(timer); reject(new Error('fixture exited ' + code + ': ' + stderr)); });
  });
  return { child, origin: `http://127.0.0.1:${info.port}`, ...info };
}

// One browser on the Desk with Autopilot switched on at 4 a week and a total cap of 10.
async function boot(browser, width) {
  const server = await startServer();
  const { origin, campaign: CID, passcode: PASS } = server;
  const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 950 }, hasTouch: width === 390, isMobile: width === 390 });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await serveStaticFromDisk(page);
  // `hold.next` holds the next campaign save before it reaches the server; `reached` is the
  // number of saves that did, `sent` the saves the server has been handed.
  const hold = { next: null, held: false, sent: 0 };
  await page.route(`${origin}/api/desk/**`, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'PATCH' && /\/campaigns\/[^/]+$/.test(path)) {
      if (hold.next) { const gate = hold.next; hold.next = null; hold.held = true; await gate; }
      hold.sent += 1;
    }
    return route.continue();
  });
  await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.evaluate((ms) => { window.DeskV1LimitSave.limits.DEADLINE_MS = ms; }, DEADLINE_MS);

  const state = async () => (await (await fetch(origin + '/__state')).json()).campaigns[CID];
  const grantOn = async () => { const a = (await state()).approved; return a?.by === 'human' && a.autopilot?.enabled === true; };
  const block = page.locator('[data-campaign-editor="launch"] [data-ap]');
  const $ = (selector) => block.locator(selector);
  const limits = (key) => page.locator(`[data-campaign-editor="limits"] [data-how-limit="${key}"]`);
  const sheet = page.locator('.desk-v1-rules-confirm-overlay');
  const passInput = page.locator('[id^="hp-passcode-"]');
  const panel = async (name) => {
    await page.evaluate(([id, to]) => window.deskV1Nav('campaign', { campaignId: id, panel: to }), [CID, name]);
    if (name === 'launch') await block.waitFor(); else await limits('per_week').waitFor();
  };
  const field = async (name, value) => { const input = $(`[data-ap-field="${name}"]`); await input.fill(value); await input.blur(); };
  const until = async (test, what) => {
    for (let i = 0; i < 80; i++) { if (await test()) return true; await page.waitForTimeout(100); }
    fail(`timed out waiting for ${what}`);
    return false;
  };
  await panel('launch');
  await $('[data-ap-preview]').click();
  await $('[data-ap-activate]').waitFor();
  await $('[data-ap-activate]').click();
  await sheet.waitFor();
  await sheet.locator('[data-confirm-accept]').click();
  await passInput.waitFor();
  await passInput.fill(PASS);
  await passInput.press('Enter');
  await $('[data-ap-state="on"]').waitFor();
  const start = await state();
  hold.sent = 0;
  return { server, origin, context, page, errors, hold, state, grantOn, block, $, limits, panel, field, until, start,
    // A held save: `release()` lets it through.
    holdNext: () => { let release; hold.next = new Promise((done) => { release = done; }); hold.held = false; return release; },
    // What Closing and reopening the Desk does to the page's campaigns: a new set of objects.
    reload: () => page.evaluate(() => window.DeskV1Store.load({ force: true })),
    close: async () => { await context.close(); server.child.kill(); } };
}

const scenarios = {
  async aSaveThatNeverFinishes(t) {
    const { page, hold } = t;
    check(t.start.plan.cadence.per_week === 4 && t.start.plan.end.post_cap === 10 && await t.grantOn(), 'Autopilot is on at 4 a week and a cap of 10');
    const release = t.holdNext();
    await t.field('per_week', '2');
    await t.until(() => hold.held, 'the first save to be held');
    await t.field('post_cap', '6');
    await page.waitForTimeout(DEADLINE_MS + 1500);
    const now = await t.state();
    check(now.plan.cadence.per_week === 4 && now.plan.end.post_cap === 10 && await t.grantOn(),
      'past the deadline the server holds 4 and 10 and Autopilot is on');
    check(hold.sent === 0, `nothing was sent: ${hold.sent} saves reached the server`);
    check((await t.$('[data-ap-field="per_week"]').inputValue()) === '4', 'the block shows the server\'s 4 for the held edit');
    check((await t.$('[data-ap-field="post_cap"]').inputValue()) === '6', 'and keeps the second edit as typed');
    check(/Not saved/.test(await t.$('[data-ap-error]').innerText().catch(() => '')), 'the second edit is shown as not saved');
    await t.panel('limits');
    check((await t.limits('per_week').inputValue()) === '4' && (await t.limits('post_cap').inputValue()) === '10',
      'the Limits editor shows what the server holds: 4 and 10');
    // A new edit made while the first is still out is refused, and says so plainly.
    const stillOut = t.limits('post_cap');
    await stillOut.fill('8');
    await stillOut.blur();
    await page.waitForTimeout(600);
    check(hold.sent === 0 && (await t.state()).plan.end.post_cap === 10, 'an edit made in the Limits editor now is not sent');
    check(/earlier save is still not confirmed/.test(await page.locator('body').innerText()),
      'the Limits editor says an earlier save is still not confirmed');
    await t.panel('launch');
    await t.field('post_cap', '7');
    await page.waitForTimeout(600);
    check(hold.sent === 0, `the new edit in the Autopilot block was not sent: ${hold.sent} saves reached the server`);
    check(/earlier save is still not confirmed/.test(await t.$('[data-ap-error]').innerText().catch(() => '')),
      'the Autopilot block says an earlier save is still not confirmed');
    release();
    await t.until(async () => (await t.state()).plan.cadence.per_week === 2, 'the held save to commit');
    await page.waitForTimeout(800);
    const after = await t.state();
    check(after.plan.cadence.per_week === 2 && after.plan.end.post_cap === 10 && await t.grantOn() && hold.sent === 1,
      `released later it commits alone: 2 a week, cap still 10, still on, ${hold.sent} save in all`);
    await t.panel('launch');
    check((await t.$('[data-ap-field="per_week"]').inputValue()) === '2', 'and the next panel opened shows the 2 it committed');
    await t.field('per_week', '1');
    await t.until(async () => (await t.state()).plan.cadence.per_week === 1, 'a further edit to save once the held one settled');
    const last = await t.state();
    check(hold.sent === 2 && last.plan.end.post_cap === 10 && await t.grantOn(),
      `a further edit saves normally: ${hold.sent} saves in all, 1 a week, cap 10, still on`);
  },

  async closingAndReopeningTheDesk(t) {
    const { page, hold } = t;
    const release = t.holdNext();
    await t.field('per_week', '2');
    await t.until(() => hold.held, 'the reduction to be held');
    await t.reload();
    await t.panel('limits');
    check((await t.limits('per_week').inputValue()) === '4', 'the reopened Desk still shows 4 a week: the reduction has not landed');
    const cap = t.limits('post_cap');
    await cap.fill('6');
    await cap.blur();
    await page.waitForTimeout(300);
    release();
    await t.until(async () => (await t.state()).plan.end.post_cap === 6, 'the second limit to be saved');
    await page.waitForTimeout(500);
    const now = await t.state();
    check(now.plan.cadence.per_week === 2, `the earlier reduction survived: ${now.plan.cadence.per_week} a week`);
    check(now.plan.end.post_cap === 6 && await t.grantOn(), 'the cap is 6 and Autopilot stays on');
  },

  async anEditQueuedFromTheOldWorkspace(t) {
    const { page, hold } = t;
    const release = t.holdNext();
    await t.field('per_week', '2');
    await t.until(() => hold.held, 'the reduction to be held');
    await t.field('post_cap', '6');          // queued behind it, made from the objects about to be replaced
    await t.reload();
    release();
    await t.until(async () => (await t.state()).plan.cadence.per_week === 2, 'the held save to commit');
    await page.waitForTimeout(800);
    const now = await t.state();
    check(now.plan.cadence.per_week === 2 && now.plan.end.post_cap === 10 && await t.grantOn() && hold.sent === 1,
      `the old workspace's second edit was not sent: 2 a week, cap ${now.plan.end.post_cap}, still on, ${hold.sent} save`);
  },
};

const browser = await chromium.launch();
const wanted = process.argv.slice(2);
try {
  for (const width of (process.env.SMOKE_WIDTHS || '1440,390').split(',').map(Number)) {
    for (const [name, scenario] of Object.entries(scenarios)) {
      if (wanted.length && !wanted.includes(name)) continue;
      console.log(`\n== ${width}px, real routes: ${name}`);
      const t = await boot(browser, width);
      try {
        await scenario(t);
        const real = t.errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
        check(real.length === 0, 'no uncaught page errors' + (real.length ? ': ' + real.join(' | ') : ''));
      } catch (e) { fail(`${name}: ${e && e.message || e}`); } finally { await t.close(); }
    }
  }
} catch (e) { fail('harness error: ' + (e && e.stack || e)); }
await browser.close();
if (bad) { console.error(`\n❌ FAIL: ${bad} case(s)`); process.exit(1); }
console.log('\n✅ PASS: a save that never finishes, closing and reopening the Desk, and an edit queued from the old workspace, against the real Desk routes at 1440 and 390.');
