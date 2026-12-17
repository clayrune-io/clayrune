#!/usr/bin/env node
// A person moves an approved post to another day and it stays approved; a
// published post moved to another day becomes a copy that needs approval. Real
// SPA, real Desk routes, temporary store. Drag at 1440, the sheet at 390.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SHOTS = resolve(ROOT, '_scratch/calendar_resubmit');
mkdirSync(SHOTS, { recursive: true });
const python = process.env.MC_PYTHON || 'python';
const SCRIPT = 'tools/smoke/_desk_calendar_resubmit_server.py';

async function register(pid, name, command) {
  try {
    await fetch('http://localhost:5199/api/processes/register', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pid, name, command, project_id: 'mission_control' }) });
  } catch { /* no dashboard on this machine: nothing to register with */ }
}

async function fixture() {
  const child = spawn(python, [resolve(ROOT, SCRIPT)], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  const lines = createInterface({ input: child.stdout });
  let stderr = '';
  let lastLine = '';
  let timer;
  child.stderr.on('data', (data) => { stderr = (stderr + data).slice(-4000); });
  const ready = new Promise((done, reject) => {
    lines.on('line', (line) => {
      lastLine = line;
      if (!line.startsWith('READY ')) return;
      try { done(JSON.parse(line.slice('READY '.length))); }
      catch (error) { reject(new Error('fixture sent invalid readiness JSON', { cause: error })); }
    });
    child.once('error', reject);
    child.once('close', (code, signal) => reject(new Error(`fixture exited (${code ?? signal}): ${lastLine}\n${stderr}`)));
    // Startup includes Python imports and real store writes. It can exceed the
    // former 20s budget when parallel browser smokes contend for the same host.
    timer = setTimeout(() => reject(new Error(`fixture did not become ready in 60s: ${lastLine}\n${stderr}`)), 60000);
  });
  try {
    const [plan] = await Promise.all([ready,
      child.pid && register(child.pid, 'Calendar resubmit fixture', python + ' ' + SCRIPT)]);
    return { child, plan, origin: 'http://127.0.0.1:' + plan.port };
  } catch (error) {
    child.kill();
    throw error;
  } finally {
    clearTimeout(timer);
    lines.close();
    child.stdout.resume();
  }
}

const stored = async (page, origin) => (await (await page.request.get(origin + '/__state')).json()).pieces;
const instant = (value) => new Date(value).getTime();

async function run(browser, width, theme) {
  const { child, plan, origin } = await fixture();
  const context = await browser.newContext({ viewport: { width, height: 900 }, isMobile: width === 390,
    hasTouch: width === 390, timezoneId: plan.zone });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    const errors = [], writes = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('request', (r) => { if (r.method() !== 'GET' && new URL(r.url()).pathname.startsWith('/api/desk/')) writes.push(r.method() + ' ' + new URL(r.url()).pathname); });
    page.on('dialog', (dialog) => { errors.push('unexpected dialog: ' + dialog.message()); dialog.dismiss(); });
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
    await serveStaticFromDisk(page);
    await page.goto(origin);
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
    await home.waitFor();

    const day = (key) => home.locator(`.dc-days [data-home-day="${key}"]`);
    const card = (key, id) => day(key).locator(`[data-home-post="${id}"]`);
    const toast = (text) => page.locator('#toast-container .toast', { hasText: text }).last();
    const clearToasts = () => page.evaluate(() => document.getElementById('toast-container').replaceChildren());
    const local = (key, h) => `${key}T${String(h).padStart(2, '0')}:00`;
    const at = (key, h) => instant(`${key}T${String(h).padStart(2, '0')}:00:00Z`) - plan.offset * 3600000;
    // Polls the store from Node: page.waitForFunction does not wait on an async check.
    async function until(check, what) {
      for (let i = 0; i < 100; i += 1) {
        if (await check()) return;
        await page.waitForTimeout(100);
      }
      assert.fail('timed out waiting for ' + what);
    }
    // The save landed: the version carries `when`, and the human's stamp covers it.
    async function kept(id, when) {
      await until(async () => instant((await stored(page, origin))[id].versions[0].scheduled_at) === when, id + ' to move');
      const version = (await stored(page, origin))[id].versions[0];
      assert.equal(version.state, 'scheduled', id + ' stays approved and waits for its new time');
      assert.equal(version.approved?.by, 'human');
      assert.equal(instant(version.approved.shown.time), when, id + ': the stamp time follows the move');
    }
    async function drag(from, to) {
      await from.scrollIntoViewIfNeeded();
      const start = await from.boundingBox();
      const end = await to.boundingBox();
      await page.mouse.move(start.x + start.width / 2, start.y + 12);
      await page.mouse.down();
      await page.mouse.move(end.x + end.width / 2, end.y + 12, { steps: 12 });
      await page.mouse.up();
      // Leaving the pointer over the drop can open Calendar's hover preview
      // during the subsequent assertions and cover the next action button.
      await page.mouse.move(1, 1);
      await page.locator('[data-cal-preview]').waitFor({ state: 'detached' });
    }
    const sheet = page.locator('[data-cal-detail]');
    async function sheetFits() {
      const box = await sheet.boundingBox();
      assert(box.x >= 0 && box.x + box.width <= width + 1, 'the sheet fits the width');
    }

    await card(plan.a, 'passed').locator('[data-cal-time-passed]').first().waitFor();
    const before = await stored(page, origin);

    // An agent's PATCH of the same move (no page Origin) is refused.
    const refused = await page.request.patch(origin + '/api/desk/pieces/passed/versions/passed-v',
      { data: { scheduled_at: new Date(at(plan.b, plan.hour)).toISOString() } });
    assert.equal(refused.status(), 409, await refused.text());
    assert.deepEqual((await stored(page, origin)).passed, before.passed);

    // The approved, time-passed post moves to the next day and stays approved.
    if (width === 1440) {
      await drag(card(plan.a, 'passed').locator('[data-chip-version]'), day(plan.b));
    } else {
      await card(plan.a, 'passed').locator('[data-cal-move-it]').click();
      await sheet.locator('[data-kbd-when]').fill(local(plan.b, plan.hour));
      await sheetFits();
      await sheet.locator('[data-kbd-move]').click();
    }
    await card(plan.b, 'passed').waitFor();
    await toast('Still approved').waitFor();
    await kept('passed', at(plan.b, plan.hour));
    assert.equal(await card(plan.b, 'passed').locator('[data-home-status="scheduled"]').count(), 1);
    assert.equal(await card(plan.a, 'passed').count(), 0);
    // It came from a time that has passed: there is nothing for Undo to go back to.
    assert.equal(await toast('Still approved').getByRole('button', { name: 'Undo' }).count(), 0);
    await page.screenshot({ path: resolve(SHOTS, `moved-${width}-${theme}.png`) });
    await clearToasts();

    // "Move it" opens the same sheet and keeps the approval too.
    await card(plan.a, 'moveit').locator('[data-cal-move-it]').click();
    await sheet.locator('[data-kbd-when]').fill(local(plan.b, 15));
    await sheet.locator('[data-kbd-move]').click();
    await card(plan.b, 'moveit').waitFor();
    await toast('Still approved').waitFor();
    await kept('moveit', at(plan.b, 15));
    await clearToasts();

    if (width === 1440) {
      // A drop that would land in the past opens the sheet with that day filled.
      const writesBefore = writes.length;
      await drag(card(plan.b, 'late').locator('[data-chip-version]'), day(plan.a));
      await sheet.waitFor();
      assert.equal(await sheet.locator('[data-kbd-when]').inputValue(), local(plan.a, plan.hour));
      assert.match(await sheet.locator('[data-cal-detail-status]').textContent(), /That time has passed/);
      assert.equal(writes.length, writesBefore, 'nothing is written until a time is picked');
      await sheet.locator('[data-cal-detail-close]').click();
    }

    // The published post: the original stays, a copy waits for approval.
    const original = (await stored(page, origin)).done;
    if (width === 1440) {
      await drag(card(plan.a, 'done').locator('[data-chip-version]'), day(plan.b));
    } else {
      await card(plan.a, 'done').locator('[data-post-actions]').click();
      await page.locator('[data-menu-date-time]').click();
      assert.equal((await sheet.locator('[data-kbd-move]').textContent()).trim(), 'Copy to this day');
      await sheetFits();
      await sheet.locator('[data-kbd-when]').fill(local(plan.a, plan.hour + 1));
      await sheet.locator('[data-kbd-move]').click();
      assert.match(await sheet.locator('[data-cal-detail-status]').textContent(), /Pick another day/);
      await sheet.locator('[data-kbd-when]').fill(local(plan.b, plan.hour));
      await page.screenshot({ path: resolve(SHOTS, `copy-sheet-${width}-${theme}.png`) });
      await sheet.locator('[data-kbd-move]').click();
    }
    await toast('Copy created for').waitFor();
    assert.match(await toast('Copy created for').textContent(), /It needs approval\./);
    const copyCard = day(plan.b).locator('[data-home-post]', { hasText: 'Already published post (copy)' });
    await copyCard.locator('[data-home-status="review"]').waitFor();
    assert.equal(await card(plan.a, 'done').locator('[data-home-status="published"]').count(), 1);
    const after = await stored(page, origin);
    assert.deepEqual(after.done, original, 'the published original is untouched');
    const [copy] = Object.values(after).filter((p) => p.copied_from?.piece_id === 'done');
    assert.equal(copy.versions[0].state, 'needs_review');
    assert.equal(copy.versions[0].approved, null);
    assert.equal(instant(copy.versions[0].scheduled_at), at(plan.b, plan.hour));
    assert.notEqual(copy.assets[0].path, original.assets[0].path, 'the copy has its own media file');
    await page.screenshot({ path: resolve(SHOTS, `copy-${width}-${theme}.png`) });

    // Undo removes the copy and nothing else.
    await toast('Copy created for').getByRole('button', { name: 'Undo' }).click();
    await until(async () => !(await stored(page, origin))[copy.id], 'Undo to remove the copy');
    await copyCard.waitFor({ state: 'detached' });
    assert.deepEqual((await stored(page, origin)).done, original);
    await clearToasts();

    // Its time has already passed on the chosen day: the copy keeps the day and
    // says the time is missing, as a draft.
    const earlier = new Date(instant(plan.a + 'T12:00:00Z') - 86400000).toISOString().slice(0, 10);
    await card(plan.a, 'done').locator('[data-post-actions]').click();
    await page.locator('[data-menu-date-time]').click();
    await sheet.locator('[data-kbd-when]').fill(local(earlier, plan.hour));
    await sheet.locator('[data-kbd-move]').click();
    await toast('Copy created for').waitFor();
    if (!(await day(earlier).count())) await home.locator('[data-home-shift="-1"]').click();
    const draftCard = day(earlier).locator('[data-home-post]', { hasText: 'Already published post (copy)' });
    await draftCard.locator('[data-home-status="draft"]').waitFor();
    assert.match(await draftCard.innerText(), /Missing:.*time/i);
    assert.equal(await draftCard.locator('.desk-v1-cal-chip-time').count(), 0, 'no invented time');
    const [dayOnly] = Object.values(await stored(page, origin)).filter((p) => p.copied_from);
    assert.equal(dayOnly.versions[0].scheduled_at, null);
    assert.equal(dayOnly.versions[0].state, 'drafting');
    assert.equal(dayOnly.versions[0].approved, null);
    await page.screenshot({ path: resolve(SHOTS, `copy-no-time-${width}-${theme}.png`) });
    await clearToasts();
    await home.locator('[data-home-shift="0"]').click();

    if (width === 1440) {
      // Month view, and Undo of a move between two future days.
      await home.locator('[data-home-view="month"]').click();
      await home.locator('[data-home-shift="1"]').click();
      const [from, to] = plan.month;
      await drag(card(from, 'month').locator('[data-chip-version]'), day(to));
      await card(to, 'month').waitFor();
      await kept('month', at(to, 15));
      await toast('Still approved').getByRole('button', { name: 'Undo' }).click();
      await card(from, 'month').waitFor();
      await kept('month', at(from, 15));
    }
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), 'no sideways scroll');
    assert(!writes.some((w) => /approve|publish/.test(w)), 'no release routes: ' + writes.join(', '));
    assert.deepEqual(errors, []);
    console.log(`PASS ${width} ${theme}: approved post moved and kept, agent refused, published post copied and undone`);
  } finally {
    await context.close();
    child.kill();
  }
}

await register(process.pid, 'Calendar resubmit smoke', 'node tools/smoke/desk-v1-calendar-resubmit.mjs');
const browser = await chromium.launch({ headless: true });
try {
  for (const width of [1440, 390]) {
    for (const theme of ['warm', 'dark']) await run(browser, width, theme);
  }
} finally {
  await browser.close();
}
