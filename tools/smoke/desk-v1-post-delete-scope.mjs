#!/usr/bin/env node
// Delete on a post with several calendar entries asks: this one, or all of them.
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { desk, root, version } from './_desk-calendar-harness.mjs';

const shots = resolve(root, '_scratch');
mkdirSync(shots, { recursive: true });
const pieces = [
  { id: 'three', versions: [
    version('three-x', 'ch-x-ron', 'approved', '08'),
    version('three-li', 'ch-li-page', 'needs_review', '09'),
    version('three-blog', 'ch-blog', 'drafting', '10'),
  ] },
  { id: 'history', versions: [
    version('history-x', 'ch-x-ron', 'verified_published', '07'),
    version('history-li', 'ch-li-page', 'needs_review', '11'),
    version('history-blog', 'ch-blog', 'drafting', null),
  ] },
  { id: 'single', versions: [
    version('single-x', 'ch-x-ron', 'drafting', '12'),
    version('single-li', 'ch-li-page', 'drafting', '12'),
  ] },
  { id: 'partial', versions: [
    version('partial-x', 'ch-x-ron', 'verified_published', '08'),
    version('partial-li', 'ch-li-page', 'approved', '09'),
    version('partial-blog', 'ch-blog', 'drafting', '10'),
  ] },
];

