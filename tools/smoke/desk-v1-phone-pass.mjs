#!/usr/bin/env node
// Unit 15C: the Desk on a phone (390 x 844, phone user agent, touch).
//
// Every route, sheet, menu, window and drawer is opened and measured: nothing
// past the screen edge, nothing covered, no sideways scroll. The ones that stack
// on the Desk page are then put away with the phone's Back, which must put away
// exactly that one thing and leave the Desk open.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { server, NOW, PASS } from './_desk-autopilot-fake.mjs';
import { boot as bootDemo, WIN } from './_desk-one-agent.mjs';
import { audit, deskState, PHONE_UA } from './_desk-phone-audit.mjs';

const browser = await chromium.launch();
const failures = [];
const ran = [];

async function bootCalendar({ theme = 'warm', mutate } = {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, userAgent: PHONE_UA, isMobile: true, hasTouch: true, timezoneId: 'America/Los_Angeles' });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.setFixedTime(new Date(NOW));
  await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
  const srv = server(mutate);
  await page.route('**/*', (route) => srv.handle(route).catch(() => {}));
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.openMobileDrawer());
  await page.locator('.mobile-drawer-item[data-nav="social"]').tap();
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.locator('.mobile-drawer.open').waitFor({ state: 'detached' });
  await page.waitForTimeout(500);
  return { context, page, errors, srv };
}

async function bootDemoPhone() {
  const phone = { newContext: (options) => browser.newContext({ ...options, userAgent: PHONE_UA, timezoneId: 'America/Los_Angeles' }) };
  const b = await bootDemo(phone, { viewport: { width: 390, height: 844 } });
  await b.page.waitForTimeout(600);
  return { context: b.context, page: b.page, errors: b.srv.errors, srv: b.srv };
}

// `name` is what the table in the report says; `open` puts the thing on screen.
// `back: 'layer'` also presses Back once and expects the Desk still open with
// that thing gone; `back: 'page'` expects the Desk to step one page.
async function walk(name, boot, open, { back = 'layer', gone, keyboard = false } = {}) {
  if (process.env.ONLY && !new RegExp(process.env.ONLY, 'i').test(name)) return;
  let t;
  try {
    t = await boot();
    const { page } = t;
    await open(t);
    await page.waitForTimeout(350);
    const found = await audit(page);
    assert.deepEqual(found.problems, [], `${name}: ${found.audited}\n  ${found.problems.join('\n  ')}`);
    if (keyboard) {
      // The keyboard takes about 40% of the screen: the same thing again in 500 px, with a field focused.
      await page.setViewportSize({ width: 390, height: 500 });
      await page.waitForTimeout(400);
      const field = page.locator('.desk-v1-agent-window textarea:visible, dialog[open] input:visible, dialog[open] textarea:visible, [data-cal-detail] input:visible, #desk-v1-body textarea:visible, #desk-v1-body input[type=text]:visible').first();
      if (await field.count()) await field.focus();
      await page.waitForTimeout(300);
      const typing = await audit(page);
      assert.deepEqual(typing.problems, [], `${name} with the keyboard up: ${typing.audited}\n  ${typing.problems.join('\n  ')}`);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(300);
    }
    if (back) {
      const before = await deskState(page);
      await page.evaluate(() => history.back());
      await page.waitForTimeout(500);
      const after = await deskState(page);
      assert.ok(after.open, `${name}: Back closed the whole Desk`);
      if (back === 'layer') {
        assert.equal(after.depth, before.depth, `${name}: Back also stepped a Desk page (${before.depth} to ${after.depth})`);
        if (gone) assert.equal(await page.locator(gone).count(), 0, `${name}: Back left ${gone} on screen`);
        else assert.ok(after.layers + after.windows < before.layers + before.windows, `${name}: Back put nothing away`);
      } else assert.ok(after.depth < before.depth, `${name}: Back did not step a page (${before.depth} to ${after.depth})`);
    }
    assert.deepEqual(t.errors, [], `${name}: page errors`);
    ran.push(name);
    console.log(`PASS ${name}`);
  } catch (error) {
    failures.push(name);
    console.log(`FAIL ${error.message.split('\n').slice(0, 6).join('\n')}`);
  } finally { await t?.context.close(); }
}

const tap = async (page, selector, n = 0) => { await page.locator(selector).nth(n).tap(); await page.waitForTimeout(400); };
const nav = (page, route, params) => page.evaluate(([r, p]) => window.deskV1Nav(r, p || {}), [route, params]);
const cal = (name, open, options) => walk(name, bootCalendar, open, options);
const demo = (name, open, options) => walk(name, bootDemoPhone, open, options);
const family = (page, id) => page.evaluate((fid) => {
  const s = window.DeskV1Store.state();
  const f = s.families?.find((x) => x.id === fid) || s.pieces?.find((x) => x.id === fid);
  return f ? { campaignId: f.campaignId, projectId: f.projectId, familyId: f.id, versionId: f.versions?.[0]?.id } : null;
}, id);

