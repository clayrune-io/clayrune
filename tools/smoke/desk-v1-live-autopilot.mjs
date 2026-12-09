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
 *   8. Save on a raise: the server stores it and turns Autopilot off.
 *   9. Two editors, one order: the block's reduction is held in flight, the Limits
 *      editor lowers further, the first is released: the later edit is what is saved
 *      and Autopilot stays on.
 *  10. Limits against a set budget: lowering warns about nothing; when the reply is
 *      lost the fields show what the server saved, and the next raise is measured
 *      from that.
 *  11. An activation the server committed but whose reply became a 502 shows On.
 *  12. Renew on a legacy campaign whose first term was shorter than the longest:
 *      the term is not moved before the first passcode is accepted, and both
 *      passcodes then renew it.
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
  const { origin, campaign: CID, legacy: LEGACY, passcode: PASS } = server;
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
    const gateway = new Set();
    // The next campaign save waits for `hold.next` before it reaches the server.
    const hold = { next: null, reached: false };
    const requests = [];
    await page.route(`${origin}/api/desk/**`, async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const name = /\/autopilot\/(\w+)$/.exec(path)?.[1] || (path === '/api/desk/workspace' ? 'workspace' : '')
        || (request.method() === 'PATCH' && /\/campaigns\/[^/]+$/.test(path) ? 'patch' : '');
      requests.push({ method: request.method(), name });
      if (name === 'patch' && hold.next) {
        const gate = hold.next;
        hold.next = null;
        hold.reached = true;
        await gate;
      }
      if (gateway.has(name)) {
        await route.fetch();                       // the server commits it ...
        return route.fulfill({ status: 502, contentType: 'text/html', body: '<html><body>Bad gateway</body></html>' });
      }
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

    const stateOf = async (id) => (await (await fetch(origin + '/__state')).json()).campaigns[id];
    const state = () => stateOf(CID);
    // Polls the server's own record: a reply the page has not seen yet is not a verdict.
    const until = async (test, what) => {
      for (let i = 0; i < 60; i++) { if (await test()) return true; await page.waitForTimeout(100); }
      fail(`timed out waiting for ${what}`);
      return false;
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

    // 8. Save on a raise. The block never clicked it before: the server stores the raise
    //    and turns the grant off.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();
    await openBlock();
    await $('[data-ap-state="on"]').waitFor();
    await field('per_week', '5');
    await $('[data-ap-raise]').waitFor();
    await $('[data-ap-raise-save]').click();
    await $('[data-ap-state="off"]').waitFor();
    check((await state()).plan.cadence.per_week === 5 && !(await grantOn()), 'Save on the raise stores 5 a week on the server and turns Autopilot off');
    await toConfirm();
    await sheet.locator('[data-confirm-accept]').click();
    await typePasscode(PASS);
    await $('[data-ap-state="on"]').waitFor();
    check(await grantOn(), 'Autopilot is on again at 5 a week');

    // 9. Two editors, one order. The block's reduction (5 to 3) is held on its way to the
    //    server; the Limits editor lowers to 2; the first is released afterwards.
    let release;
    hold.next = new Promise((done) => { release = done; });
    hold.reached = false;
    await field('per_week', '3');
    await until(() => hold.reached, 'the block\'s save to be held');
    await page.evaluate((id) => window.deskV1GotoCampaignPanel('limits', { campaignId: id }), CID);
    const limitsField = page.locator('[data-campaign-editor="limits"] [data-how-limit="per_week"]');
    await limitsField.fill('2');
    await limitsField.blur();
    await page.waitForTimeout(600);
    release();
    await until(async () => (await state()).plan.cadence.per_week === 2, 'the later reduction to be the saved one');
    await page.waitForTimeout(400);
    check((await state()).plan.cadence.per_week === 2 && await grantOn(),
      'the Limits editor\'s 2 is what the server holds, after the block\'s held 3 was released, and Autopilot is still on');

    // 10. Limits against a set budget ($5), with the reply to the save lost.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();
    await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'limits' }), CID);
    await limitsField.waitFor();
    lose.add('patch');
    await limitsField.fill('1');
    await limitsField.blur();
    await until(async () => (await state()).plan.cadence.per_week === 1, 'the lowering to reach the server');
    await page.waitForTimeout(600);
    lose.delete('patch');
    check((await sheet.count()) === 0, 'lowering a limit with a set budget warns about nothing');
    check((await limitsField.inputValue()) === '1', 'after the lost reply the Limits field shows what the server saved (1), not the old 2');
    check(await grantOn(), 'and Autopilot is still on');
    await openBlock();
    await $('[data-ap-state="on"]').waitFor();
    check((await $('[data-ap-field="per_week"]').inputValue()) === '1', 'the Autopilot block shows the same 1');
    await field('per_week', '3');
    await $('[data-ap-raise]').waitFor();
    check(/Posts a week 1 to 3/.test(await $('[data-ap-raise]').innerText()), 'a raise over the saved 1 shows the warning');
    await $('[data-ap-raise-keep]').click();
    await page.waitForTimeout(300);
    check((await state()).plan.cadence.per_week === 1 && await grantOn(), 'and Keep leaves the server at 1, still on');

    // 11. The server committed the activation and a gateway turned the reply into a 502.
    await $('[data-ap-turn-off]').click();
    await sheet.locator('[data-confirm-accept]').click();
    await $('[data-ap-state="off"]').waitFor();
    await toConfirm();
    gateway.add('activate');
    await sheet.locator('[data-confirm-accept]').click();
    await typePasscode(PASS);
    await page.waitForTimeout(800);
    gateway.delete('activate');
    await $('[data-ap-state="on"]').waitFor();
    check(await grantOn() && (await $('[data-ap-activate]').count()) === 0 && !/Not switched on/i.test(await block.innerText()),
      'a committed activation whose reply was a 502 shows On, never "Not switched on yet"');

    // 12. Renew on a legacy campaign: first term 30 days, ended five days ago, plan end sixty days out.
    const legacy = await (await fetch(origin + '/__seed_legacy', { method: 'POST' })).json();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();
    await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'launch' }), LEGACY);
    await page.locator('[data-renew-term]').waitFor();
    await page.locator('[data-renew-term]').click();
    await sheet.locator('[data-confirm-accept]').click();
    await passInput.waitFor();
    check((await stateOf(LEGACY)).term.ends === legacy.term.ends,
      `the term still ends ${legacy.term.ends} on the server while the first passcode is asked for`);
    // The second passcode box can open before the first is gone: wait for this one by its id.
    const firstBox = await passInput.getAttribute('id');
    await typePasscode(PASS);
    await page.locator(`[id="${firstBox}"]`).waitFor({ state: 'detached' });
    await typePasscode(PASS);
    await until(async () => ((await stateOf(LEGACY)).terms || []).length === 2, 'the second term to be opened');
    const renewed = await stateOf(LEGACY);
    check(renewed.term.index === 2 && renewed.term.starts === legacy.term.ends && renewed.approved?.by === 'human',
      `both passcodes renewed it: term 2 starts ${renewed.term.starts}, the day term 1 ended, and a person approved it`);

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
  for (const width of (process.env.SMOKE_WIDTHS || '1440,390').split(',').map(Number)) await run(browser, width);
} catch (e) { fail('harness error: ' + (e && e.stack || e)); }
await browser.close();
if (bad) { console.error(`\n❌ FAIL: ${bad} case(s)`); process.exit(1); }
console.log('\n✅ PASS: the Autopilot block preview, activate (wrong and right passcode), on-state, lower, raise, off and the uncertain writes, plus Save on a raise, ordered editors, Limits with a set budget, a 502 over a committed activation and legacy renewal, against the real Desk routes at 1440 and 390.');
