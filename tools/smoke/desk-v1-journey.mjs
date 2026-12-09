#!/usr/bin/env node
/**
 * Desk v1 (MC-977 IA revision 2, docs/THE_DESK_V1_IA_REVISION_2.md §8 row
 * R2-13) — the acceptance journey on the map path.
 *
 * ONE continuous page, driven the way a user clicks it:
 *
 *   Home -> Projects picker -> Engulfing scanner -> New campaign (opens on
 *   ① Brief) -> Brief: pick the agent -> left at ② Goal, resume -> Goal: accept
 *   a long goal -> Brief: Suggest (forced failure + Retry) -> ③ What: Accept
 *   all, drop Video -> Create new -> Studio storyboard -> Render -> back ->
 *   ④ Where: drag a source up + a message into it -> ⑤ When: drag an own slot
 *   -> ⑥ Launch: Start -> Home row `Active · on track` -> term end (fixture
 *   clock) -> Needs-you `Retro ready` -> Goal: paste per-post numbers ->
 *   Confirm one finding, Reject one -> Renew term -> What: Suggest shows
 *   `Based on F<n> ›` and never the rejected one -> Delete a never-started
 *   Draft (Undo).
 *
 * R2-12 is deferred, so its steps are not here. Stand-ins, each commented at
 * its place: the project's roster (Brief's agent picker), the plan's
 * cadence (no control writes it), and the term-end retro (no backend clock).
 *
 * Each hop asserts what the user SEES (pill text, facet body copy, filtered
 * row ids, toast text) — never just that a selector exists.
 *
 * Real headless boot (real index.html + real static/js|css, no network),
 * same hermetic shape as every other desk-v1-*.mjs smoke.
 *
 * RUN
 *   cd tools/smoke && node desk-v1-journey.mjs
 * Exit 0 = the whole journey holds; 1 = a hop regressed / harness error.
 */
import { calendarHome, openAskSuggestions, openCalendarKind, openHoldTime } from './_desk-campaign-actions.mjs';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';
import { createFromSheet } from './_desk-new-label.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const ASSETS_DIR = resolve(REPO_ROOT, 'assets');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';

const MIME = { '.webp': 'image/webp', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml' };
const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));
for (const f of readdirSync(ASSETS_DIR)) {
  const ext = f.slice(f.lastIndexOf('.'));
  if (MIME[ext]) STATIC[`/assets/${f}`] = [MIME[ext], readFileSync(resolve(ASSETS_DIR, f))];
}

