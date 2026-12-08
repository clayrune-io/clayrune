#!/usr/bin/env node
/**
 * Desk Calendar Home: the attention bar, the per-chip Review control and the
 * "Time passed" state (static/js/desk-v1-calendar-attention.js,
 * desk-v1-calendar-chip-actions.js), at 1440 and at 390 (phone agenda).
 *
 * Live mode (`desk_v1_live` ON) against a fake server, because "time passed" only
 * exists live (a demo fixture's dates are not tied to the clock). The clock is
 * pinned to Wed 2026-09-30 12:00 -07:00, so the data below is the same every day.
 *
 * Data (week Mon 28 Sep .. Sun 4 Oct), each version in its own post so the review
 * screen's title says which one opened:
 *   Soon post       needs_review  Thu 1 Oct 10:00   next due
 *   Later post      needs_review  Fri 2 Oct 10:00
 *   Missed post     needs_review  Tue 29 Sep 09:00  time passed
 *   Tray post       needs_review  no time           tray card
 *   Draft passed    drafting      Wed 30 Sep 09:00  time passed, not in review
 *   Sent post       published     Tue 29 Sep 08:00  past, but sent: no state
 *   Future post     scheduled     Sat 3 Oct 10:00   no control
 *
 * RUN   cd tools/smoke && node desk-v1-calendar-attention.mjs
 * Exit 0 = every check holds. Writes two screenshots to _scratch/desk-attn/.
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const SHOT_DIR = resolve(REPO_ROOT, '_scratch', 'desk-attn');
mkdirSync(SHOT_DIR, { recursive: true });
const ORIGIN = 'http://mc.smoke.test';
const SMOKE_TZ = 'America/Los_Angeles';
const SMOKE_NOW = new Date('2026-09-30T12:00:00-07:00');
const STATIC = loadStaticJsCss(REPO_ROOT);

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, bad_) => (cond ? ok(good) : fail(bad_));

const SENT = ['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'failed'];
const WRITABLE = ['drafting', 'needs_review', 'planned', 'skipped', 'archived'];

function makeServer({ noReview = false } = {}) {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const v = (id, channelId, state, extra = {}) => ({ id, channelId, state, revision: 0, body: 'Body of ' + id, claimsState: {}, approved: null, failure: null, ...extra });
  const rv = noReview ? 'planned' : 'needs_review';
  const piece = (id, title, versions) => ({ id, campaignId: 'camp-1', kind: 'post', title, assets: [], versions });
  const pieces = [
    piece('p-soon', 'Soon post', [v('v-soon', 'ch-x-ron', rv, { publishAt: '2026-10-01T10:00:00-07:00' })]),
    piece('p-later', 'Later post', [v('v-later', 'ch-blog', rv, { publishAt: '2026-10-02T10:00:00-07:00' })]),
    piece('p-missed', 'Missed post', [v('v-missed', 'ch-blog', rv, { publishAt: '2026-09-29T09:00:00-07:00' })]),
    piece('p-tray', 'Tray post', [v('v-tray', 'ch-x-ron', rv)]),
    piece('p-draft', 'Draft passed', [v('v-draft', 'ch-x-ron', 'drafting', { publishAt: '2026-09-30T09:00:00-07:00' })]),
    piece('p-sent', 'Sent post', [v('v-sent', 'ch-x-ron', 'verified_published', { publishedAt: '2026-09-29T08:00:00-07:00', receipt: { post_id: '1', posted_at: '2026-09-29T08:00:00-07:00' } })]),
    piece('p-future', 'Future post', [v('v-future', 'ch-blog', 'scheduled', { publishAt: '2026-10-03T10:00:00-07:00', approved: { at: '2026-09-29T10:00:00Z', by: 'ron' } })]),
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  camp.when = { slots: [] };
  const srv = { log: [], pieces, camp, projects, fx, ws };
  srv.workspace = () => ({ ...ws, projects, campaigns: [JSON.parse(JSON.stringify(srv.camp))], pieces: JSON.parse(JSON.stringify(srv.pieces)) });
  return srv;
}

async function newPage(browser, srv, viewport, tone = 'warm') {
  const ctx = await browser.newContext({ viewport, timezoneId: SMOKE_TZ, hasTouch: viewport.width < 700 });
  await ctx.clock.install({ time: SMOKE_NOW });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript((theme) => {
    localStorage.setItem('mc_tone', theme);
    window.confirm = () => true;
  }, tone);
  await page.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return J(srv.fx.projects.map((p) => ({
      id: p.id, name: p.name, status: 'active', domain: 'general', emoji: '🧪', description: '', summary: '', current_task: 'Idle',
      next_action: '', blocked: false, blocked_reason: null, activity_log: [], backlog: [], project_path: '/smoke/' + p.id,
      last_updated: '2026-09-09T00:00:00Z', last_updated_relative: 'today', last_completed: null, live_agent: null, display_order: 0,
      provider: 'claude', use_streaming_agent: true, distiller_mode: 'proposed', distiller_min_recurrence: 3,
      distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3, distiller_max_explorations_per_session: 3,
      distiller_min_turns: 5, distiller_skip_errors: true, roster: [],
    })));
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (path === '/api/characters') return J([]);
    if (path === '/api/local-auth/status') return J({ configured: true });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch (_) { /* none */ }
    srv.log.push({ method, path, body });
    if (path === '/api/desk/workspace') return J(srv.workspace());
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const p = srv.pieces.find((x) => x.id === m[1]);
      const ver = p && p.versions.find((x) => x.id === m[2]);
      if (!ver) return J({ error: 'version not found' }, 404);
      if ('state' in body && !WRITABLE.includes(body.state)) return J({ error: 'state not writable here' }, 400);
      if (SENT.includes(ver.state)) return J({ error: `this version is ${ver.state}` }, 409);
      if ('scheduled_at' in body) { if (body.scheduled_at) ver.publishAt = body.scheduled_at; else delete ver.publishAt; }
      if (body.state) ver.state = body.state;
      return J(p);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0, null, { timeout: 8000 });
  return { ctx, page, pageErrors };
}