async function run(browser, width, tone) {
  const d = await desk(browser, { width, tone, pieces });
  const { page, phone, calendar, press, dayCard, row } = d;
  const dialog = page.locator('dialog[data-calendar-sheet="delete-scope"]');
  const one = dialog.locator('[data-delete-scope="one"]');
  const all = dialog.locator('[data-delete-scope="all"]');
  // Every answer from the server draws the cards again, and takes an open menu with
  // them. A step is over when no call is open: the page draws in the same turn as it
  // takes the answer, so the count is only seen at 0 after that drawing.
  await page.evaluate(() => {
    const store = window.DeskV1Store;
    const api = store.api;
    window.__openCalls = 0;
    store.api = (...args) => {
      window.__openCalls += 1;
      return api(...args).finally(() => { window.__openCalls -= 1; });
    };
  });
  const settled = () => page.waitForFunction(() => window.__openCalls === 0);
  const del = async (card) => {
    await settled();
    await press(card.locator('[data-post-actions]'));
    await press(page.locator('.desk-v1-post-actions-menu [data-menu-delete-piece]'));
  };
  const states = (id) => d.piece(id).versions.map((v) => v.state);
  // Settled first: a change can be undone once the page has its answer.
  const undo = async () => {
    await settled();
    await press(page.locator('#desk-v1-undo'));
    await settled();
  };
  const trashes = () => d.writes.filter((w) => w.path.endsWith('/trash')).length;
  const gone = (card) => card.waitFor({ state: 'detached' });

  // The choice names what each option removes, and Cancel removes nothing.
  await del(dayCard('three', '09'));
  await dialog.waitFor();
  assert.match(await one.innerText(), /Only this one[\s\S]*Dec 9, 2026[\s\S]*Clayrune page/);
  const listed = await all.innerText();
  assert.match(listed, /All 3 entries of this post[\s\S]*Dec 8[\s\S]*@ron[\s\S]*Dec 9[\s\S]*Dec 10[\s\S]*blog/i);
  if (phone) {
    for (const button of [one, all, dialog.locator('[data-delete-cancel]')]) {
      const box = await button.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.height >= 44, JSON.stringify(box));
    }
  }
  if (tone === 'warm') await page.screenshot({ path: resolve(shots, `unit18-delete-choice-${width}.png`), animations: 'disabled' });
  await press(dialog.locator('[data-delete-cancel]'));
  await dialog.waitFor({ state: 'detached' });
  assert.equal(d.writes.length, 0);

  // Only this one.
  await del(dayCard('three', '09'));
  await press(one);
  await gone(dayCard('three', '09'));
  await d.until(() => row('three', 'three-li').state === 'archived', 'LinkedIn entry was not removed');
  assert.deepEqual(states('three'), ['approved', 'archived', 'drafting']);
  assert.deepEqual(row('three', 'three-x').approved, { by: 'you' });
  assert.equal(await dayCard('three', '08').count(), 1);
  assert.equal(await dayCard('three', '10').count(), 1);
  await undo();
  await dayCard('three', '09').waitFor();
  assert.deepEqual(states('three'), ['approved', 'needs_review', 'drafting']);

  // Deleting an approved entry and undoing does not bring the approval back.
  await del(dayCard('three', '08'));
  await press(one);
  await gone(dayCard('three', '08'));
  await d.until(() => row('three', 'three-x').state === 'archived', 'approved entry was not removed');
  await undo();
  await dayCard('three', '08').waitFor();
  await d.until(() => row('three', 'three-x').state === 'needs_review', 'approved entry did not return to review');
  assert.equal(row('three', 'three-x').approved, null);
  assert.equal(trashes(), 0);

  // All entries of a post nothing was sent from is the post's own Delete.
  await del(dayCard('three', '10'));
  await press(all);
  await gone(dayCard('three', '08'));
  await gone(dayCard('three', '10'));
  await d.until(() => !d.piece('three'), 'the post was not trashed');
  assert.equal(trashes(), 1);
  await undo();
  await dayCard('three', '08').waitFor();
  assert.equal(await dayCard('three', '09').count(), 1);
  assert.equal(await dayCard('three', '10').count(), 1);

  // A published entry cannot be deleted, and "all" leaves it.
  await del(dayCard('history', '07'));
  assert.equal(await one.isDisabled(), true);
  assert.match(await all.innerText(), /All 2 unsent entries[\s\S]*Dec 11[\s\S]*Unscheduled/);
  assert.match(await dialog.innerText(), /Published entries stay on the calendar/);
  await press(all);
  await gone(dayCard('history', '11'));
  await d.until(() => states('history').join() === 'verified_published,archived,archived', 'unsent entries were not removed');
  assert.equal(await dayCard('history', '07').count(), 1);
  assert.equal(trashes(), 1);
  await undo();
  await dayCard('history', '11').waitFor();
  await d.until(() => states('history').join() === 'verified_published,needs_review,drafting', 'unsent entries did not return');

  // A refused removal puts the others back, and the screen says what the server holds.
  d.refused.add('partial-blog');
  await del(dayCard('partial', '10'));
  await press(all);
  await d.until(() => d.writes.some((w) => w.path.endsWith('partial-li') && w.body.state === 'needs_review'), 'the removed entry was not put back');
  await dayCard('partial', '09').waitFor();
  const shown = () => page.evaluate(() => window.DeskV1Store.state().families.find((f) => f.id === 'partial')
    .versions.map((v) => [v.state, v.approved || null]));
  await d.until(async () => (await shown())[2][0] === 'drafting', 'the refused entry did not come back');
  assert.deepEqual(await shown(), [['verified_published', null], ['needs_review', null], ['drafting', null]]);

  // The Unscheduled card is its own entry.
  if (phone) await press(calendar.locator('[data-home-tray-sheet]'));
  await del(calendar.locator('[data-home-tray-post="history"]'));
  assert.match(await one.innerText(), /Unscheduled: .*blog/i);
  await press(dialog.locator('[data-delete-cancel]'));
  if (phone) await press(calendar.locator('[data-home-tray-close]'));

  // A To review card is one account.
  if (phone) await press(calendar.locator('[data-home-filter="review"]:visible'));
  else await press(calendar.locator('[data-home-filter="review"]'));
  await del(calendar.locator('[data-rq-card="history-li"]'));
  assert.match(await one.innerText(), /Dec 11, 2026[\s\S]*Clayrune page/);
  await press(dialog.locator('[data-delete-cancel]'));
  await press(calendar.locator('[data-home-filter="all"]:visible'));

  // One entry: no question about scope.
  await del(dayCard('single', '12'));
  const confirm = page.locator('.desk-v1-rules-confirm-overlay');
  await confirm.waitFor();
  assert.equal(await dialog.count(), 0);
  await press(confirm.getByRole('button', { name: 'Delete', exact: true }));
  await d.until(() => !d.piece('single'), 'the single post was not trashed');
  assert.deepEqual(d.errors, []);
  console.log(`PASS ${width} ${tone}: delete scope, only this one, all, published history, Undo, single entry`);
  await page.close();
}

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    for (const tone of ['warm', 'dark']) await run(browser, width, tone);
  }
} finally {
  await browser.close();
}
