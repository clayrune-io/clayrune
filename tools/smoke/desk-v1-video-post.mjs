#!/usr/bin/env node
// A video post opened from the calendar lands in the composer: its text per
// account, its film to watch, the storyboard one click away and Back from it.
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { desk, root, version } from './_desk-calendar-harness.mjs';

const shots = resolve(root, '_scratch');
mkdirSync(shots, { recursive: true });
const film = { id: 'asset-film', kind: 'video', title: 'The whole way', play: '/fixture.mp4' };
const pieces = [
  { id: 'film', kind: 'video', assets: [film], versions: [
    version('film-x', 'ch-x-ron', 'needs_review', '08', 'Words for X'),
    version('film-li', 'ch-li-page', 'approved', '08', 'Words for LinkedIn'),
    version('film-blog', 'ch-blog', 'drafting', '10', ''),
  ] },
  { id: 'loose', kind: 'video', versions: [version('loose-blog', 'ch-blog', 'drafting', null, '')] },
  { id: 'sent', kind: 'video', assets: [film], versions: [
    version('sent-x', 'ch-x-ron', 'verified_published', '07', 'Already out'),
    version('sent-blog', 'ch-blog', 'drafting', '09', 'Still to come'),
  ] },
];

async function run(browser, width, tone) {
  const d = await desk(browser, { width, tone, pieces });
  const { page, phone, calendar, press, dayCard } = d;
  const composer = page.locator('[data-composer]');
  const text = composer.locator('[data-composer-text]');
  const account = (id) => composer.locator(`[data-composer-text-account="${id}"]`);
  const pressed = async (id) => assert.equal(await account(id).getAttribute('aria-pressed'), 'true', `${id} is on screen`);
  const open = async (id, day) => {
    if (phone) await dayCard(id, day).scrollIntoViewIfNeeded();
    await press(dayCard(id, day).locator('[data-chip-version]'));
    await composer.waitFor();
  };
  const close = async () => {
    await press(page.locator('[data-composer-close]'));
    await calendar.waitFor();
  };

  // A card that says text is missing leads to that field in one click.
  assert.match(await dayCard('film', '10').innerText(), /text/i);
  await open('film', '10');
  await pressed('ch-blog');
  assert.equal(await text.inputValue(), '');
  assert.equal(await text.evaluate((el) => el === document.activeElement), true, 'the empty field has focus');
  assert.match(await account('ch-blog').innerText(), /no text/);

  // The film is shown, and nothing here changes it.
  const section = composer.locator('[data-composer-media-section]');
  assert.equal(await section.locator('[data-composer-storyboard]').count(), 1);
  assert.equal(await section.locator('[data-asset-id="asset-film"]').count(), 1);
  for (const control of ['[data-composer-add-media]', '[data-pmed-remove]', '[data-render-kind]']) {
    assert.equal(await composer.locator(control).count(), 0, control);
  }
  assert.equal(await composer.locator('[data-composer-reuse]').isVisible(), false);

  await text.fill('Words for the blog');
  await press(composer.locator('[data-composer-save]'));
  await d.until(() => d.row('film', 'film-blog').body === 'Words for the blog', 'the blog version did not get its text');
  assert.equal(d.piece('film').body, '', 'shared text untouched');
  assert.equal(d.row('film', 'film-x').body, 'Words for X');
  assert.equal(d.row('film', 'film-li').state, 'approved', 'the other approval is kept');

  await press(account('ch-x-ron'));
  assert.equal(await text.inputValue(), 'Words for X');
  await press(account('ch-li-page'));
  assert.equal(await text.inputValue(), 'Words for LinkedIn');
  assert.equal(await composer.locator('[data-composer-text-approved]').isVisible(), true);

  // Storyboard and back: the composer again, on the same account.
  await press(composer.locator('[data-composer-storyboard]'));
  await page.locator('[data-video-editor-body] [data-storyboard]').waitFor();
  await press(page.locator('.desk-v1-back:visible, [data-modal-id="__desk"] .modal-back:visible').first());
  await composer.waitFor();
  await pressed('ch-li-page');
  assert.equal(await text.inputValue(), 'Words for LinkedIn');

  if (tone === 'warm') {
    await press(account('ch-blog'));
    await page.screenshot({ path: resolve(shots, `unit18-composer-video-${width}.png`), animations: 'disabled' });
    await section.scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(shots, `unit18-composer-film-${width}.png`), animations: 'disabled' });
    await press(account('ch-li-page'));
  }

  // Changing approved text sends only that account back to review.
  await text.fill('New words for LinkedIn');
  await press(composer.locator('[data-composer-save]'));
  await d.until(() => d.row('film', 'film-li').body === 'New words for LinkedIn', 'LinkedIn text did not save');
  assert.equal(d.row('film', 'film-li').state, 'needs_review');
  assert.equal(d.row('film', 'film-x').body, 'Words for X');
  await close();

  // With nothing missing, the card opens on the account it is about.
  const named = await dayCard('film', '08').locator('[data-chip-version]').getAttribute('data-chip-version');
  await open('film', '08');
  await pressed(d.row('film', named).channelId);
  await close();

  // A sent account is read only; the others are not.
  await open('sent', '09');
  await pressed('ch-blog');
  assert.equal(await text.evaluate((el) => el.readOnly), false);
  await press(account('ch-x-ron'));
  assert.equal(await text.evaluate((el) => el.readOnly), true);
  assert.equal(await composer.locator('[data-composer-text-lock]').isVisible(), true);
  await close();

  // Unscheduled opens the same screen.
  if (phone) await press(calendar.locator('[data-home-tray-sheet]'));
  await press(calendar.locator('[data-home-tray-edit="loose"]'));
  await composer.waitFor();
  await pressed('ch-blog');
  assert.equal(await text.inputValue(), '');
  assert.deepEqual(d.errors, []);
  console.log(`PASS ${width} ${tone}: video post composer, per-account text, film read only, storyboard and Back`);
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
