#!/usr/bin/env node
/**
 * Desk v1 (MC-977, R0 plan T0a) — shell + router smoke, flag ON, fixtures only.
 *
 * WHY THIS EXISTS BEYOND boot-smoke.mjs. The boot smoke does not open the Desk,
 * so it would never catch a v1 regression (the legacy Desk this file used to be
 * contrasted with, and its desk.mjs smoke, were deleted in MC-1179 pass 04):
 *   1. Every pre-registered route (home, campaign, rules, review, calendar,
 *      video, conversations, results) must render SOMETHING when navigated to
 *      directly — a stub file failing to load must show the shell's honest
 *      "not built yet" placeholder, never a blank pane.
 *   2. Back must always read the REAL previous stack entry's title (ticket's
 *      "Home -> campaign -> item with '<parent>' back" requirement), not a
 *      hardcoded label.
 *   3. A1 (docs/desk_v1_r0_plan.md §13): no SVG connector paths on ANY v1
 *      route, in ANY of the three tones (ground rule 5).
 *   4. (ported from the deleted desk.mjs) the sidebar item and the MOBILE drawer
 *      item both read "The Desk" and open the `__desk` workspace. The drawer is a
 *      second, separate list in index.html; a rename once touched only one of
 *      them and only one had a check.
 *   5. A stored `desk_v1: false` (an install that had the old switch off) opens
 *      the same v1 shell: the default/dark tone runs with it, the others with true.
 *
 * Real headless boot (real index.html + real static/js|css, no network), same
 * hermetic shape as desk-v1-review.mjs.
 *
 * RUN
 *   cd tools/smoke && node desk-v1-harness.mjs
 * Exit 0 = every route + Back + the A1 check hold in all three tones; 1 = a
 * case regressed / harness error.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';

const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));

const PID = 'smoke_deskv1';
const PROJECTS = [{
  id: PID, name: 'Desk v1 smoke', status: 'active', domain: 'general', emoji: '🧪',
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

// The 8 pre-registered routes (desk-v1-shell.js ROUTES) — home and campaign
// are reached through real navigation below; the rest are item-level surfaces
// normally reached FROM a campaign, so they are entered directly via
// `deskV1Nav`, which is exactly how a later ticket's own UI will reach them.
// R2-3b retired the 'rules' route and its popover (T5's "Raise budget…" now
// opens the ② How stop), so there is nothing left to exclude here.
//
// T2 (§2, §8): 'calendar', 'conversations' and 'results' stopped being real
// pushed routes — `deskV1Nav` now resolves them to an IN-PLACE panel switch
// on the current `campaign` stack entry (desk-v1-shell.js's PANEL_ALIASES),
// so they never get their own crumb/back stub. They keep their own loop
// below (PANEL_ALIAS_ROUTES); ITEM_ROUTES now covers only the routes that
// still push a real stack entry.
const ITEM_ROUTES = ['review', 'video'];
const PANEL_ALIAS_ROUTES = ['results'];
// R2-3: the tab strip is now the six-stop map — 'results' lands on ① Goal
// and 'calendar' lands on ④ When (desk-v1-shell.js's PANEL_ALIASES).
// R2-3b: 'conversations' is no longer a campaign panel — it routes to
// Engagement filtered to the campaign, checked separately below.
const PANEL_ALIAS_STOP = { results: 'goal' };
const TONES = [
  // `deskV1Stored` is what /api/config reports for the retired `desk_v1` key.
  { name: 'default/dark', ls: {}, deskV1Stored: false },
  { name: 'tone-warm', ls: { mc_tone: 'warm' }, deskV1Stored: true },
  { name: 'tone-editorial', ls: { mc_tone: 'editorial' }, deskV1Stored: true },
];
let deskV1Stored = true;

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
  if (path === '/api/config') return J({ desk_v1: deskV1Stored, user_timezone: '' });
  if (path === '/api/characters') return J([]);
  return route.abort();
}

async function runTone(browser, tone) {
  deskV1Stored = tone.deskV1Stored;
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 } });
  const page = await ctx.newPage();
  await page.addInitScript((ls) => {
    try { for (const k of Object.keys(ls)) localStorage.setItem(k, ls[k]); } catch (e) {}
  }, tone.ls);
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', fulfillOrAbort);

  await seedDeskV1Fixtures(page);

  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card', { timeout: 15000 });
  if (pageErrors.length) { pageErrors.forEach((e) => fail(`[${tone.name}] uncaught page error during boot: ${e}`)); await ctx.close(); return; }
  ok(`[${tone.name}] app booted clean (stored desk_v1=${tone.deskV1Stored})`);

  // Two nav lists, two assertions (see header, item 4).
  const sideLabel = await page.textContent('.sidebar-item[data-nav="social"] .si-label');
  if ((sideLabel || '').trim() === 'The Desk') ok(`[${tone.name}] sidebar reads "The Desk"`);
  else fail(`[${tone.name}] sidebar label is ${JSON.stringify(sideLabel)}, expected "The Desk"`);
  const drawerLabel = await page.textContent('.mobile-drawer-item[data-nav="social"] .mdi-label');
  if ((drawerLabel || '').trim() === 'The Desk') ok(`[${tone.name}] mobile drawer reads "The Desk" too`);
  else fail(`[${tone.name}] mobile drawer label is ${JSON.stringify(drawerLabel)}, expected "The Desk"`);

  await page.click('.sidebar-item[data-nav="social"]');
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  ok(`[${tone.name}] the Desk opens the v1 shell whatever desk_v1 is stored as (${tone.deskV1Stored})`);

  const legacyTabs = await page.$('#desk-tabs .desk-tab');
  if (!legacyTabs) ok(`[${tone.name}] no legacy #desk-tabs rendered alongside v1`);
  else fail(`[${tone.name}] legacy desk-tabs rendered (the legacy Desk was deleted)`);

  // ── Home: root of the stack, no Back ─────────────────────────────────────
  // IA1 (docs/THE_DESK_V1_IA_REVISION.md §5 row IA1): Home's crumb label
  // renamed 'Home' -> 'Desk' when IA1 replaced Home's campaign grid with
  // project cards (§1's hierarchy: Home -> project -> campaign).
  const homeTitle = await page.textContent('.desk-v1-crumb-title');
  const homeBack = await page.$('.desk-v1-back');
  if ((homeTitle || '').trim() === 'Desk' && !homeBack) {
    ok(`[${tone.name}] Home is the stack root: no Back button`);
  } else {
    fail(`[${tone.name}] Home crumb wrong: title=${JSON.stringify(homeTitle)}, hasBack=${!!homeBack}`);
  }
  await page.locator('[data-home-route="campaigns"]').click();
  // R2-2c (Dave's review pass 4, §2's one-row header): Home now folds
  // Engagement + Settings into this SAME shared slot instead of its own
  // second header row — so unlike every other route, Home's crumb-tools is
  // deliberately non-empty.
  const homeToolsBtns = await page.$$eval('#desk-v1-crumb-tools button', (els) => els.map((e) => e.className));
  if (homeToolsBtns.some((c) => /desk-v1-home-engagement-btn/.test(c)) && homeToolsBtns.some((c) => /desk-v1-home-newcamp-page-btn/.test(c))) {
    ok(`[${tone.name}] Home: #desk-v1-crumb-tools carries Engagement + New campaign (one-row crumb, R2-2c/2e)`);
  } else {
    fail(`[${tone.name}] Home: #desk-v1-crumb-tools missing Engagement/New campaign: ${JSON.stringify(homeToolsBtns)}`);
  }
  // IA1 replaced Home's direct campaign links with project cards (one per
  // project with a presence) — the fixture campaign camp-1 now sits under
  // the 'clayrune' project card, not a bare link on Home itself.
  const homeProjectCard = await page.$('.desk-v1-home-block[data-project-id="clayrune"]');
  if (homeProjectCard) ok(`[${tone.name}] Home renders the fixture project as a block`);
  else fail(`[${tone.name}] Home did not render the fixture campaign`);

  // ── Home -> project -> campaign: skeleton's 5 slots + Back reads the real
  // previous stack entry at each hop (IA1: an extra project layer sits
  // between Home and campaign now). ───────────────────────────────────────
  await page.click('.desk-v1-home-block-name[data-project-id="clayrune"]');
  await page.waitForSelector('.desk-v1-project', { timeout: 8000 });
  const projTitle = (await page.textContent('.desk-v1-crumb-title').catch(() => '') || '').trim();
  const projBack = (await page.textContent('.desk-v1-back').catch(() => '') || '').trim();
  if (projTitle === 'Clayrune' && projBack.includes('Campaign table')) {
    ok(`[${tone.name}] project page: title "${projTitle}", Back reads "${projBack}"`);
  } else {
    fail(`[${tone.name}] project page crumb wrong: title=${JSON.stringify(projTitle)}, back=${JSON.stringify(projBack)}`);
  }
  await page.click('.desk-v1-project-camp-card[data-campaign-id="camp-1"]');
  await page.waitForSelector('[data-campaign-drawer]', { timeout: 8000 });
  const campSlots = await page.$$eval(
    '[data-campaign-section]',
    els => els.length);
  if (campSlots === 9) ok(`[${tone.name}] campaign shows the 9 campaign drawer sections`);
  else fail(`[${tone.name}] expected 9 campaign drawer sections, got ${campSlots}`);
  const campBack = await page.textContent('.desk-v1-back').catch(() => null);
  const campTitle = await page.textContent('.desk-v1-crumb-title');
  // IA1: campaign's real parent is now the project page (Back reads the
  // ACTUAL previous stack entry, per _renderCrumb — "Clayrune", not "Home").
  if ((campBack || '').includes('Clayrune') && (campTitle || '').includes('Windows beta testers')) {
    ok(`[${tone.name}] campaign Back reads "${campBack.trim()}", title is the real campaign name`);
  } else {
    fail(`[${tone.name}] campaign crumb wrong: back=${JSON.stringify(campBack)}, title=${JSON.stringify(campTitle)}`);
  }
  // T2a (frame 12a): the name is not duplicated in the summary — it's
  // already the crumb title above — so resolve against the goal text
  // instead, which IS rendered there.
  const summaryText = await page.textContent('[data-campaign-preview="goal"]');
  if ((summaryText || '').includes('tester signups')) ok(`[${tone.name}] summary slot resolves the fixture campaign`);
  else fail(`[${tone.name}] summary slot did not resolve the campaign: ${JSON.stringify(summaryText)}`);
  const campToolsEmpty = await page.$eval('#desk-v1-crumb-tools', (el) => el.children.length === 0).catch(() => null);
  if (campToolsEmpty) ok(`[${tone.name}] campaign: #desk-v1-crumb-tools stays empty (one-row crumb)`);
  else fail(`[${tone.name}] campaign: #desk-v1-crumb-tools is not empty: ${JSON.stringify(campToolsEmpty)}`);

  // Dave's review (T2a pass 2/4): app.css's .agent-line is styled for
  // terminal-style agent transcripts (JetBrains Mono) — every Desk v1
  // caller that reuses it (kit's Posy box, T7's Results read) is product
  // copy, not a log line, so desk-v1.css's `.desk-v1-shell .agent-line`
  // rule must win. Checked once, here, rather than per-surface.
  const posyLineFont = await page.$eval('.desk-v1-shell .agent-line', (el) => getComputedStyle(el).fontFamily).catch(() => null);
  if (posyLineFont && !/mono/i.test(posyLineFont)) ok(`[${tone.name}] Desk v1 .agent-line uses the body font, not monospace: "${posyLineFont}"`);
  else fail(`[${tone.name}] Desk v1 .agent-line font-family: ${JSON.stringify(posyLineFont)}`);

  // Back from campaign returns to the project page, then Home (IA1's extra
  // hierarchy layer — two hops, not one).
  await page.click('.desk-v1-back');
  await page.waitForFunction(() => (document.querySelector('.desk-v1-crumb-title') || {}).textContent === 'Clayrune', null, { timeout: 5000 });
  ok(`[${tone.name}] Back from campaign lands on the project page`);
  await page.click('.desk-v1-back');
  await page.waitForFunction(() => (document.querySelector('.desk-v1-crumb-title') || {}).textContent === 'Campaign table', null, { timeout: 5000 });
  ok(`[${tone.name}] Back from the project page lands on the campaign table`);

  await page.click('.desk-v1-back'); // Campaign table -> Calendar Home

  // ── Every item-level route: reached from the campaign that is its declared
  // parent (ROUTES[route].parent === 'campaign' in desk-v1-shell.js) — the
  // real "Home -> campaign -> item" stack the ticket specifies, not a bare
  // jump from Home. The shell builds Back from the ACTUAL previous stack
  // entry, not the route table's parent field, so skipping the campaign hop
  // here would assert a stack no real caller ever produces. ──
  for (const route of ITEM_ROUTES) {
    await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
    await page.waitForTimeout(30);
    await page.evaluate((r) => window.deskV1Nav(r, { campaignId: 'camp-1' }), route);
    await page.waitForTimeout(30);
    const title = (await page.textContent('.desk-v1-crumb-title').catch(() => '') || '').trim();
    const bodyText = await page.textContent('#desk-v1-body').catch(() => '');
    const notBuilt = /is not built yet/.test(bodyText || '');
    if (route === 'review') {
      // T3 shell polish: review's own crumb-title is intentionally empty —
      // its doc label/count + controls render into the shell's
      // #desk-v1-crumb-tools slot instead (frame 12b's one row). See the
      // ROUTES.review comment in desk-v1-shell.js.
      const toolsText = (await page.textContent('#desk-v1-crumb-tools').catch(() => '') || '');
      if (title === '' && /to review/.test(toolsText) && !notBuilt) {
        ok(`[${tone.name}] route "review" renders its own stub, crumb-title intentionally empty, doc label/count lives in #desk-v1-crumb-tools`);
      } else {
        fail(`[${tone.name}] route "review" did not render correctly: title=${JSON.stringify(title)}, toolsText=${JSON.stringify(toolsText)}, fellBackToShellStub=${notBuilt}`);
      }
    } else if (title.toLowerCase() === route && !notBuilt) {
      ok(`[${tone.name}] route "${route}" renders its own stub (not the shell's fallback)`);
      const toolsEmpty = await page.$eval('#desk-v1-crumb-tools', (el) => el.children.length === 0).catch(() => null);
      if (toolsEmpty) ok(`[${tone.name}] route "${route}": #desk-v1-crumb-tools stays empty (one-row crumb)`);
      else fail(`[${tone.name}] route "${route}": #desk-v1-crumb-tools is not empty: ${JSON.stringify(toolsEmpty)}`);
    } else {
      fail(`[${tone.name}] route "${route}" did not render correctly: title=${JSON.stringify(title)}, fellBackToShellStub=${notBuilt}`);
    }
    const back = (await page.textContent('.desk-v1-back').catch(() => '') || '').trim();
    if (back.includes('Windows beta testers')) {
      ok(`[${tone.name}] "${route}" Back reads "${back}"`);
    } else {
      fail(`[${tone.name}] "${route}" Back wrong: ${JSON.stringify(back)}`);
    }
    await page.click('.desk-v1-back'); // item -> campaign
    await page.waitForTimeout(30);
    await page.click('.desk-v1-back'); // campaign -> home, reset for the next route
    await page.waitForTimeout(30);
  }

  // ── T2 (§2, §8): 'calendar' / 'conversations' / 'results' are panel
  // aliases now, not pushed routes — `deskV1Nav` must land on the SAME
  // `campaign` stack entry (crumb title stays the campaign name, Back skips
  // straight to Home in one hop) with the matching tab selected, never a
  // "‹ <campaign>" item stub. ──────────────────────────────────────────────
  for (const route of PANEL_ALIAS_ROUTES) {
    await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
    await page.waitForTimeout(30);
    await page.evaluate((r) => window.deskV1Nav(r, { campaignId: 'camp-1' }), route);
    await page.waitForTimeout(30);
    const title = (await page.textContent('.desk-v1-crumb-title').catch(() => '') || '').trim();
    if (title === 'Windows beta testers') {
      ok(`[${tone.name}] alias "${route}" stays on the campaign page (crumb title unchanged)`);
    } else {
      fail(`[${tone.name}] alias "${route}" changed the crumb title: ${JSON.stringify(title)}`);
    }
    // 'calendar'/'results' land on a real stop button, "here" state.
    {
      const stop = PANEL_ALIAS_STOP[route];
      const stopSelected = await page.$eval(`[data-stop="${stop}"]`, (el) => el.getAttribute('aria-expanded') === 'true').catch(() => false);
      if (stopSelected) {
        ok(`[${tone.name}] alias "${route}" selects the "${stop}" stop`);
      } else {
        fail(`[${tone.name}] alias "${route}" did not select the "${stop}" stop`);
      }
    }
    const back = (await page.textContent('.desk-v1-back').catch(() => '') || '').trim();
    // This loop pushes 'campaign' directly onto whatever's on top of the
    // stack (home, at this point) via deskV1Nav, bypassing the project page
    // real callers go through — so campaign's real previous entry here is
    // still Home ('Desk', IA1's renamed label), one hop, no item pushed.
    if (back.includes('Desk') && !back.includes('Windows beta testers')) {
      ok(`[${tone.name}] alias "${route}" Back reads "${back}" (one hop, no item entry pushed)`);
    } else {
      fail(`[${tone.name}] alias "${route}" Back wrong: ${JSON.stringify(back)}`);
    }
    await page.click('.desk-v1-back'); // campaign (with panel) -> home, reset for the next route
    await page.waitForTimeout(30);
  }

  // ── R2-3b: 'conversations' is not a campaign panel any more — the old deep
  // link navigates to Engagement filtered to that campaign (a pushed route,
  // so Back returns to the campaign page), and the campaign page itself has
  // no Conversations tab. The 'rules' route and popover are retired: nothing
  // on the campaign page offers a rules trigger. ─────────────────────────────
  await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
  await page.waitForTimeout(30);
  const hasConvTab = await page.$('[data-campaign-drawer] [data-stop="conversations"], [data-campaign-drawer] [data-tab="conversations"]');
  if (!hasConvTab) ok(`[${tone.name}] campaign page has no Conversations tab/stop`);
  else fail(`[${tone.name}] campaign page still has a Conversations tab/stop`);
  const hasRulesTrigger = await page.$('[data-campaign-drawer] [data-rules-edit], [data-campaign-drawer] .desk-v1-camp-rule-chip');
  if (!hasRulesTrigger) ok(`[${tone.name}] campaign page has no rules popover trigger or rule chips`);
  else fail(`[${tone.name}] campaign page still has a rules trigger/chip`);
  await page.evaluate(() => window.deskV1Nav('conversations', { campaignId: 'camp-1' }));
  await page.waitForTimeout(60);
  const convTitle = (await page.textContent('.desk-v1-crumb-title').catch(() => '') || '').trim();
  const convShown = await page.$('.desk-v1-conv-layout, .desk-v1-conversations, .desk-v1-conv-empty');
  const convBack = (await page.textContent('.desk-v1-back').catch(() => '') || '').trim();
  if (convTitle === 'Engagement' && convShown && convBack.includes('Windows beta testers')) {
    ok(`[${tone.name}] old "conversations" deep link lands on Engagement filtered to the campaign; Back reads "${convBack}"`);
  } else {
    fail(`[${tone.name}] "conversations" deep link wrong: title=${JSON.stringify(convTitle)}, conversationsShown=${!!convShown}, back=${JSON.stringify(convBack)}`);
  }
  await page.click('.desk-v1-back'); // engagement -> campaign
  await page.waitForTimeout(30);
  await page.click('.desk-v1-back'); // campaign -> home, reset for the A1 sweep below
  await page.waitForTimeout(30);

  // ── A1: no SVG connector paths on ANY v1 route, in this tone ─────────────
  // Re-visit every route (home already current after the loop's last Back)
  // and check the whole modal, not just the body, so a connector added to the
  // crumb or a future header would still be caught.
  const routesToCheck = ['home', 'campaign', ...ITEM_ROUTES, ...PANEL_ALIAS_ROUTES];
  let svgFound = 0;
  for (const route of routesToCheck) {
    if (route === 'home') await page.evaluate(() => { while (true) { const btn = document.querySelector('.desk-v1-back'); if (!btn) break; btn.click(); } });
    else await page.evaluate((r) => window.deskV1Nav(r, { campaignId: 'camp-1' }), route);
    await page.waitForTimeout(20);
    // Connector graphs, not icons: a glyph-sized SVG (32px or less) is exempt, as
    // in desk-v1-exit-sweeps.mjs.
    svgFound += await page.$$eval('.modal-window[data-modal-id="__desk"] svg path', els => els.filter((p) => {
      const r = p.ownerSVGElement.getBoundingClientRect();
      return r.width > 32 || r.height > 32;
    }).length);
  }
  if (svgFound === 0) ok(`[${tone.name}] A1 holds: no SVG connector paths on any of the ${routesToCheck.length} v1 routes`);
  else fail(`[${tone.name}] A1 violated: ${svgFound} SVG <path> element(s) found across v1 routes`);

  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  if (uncaught.length) uncaught.forEach((e) => fail(`[${tone.name}] uncaught page error: ${e}`));

  await ctx.close();
}

let browser, exitCode = 1;
try {
  browser = await chromium.launch();
  for (const tone of TONES) await runTone(browser, tone);
  exitCode = bad ? 1 : 0;
} catch (e) {
  console.error('❌ FAIL — smoke harness error: ' + (e && e.message ? e.message : e));
  exitCode = 1;
} finally {
  if (browser) await browser.close();
}

console.log(bad
  ? `\n❌ FAIL — ${bad} Desk v1 check(s) regressed.`
  : '\n✅ PASS — Desk v1 shell: every route renders its stub, Back always names the real parent, A1 holds in all three tones.');
process.exit(exitCode);
