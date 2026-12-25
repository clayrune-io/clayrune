#!/usr/bin/env node
/**
 * Desk v1 - the campaign drawer's "Keep 7 days of posts ready" card (MC-1301
 * unit 4) against the REAL routes and store (`_desk_keep_ready_server.py`; the
 * model call is replaced, nothing is sent).
 *
 *   1. Off by default, and the line says so.
 *   2. Turning it on asks for the passcode; cancel and a wrong one change nothing.
 *   3. The right one turns it on; the server stores who.
 *   4. One drafting pass: posts land in To review, and the line reports the run.
 *   5. Fewer runs a week saves without a passcode; more asks for it.
 *   6. Turning it off saves without a passcode.
 *
 * Runs at 1440 and 390, each against its own server. Screenshots land in
 * docs/desk_v1/screens/keep-ready-*.
 *
 * RUN   node tools/smoke/desk-v1-keep-ready.mjs
 */
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SHOTS = resolve(ROOT, 'docs/desk_v1/screens');
let bad = 0;
const ok = (message) => console.log('  ✓ ' + message);
const fail = (message) => { console.error('  ✗ ' + message); bad++; };
const check = (condition, message) => (condition ? ok(message) : fail(message));

async function startServer() {
  const child = spawn('python', [resolve(ROOT, 'tools/smoke/_desk_keep_ready_server.py')], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (data) => { stderr += data; });
  // Registered so the Process Manager can see (and stop) it; a smoke run outside Clayrune just skips this.
  fetch('http://localhost:5199/api/processes/register', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pid: child.pid, name: 'Keep-ready smoke fixture', project_id: 'mission_control',
      command: 'python tools/smoke/_desk_keep_ready_server.py' }) }).catch(() => {});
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

async function run(browser, width) {
  console.log(`\n== ${width}px, real routes`);
  const server = await startServer();
  const { origin, campaign: CID, passcode: PASS } = server;
  const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 950 }, hasTouch: width === 390, isMobile: width === 390 });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await serveStaticFromDisk(page);
    await fetch(origin + '/__start', { method: 'POST' });
    await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();

    const state = async () => (await (await fetch(origin + '/__state')).json());
    const saved = async () => (await state()).campaigns[CID].keep_ready;
    const card = page.locator('[data-campaign-section="keep-ready"]');
    const box = card.locator('[data-kr-on]');
    const runs = card.locator('[data-kr-runs]');
    const line = card.locator('[data-kr-line]');
    const passInput = page.locator('[id^="hp-passcode-"]');
    const said = async (pattern, what) => {
      try {
        await page.waitForFunction(([source]) => new RegExp(source).test(
          document.querySelector('[data-kr-line]')?.textContent || ''), [pattern.source], { timeout: 8000 });
        ok(what);
      } catch { fail(`${what}: the line reads "${await line.innerText().catch(() => 'nothing')}"`); }
    };
    const open = async () => {
      await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id }), CID);
      await box.waitFor();
      await page.waitForFunction(() => !document.querySelector('[data-kr-on]')?.disabled);
    };
    const typePasscode = async (code) => { await passInput.waitFor(); await passInput.fill(code); await passInput.press('Enter'); };
    const cancelPasscode = async () => {
      await page.locator('.modal-window[data-modal-id^="__human-proof-"] .btn-secondary').click();
      await passInput.waitFor({ state: 'detached' });
    };
    const fits = async (what) => {
      const over = await card.evaluate((node) => {
        const edge = node.getBoundingClientRect().right;
        const out = [...node.querySelectorAll('h3, label, select, input, p, button')]
          .filter((n) => n.getBoundingClientRect().right > edge + 1).map((n) => n.outerHTML.slice(0, 80));
        if (document.documentElement.scrollWidth > window.innerWidth) out.push('the page scrolls sideways');
        return out;
      });
      check(!over.length, `${what}: the card fits at ${width}${over.length ? ' ' + over.join(' ') : ''}`);
    };
    const shot = async (name) => {
      await card.scrollIntoViewIfNeeded();
      await page.screenshot({ path: resolve(SHOTS, `keep-ready-${name}-${width}.png`) });
    };
    mkdirSync(SHOTS, { recursive: true });

    // 1. Off by default.
    await open();
    check(!(await box.isChecked()) && (await runs.inputValue()) === '3', 'off by default, 3 runs a week');
    await said(/^Off\. 3 posts dated in the next 7 days\.$/, 'the line says it is off');
    check((await saved()) === undefined, 'and nothing is stored');
    await fits('off');
    await shot('off');

    // 2. The passcode.
    await box.click();
    await passInput.waitFor();
    await cancelPasscode();
    await page.waitForFunction(() => !document.querySelector('[data-kr-on]').disabled);
    check(!(await box.isChecked()) && (await saved()) === undefined, 'cancelling the passcode leaves it off');
    await box.click();
    await typePasscode('not-the-passcode');
    await page.getByText(/passcode/i).first().waitFor();
    check((await saved()) === undefined, 'a wrong passcode stores nothing');

    // 3. On.
    await typePasscode(PASS);
    await said(/3 of 3 runs left this week\. Drafting starts within a few minutes\./, 'the right passcode turns it on');
    check(await box.isChecked(), 'the box is ticked');
    check((await saved())?.enabled === true && (await saved())?.by === 'human', 'the server records a person turned it on');
    await shot('on');

    // 4. One pass drafts.
    await fetch(origin + '/__draft', { method: 'POST' });
    await open();
    await said(/Last run \d+ \w{3}: \d+ posts\. 2 of 3 runs left this week\./, 'the line reports the run and what is left');
    const drafted = Object.values((await state()).pieces).filter((p) => p.source?.kind === 'keep_ready');
    check(drafted.length > 0 && drafted.every((p) => p.versions[0].state === 'needs_review' && p.versions[0].scheduled_at),
      `${drafted.length} dated posts are in To review`);
    await fits('after a run');
    await shot('drafted');

    // 5. Fewer is free, more is not.
    await runs.selectOption('2');
    await said(/1 of 2 runs left this week\./, 'lowering saves without a passcode');
    check((await passInput.count()) === 0 && (await saved()).runs_per_week === 2, 'and the server holds 2');
    await runs.selectOption('5');
    await passInput.waitFor();
    check((await saved()).runs_per_week === 2, 'raising is not saved before the passcode');
    await typePasscode(PASS);
    await said(/4 of 5 runs left this week\./, 'raising saves with the passcode');

    // 6. Off.
    await box.click();
    await said(/^Off\. \d+ posts? dated in the next 7 days\./, 'turning it off saves at once');
    check((await passInput.count()) === 0 && (await saved()).enabled === false, 'without a passcode');
    check(!errors.length, `no page errors${errors.length ? ': ' + errors.join(' | ') : ''}`);
  } finally {
    await context.close();
    server.child.kill();
  }
}

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) await run(browser, width);
} catch (e) { fail('harness error: ' + (e && e.stack || e)); }
await browser.close();
if (bad) { console.error(`\n❌ FAIL: ${bad} case(s)`); process.exit(1); }
console.log('\n✅ PASS: keep 7 days of posts ready: off by default, passcode to turn on or raise, one run reported, lower and off without it, at 1440 and 390.');
