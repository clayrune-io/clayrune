#!/usr/bin/env node
/**
 * One Desk agent that walks with the person (Ron 2026-12-08). The window is opened
 * once on the calendar and stays open while the person goes to a post, to its
 * storyboard and to a campaign, using the screens' own controls.
 *
 *   - the window and its thread are the same two DOM nodes on every screen;
 *   - what was said stays, in order; moving only adds a "Now on:" line;
 *   - a message sent from a screen carries that screen as its place;
 *   - nothing asks for an agent or a project again, and there is one agent field.
 *
 * RUN   cd tools/smoke && node desk-v1-agent-walk.mjs
 */
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { desk, root, version } from './_desk-calendar-harness.mjs';
import { agentFields } from './_desk-one-agent.mjs';

const shots = resolve(root, '_scratch/agent-walk');
mkdirSync(shots, { recursive: true });
const film = { id: 'asset-film', kind: 'video', title: 'The whole way', play: '/fixture.mp4' };
const pieces = [{ id: 'film', kind: 'video', assets: [film], versions: [
  version('film-x', 'ch-x-ron', 'needs_review', '08', 'Words for X'),
] }];

async function run(browser, width, tone) {
  const d = await desk(browser, { width, tone, pieces });
  const { page, phone, calendar, press, dayCard } = d;
  const posts = [];
  const thread = [];
  let n = 0;
  await page.route('**/api/desk/projects/*/chat**', async (route) => {
    const request = route.request();
    const agent = { ref: 'global:dave', name: 'Dave' };
    if (new URL(request.url()).pathname.endsWith('/read')) return route.fulfill({ json: { agent, thread } });
    const body = request.postDataJSON();
    posts.push(body);
    const turns = [
      { id: `tn-${++n}`, role: 'user', text: body.message, place: body.place },
      { id: `tn-${++n}`, role: 'agent', agent: 'Dave', text: `Heard: ${body.message}`, place: body.place },
    ];
    thread.push(...turns);
    return route.fulfill({ json: { agent, turns } });
  });

  const win = page.locator('.desk-v1-agent-window');
  const field = win.locator('[data-chat-input]');
  const history = win.locator('.desk-v1-agent-window-thread');
  const lines = () => history.locator(':scope > p').allInnerTexts();
  const lastPlace = () => history.locator('.desk-v1-agent-window-place').last().innerText();

  // With several projects the calendar is asked once whose conversation this is.
  await page.locator('[data-bar-project]').selectOption(d.workspace.campaigns[0].projectId);
  // The window is opened once, here, and never again.
  await press(page.locator('.desk-v1-agent-bar [data-bar-identity]'));
  await win.waitFor();
  await page.evaluate(() => {
    window.__walk = { win: document.querySelector('.desk-v1-agent-window'), thread: document.querySelector('.desk-v1-agent-window-thread') };
  });

  // On a phone the window is a sheet over the lower half and the calendar under it does
  // not scroll that far, so a person drags its top edge down once to see the page.
  if (phone) {
    // The sheet slides in; its edge is only where it will stay once that has finished.
    await win.evaluate((el) => Promise.all(el.getAnimations({ subtree: true }).map((a) => a.finished)));
    const grip = await win.locator('.mc-resize-n').boundingBox();
    const x = grip.x + grip.width / 2;
    const y = grip.y + grip.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x, y + 400, { steps: 8 });
    await page.mouse.up();
    await page.waitForFunction(() => document.querySelector('.desk-v1-agent-window-content').offsetHeight <= 130);
  }

  // Every step is a real press, so a control the window covers fails the walk.
  const reach = async (control) => {
    if (phone) await control.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await press(control);
  };
  let said = [];
  async function arrive(where, label) {
    await page.waitForFunction((text) => [...document.querySelectorAll('.desk-v1-agent-window-place')].at(-1)?.textContent === text,
      `Now on: ${label}`);
    assert.equal(await win.isVisible(), true, `${where}: the window is still open`);
    assert.equal(await page.evaluate(() => document.querySelector('.desk-v1-agent-window') === window.__walk.win
      && document.querySelector('.desk-v1-agent-window-thread') === window.__walk.thread
      && document.querySelectorAll('.desk-v1-agent-window').length === 1), true, `${where}: the same window and thread`);
    assert.equal(await agentFields(page), 1, `${where}: one agent field`);
    assert.equal(await page.getByRole('listbox').count(), 0, `${where}: nothing asks which agent or project`);
    const now = await lines();
    // Everything said before is still there, in order. Only the closing line moves.
    const kept = said.at(-1)?.startsWith('Now on:') ? said.slice(0, -1) : said;
    assert.deepEqual(now.slice(0, kept.length), kept, `${where}: the thread was kept`);
    said = now;
  }

  async function say(where, message, label) {
    await field.fill(message);
    await field.press('Enter');
    await history.getByText(`Heard: ${message}`, { exact: false }).waitFor();
    assert.equal(await lastPlace(), `Now on: ${label}`, `${where}: the line over the message`);
    said = await lines();
    await page.screenshot({ path: resolve(shots, `${where}-${width}-${tone}.png`), animations: 'disabled' });
    return posts.at(-1).place;
  }

  // Nothing has been said yet: each screen still names itself.
  const goBack = () => press(page.locator('.desk-v1-back:visible, [data-modal-id="__desk"] .modal-back:visible').first());
  const openCampaign = async () => {
    const control = calendar.locator('[data-home-open-campaign="camp-1"]');
    if (phone && !await control.isVisible()) await reach(calendar.locator('[data-home-filters]'));
    await reach(control);
    await page.locator('[data-campaign-drawer]').waitFor();
    return page.locator('[data-campaign-name]').innerText();
  };
  await arrive('calendar, nothing said', 'Desk');
  await reach(dayCard('film', '08').locator('[data-chip-version]'));
  await page.locator('[data-composer]').waitFor();
  await arrive('post, nothing said', 'Post composer · film');
  await reach(page.locator('[data-composer-storyboard]'));
  await page.locator('[data-video-editor-body] [data-storyboard]').waitFor();
  await arrive('storyboard, nothing said', 'Storyboard · film');
  await goBack();
  await page.locator('[data-composer]').waitFor();
  await reach(page.locator('[data-composer-close]'));
  await calendar.waitFor();
  await arrive('campaign, nothing said', `Campaign · ${await openCampaign()}`);
  await reach(page.locator('[data-campaign-close]'));
  await calendar.waitFor();

  await arrive('calendar', 'Desk');
  let place= await say('calendar', 'what is next week?', 'Desk');
  assert.deepEqual(place, { surface: 'home', campaign_id: null, piece_id: null });

  await reach(dayCard('film', '08').locator('[data-chip-version]'));
  await page.locator('[data-composer]').waitFor();
  await arrive('post', 'Post composer · film');
  place = await say('post', 'is this post ready?', 'Post composer · film');
  assert.deepEqual([place.surface, place.campaign_id, place.piece_id], ['composer', 'camp-1', 'film']);

  await reach(page.locator('[data-composer-storyboard]'));
  await page.locator('[data-video-editor-body] [data-storyboard]').waitFor();
  await page.waitForSelector('[data-sb-story]:not([disabled])');
  await arrive('storyboard', 'Storyboard · film');
  place = await say('storyboard', 'how should it open?', 'Storyboard · film');
  assert.deepEqual([place.surface, place.piece_id, place.board], ['storyboard', 'film', { kind: 'piece', id: 'film' }]);
  assert.ok(posts.at(-1).context, 'the storyboard sends what it shows');

  await goBack();
  await page.locator('[data-composer]').waitFor();
  await arrive('back on the post', 'Post composer · film');
  await reach(page.locator('[data-composer-close]'));
  await calendar.waitFor();
  await arrive('back on the calendar', 'Desk');

  const title = await openCampaign();
  await arrive('campaign', `Campaign · ${title}`);
  place = await say('campaign', 'how is it going?', `Campaign · ${title}`);
  assert.deepEqual([place.surface, place.campaign_id, place.piece_id], ['campaign', 'camp-1', null]);

  assert.equal(posts.length, 4);
  assert.deepEqual((await lines()).filter((line) => line.startsWith('Now on:')),
    ['Now on: Desk', 'Now on: Post composer · film', 'Now on: Storyboard · film', `Now on: Campaign · ${title}`]);
  assert.deepEqual(d.errors, []);
  console.log(`PASS ${width} ${tone}: one window and one thread from the calendar to a post, its storyboard and a campaign`);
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