const home = '.desk-v1-calendar-home';
const board = '.dc-board';
async function openFilter(page, filter) {
  await page.locator(home).waitFor();
  await page.locator(`[data-home-filter="${filter}"]`).click();
}

const vis = (sel) => `${sel}:visible`;
const reviewTitle = async (page) => {
  await page.waitForSelector('.desk-v1-review-title', { timeout: 8000 });
  return (await page.textContent('.desk-v1-review-title')).trim();
};
async function backToCalendar(page, filter) {
  await page.locator('.desk-v1-back').click();
  await page.locator('[data-home-filter=' + JSON.stringify(filter) + '][aria-pressed="true"]').waitFor();
}

async function run(browser, label, viewport, tone) {
  console.log(`\n== ${label} (${viewport.width}x${viewport.height}) ==`);
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv, viewport, tone);
  await openFilter(page, 'review');
  const T = `[${label}]`;

  // 1. the bar: count, next due, Review next
  const bar = page.locator(vis('[data-cal-attn]'));
  check(await bar.count() === 1, `${T} attention bar is visible`, `${T} attention bar missing`);
  const count = (await page.textContent('[data-cal-attn-count]')).trim();
  check(count === '4 to review', `${T} count reads "4 to review"`, `${T} count: ${JSON.stringify(count)}`);
  const due = (await page.textContent('[data-cal-attn-due]')).trim();
  check(/next due/.test(due) && /Oct 1/.test(due) && /10:00/.test(due), `${T} next due is Thu 1 Oct 10:00 (the soonest time still ahead, not the missed one): "${due}"`, `${T} due text: ${JSON.stringify(due)}`);
  const nextBtn = (await page.textContent('[data-cal-review-next]')).replace(/\s+/g, ' ').trim();
  check(nextBtn === 'Review next: Soon post ›', `${T} button reads "${nextBtn}"`, `${T} Review next label: ${JSON.stringify(nextBtn)}`);
  if (viewport.width < 700) {
    const bb = await bar.locator('[data-cal-review-next]').boundingBox();
    check(bb.height >= 44 && bb.x >= 0 && bb.x + bb.width <= viewport.width,
      `${T} Review next fits a 44px touch target`, `${T} Review next box ${JSON.stringify(bb)}`);
  }
  if (tone === 'warm') await page.screenshot({ path: resolve(SHOT_DIR, `attn_${viewport.width}.png`), fullPage: false });

  await page.click('[data-cal-review-next]');
  check(await reviewTitle(page) === 'Soon post', `${T} Review next lands on Soon post's review`, `${T} Review next landed elsewhere`);
  await backToCalendar(page, 'review');
  ok(`${T} Back from Review keeps the To review filter`);

  await openFilter(page, 'all');

  // 2. every needs_review chip / agenda row / tray card has its own Review; nothing else does
  for (const [vid, title] of [['v-soon', 'Soon post'], ['v-later', 'Later post'], ['v-missed', 'Missed post'], ['v-tray', 'Tray post']]) {
    const inTray = vid === 'v-tray';
    if (inTray && viewport.width < 700) await page.locator('[data-home-tray-sheet]').click();
    const btn = page.locator(vis((inTray ? '.dc-tray ' : board + ' ') + '[data-cal-review-version=' + JSON.stringify(vid) + ']'));
    if (await btn.count() !== 1) { fail(`${T} ${vid}: expected one visible Review control, found ${await btn.count()}`); continue; }
    await btn.scrollIntoViewIfNeeded();
    if (viewport.width < 700) {
      const bb = await btn.boundingBox();
      check(bb.height >= 44 && bb.x >= 0 && bb.x + bb.width <= viewport.width, `${T} ${vid}: Review is a ${Math.round(bb.height)}px target inside the screen`, `${T} ${vid}: Review box ${JSON.stringify(bb)}`);
    }
    await btn.click();
    const got = await reviewTitle(page);
    check(got === title, `${T} Review on ${vid} opens "${title}"`, `${T} Review on ${vid} opened ${JSON.stringify(got)}`);
    await backToCalendar(page, 'all');
    if (inTray && viewport.width < 700) await page.locator('[data-home-tray-close]').click();
  }
  for (const vid of ['v-draft', 'v-sent', 'v-future']) {
    const n = await page.locator(`[data-cal-review-version="${vid}"]`).count();
    check(n === 0, `${T} ${vid} is not waiting for review and has no Review control`, `${T} ${vid} wrongly has a Review control`);
  }

  // 3. keyboard: from a chip, Tab reaches its Review, Enter opens it
  const chipSel = vis('[data-chip-version="v-later"]');
  await page.locator(chipSel).first().focus();
  let reached = false;
  for (let i = 0; i < 4 && !reached; i++) {
    await page.keyboard.press('Tab');
    reached = await page.evaluate(() => document.activeElement && document.activeElement.dataset.calReviewVersion === 'v-later');
  }
  check(reached, `${T} Tab from the chip reaches its Review control`, `${T} Review not reachable by Tab from the chip`);
  await page.keyboard.press('Enter');
  check(await reviewTitle(page) === 'Later post', `${T} Enter on the focused Review opens Later post`, `${T} Enter did not open Later post`);
  await backToCalendar(page, 'all');

  // 4. time passed: on the unsent chips only, with Move it
  for (const vid of ['v-missed', 'v-draft']) {
    const tag = page.locator(vis(`[data-chip-version="${vid}"] [data-cal-time-passed]`));
    check(await tag.count() === 1 && /Time passed/.test(await tag.textContent()), `${T} ${vid} chip says "Time passed"`, `${T} ${vid} chip has no Time passed`);
    check(await page.locator(vis(`[data-cal-move-it="${vid}"]`)).count() === 1, `${T} ${vid} has Move it`, `${T} ${vid} has no Move it`);
  }
  for (const vid of ['v-soon', 'v-later', 'v-sent', 'v-future']) {
    const n = await page.locator(`[data-chip-version="${vid}"] [data-cal-time-passed]`).count();
    check(n === 0, `${T} ${vid} (future or already sent) is not marked Time passed`, `${T} ${vid} wrongly marked Time passed`);
  }
  await page.locator(vis('[data-cal-move-it="v-draft"]')).scrollIntoViewIfNeeded();
  if (tone === 'warm') await page.screenshot({ path: resolve(SHOT_DIR, `passed_${viewport.width}.png`), fullPage: false });

  await openFilter(page, 'passed');
  check(await page.locator('.dc-board [data-home-post]').count() === 2,
    `${T} the Time passed filter contains only the late unsent posts`, `${T} wrong Time passed list`);

  // Move it opens the existing reschedule sheet, focused on the date, and Set time saves through the same PATCH
  srv.log.length = 0;
  await page.locator(vis('[data-cal-move-it="v-draft"]')).click();
  await page.waitForSelector('[data-cal-detail] [data-kbd-when]', { timeout: 3000 });
  const focused = await page.evaluate(() => document.activeElement && document.activeElement.hasAttribute('data-kbd-when'));
  check(focused, `${T} Move it opens the existing reschedule sheet with the date field focused`, `${T} Move it sheet: date field not focused`);
  await page.fill('[data-cal-detail] [data-kbd-when]', '2026-10-03T15:00');
  await page.click('[data-cal-detail] [data-kbd-move]');
  await page.waitForFunction(() => !document.querySelector('[data-chip-version="v-draft"] [data-cal-time-passed]'), null, { timeout: 8000 });
  const patches = srv.log.filter((r) => r.method === 'PATCH' && /versions\/v-draft$/.test(r.path));
  check(patches.length === 1 && JSON.stringify(Object.keys(patches[0].body)) === '["scheduled_at"]',
    `${T} Move it saved {scheduled_at} only through the existing PATCH; the chip no longer says Time passed`,
    `${T} Move it PATCH: ${JSON.stringify(patches.map((p) => p.body))}`);

  const errs = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  errs.length === 0 ? ok(`${T} no uncaught page errors`) : errs.forEach((e) => fail(`${T} page error: ${e}`));
  if (viewport.width < 700) {
    const over = await page.evaluate(() => { const c = document.querySelector('.desk-v1-calendar-home'); return c.scrollWidth - c.clientWidth; });
    check(over <= 1, `${T} the calendar does not scroll sideways (${over}px over)`, `${T} calendar overflows by ${over}px`);
  }
  await ctx.close();
}