// ── The calendar and what hangs off it ──
await cal('calendar week', async () => {}, { back: null });
await cal('calendar month', async ({ page }) => tap(page, '[data-home-view="month"], button:has-text("Month")'), { back: null });
await cal('calendar list', async ({ page }) => tap(page, '[data-home-view="list"], button:has-text("List")'), { back: null });
await cal('filters', async ({ page }) => tap(page, '[data-home-filters]'), { back: null });
await cal('To review', async ({ page }) => tap(page, '[data-home-filter="review"]'), { back: null });
await cal('Approve all', async ({ page }) => { await tap(page, '[data-home-filter="review"]'); await tap(page, '[data-rq-all]'); });
await cal('Time passed', async ({ page }) => tap(page, '[data-home-filter="passed"]'), { back: null });
await cal('post More menu', async ({ page }) => tap(page, '[data-post-actions]'), { gone: '.desk-v1-post-actions-menu' });
await cal('Date and time', async ({ page }) => {
  await tap(page, '[data-post-actions]');
  await page.locator('.desk-v1-post-actions-menu button:has-text("Date and time")').tap();
}, { gone: '[data-cal-detail]', keyboard: true });
await cal('post info', async ({ page }) => tap(page, '[data-cal-info]'), { gone: '[data-cal-preview]' });
await cal('Unscheduled sheet', async ({ page }) => tap(page, '[data-home-tray-sheet]'), { gone: '.dc-tray[data-sheet]' });
await cal('New post sheet', async ({ page }) => tap(page, '.dc-new-post'), { gone: 'dialog.dc-calendar-sheet[open]', keyboard: true });
await cal('Add to this day', async ({ page }) => tap(page, '[data-home-new-post]:not(.dc-new-post):visible'), { gone: 'dialog.dc-calendar-sheet[open]', keyboard: true });
await cal('Hold a time', async ({ page }) => { await tap(page, '[data-home-new-post]:not(.dc-new-post):visible'); await tap(page, '[data-hold-time]'); }, { keyboard: true });
await cal('New campaign sheet', async ({ page }) => { await tap(page, '[data-home-filters]'); await tap(page, '[data-home-new-campaign]'); }, { gone: '[data-campaign-sheet]', keyboard: true });
await cal('Ask for suggestions', async ({ page }) => { await tap(page, '[data-home-filters]'); await tap(page, '[data-home-ask-suggestions]'); }, { gone: 'dialog.dc-calendar-sheet[open]', keyboard: true });

await cal('Archived', async ({ page }) => { await tap(page, '[data-home-filters]'); await tap(page, '[data-home-filter="archived"]'); }, { back: null });
const draft = { campaignId: 'camp-1', projectId: 'clayrune', familyId: 'draft', versionId: 'draft-v' };
await cal('Composer on a live Desk', async ({ page }) => nav(page, 'composer', draft), { back: 'page', keyboard: true });
await cal('Add media picker', async ({ page }) => { await nav(page, 'composer', draft); await page.waitForTimeout(500); await tap(page, '[data-composer-add-media]'); }, { gone: 'dialog[data-composer-media-picker][open]' });

// ── The campaign drawer's Autopilot block ──
const autopilot = ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'launch' });
const budget = (ws) => { ws.campaigns[0].how.budget = { source: 'own', amount: 5 }; };
const blockOf = (page) => page.locator('[data-campaign-editor="launch"] [data-ap]');
await walk('Autopilot off', () => bootCalendar({ mutate: budget }), async (t) => { await autopilot(t); await blockOf(t.page).waitFor(); }, { back: 'page' });
await walk('Autopilot preview', () => bootCalendar({ mutate: budget }), async (t) => {
  await autopilot(t); await blockOf(t.page).waitFor();
  await blockOf(t.page).locator('[data-ap-preview]').tap(); await blockOf(t.page).locator('[data-ap-goes]').waitFor();
}, { back: 'page' });
await walk('Autopilot confirm sheet', () => bootCalendar({ mutate: budget }), async (t) => {
  await autopilot(t); await blockOf(t.page).waitFor();
  await blockOf(t.page).locator('[data-ap-preview]').tap(); await blockOf(t.page).locator('[data-ap-goes]').waitFor();
  await blockOf(t.page).locator('[data-ap-activate]').tap(); await t.page.locator('.desk-v1-rules-confirm-overlay').waitFor();
}, { gone: '.desk-v1-rules-confirm-overlay' });
await walk('Autopilot passcode prompt', () => bootCalendar({ mutate: budget }), async (t) => {
  await autopilot(t); await blockOf(t.page).waitFor();
  await blockOf(t.page).locator('[data-ap-preview]').tap(); await blockOf(t.page).locator('[data-ap-goes]').waitFor();
  await blockOf(t.page).locator('[data-ap-activate]').tap(); await t.page.locator('.desk-v1-rules-confirm-overlay').waitFor();
  await t.page.locator('.desk-v1-rules-confirm-overlay [data-confirm-accept]').tap();
  await t.page.locator('[id^="hp-passcode-"]').waitFor();
}, { gone: '[id^="hp-passcode-"]' });
await walk('Autopilot on', () => bootCalendar({ mutate: budget }), async (t) => {
  const { page } = t;
  await autopilot(t); await blockOf(page).waitFor();
  await blockOf(page).locator('[data-ap-preview]').tap(); await blockOf(page).locator('[data-ap-goes]').waitFor();
  await blockOf(page).locator('[data-ap-activate]').tap(); await page.locator('.desk-v1-rules-confirm-overlay').waitFor();
  await page.locator('.desk-v1-rules-confirm-overlay [data-confirm-accept]').tap();
  const field = page.locator('[id^="hp-passcode-"]');
  await field.waitFor(); await field.fill(PASS); await field.press('Enter');
  await blockOf(page).locator('[data-ap-state="on"]').waitFor();
}, { back: 'page' });

