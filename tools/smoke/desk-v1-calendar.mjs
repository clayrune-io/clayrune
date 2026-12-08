#!/usr/bin/env node
// Demo Calendar Home layouts and campaign reservation rules. Mocked live
// persistence and version writes remain covered by desk-v1-live-calendar.mjs.
import { openHoldTime } from './_desk-campaign-actions.mjs';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const ASSETS_DIR = resolve(REPO_ROOT, 'assets');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';

const MIME = { '.webp': 'image/webp', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml' };

const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));
// See desk-v1-review.mjs for why: the Claydo FAB (app chrome) requests
// /assets/claydo-*.webp; without this every screenshot near it shows a
// broken-image glyph instead of the real mascot icon.
for (const f of readdirSync(ASSETS_DIR)) {
  const ext = f.slice(f.lastIndexOf('.'));
  if (MIME[ext]) STATIC[`/assets/${f}`] = [MIME[ext], readFileSync(resolve(ASSETS_DIR, f))];
}

const SMOKE_TZ = 'America/Los_Angeles';
const SMOKE_NOW = new Date('2026-09-30T12:00:00-07:00');
const PID = 'smoke_deskv1calendar';
const PROJECTS = [{
  id: PID, name: 'Desk v1 calendar smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-09-09T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3,
  distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
  distiller_max_explorations_per_session: 3, distiller_min_turns: 5,
  distiller_skip_errors: true, roster: [],
}];

const TONES = [
  { name: 'default/dark', ls: {} },
  { name: 'tone-warm', ls: { mc_tone: 'warm' } },
  { name: 'tone-editorial', ls: { mc_tone: 'editorial' } },
];


async function fulfillOrAbort(route) {
  const req = route.request();
  const path = new URL(req.url()).pathname;
  const J = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
  const hit = STATIC[path];
  if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
  if (path === '/api/projects') return J(PROJECTS);
  if (path === '/api/config') return J({ desk_v1: true, user_timezone: '' });
  if (path === '/api/characters') return J([]);
  return route.abort();
}

async function newBootedPage(browser, tone, viewport) {
  // PIN THE WALL CLOCK AND THE ZONE. The fixtures (desk-v1-fixtures.js:
  // CALENDAR_SCHEDULE, publishedAt/publishAt) are dated late Sep / 1 Oct 2026 and
  // authored in -07:00; the calendar anchors on the page's own `new Date()`. Run
  // against the real clock this smoke passed 2026-09-30 and failed from 2026-10-01
  // (month view moved to October, so only 'Thursday, Oct 1' had chips). The product
  // is right on that boundary; the fixtures simply aren't "today" any more. The
  // clock keeps ticking from the pinned instant (install without pauseAt), so
  // Date.now()-derived ids and timers still behave.
  const ctx = await browser.newContext({
    viewport: viewport || { width: 1440, height: 950 },
    timezoneId: SMOKE_TZ,
    isMobile: viewport?.width === 390, hasTouch: viewport?.width === 390,
  });
  await ctx.clock.install({ time: SMOKE_NOW });
  const page = await ctx.newPage();
  await page.addInitScript((ls) => {
    try { for (const k of Object.keys(ls)) localStorage.setItem(k, ls[k]); } catch (e) {}
  }, (tone && tone.ls) || {});
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', fulfillOrAbort);

  await seedDeskV1Fixtures(page);
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  await page.evaluate(() => {
    const fx = window.DeskV1Fixtures;
    const campaign = fx.campaigns.find((item) => item.id === 'camp-1');
    campaign.plan.cadence = { per_week: 2, min_gap_h: 12 };
    campaign.when = { slots: [{
      id: 'proposal', at: '2026-10-01T17:00:00-07:00', origin: 'agent', state: 'suggested',
    }] };
    const family = fx.families.find((item) => item.campaignId === campaign.id && item.versions.some((v) => v.channelId === 'ch-x-ron'));
    const version = family.versions.find((item) => item.channelId === 'ch-x-ron');
    version.publishedAt = null;
    version.publishAt = '2026-09-30T17:00:00-07:00';
    version.state = 'needs_review';
    window.testCalendarVersion = version.id;
    window.deskV1Render();
  });
  return { ctx, page, pageErrors };
}


async function run(browser, tone, width) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, tone, { width, height: 900 });
  try {
    page.setDefaultTimeout(6000);
    const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
    const drawer = page.locator('[data-campaign-drawer]');
    const proposal = home.locator('[data-home-slot="proposal"]');
    const version = await page.evaluate(() => window.testCalendarVersion);
    for (const view of ['week', 'month', 'list']) {
      await home.locator('[data-home-view="' + view + '"]').click();
      if (width === 390 && view === 'month') await home.locator('[data-home-day-pick="2026-09-30"]').click();
      assert.ok(await home.locator('[data-home-day="2026-09-30"] [data-chip-version="' + version + '"]').isVisible(), view + ' displays the saved version on its day');
      if (view !== 'month') assert.equal(await proposal.count(), 1);
      assert.equal(await home.locator('.desk-v1-cal-grid, [data-cal-scope-select]').count(), 0);
    }
    if (width === 390) await home.locator('[data-home-filters]').click();
    await home.locator('[data-home-open-campaign="camp-1"]').click();
    await drawer.locator('[data-stop="limits"]').click();
    assert.equal(await drawer.locator('[data-how-limit="per_week"]').inputValue(), '2');
    assert.equal(await drawer.locator('[data-how-limit="min_gap_h"]').inputValue(), '12');
    await drawer.locator('[data-campaign-close]').click();
    const reserve = async (day, hour) => {
      const sheet = await openHoldTime(page, day);
      await sheet.locator('[name="hour"]').fill(hour);
      await sheet.getByRole('button', { name: 'Hold time' }).click();
    };
    await reserve('2026-09-28', '14:00');
    assert.equal(await home.locator('[data-home-slot]').count(), 2);
    await reserve('2026-09-28', '16:00');
    assert.match(await page.locator('[data-calendar-sheet] [role=status]').textContent(), /at least 12 hours/);
    await page.locator('[data-calendar-sheet] [data-sheet-close]').click();
    assert.equal(await home.locator('[data-home-slot]').count(), 2);
    await reserve('2026-09-29', '14:00');
    assert.equal(await home.locator('[data-home-slot]').count(), 3);
    await reserve('2026-10-02', '14:00');
    assert.match(await page.locator('[data-calendar-sheet] [role=status]').textContent(), /2 reserved slots/);
    await page.locator('[data-calendar-sheet] [data-sheet-close]').click();
    assert.equal(await home.locator('[data-home-slot]').count(), 3);
    await page.locator('#desk-v1-undo').click();
    assert.equal(await home.locator('[data-home-slot]').count(), 2);
    await home.waitFor();
    assert.equal(await home.locator('[data-home-slot]').count(), 2);
    const old = await proposal.getAttribute('data-home-slot');
    await proposal.locator('[data-slot-accept]').click();
    await proposal.locator('[data-slot-open]').waitFor();
    assert.equal(await proposal.getAttribute('data-home-slot'), old);
    assert.deepEqual(pageErrors, []);
    console.log('PASS ' + tone.name + ' ' + width + ' calendar layouts, limit checks, Undo and slot acceptance');
  } finally {
    await ctx.close();
  }
}
const browser = await chromium.launch();
try {
  for (const tone of TONES) await run(browser, tone, 1440);
  await run(browser, TONES[0], 390);
} finally {
  await browser.close();
}