async function noneToReview(browser) {
  console.log('\n== nothing to review ==');
  const srv = makeServer({ noReview: true });
  const { ctx, page } = await newPage(browser, srv, { width: 1440, height: 1400 });
  await openFilter(page, 'review');
  check(await page.locator('[data-cal-attn]').count() === 0, 'with 0 to review the bar is not in the page', 'bar present with 0 to review');
  check(await page.locator('[data-cal-review-version]').count() === 0, 'and no chip carries a Review control', 'a Review control exists with 0 to review');
  await openFilter(page, 'passed');
  check(await page.locator('[data-home-filter="passed"] .dc-count').innerText() === '2',
    'Time passed has its own count independent of the review queue', 'Time passed count in the rail is wrong');
  check(await page.locator(vis('[data-cal-time-passed]')).count() === 2, 'Time passed still shows on the 2 late unsent posts (it does not depend on review)', 'Time passed count wrong with 0 to review');
  await ctx.close();
}

const browser = await chromium.launch();
try {
  for (const tone of ['warm', 'dark']) {
    await run(browser, `1440 ${tone}`, { width: 1440, height: 1400 }, tone);
    await run(browser, `390 ${tone}`, { width: 390, height: 844 }, tone);
  }
  await noneToReview(browser);
} finally {
  await browser.close();
}
console.log(bad ? `\n${bad} check(s) FAILED` : '\nall checks passed');
process.exit(bad ? 1 : 0);
