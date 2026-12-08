#!/usr/bin/env node
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const dated = '2026-12-08T10:00:00-08:00';
const once = '2026-12-06T10:00:00-08:00';
const version = (id, publishAt, state = 'drafting', channelId = 'ch-x-ron') => ({
  id, channelId, publishAt, state, revision: 0, body: 'Draft copy',
});

async function run(browser, width, tone) {
  const phone = width === 390;
  const page = await browser.newPage({ viewport: { width, height: phone ? 844 : 900 }, hasTouch: phone, isMobile: phone });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
  await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), tone);
  const workspace = workspaceFromFixtures();
  for (const project of workspace.projects) project.presence = { ...project.presence, desk_agent: 'global:dave' };
  const camp = workspace.campaigns.find((campaign) => campaign.id === 'camp-1');
  const other = { ...structuredClone(camp), id: 'camp-backup', plan: { ...camp.plan, title: 'Studio notes' } };
  workspace.campaigns = [camp, other];
  const piece = (id, title, versions, extra = {}) => ({
    id, title, versions, campaignId: camp.id, projectId: camp.projectId, kind: 'post', assets: [], ...extra,
  });
  workspace.pieces = [
    piece('week', 'A week on the Floor', [version('week-x', dated), version('week-blog', null, 'drafting', 'ch-blog')]),
    piece('week-skip', 'Move to next week', [version('week-skip-x', dated)]),
    piece('week-delete', 'A spare draft', [version('week-delete-x', dated)]),
    piece('tray', 'Notes from the workshop', [version('tray-x', null)]),
    piece('tray-skip', 'An early idea', [version('tray-skip-x', null)]),
    piece('tray-delete', 'Discarded notes', [version('tray-delete-x', null)]),
    piece('solo', 'One-off announcement', [version('solo-x', dated)], { campaignId: null }),
    piece('video', 'Workshop video', [version('video-x', dated), version('video-blog', null, 'drafting', 'ch-blog')], { kind: 'video' }),
    piece('review', 'Review this article', [version('review-x', dated, 'needs_review')], { kind: 'article' }),
    piece('passed', 'Missed artwork', [version('passed-x', once)], { kind: 'image' }),
  ];
  const writes = [];
  const archivedVersions = new Map();
  await page.route('**/*', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body) => route.fulfill({ json: body });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
    if (path === '/api/projects') return json(workspace.projects.map((project) => ({ ...project, status: 'active', activity_log: [], backlog: [] })));
    if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/desk/workspace') return json(workspace);
    if (path.startsWith('/api/desk/projects/') && path.endsWith('/chat')) return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
    if (path.endsWith('/storyboard')) return json({ rev: 0, scenes: [], pending_edits: [] });
    const match = path.match(/^\/api\/desk\/pieces\/([^/]+)\/(duplicate|archive|unarchive|trash|versions\/([^/]+))$/);
    if (match && req.method() !== 'GET') {
      const [, id, action, versionId] = match;
      const source = workspace.pieces.find((item) => item.id === id);
      assert.ok(source, id);
      const body = req.postDataJSON();
      writes.push({ id, action, method: req.method(), body });
      if (action === 'duplicate') {
        const destination = Object.hasOwn(body, 'campaign_id') ? body.campaign_id : source.campaignId;
        const copy = piece(body.id, source.title + ' (copy)', [], { campaignId: destination });
        workspace.pieces.push(copy);
        return json(copy);
      }
      if (action === 'archive') {
        archivedVersions.set(id, source.versions.map((entry) => ({ ...entry })));
        source.archivedAt = dated;
        source.versions.forEach((entry) => { entry.state = 'archived'; });
      } else if (action === 'unarchive') {
        source.archivedAt = null;
        if (archivedVersions.has(id)) source.versions = archivedVersions.get(id);
        else source.versions.forEach((entry) => { entry.state = 'needs_review'; entry.publishAt = null; });
      } else if (action === 'trash') {
        workspace.pieces.splice(workspace.pieces.indexOf(source), 1);
        return json({ token: id });
      } else {
        source.versions.find((entry) => entry.id === versionId).state = body.state;
      }
      return json(source);
    }
    if (path === '/assets/claydo-idle.webp') {
      return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/claydo-idle.webp')) });
    }
    if (path === '/api/avatars/guard') {
      return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/avatars/guard.webp')) });
    }
    if (path.startsWith('/api/desk/')) return json({ thread: [], library: [] });
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  const calendar = page.locator('.desk-v1-calendar-home');
  await calendar.waitFor();
  if (!phone) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
  const datedCard = (id) => calendar.locator(`[data-home-post="${id}"]`);
  const trayCard = (id) => calendar.locator(`[data-home-tray-post="${id}"]`);
  const archiveCard = (id) => calendar.locator(`[data-home-archived-post="${id}"]`);
  const activate = (control) => phone ? control.tap() : control.click();
  const filter = (key) => activate(calendar.locator(`[data-home-filter="${key}"]:visible`));
  const back = () => page.locator('[data-composer-close]:visible, .desk-v1-back:visible').first().click();
  const tray = async (open) => {
    if (phone) await activate(calendar.locator(open ? '[data-home-tray-sheet]' : '[data-home-tray-close]'));
  };
  async function menu(card, action, keyboard = false) {
    const trigger = card.locator('[data-post-actions]');
    await trigger.waitFor({ timeout: 1800 });
    if (phone) {
      const bounds = await trigger.boundingBox();
      assert.ok(bounds.width >= 44 && bounds.height >= 44, JSON.stringify(bounds));
    }
    if (keyboard) {
      await trigger.focus();
      await trigger.press('Enter');
    } else await activate(trigger);
    const popup = page.locator('.desk-v1-post-actions-menu');
    await popup.waitFor();
    if (keyboard) {
      await page.keyboard.press('ArrowDown');
      assert.equal(await page.locator(':focus').getAttribute('data-menu-dup-campaign'), '');
      await page.keyboard.press('Escape');
      assert.equal(await trigger.evaluate((button) => button === document.activeElement), true);
      await activate(trigger);
    }
    const button = popup.locator(`[data-menu-${action}]`);
    if (phone) assert.ok((await button.boundingBox()).height >= 44);
    await activate(button);
  }
  async function deletePost(card, id) {
    await menu(card, 'delete-piece');
    const dialog = page.getByRole('dialog', { name: /^Delete/ });
    await dialog.waitFor();
    assert.equal(await page.locator(':focus').getAttribute('data-confirm-decline'), '');
    assert.ok(!writes.some((write) => write.id === id && write.action === 'trash'));
    await activate(dialog.getByRole('button', { name: 'Cancel' }));
    assert.ok(await card.isVisible());
    await menu(card, 'delete-piece');
    await activate(dialog.getByRole('button', { name: 'Delete', exact: true }));
    await card.waitFor({ state: 'detached' });
    await page.waitForFunction(() => document.body.innerText.includes('Deleted'));
    assert.ok(writes.some((write) => write.id === id && write.action === 'trash' && write.method === 'POST'));
  }

  const week = datedCard('week');
  await menu(week, 'dup', !phone);
  await page.locator('[data-composer]').waitFor();
  assert.equal(writes.at(-1).id, 'week');
  assert.equal(writes.at(-1).action, 'duplicate');
  assert.equal(writes.at(-1).method, 'POST');
  assert.equal(writes.at(-1).body.campaign_id, camp.id);
  await back();
  for (const layout of ['month', 'list']) {
    await activate(calendar.locator(`[data-home-view="${layout}"]`));
    if (phone && layout === 'month') await activate(calendar.locator('[data-home-day-pick="2026-12-08"]'));
    await week.locator('[data-post-actions]').waitFor();
  }
  await activate(calendar.locator('[data-home-view="week"]'));
  await menu(datedCard('solo'), 'dup-campaign');
  const picker = page.getByRole('menu', { name: 'Duplicate to campaign' });
  assert.equal(await picker.getByRole('menuitem').count(), 3);
  await activate(picker.getByRole('menuitem', { name: 'No campaign', exact: true }));
  await page.locator('[data-composer]').waitFor();
  assert.equal(writes.at(-1).body.campaign_id, null);
  await back();
  if (tone === 'warm') {
    await activate(week.locator('[data-post-actions]'));
    await page.locator('.desk-v1-post-actions-menu').waitFor();
    if (!process.env.DESK_POST_ACTIONS_NO_SCREENSHOTS) {
      await page.screenshot({ path: resolve(root, 'docs/desk_v1/screens', `calendar-post-actions-${width}.png`), animations: 'disabled' });
    }
    await page.keyboard.press('Escape');
  }
  await menu(week, 'archive');
  await week.waitFor({ state: 'detached' });
  await menu(datedCard('week-skip'), 'skip');
  await datedCard('week-skip').waitFor({ state: 'detached' });
  await deletePost(datedCard('week-delete'), 'week-delete');
  if (phone) await activate(calendar.locator('[data-home-filters]'));
  await filter('archived');
  await archiveCard('week').waitFor();
  await archiveCard('week-skip').waitFor();
  await activate(calendar.locator('[data-home-campaign="camp-1"]'));
  await archiveCard('week').waitFor({ state: 'detached' });
  await activate(calendar.locator('[data-home-campaign="camp-1"]'));
  await menu(archiveCard('week'), 'archive');
  await archiveCard('week').waitFor({ state: 'detached' });
  await menu(archiveCard('week-skip'), 'archive');
  await archiveCard('week-skip').waitFor({ state: 'detached' });
  assert.equal(writes.filter((write) => write.action === 'unarchive').length, 2);
  if (phone) await activate(calendar.locator('[data-home-filters]'));
  for (const [filterKey, id] of [['review', 'review'], ['passed', 'passed']]) {
    await filter(filterKey);
    const card = datedCard(id);
    await card.locator('[data-post-actions]').waitFor();
    // A To review card opens its post from its text; a Time passed chip is the calendar chip.
    await activate(card.locator(filterKey === 'review' ? '[data-home-open-piece]' : '[data-chip-version]'));
    await page.locator('.desk-v1-piece').waitFor();
    await back();
  }
  await filter('all');
  await tray(true);
  assert.match(await trayCard('week').innerText(), /Undated accounts:.*Blog/i);
  await menu(trayCard('tray'), 'dup');
  await page.locator('[data-composer]').waitFor();
  await back();
  await menu(trayCard('tray'), 'archive');
  await trayCard('tray').waitFor({ state: 'detached' });
  await menu(trayCard('tray-skip'), 'skip');
  await trayCard('tray-skip').waitFor({ state: 'detached' });
  await deletePost(trayCard('tray-delete'), 'tray-delete');
  // A video post is a post: its text and time are in the composer (unit 18).
  await activate(trayCard('video').locator('[data-home-tray-edit]'));
  await page.locator('[data-composer] [data-composer-storyboard]').waitFor();
  await back();
  await tray(false);
  if (phone) await activate(calendar.locator('[data-home-filters]'));
  await filter('archived');
  await deletePost(archiveCard('tray'), 'tray');
  if (phone) await activate(calendar.locator('[data-home-filters]'));
  await filter('all');
  await activate(datedCard('video').locator('[data-chip-version]'));
  await page.locator('[data-composer] [data-composer-storyboard]').waitFor();
  assert.deepEqual(errors, []);
  console.log(`PASS ${width} ${tone}: Week, Month, List, review, passed, Unscheduled, Archive/Skip/Restore, Delete/Cancel, campaignless copy and piece editors`);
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