const PID = 'smoke_deskv1journey';
const PROJECTS = [{
  id: PID, name: 'Desk v1 journey smoke', status: 'active', domain: 'general', emoji: '🧪',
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

// kit.js reads this at module load and again whenever the Brief's agent picker
// paints; the picker offers only the ones hired on the project's roster.
const CHARACTERS = [
  { scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: '🧱' },
  { scope: 'global', name: 'dave', agent_name: 'Dave', avatar: '🛡️' },
  { scope: 'global', name: 'not-hired', agent_name: 'Not Hired', avatar: '👻' },
];

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };

async function fulfillOrAbort(route) {
  const req = route.request();
  const path = new URL(req.url()).pathname;
  const J = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
  const hit = STATIC[path];
  if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
  if (path === '/api/projects') return J(PROJECTS);
  if (path === '/api/config') return J({ desk_v1: true, user_timezone: '' });
  if (path === '/api/characters') return J(CHARACTERS);
  if (path === '/api/floor') return J({ bench: [] });
  return route.abort();
}

async function newBootedPage(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 950 } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  // A runaway loop (2026-10-29: Where's message drop recursed on awaited
  // microtasks) ate ~4 GB before Chromium died with a bare "Target closed".
  // The heap is capped below, so it now dies in seconds; name it when it does.
  page.on('crash', () => { console.error('journey smoke error: the page RENDERER CRASHED (out of memory / runaway loop) during: ' + (page.__step || 'unknown step')); process.exit(1); });
  await page.route('**/*', fulfillOrAbort);

  await seedDeskV1Fixtures(page);
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.evaluate(() => window.deskV1Nav('campaigns'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors };
}

function reportUncaught(pageErrors, tag) {
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  if (uncaught.length) uncaught.forEach((e) => fail(`${tag} uncaught page error: ${e}`));
}

async function pillText(page) {
  return (await page.textContent('.desk-v1-camp-state-pill').catch(() => '') || '').trim();
}

// The last campaign fixture pushed — same technique desk-v1-setup.mjs uses
// to resolve a just-created draft's id without assuming card order.
async function lastCampaignId(page) {
  return page.evaluate(() => {
    const camps = window.DeskV1Fixtures.campaigns;
    return camps[camps.length - 1].id;
  });
}

const SHOT_DIR = resolve(REPO_ROOT, '_scratch', process.env.COMPOSER_SHOTS || 'composer_c5');
const text = async (page, sel) => ((await page.textContent(sel).catch(() => '')) || '').replace(/\s+/g, ' ').trim();
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const DAY = 86400000;

// Real pointer drag (same shape as desk-v1-where.mjs's `drag`): mouse down on
// the source, cross the slop, release over the target's centre. Both ends are
// scrolled into view first — the drag engine has no auto-scroll.
// Bound every drag: a drop handler that never returns would otherwise block
// mouse.up until the renderer runs out of heap. Fail by name instead.
const DRAG_DEADLINE_MS = 20000;
async function drag(page, fromSel, toSel) {
  page.__step = `drag ${fromSel} -> ${toSel}`;
  let timer;
  const hung = new Promise((_, rej) => {
    timer = setTimeout(() => rej(new Error(`drag did not finish in ${DRAG_DEADLINE_MS / 1000}s - the page is hung or looping (${page.__step})`)), DRAG_DEADLINE_MS);
  });
  try { await Promise.race([dragSteps(page, fromSel, toSel), hung]); } finally { clearTimeout(timer); }
}
async function dragSteps(page, fromSel, toSel) {
  const from = page.locator(fromSel).first();
  const to = page.locator(toSel).first();
  await to.scrollIntoViewIfNeeded();
  await from.scrollIntoViewIfNeeded();
  const fb = await from.boundingBox();
  if (!fb) throw new Error(`drag source not visible: ${fromSel}`);
  await page.mouse.move(fb.x + fb.width / 2, fb.y + fb.height / 2);
  await page.mouse.down();
  await page.mouse.move(fb.x + fb.width / 2 + 14, fb.y + fb.height / 2 + 14, { steps: 4 });
  const tb = await to.boundingBox();
  if (!tb) throw new Error(`drag target not visible: ${toSel}`);
  const body = await page.locator('[data-campaign-drawer] [data-campaign-editor]:not([hidden])').boundingBox();
  const top = Math.max(tb.y, body ? body.y : tb.y);
  const bottom = Math.min(tb.y + tb.height, body ? body.y + body.height : tb.y + tb.height);
  await page.mouse.move(tb.x + tb.width / 2, top + Math.min((bottom - top) / 2, 120), { steps: 10 });
  await page.waitForTimeout(40);
  await page.mouse.up();
  await page.waitForTimeout(120);
}

// Reads one campaign off the fixture store; `fn` runs in the page.
const campOf = (page, id, fn) => page.evaluate(([cid, src]) => {
  const c = window.DeskV1Fixtures.campaigns.find((x) => x.id === cid);
  return (0, eval)(`(${src})`)(c, window.DeskV1Fixtures);
}, [id, fn.toString()]);

// The campaign page's stepper is the only way between stops a user has.
async function gotoStop(page, stop) {
  if (stop === 'what') {
    await page.locator('[data-campaign-section="suggestions"]').scrollIntoViewIfNeeded();
    return;
  }
  const edit = page.locator('[data-stop="' + stop + '"]');
  if (await edit.getAttribute('aria-expanded') !== 'true') await edit.click();
  await page.locator('[data-campaign-editor="' + stop + '"]').waitFor();

}

async function run(browser) {
  const { ctx, page, pageErrors } = await newBootedPage(browser);

  // ── Home -> picker -> Engulfing scanner ──────────────────────────────────
  await page.waitForSelector('.desk-v1-home-block-name[data-project-id="engulfing_scanner"]', { timeout: 8000 });
  await page.click('#desk-v1-crumb .desk-v1-projects-picker');
  await page.waitForSelector('[role="menu"] [role="menuitem"]', { timeout: 4000 });
  const pickerItems = await page.$$eval('[role="menu"] [role="menuitem"]', (els) => els.map((e) => e.textContent.trim()));
  pickerItems.includes('Engulfing scanner')
    ? ok(`Home -> Projects picker lists ${JSON.stringify(pickerItems)}`)
    : fail(`Home -> Projects picker missing Engulfing scanner: ${JSON.stringify(pickerItems)}`);
  await page.click('[role="menu"] [role="menuitem"]:has-text("Engulfing scanner")');
  await page.waitForSelector('.desk-v1-project', { timeout: 8000 });
  const projectTitle = await text(page, '.desk-v1-crumb-title, .desk-v1-project-title');
  /Engulfing scanner/.test(projectTitle)
    ? ok(`picker -> project: landed on "${projectTitle}"`)
    : fail(`picker -> project: wrong project page: ${JSON.stringify(projectTitle)}`);

  // ── New campaign: lands on the map at ① Brief ────────────────────────────
  // The fixture project hires nobody on its floor yet; standing in for "Ron
  // hired Claydo and Dave there" so the Brief's agent picker has a roster.
  await page.evaluate(() => {
    window.DeskV1Fixtures.projects.find((p) => p.id === 'engulfing_scanner').roster = ['global:claydo', 'global:dave'];
  });
  await page.click('.desk-v1-project-newcamp-btn');
  const campA = await createFromSheet(page, { name: 'Scanner launch' });
  await page.click(`.desk-v1-project-camp-card[data-campaign-id="${campA}"]`);
  await page.waitForSelector('[data-campaign-drawer]', { timeout: 8000 });
  await page.waitForSelector('[data-stop="how"][aria-expanded="true"]', { timeout: 8000 });
  const stops = await page.$$eval('[data-stop]', (els) => els.map((e) => e.dataset.stop));
  const bodyText = await page.evaluate(() => document.body.innerText);
  JSON.stringify(stops) === JSON.stringify(['how', 'goal', 'where', 'limits', 'launch']) && !/Setup\s+\d\s+of\s+3/.test(bodyText)
    ? ok(`new campaign: opens on ① Brief of ${stops.length} stops, no "Setup n of 3"`)
    : fail(`new campaign: wrong stepper ${JSON.stringify(stops)}`);

  // ── Brief: pick the agent (R2-18's "Change agent"); the agent box names it ─
  await page.waitForFunction(() => { const s = document.querySelector('[data-how-agent]'); return s && !s.disabled; }, null, { timeout: 6000 });
  const projSel = await page.$eval('[data-setup-project]', (s) => s.value).catch(() => null);
  projSel === 'engulfing_scanner'
    ? ok('Brief: Project select is pre-filled from the project page')
    : fail(`Brief: project select not pre-filled: ${JSON.stringify(projSel)}`);
  await page.click('[data-how-agent]');
  await page.waitForSelector('.desk-v1-agentlist [role="option"]', { timeout: 3000 });
  const agentOpts = await page.$$eval('.desk-v1-agentlist [role="option"]', (os) => os.map((o) => o.querySelector('.desk-v1-agentlist-name').textContent.trim().replace(/\s+/g, ' ')));
  agentOpts.length === 4 && agentOpts[3] === 'Create new agent' && /^Hire an agent onto/.test(agentOpts[2]) && /Claydo/.test(agentOpts[0]) && /Dave/.test(agentOpts[1])
    ? ok(`Brief: agent picker offers the project's hired agents, "+ Hire an agent onto <project>…", then "+ Create new agent": ${JSON.stringify(agentOpts)}`)
    : fail(`Brief: agent picker wrong: ${JSON.stringify(agentOpts)}`);
  await page.click('.desk-v1-agentlist [data-agent-id="global:dave"]');
  await page.waitForTimeout(80);
  const agentName = await text(page, '.desk-v1-posy-box .desk-thread-name');
  const storedAgent = await page.evaluate((id) => {
    const fx = window.DeskV1Fixtures;
    const projectId = fx.campaigns.find((c) => c.id === id).projectId;
    return fx.projects.find((p) => p.id === projectId).presence.desk_agent;
  }, campA);
  storedAgent === 'global:dave' && /Dave/.test(agentName)
    ? ok(`Brief: picking Dave sets the Desk agent and the agent box reads "${agentName}"`)
    : fail(`Brief: agent pick wrong: stored=${storedAgent} box=${JSON.stringify(agentName)}`);
  await page.fill('[data-how-strategy]', 'Show the scanner catching real engulfing setups, with the misses.');
  await page.press('[data-how-strategy]', 'Tab');

  // ── left at ② Goal -> resume ─────────────────────────────────────────────
  await gotoStop(page, 'goal');
  await page.waitForSelector('[data-stop="goal"][aria-expanded="true"]', { timeout: 8000 });
  await page.click('.desk-v1-back');
  await page.waitForSelector('.desk-v1-project', { timeout: 8000 });
  const cardWordSel = `.desk-v1-project-camp-card[data-campaign-id="${campA}"] .desk-v1-state-word`;
  const cardLabel = await text(page, cardWordSel);
  /Draft · at Goal/.test(cardLabel)
    ? ok(`left at ② Goal: project card reads "${cardLabel}"`)
    : fail(`left-at-Goal card label wrong: ${JSON.stringify(cardLabel)}`);
  await page.click(`.desk-v1-project-camp-card[data-campaign-id="${campA}"]`);
  await page.waitForSelector('[data-stop="goal"][aria-expanded="true"]', { timeout: 8000 });
  ok('resume: back on ② Goal');

  // ── Goal: accept a long goal (R2-4) ──────────────────────────────────────
  // A long horizon renews in ≤90-day terms; the deadline is ~200 days out.
  const deadline = iso(new Date(Date.now() + 200 * DAY));
  await page.fill('[data-goal-field="metric"]', 'trial downloads');
  await page.press('[data-goal-field="metric"]', 'Tab');
  await page.fill('[data-goal-field="target"]', '500');
  await page.press('[data-goal-field="target"]', 'Tab');
  await page.fill('[data-goal-field="unit"]', 'downloads');
  await page.press('[data-goal-field="unit"]', 'Tab');
  await page.selectOption('[data-goal-field="horizon"]', 'long');
  await page.fill('[data-goal-field="deadline"]', deadline);
  await page.press('[data-goal-field="deadline"]', 'Tab');
  await page.selectOption('[data-goal-field="source"]', 'manual');
  const goal = await campOf(page, campA, (c) => ({ metric: c.goal.metric, target: c.goal.target, horizon: c.goal.horizon, deadline: c.goal.deadline, source: c.goal.source }));
  goal.metric === 'trial downloads' && goal.target === 500 && goal.horizon === 'long' && goal.source === 'manual' && String(goal.deadline).slice(0, 10) === deadline
    ? ok(`Goal: a long goal accepted — ${JSON.stringify(goal)}`)
    : fail(`Goal: long goal not stored: ${JSON.stringify(goal)}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_goal_1440.png') });

  // ── Brief: Suggest — forced failure + Retry ──────────────────────────────
  await gotoStop(page, 'how');
  const ask = await openAskSuggestions(page, campA);
  for (const choice of await ask.locator('[name="kind"]').all()) await choice.uncheck();
  await ask.locator('[type="submit"]').click();
  /Choose at least one/.test(await ask.locator('[role="status"]').textContent())
    ? ok('An empty suggestion request gives a clear refusal')
    : fail('Empty suggestion request gave no reason');
  (await campOf(page, campA, (c) => c.state)) === 'draft'
    ? ok('The refused request leaves the campaign in Draft')
    : fail('The refused request mutated the campaign');
  await ask.locator('[value="posts"]').check();
  await ask.locator('[value="times"]').check();
  await ask.locator('[type="submit"]').click();
  const cards = page.locator('[data-home-suggestion]');
  await cards.first().waitFor();
  (await cards.count()) === 3 ? ok('The calendar shows three suggested posts') : fail('Expected three suggested posts');
  (await cards.locator('[data-because-finding]').count()) === 0
    ? ok('No Based on chip without a confirmed finding')
    : fail('Found provenance without a confirmed finding');
  await page.click('[data-suggestion-accept-all]');
  await cards.first().waitFor({ state: 'detached' });
  const suggestions = await page.evaluate((id) => window.DeskV1Store.state().families.filter((f) => f.campaignId === id).length, campA);
  suggestions === 3 ? ok('Accept all saves three drafts') : fail('Expected three accepted pieces');
  await openCalendarKind(page, 'video', campA);
  await page.waitForSelector('[data-what-create][data-kind="video"]', { timeout: 4000 });
  const sources = await page.$$eval('[data-what-create] [data-what-source]', (els) => els.map((e) => e.dataset.whatSource));
  sources.join() === 'record,upload,online,create'
    ? ok(`What: dropping Video opens the source-first card: ${sources.join(' · ')}`)
    : fail(`What: video card sources wrong: ${sources}`);
  await page.click('[data-what-source="create"]');
  await page.waitForSelector('[data-storyboard]', { timeout: 6000 });
  const sbCrumb = await text(page, '.desk-v1-crumb-title');
  const strip = await text(page, '[data-returning-to]');
  sbCrumb === 'Video1 · Storyboard' && /Scanner launch · Video1/.test(strip)
    ? ok(`Create new -> storyboard: "${sbCrumb}", strip "${strip}"`)
    : fail(`storyboard header wrong: ${JSON.stringify([sbCrumb, strip])}`);
  await page.evaluate(() => document.querySelectorAll('#toast-container .toast').forEach((t) => t.remove()));
  await page.click('[data-sb-render]');
  await page.waitForSelector('[data-sb-rendering]', { timeout: 4000 });
  await page.click('.desk-v1-back');
  await calendarHome(page);
  const vrow = page.locator('[data-home-tray-post]', { hasText: 'Video1' }).first();
  const vtext = ((await vrow.textContent()) || '').replace(/\s+/g, ' ');
  const vnow = await vrow.locator('progress').getAttribute('value').catch(() => null);
  /Rendering 40%/.test(vtext) && vnow === '40'
    ? ok('Unscheduled shows the video render progress')
    : fail(`Render progress in Unscheduled: ${vtext} / ${vnow}`);
  await page.locator('[data-home-open-campaign="' + campA + '"]').click();

  // ── Where: drag a source up, then a message into its column (R2-10/R2-19) ─
  // Where owns channel placement; When only times what Where already placed.
  await gotoStop(page, 'where');
  await page.waitForSelector('.desk-v1-where[data-where]', { timeout: 6000 });
  const nSources = await page.locator('[data-where-source]').count();
  nSources > 0 ? ok(`Where: SOURCES offers the project's ${nSources} connected account(s)`) : fail('Where: no sources offered');
  const srcChannel = await page.locator('[data-where-source]').first().getAttribute('data-channel-id');
  await page.locator(`[data-where-source][data-channel-id="${srcChannel}"]`).click();
  const colSel = `.desk-v1-where-col[data-channel-id="${srcChannel}"]`;
  (await page.$(colSel)) && !(await page.$('[data-where-awaiting]'))
    ? ok(`Where: a source selected opened the ${srcChannel} column (Draft: no approval state)`)
    : fail(`Where: source selection did not open ${srcChannel} column`);
  // C5: individual placement belongs to the composer, not the overview.
  await page.click('[data-campaign-only]');
  await page.locator('#desk-v1-body > .desk-v1-calendar-home .dc-new-post').click();
  await page.locator('[data-new-kind="post"]').click();
  await page.waitForSelector('[data-composer]');
  await page.fill('[data-composer-text]', 'The campaign journey starts posts from the calendar.');
  await page.click('[data-composer-save]');
  await page.waitForSelector('[data-composer-save][data-state="saved"]');
  await page.click('[data-composer-close]');
  await page.locator('[data-home-open-campaign="' + campA + '"]').click();
  await gotoStop(page, 'limits');
  await page.fill('[data-how-limit="end_date"]', iso(new Date(Date.now() + 60 * DAY)));
  await page.$eval('[data-how-limit="end_date"]', (el) => el.dispatchEvent(new Event('change', { bubbles: true })));
  await page.fill('[data-how-limit="per_week"]', '2');
  await page.$eval('[data-how-limit="per_week"]', (el) => el.dispatchEvent(new Event('change', { bubbles: true })));
  const today = await page.evaluate(() => window.DeskV1CalendarDates.dayKey(new Date()));
  const hold = await openHoldTime(page, today, campA);
  await hold.getByRole('button', { name: 'Hold time' }).click();
  await page.waitForSelector('[data-home-slot]');
  const slots = await campOf(page, campA, (c) => c.when.slots);
  slots.some((item) => item.origin === 'user') ? ok('Calendar reserves an open slot') : fail('Slot not saved');
  await page.locator('[data-home-open-campaign="' + campA + '"]').click();
  await gotoStop(page, 'launch');
  // Nothing Starts a campaign any more: it is a draft with the Autopilot switch
  // off, and activation itself is desk-v1-autopilot.mjs's (it needs the server).
  await page.waitForSelector('[data-ap] [data-ap-preview]', { timeout: 4000 });
  const ap = await page.evaluate(() => ({
    state: document.querySelector('[data-ap-state]').dataset.apState,
    starts: document.querySelectorAll('[data-map-start-btn]').length,
  }));
  ap.state === 'off' && ap.starts === 0
    ? ok('Autopilot: off by default, and there is no Start button')
    : fail(`Autopilot block wrong on a new campaign: ${JSON.stringify(ap)}`);

  // ── Home: the new campaign's row reads Draft until it posts ───────────────
  async function gotoHome() {
    while (await page.$('.desk-v1-back')) { await page.click('.desk-v1-back'); await page.waitForTimeout(20); }
    await page.evaluate(() => window.deskV1Nav('campaigns'));
    await page.waitForSelector('.desk-v1-home-row', { timeout: 8000 });
  }
  await gotoHome();
  const rowSel = `.desk-v1-home-row[data-campaign-id="${campA}"]`;
  await page.waitForSelector(rowSel, { timeout: 4000 });
  const rowStage = await text(page, `${rowSel} .desk-v1-home-row-stage`);
  /Draft/.test(rowStage)
    ? ok(`Home: the new campaign's row reads "${rowStage}"`)
    : fail(`Home: row stage wrong: ${JSON.stringify(rowStage)}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_home_draft_1440.png') });

  // ── Active term: the row reads Active · on track ──────────────────────────
  // Nothing in the UI opens a term now (Autopilot turns on in desk-v1-autopilot.mjs,
  // against the server), so the running term the old Start left is seeded.
  await page.evaluate(({ id, starts, ends }) => {
    const c = window.DeskV1Fixtures.campaigns.find((x) => x.id === id);
    c.state = 'active';
    c.term = { index: 1, starts, ends };
    c.approval = { at: starts, by: 'human', term: 1, bounds: JSON.parse(JSON.stringify(window.deskV1CampaignBounds(c))) };
    c.approvals = [c.approval];
  }, { id: campA, starts: iso(new Date()), ends: iso(new Date(Date.now() + 30 * DAY)) });
  await gotoHome();
  await page.waitForSelector(rowSel, { timeout: 4000 });
  const activeStage = await text(page, `${rowSel} .desk-v1-home-row-stage`);
  const activePace = await text(page, `${rowSel} .desk-v1-home-row-pace`);
  /Active/.test(activeStage) && /on track/i.test(activePace)
    ? ok(`Home: the active campaign's row reads "${activeStage}" · "${activePace}"`)
    : fail(`Home: row not Active · on track: stage=${JSON.stringify(activeStage)} pace=${JSON.stringify(activePace)}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_home_active_1440.png') });

  // ── Term end (fixture clock) -> Needs-you `Retro ready` ───────────────────
  // The product has no clock of its own and the backend retro run is not wired
  // to the Desk fixtures, so "the term ended and the retro ran" is stood in by
  // seeding what that run would have written: the term dates moved 61 days
  // back, three ledger rows for the term, a closed retro keyed
  // `<campaign>:<term>` (fixtures.js RETROS) and two proposed findings (F7,
  // F8) on this project. The agent's Suggest reply is pointed at those same
  // ids (plus an invented F99), so the later `Based on` check exercises the
  // confirmed/rejected/invented split on the journey's own data.
  const metricName = 'clicks';
  await page.evaluate(({ id, starts, ends, posts }) => {
    const fx = window.DeskV1Fixtures;
    const c = fx.campaigns.find((x) => x.id === id);
    // A term is what the old Start left on a campaign; nothing in the UI opens one now.
    c.state = 'active';
    c.term = { index: 1, starts, ends };
    c.approval = { at: starts, by: 'human', term: 1, bounds: JSON.parse(JSON.stringify(window.deskV1CampaignBounds(c))) };
    c.approvals = [c.approval];
    posts.forEach((at, i) => fx.ledger.push({
      id: `post-${id}-${i + 1}`, piece_id: `piece-${id}-${i + 1}`, format: i === 2 ? 'image' : 'post', account: 'ch-x-ron',
      campaign_id: id, project_id: c.projectId, term: 1, platform: 'x', voice: 'Ron (first person)', cost: 0.015,
      published_at: at, outcomes: [],
    }));
    const mk = (fid, dimension, arms, ratio) => ({
      id: fid, project_id: c.projectId, scope: 'project', dimension, arms, account: 'x:ron', metric: 'clicks',
      effect: { ratio, direction: 'a>b' }, evidence: [{ campaign_id: id, term: 1, n_a: 14, n_b: 11 }],
      n_total: 25, confidence: 'low', state: 'proposed', origin: 'unattended', decided_at: null, decided_by: null,
    });
    fx.playbook.findings.push(mk('F7', 'format', { a: 'post', b: 'image' }, 1.8), mk('F8', 'slot', { a: 'Tue/Thu 08-10', b: 'other slots' }, 2.1));
    fx.retros[`${id}:1`] = {
      campaign_id: id, project_id: c.projectId, term: 1, status: 'closed', computed_at: new Date().toISOString(),
      metric: 'clicks', goal: { metric: 'trial downloads', target: 500, actual: 140, baseline: 0 },
      spend: { publishing: 0.05, media_cost: 0, total: 0.05, ceiling: null, cost_per_outcome: 0.0004 },
      dimensions: [
        { dimension: 'format', verdict: 'finding', confidence: 'low', arms: { a: 'post', b: 'image' }, effect: { ratio: 1.8, direction: 'a>b' }, n_total: 25, evidence: [{ campaign_id: id, term: 1, n_a: 14, n_b: 11 }] },
        { dimension: 'slot', verdict: 'finding', confidence: 'low', arms: { a: 'Tue/Thu 08-10', b: 'other slots' }, effect: { ratio: 2.1, direction: 'a>b' }, n_total: 25, evidence: [{ campaign_id: id, term: 1, n_a: 14, n_b: 11 }] },
        { dimension: 'angle', verdict: 'too_few_campaigns', text: 'Too few campaigns to tell (1 and 1; need 3 each)' },
      ],
      summary: 'Term 1 closed: 140 of 500 trial downloads, $0.05 spent.',
      findings: ['F7', 'F8'],
    };
    fx.suggestReply = {
      what: [{ because: ['F7'] }, { because: ['F8', 'F99'] }, { because: 'untested' }],
      when: { weekday: 2, time: '09:00', because: ['F8'] },
      where: { because: 'untested' },
    };
  }, {
    id: campA, starts: iso(new Date(Date.now() - 61 * DAY)), ends: iso(new Date(Date.now() - DAY)),
    posts: [0, 1, 2].map((i) => new Date(Date.now() - (50 - i * 10) * DAY).toISOString()),
  });
  await page.evaluate(() => window.deskV1Nav('campaigns'));
  await page.waitForSelector(rowSel, { timeout: 8000 });
  const needsYou = await text(page, `${rowSel} .desk-v1-home-row-needsyou`);
  /Retro ready: 2 findings to confirm/.test(needsYou)
    ? ok(`term end -> Home Needs-you reads "${needsYou}"`)
    : fail(`term end -> Needs-you pill wrong: ${JSON.stringify(needsYou)}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_home_retro_ready_1440.png') });

  // ── Retro ready -> Goal: paste per-post numbers ───────────────────────────
  await page.click(`${rowSel} .desk-v1-home-needsyou-pill`);
  await page.waitForSelector('[data-retro-section] [data-retro-paste]', { timeout: 8000 });
  const retroHead = await text(page, '.desk-v1-retro-title');
  /Retro · Term 1/.test(retroHead)
    ? ok(`Needs-you pill -> ① Goal shows "${retroHead}" with 2 proposed findings`)
    : fail(`Needs-you pill landed wrong: ${JSON.stringify(retroHead)}`);
  await page.fill('[data-retro-paste]', '120, 80, 45');
  await page.click('[data-retro-paste-fill]');
  const gridVals = await page.$$eval('.desk-v1-retro-grid-value', (els) => els.map((e) => e.textContent.trim()));
  gridVals.join() === '120,80,45'
    ? ok(`Goal: pasted per-post ${metricName} fill the grid in order: ${gridVals.join(' · ')}`)
    : fail(`Goal: paste fill wrong: ${JSON.stringify(gridVals)}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_retro_1440.png') });

  // ── Confirm one finding, Reject one ───────────────────────────────────────
  await page.click('[data-finding-id="F7"] [data-finding-confirm]');
  await page.click('[data-finding-id="F8"] [data-finding-reject]');
  const fstates = await page.evaluate(() => Object.fromEntries(['F7', 'F8'].map((f) => [f, window.DeskV1Fixtures.playbook.findings.find((x) => x.id === f).state])));
  const toConfirm = await page.evaluate((id) => window.deskV1RetroFindingsToConfirm(id), campA);
  fstates.F7 === 'confirmed' && fstates.F8 === 'rejected' && toConfirm === 0
    ? ok(`Retro: Confirm F7, Reject F8 -> ${JSON.stringify(fstates)}, 0 left to confirm`)
    : fail(`Retro decisions wrong: ${JSON.stringify(fstates)} left=${toConfirm}`);
  const stub = await text(page, '.desk-v1-retro-findings .desk-v1-stub-inline');
  /0 proposed findings/.test(stub) ? ok(`Retro: findings list reads "${stub}"`) : fail(`Retro list wrong after decisions: ${JSON.stringify(stub)}`);

  // ── Renew term ────────────────────────────────────────────────────────────
  await gotoStop(page, 'launch');
  await page.waitForSelector('[data-renew-term]:not([disabled])', { timeout: 4000 });
  await page.click('[data-renew-term]');
  await page.waitForFunction(() => /Term 2/.test((document.querySelector('[data-launch-term]') || {}).textContent || ''), null, { timeout: 4000 });
  const termInfo = await campOf(page, campA, (c) => ({ index: c.term.index, approvals: (c.approvals || []).length }));
  termInfo.index === 2 && termInfo.approvals >= 1
    ? ok(`Renew term: "${await text(page, '[data-launch-term]')}" with a new approval record (${termInfo.approvals})`)
    : fail(`Renew term wrong: ${JSON.stringify(termInfo)}`);

  // ── How: Suggest cites the confirmed finding, never the rejected one ──────
  await gotoStop(page, 'how');
  await (await openAskSuggestions(page, campA)).locator('[type="submit"]').click();
  await page.waitForSelector('[data-home-suggestion]', { timeout: 4000 });
  const chips = await page.$$eval('[data-home-suggestion] [data-because-finding]', (els) => els.map((e) => e.textContent.trim()));
  const trying = await page.$$eval('[data-home-suggestion] [data-because-trying]', (els) => els.length);
  chips.join() === 'Based on F7 ›' && trying === 1
    ? ok(`What: Suggest shows ${JSON.stringify(chips)} + ${trying} "Trying" — F8 (rejected) and F99 (invented) show no chip`)
    : fail(`What: Based-on chips wrong: ${JSON.stringify(chips)} trying=${trying}`);
  await page.screenshot({ path: resolve(SHOT_DIR, 'r2_13_journey_based_on_1440.png') });
  await page.click('[data-because-finding="F7"]');
  await page.waitForSelector('.desk-v1-project', { timeout: 8000 });
  ok('Based on F7 › opens the project page (Playbook)');

  // ── Delete a never-started Draft (Undo) ──────────────────────────────────
  await page.click('.desk-v1-project-newcamp-btn');
  const campB = await createFromSheet(page, { name: 'Never touched' });
  await page.click(`.desk-v1-project-camp-card[data-campaign-id="${campB}"]`);
  await page.waitForSelector('[data-stop="how"]', { timeout: 8000 }); // ① Brief — never touched
  await page.click('[data-camp-more-btn]');
  await page.waitForSelector('.desk-v1-camp-cardmenu', { timeout: 4000 });
  const menuText = (await page.textContent('.desk-v1-camp-cardmenu').catch(() => '') || '');
  /Delete draft/.test(menuText) && !/Archive/.test(menuText)
    ? ok('never-started Draft: More menu offers Delete draft (not Archive)')
    : fail(`never-started Draft: More menu wrong: ${JSON.stringify(menuText)}`);
  // R2-3b: no confirm sheet for a Draft — the Undo toast is the safety.
  await page.evaluate(() => document.querySelectorAll('#toast-container .toast').forEach((toast) => toast.remove()));
  await page.click('.desk-v1-camp-cardmenu [data-menu-delete-draft]');
  // Ron 2026-10-02: no destructive popup; the header Undo names the delete.
  await page.waitForTimeout(100);
  const toastText = (await page.getAttribute('#desk-v1-undo', 'title')) || '';
  /Deleted/.test(toastText) && (await page.$$('.toast')).length === 0
    ? ok(`Delete: raises no toast; the header Undo reads "${toastText.trim()}"`)
    : fail(`Delete: should be quiet with a header Undo: ${JSON.stringify(toastText)}`);
  (await page.evaluate((id) => !window.DeskV1Fixtures.campaigns.some((c) => c.id === id), campB))
    ? ok('Delete: campaign removed from the fixture')
    : fail('Delete: campaign still present after confirm');
  // Delete navigated to Home synchronously; Undo only restores the fixture.
  await page.click('#desk-v1-undo');
  await page.waitForTimeout(50);
  (await page.evaluate((id) => window.DeskV1Fixtures.campaigns.some((c) => c.id === id), campB))
    ? ok('Undo: campaign restored to the fixture')
    : fail('Undo: campaign was not restored');
  await page.evaluate(() => window.deskV1Nav('project', { projectId: 'engulfing_scanner' }));
  await page.waitForSelector('.desk-v1-project', { timeout: 8000 });
  (await page.$(`.desk-v1-project-camp-card[data-campaign-id="${campB}"]`))
    ? ok('Undo: the never-started Draft is visible on the project page again')
    : fail('Undo: draft card did not reappear on the project page');
  reportUncaught(pageErrors, '[journey]');
  await ctx.close();
}

let browser, exitCode = 1;
try {
  // 768 MB renderer heap: any real Desk screen is far under it, a runaway loop hits it in seconds.
  browser = await chromium.launch({ args: ['--js-flags=--max-old-space-size=768'] });
  await run(browser);
  exitCode = bad === 0 ? 0 : 1;
} catch (e) {
  console.error('journey smoke error:', e);
  exitCode = 1;
} finally {
  if (browser) await browser.close();
}
console.log(exitCode === 0 ? `\nAll checks passed.` : `\nJourney failed (${bad} assertion failures; see harness errors above).`);
process.exit(exitCode);
