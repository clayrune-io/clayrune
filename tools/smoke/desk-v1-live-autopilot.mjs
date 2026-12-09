#!/usr/bin/env node
/**
 * Desk v1 (unit 14b) - the Autopilot block against the REAL routes.
 *
 * `_desk_autopilot_server.py` is the real Flask app, the real Desk store and the real
 * Autopilot routes in a temporary directory. Only the edges are replaced: the vault
 * (one X token), the platform transport (nothing is ever sent) and the dashboard
 * passcode, which the real `_require_human_passcode` checks against `smoke-pass`.
 * So what is under test is the page against what the server actually answers, not
 * against what a fake was written to answer (the fake in `_desk-autopilot-fake.mjs`
 * is for the faults a real server cannot be made to produce on demand).
 *
 *   1. Off by default, with the stored limits in the form.
 *   2. Preview lists the three waiting posts; Activate + Confirm; a wrong passcode
 *      is refused by the server and nothing turns on; the right one does.
 *   3. On-state: who, this week's count, the next sends; the server stores it.
 *   4. Lowering a limit saves at once and names the posts it sends back.
 *   5. Blocker 2: lower to 1, then raise to 3: the warning shows and the server
 *      still holds 1 until the person confirms; Keep leaves it at 1.
 *   6. Turn off: one confirm, no passcode.
 *   7. Blocker 1: the Activate reply is lost after the server committed it: the
 *      block reads the campaign again and shows On. The Off reply lost: shows Off.
 *      Reply and read both lost: "Could not confirm", and no Activate is offered.
 *
 * Runs at 1440 and 390, each against its own server. Screenshots land in
 * docs/desk_v1/screens/autopilot-live-*.
 *
 * RUN   node tools/smoke/desk-v1-live-autopilot.mjs
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SHOTS = resolve(ROOT, 'docs/desk_v1/screens');
const UNKNOWN = 'Could not confirm whether Autopilot is on. Reload.';
let bad = 0;
const ok = (message) => console.log('  ✓ ' + message);
const fail = (message) => { console.error('  ✗ ' + message); bad++; };
const check = (condition, message) => (condition ? ok(message) : fail(message));

async function startServer() {
  const child = spawn('python', [resolve(ROOT, 'tools/smoke/_desk_autopilot_server.py')], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (data) => { stderr += data; });
  // Registered so the Process Manager can see (and stop) it; a smoke run outside Clayrune just skips this.
  fetch('http://localhost:5199/api/processes/register', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pid: child.pid, name: 'Autopilot live smoke fixture', project_id: 'mission_control',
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
    // Faults the real server cannot be told to make: the reply to a request the server
    // DID answer is thrown away before the page sees it, or a read is refused.
    const lose = new Set();
    const down = new Set();
    const requests = [];
    await page.route(`${origin}/api/desk/**`, async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const name = /\/autopilot\/(\w+)$/.exec(path)?.[1] || (path === '/api/desk/workspace' ? 'workspace' : '');
      requests.push({ method: request.method(), name });
      if (down.has(name) && request.method() === 'GET') return route.abort('connectionreset');
      if (lose.has(name)) {
        await route.fetch();                       // the server commits it ...
        return route.abort('connectionreset');     // ... and the page never hears.
      }
      return route.continue();
    });
    await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();

    const state = async () => {
      const store = await (await fetch(origin + '/__state')).json();
      return store.campaigns[CID];
    };
    // The server's own record (mc/desk_autopilot.py grant): a human approval carrying an enabled mark.
    const grantOn = async () => { const a = (await state()).approved; return a?.by === 'human' && a.autopilot?.enabled === true; };
    const block = page.locator('[data-campaign-editor="launch"] [data-ap]');
    const $ = (selector) => block.locator(selector);
    const sheet = page.locator('.desk-v1-rules-confirm-overlay');
    const passInput = page.locator('[id^="hp-passcode-"]');
    const openBlock = async () => {
      await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'launch' }), CID);
      await block.waitFor();
    };
    const field = async (name, value) => { const input = $(`[data-ap-field="${name}"]`); await input.fill(value); await input.blur(); };
    const typePasscode = async (code) => { await passInput.waitFor(); await passInput.fill(code); await passInput.press('Enter'); };
    const cancelPasscode = async () => {
      await page.locator('.modal-window[data-modal-id^="__human-proof-"] .btn-secondary').click();
      await passInput.waitFor({ state: 'detached' });
    };
    const toConfirm = async ({ includeWaiting = false } = {}) => {
      await $('[data-ap-preview]').click();
      await $('[data-ap-activate]').waitFor();
      if (includeWaiting) await $('[data-ap-include]').click();
      await $('[data-ap-activate]').click();
      await sheet.waitFor();
    };
    // The block is a long panel on a phone: bring the part the shot is about into view first.
    const shot = async (name, selector) => {
      if (selector) await $(selector).scrollIntoViewIfNeeded();
      await page.screenshot({ path: resolve(SHOTS, `autopilot-live-${name}-${width}.png`) });
    };
    mkdirSync(SHOTS, { recursive: true });

    // 1. Off by default.
    await openBlock();
    await $('[data-ap-state="off"]').waitFor();
    check(!(await grantOn()), 'the campaign starts with Autopilot off, and the server agrees');
    check(await $('[data-ap-account="ch-x"]').isChecked(), 'the stored account is ticked');
    check((await $('[data-ap-field="per_week"]').inputValue()) === '4', 'the stored posts a week is in the form');

    // 2. Preview, Activate, Confirm, passcode.
    await $('[data-ap-preview]').click();
    await $('[data-ap-activate]').waitFor();
    const waitsText = await $('[data-ap-waits]').innerText();
    check(['First post waiting', 'Second post waiting', 'Third post waiting'].every((text) => waitsText.includes(text)),
      'Preview lists the three posts already waiting, from the real server');
    check((await $('[data-ap-goes]').count()) === 0 || !/First post/.test(await $('[data-ap-goes]').innerText()),
      'and none of them is listed as going out');
    await shot('preview', '[data-ap-waits]');
    await $('[data-ap-include]').click();
    await $('[data-ap-activate]').click();
    await sheet.waitFor();
    check(/@clayrune/.test(await sheet.innerText()), 'the confirm sheet names the destination the server returned');
    await sheet.locator('[data-confirm-accept]').click();
    await typePasscode('not-the-passcode');
    await page.getByText(/Wrong dashboard passcode|bad_passcode|passcode/i).first().waitFor();
    check(!(await grantOn()), 'a wrong passcode is refused by the real route and nothing turns on');
    await typePasscode(PASS);
    await $('[data-ap-state="on"]').waitFor();
    check(await grantOn(), 'the right passcode turns Autopilot on, and the server stores it');
    const stored = (await state()).approved;
    check(stored.by === 'human' && stored.autopilot.agent === 'global:writer', `the server records who: ${JSON.stringify({ by: stored.by, agent: stored.autopilot.agent })}`);

    // 3. On-state.
    check((await $('[data-ap-by]').count()) === 1 && (await $('[data-ap-week]').count()) === 1, 'the on-state names who turned it on and shows this week');
    check((await $('[data-ap-next]').count()) === 1, 'and lists the next sends');
    await shot('on', '[data-ap-state="on"]');

    // 4. Lowering saves at once and names what it sends back.
    await field('per_week', '1');
    await $('[data-ap-sent-back]').waitFor();
    check((await state()).plan.cadence.per_week === 1, 'lowering to 1 a week is saved on the server at once');
    check(await grantOn(), 'and Autopilot stays on');
    check(/post/i.test(await $('[data-ap-sent-back]').innerText()), 'the block names the posts it sent back');
    await shot('lowered', '[data-ap-sent-back]');

    // 5. Blocker 2: a raise is measured against the saved limits (1), not the grant (4).
    await field('per_week', '3');
    await $('[data-ap-raise]').waitFor();
    check(/Posts a week 1 to 3/.test(await $('[data-ap-raise]').innerText()), 'raising 1 to 3 warns, although 3 is below the 4 first approved');
    await page.waitForTimeout(500);
    check((await state()).plan.cadence.per_week === 1 && await grantOn(), 'nothing is saved before the person confirms: the server still holds 1, still on');
    await shot('raise', '[data-ap-raise]');
    await $('[data-ap-raise-keep]').click();
    await page.waitForTimeout(400);
    check((await $('[data-ap-field="per_week"]').inputValue()) === '1' && (await state()).plan.cadence.per_week === 1, 'Keep puts the form back to 1 and saves nothing');

    // 6. Turn off.
    await $('[data-ap-turn-off]').click();
    await sheet.locator('[data-confirm-accept]').click();
    await $('[data-ap-state="off"]').waitFor();
    check(!(await grantOn()), 'Turn off asks once, needs no passcode, and the server is off');

    // 7. Blocker 1: uncertain writes.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();
    await openBlock();
    await $('[data-ap-state="off"]').waitFor();
    await toConfirm();
    lose.add('activate');
    await sheet.locator('[data-confirm-accept]').click();
    await typePasscode(PASS);
    await page.waitForTimeout(600);
    if (await passInput.count()) await cancelPasscode();
    lose.delete('activate');
    await $('[data-ap-state="on"]').waitFor();
    check(await grantOn() && (await $('[data-ap-activate]').count()) === 0,
      'the Activate reply was lost after the server committed: the block reads the campaign and shows On, with no Activate');

    lose.add('off');
    await $('[data-ap-turn-off]').click();
    await sheet.locator('[data-confirm-accept]').click();
    await $('[data-ap-state="off"]').waitFor();
    lose.delete('off');
    check(!(await grantOn()), 'the Off reply was lost after the server committed: the block reads the campaign and shows Off');

    await toConfirm();
    lose.add('activate');
    await sheet.locator('[data-confirm-accept]').click();
    await typePasscode(PASS);
    await page.waitForTimeout(600);
    down.add('workspace');
    if (await passInput.count()) await cancelPasscode();
    await $('[data-ap-unknown]').waitFor();
    check((await $('[data-ap-unknown]').innerText()).includes(UNKNOWN) && await grantOn(),
      'reply and read both lost: it says it could not confirm (the server is on), not Off');
    check((await $('[data-ap-activate], [data-ap-preview]').count()) === 0, 'and offers no Activate');
    await shot('unknown', '[data-ap-unknown]');
    lose.delete('activate');
    down.delete('workspace');
    await $('[data-ap-reload]').click();
    await $('[data-ap-state="on"]').waitFor();
    check(true, 'Reload reads the server and shows On');

    const real = errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    check(real.length === 0, 'no uncaught page errors' + (real.length ? ': ' + real.join(' | ') : ''));
    const writes = requests.filter((r) => r.method !== 'GET').length;
    ok(`${requests.length} Desk requests reached the real server (${writes} writes)`);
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
console.log('\n✅ PASS: the Autopilot block preview, activate (wrong and right passcode), on-state, lower, raise, off and the uncertain writes, against the real Desk routes at 1440 and 390.');