// ── The rest of the Desk, on the demo workspace ──
await demo('Desk home with the agent bar', async () => {}, { back: null });
await demo('Campaigns', async ({ page }) => nav(page, 'campaigns'), { back: 'page' });
await demo('Campaign What', async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'what' }), { back: 'page' });
await demo('Campaign Library', async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'library' }), { back: 'page' });
await demo('Campaign How', async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'how' }), { back: 'page' });
await demo('Campaign Goal', async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'goal' }), { back: 'page' });
await demo('Campaign Results', async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel: 'results' }), { back: 'page' });
await demo('Composer', async ({ page }) => nav(page, 'composer', await family(page, 'fam-30-testers')), { back: 'page' });
await demo('Post piece', async ({ page }) => nav(page, 'piece', await family(page, 'fam-30-testers')), { back: 'page' });
await demo('Storyboard', async ({ page }) => nav(page, 'storyboard', await family(page, 'fam-install-video')), { back: 'page' });
await demo('Story Expand', async ({ page }) => { await nav(page, 'storyboard', await family(page, 'fam-install-video')); await page.waitForTimeout(500); await tap(page, '[data-story-expand]'); }, { gone: 'dialog[data-story-dialog][open]' });
await demo('Library picker', async ({ page }) => { await nav(page, 'storyboard', await family(page, 'fam-install-video')); await page.waitForTimeout(500); await tap(page, '[data-timeline-material]'); }, { gone: '[data-lp]' });
await demo('Article', async ({ page }) => nav(page, 'piece', await family(page, 'fam-restore-points')), { back: 'page' });
await demo('Video', async ({ page }) => nav(page, 'video', await family(page, 'fam-install-video')), { back: 'page' });
await demo('Review', async ({ page }) => nav(page, 'review', await family(page, 'fam-30-testers')), { back: 'page' });
await demo('Connections', async ({ page }) => nav(page, 'connections'), { back: 'page' });
await demo('Connection tile', async ({ page }) => { await nav(page, 'connections'); await page.waitForTimeout(400); await tap(page, '[data-conn-tile]'); }, { back: 'page' });
await demo('Remove a connection', async ({ page }) => { await nav(page, 'connections'); await page.waitForTimeout(400); await tap(page, '[data-conn-tile]'); await tap(page, '[data-connection-remove]'); });
await demo('Engagement', async ({ page }) => nav(page, 'engagement'), { back: 'page' });
await demo('Studio', async ({ page }) => nav(page, 'studio'), { back: 'page' });
await demo('Studio new video', async ({ page }) => nav(page, 'studio-create', { kind: 'video' }), { back: 'page' });
await demo('Studio new article', async ({ page }) => nav(page, 'studio-create', { kind: 'article' }), { back: 'page' });
await demo('Project', async ({ page }) => nav(page, 'project', { projectId: 'clayrune' }), { back: 'page' });
for (const panel of ['limits', 'log', 'conversations']) await demo(`Campaign ${panel}`, async ({ page }) => nav(page, 'campaign', { campaignId: 'camp-1', panel }), { back: 'page' });
await demo('Intake', async ({ page }) => nav(page, 'intake', { kind: 'video', day: null, campaignId: 'camp-1', projectId: 'clayrune' }), { back: 'page' });
const pickAgent = async (page) => { await page.locator('.desk-v1-agent-bar [data-bar-project]').selectOption('clayrune'); await page.waitForTimeout(500); };
await demo('Agent chat window', async ({ page }) => { await pickAgent(page); await tap(page, '.desk-v1-agent-bar [data-bar-identity]'); }, { gone: WIN, keyboard: true });

await browser.close();
console.log(`${ran.length} walked, ${failures.length} failed`);
process.exit(failures.length ? 1 : 0);
