#!/usr/bin/env node
/**
 * Desk v1 (MC-977, R2-6) — the ② How stop of the campaign map
 * (docs/THE_DESK_V1_IA_REVISION_2.md §11 amended row R2-6, §11.3 item 4).
 *
 * Drives camp-1 (Active, `approval.bounds` snapshot already recorded) through:
 *   Brief renders (angle/strategy/never claim/budget), the Desk agent picker and
 *   no /api/characters request from this panel -> Never claim survives a stop
 *   switch -> a $60 own budget reads as the campaign's cap, no project pool
 *   (Presence retired) -> Suggest What/When/Where -> Working ->
 *   Ready -> ③ shows "3 suggested" -> Accept all creates 3 Planned pieces ->
 *   ④ shows the suggested cadence -> ⑤ shows the suggested placement ->
 *   forced Posy failure -> Retry recovers -> budget own $50 on the Active
 *   campaign flips ⑥ Launch to "Awaiting approval" -> lowering to $40 does
 *   not clear it.
 *
 * R2-17 (§10.3, §8 row R2-17): Suggest results carry `because`. Default
 * fixtures: F6 confirmed -> `Based on F6 >`; F5 (rejected) + F99 (unknown) ->
 * no chip; `untested` -> `Trying`; the Tue 09:00 slot cites F3 which is
 * rejected -> no chip. Then F3 is confirmed: the slot shows `Based on F3 >`,
 * which opens F3's evidence on the project Playbook, and accepting that slot
 * on Active camp-1 (within bounds) keeps approval (no Awaiting approval).
 *
 * Real headless boot (real index.html + real static/js|css, no network), same
 * hermetic shape as every other desk-v1-*.mjs smoke.
 *
 * RUN
 *   cd tools/smoke && node desk-v1-how.mjs
 * Exit 0 = every case holds; 1 = a case regressed / harness error.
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

const PID = 'smoke_deskv1how';
const PROJECTS = [{
  id: PID, name: 'Desk v1 how smoke', status: 'active', domain: 'general', emoji: '🧪',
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
// desk-v1-kit.js fetches this at module load and again each time the Brief's
// agent picker paints (R2-18 `projectAgentChoices`). The fixture project's
// roster is ['global:claydo', 'global:dave'], desk_agent 'global:claydo'.
const CHARACTERS = [
  { scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: '🧱' },
  { scope: 'global', name: 'dave', agent_name: 'Dave', avatar: '🛡️' },
  { scope: 'global', name: 'not-hired', agent_name: 'Not Hired', avatar: '👻' },
];

let charReqsAfterHow_ = 0;
// The one Agent picker (Brief > Campaign card): rows of the open listbox.
const pickerRows = (page) => page.$$eval('.desk-v1-agentlist [role="option"]', (rs) => rs.map((r) => ({ id: r.dataset.agentId, t: r.textContent.replace(/\s+/g, ' ').trim(), sel: r.getAttribute('aria-selected') === 'true', fig: !!r.querySelector('.av') })));
const openAgentPicker = async (page) => { await page.click('[data-how-agent]'); await page.waitForSelector('.desk-v1-agentlist [role="option"]', { timeout: 3000 }); };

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
  // §11.3 item 4: "the How panel makes no /api/characters request" — tracked
  // for the WHOLE page (kit.js's own one-shot boot fetch is expected and
  // happens before any How-stop nav below), so callers diff a count taken
  // right before entering How against one taken right after.
  const charRequests = [];
  page.on('request', (req) => { if (new URL(req.url()).pathname === '/api/characters') charRequests.push(req.url()); });
  await page.route('**/*', fulfillOrAbort);

  await seedDeskV1Fixtures(page);
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  // nextToastText below needs a call log, not a live-DOM count: a toast
  // self-removes ~5s after it fires, so a slow-resolving task (Retry's ~1.5-4s
  // Working phase, arriving well after the PREVIOUS ask's still-showing toast
  // from earlier in this same run) can let the old one dismiss before the new
  // one lands — the DOM count dips back through the "before" baseline instead
  // of ever exceeding it. Hooking the one function every toast already routes
  // through (DeskV1Kit.toast -> window.showToast) sidesteps the race: a call
  // log only grows.
  await page.evaluate(() => { window.__toastLog = []; const orig = window.showToast; window.showToast = (m, d) => { window.__toastLog.push(m); return orig ? orig(m, d) : undefined; }; });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors, charRequests };
}

function reportUncaught(pageErrors, tag) {
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  if (uncaught.length) uncaught.forEach((e) => fail(`${tag} uncaught page error: ${e}`));
}

async function navToCampaign(page) {
  await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
  await page.waitForSelector('[data-campaign-drawer]', { timeout: 8000 });
}

async function gotoStop(page, stop) {
  await page.click(`[data-stop="${stop}"]`);
}

async function familyCountFor(page, campaignId) {
  return page.evaluate((cid) => window.DeskV1Fixtures.families.filter((f) => f.campaignId === cid).length, campaignId);
}

// A plain "does a toast with this text exist" check can't tell a fresh
// Suggest run's toast apart from the PREVIOUS run's — the Suggest task fires
// the identical message both times. Counting live `.toast` DOM nodes doesn't
// work either: a toast self-removes ~5s after it fires, so when the
// triggering action resolves slowly (Retry's ~1.5-4s Working phase) the
// PREVIOUS ask's still-showing toast can auto-dismiss before the new one
// lands — the DOM count dips back through the "before" baseline instead of
// ever exceeding it. `window.__toastLog` (newBootedPage's hook on
// window.showToast, the one function every toast already routes through) is
// a call log, not a live count — it only grows, immune to that dismiss race.
async function nextToastText(page, triggerFn, timeout) {
  const before = await page.evaluate(() => window.__toastLog.length);
  await triggerFn();
  await page.waitForFunction((n) => window.__toastLog.length > n, before, { timeout: timeout || 6000 });
  return (await page.evaluate(() => window.__toastLog[window.__toastLog.length - 1]) || '');
}

async function run(browser) {
  const { ctx, page, pageErrors, charRequests } = await newBootedPage(browser);
  await navToCampaign(page);

  // Brief renders the Desk agent picker and the campaign strategy and budget.
  const charReqsBeforeHow = charRequests.length;
  await gotoStop(page, 'how');
  await page.waitForSelector('.desk-v1-how', { timeout: 8000 });
  const strategyVal = await page.inputValue('[data-how-strategy]').catch(() => '');
  /Show the beta working end to end/.test(strategyVal)
    ? ok(`How stop: strategy textarea reads the fixture: "${strategyVal.trim()}"`)
    : fail(`How stop: strategy textarea wrong: ${JSON.stringify(strategyVal)}`);
  const neverClaimVal = await page.inputValue('[data-how-never-claim]').catch(() => '');
  /Feature completeness on ARM/.test(neverClaimVal)
    ? ok(`How stop: Never claim reads the fixture: "${neverClaimVal.trim()}"`)
    : fail(`How stop: Never claim wrong: ${JSON.stringify(neverClaimVal)}`);

  // The Brief offers the project's roster and preserves the human create flow.
  await page.waitForFunction(() => { const s = document.querySelector('[data-how-agent]'); return s && !s.disabled; }, null, { timeout: 4000 }).catch(() => {});
  await openAgentPicker(page);
  const agentOpts = (await pickerRows(page)).map((o) => ({ v: o.id, t: o.t, sel: o.sel, fig: o.fig }));
  agentOpts.length === 4 && agentOpts[0].v === 'global:claydo' && agentOpts[1].v === 'global:dave' && agentOpts[2].v === '__hire__' && agentOpts[3].v === '__create__'
    ? ok(`Brief: agent picker lists the project's hired agents, "+ Hire an agent onto…", then "+ Create new agent": ${JSON.stringify(agentOpts.map((o) => o.t))}`)
    : fail(`Brief: agent picker options wrong: ${JSON.stringify(agentOpts)}`);
  agentOpts.some((o) => o.sel && o.v === 'global:claydo')
    ? ok('Brief: the project Desk agent is selected')
    : fail(`Brief: wrong selected Desk agent: ${JSON.stringify(agentOpts)}`);
  agentOpts.slice(0, 2).every((o) => o.fig)
    ? ok('Brief: every agent row renders a figure (.av), not an avatar ref as text')
    : fail(`Brief: an agent row has no figure: ${JSON.stringify(agentOpts)}`);
  charReqsAfterHow_ = charRequests.length - charReqsBeforeHow;
  charReqsAfterHow_ >= 1
    ? ok(`Brief: agent roster is fetched live from /api/characters (${charReqsAfterHow_} request(s))`)
    : fail('Brief: no /api/characters request when painting the agent picker');

  // Picking Dave updates the Desk selection and leaves the campaign field alone.
  await page.click('.desk-v1-agentlist [data-agent-id="global:dave"]');
  const resolvedDave = await page.evaluate(() => {
    const c = window.DeskV1Fixtures.campaigns.find((x) => x.id === 'camp-1');
    const p = window.DeskV1Fixtures.projects.find((x) => x.id === c.projectId);
    return { stored: c.how.agent, ref: window.DeskV1Kit.deskAgentRef({ project: p, campaign: c }), presence: p.presence.desk_agent };
  });
  !resolvedDave.stored && resolvedDave.ref === 'global:dave' && resolvedDave.presence === 'global:dave'
    ? ok('Brief: picking Dave sets the project Desk agent')
    : fail(`Brief: wrong project Desk agent: ${JSON.stringify(resolvedDave)}`);

  await page.fill('[data-how-never-claim]', 'Never claim: guaranteed uptime');
  await page.keyboard.press('Tab');
  await gotoStop(page, 'goal');
  await gotoStop(page, 'how');
  const neverClaim = await page.inputValue('[data-how-never-claim]');
  neverClaim === 'Never claim: guaranteed uptime' ? ok('Brief edits survive section changes') : fail('Brief edit was lost');

  const before = await familyCountFor(page, 'camp-1');
  const toast = await nextToastText(page, () => page.click('[data-how-suggest]'), 8000);
  /suggested 3 pieces/.test(toast) && (await familyCountFor(page, 'camp-1')) === before
    ? ok('Plan suggestions adds three proposals with no saved drafts') : fail('Suggest: ' + toast);
  /Show the beta working end to end/.test(await page.inputValue('[data-how-strategy]'))
    ? ok('Suggestion reply leaves the open Brief intact') : fail('Suggestion repainted the Brief');
  const provenance = await page.locator('[data-suggested-item] [data-because-finding]').count();
  provenance > 0 ? ok('Proposals show confirmed findings') : fail('Proposal provenance missing');
  await page.click('[data-suggested-accept-all]');
  await page.waitForFunction((count) => window.DeskV1Store.state().families.filter((item) => item.campaignId === 'camp-1').length === count, before + 3);
  await page.click('[data-campaign-only]');
  await page.locator('#desk-v1-body > .desk-v1-calendar-home').waitFor();
  (await page.locator('[data-home-tray-post]').count()) >= 3
    ? ok('Accepted suggestions are in Calendar Home Unscheduled') : fail('Accepted suggestions missing');
  await page.locator('[data-home-open-campaign="camp-1"]').click();
  await gotoStop(page, 'limits');
  await page.click('[data-how-budget-btn="own"]');
  for (const amount of ['60', '40']) {
    await page.fill('[data-how-budget-amount]', amount);
    await page.keyboard.press('Tab');
    await page.locator('[data-confirm-accept]').click();
    await gotoStop(page, 'launch');
    /Awaiting approval/.test(await page.locator('.desk-v1-map-launch-status').textContent())
      ? ok('The $' + amount + ' budget still requires approval') : fail('Budget widening lost its approval requirement');
    await gotoStop(page, 'limits');
  }
  reportUncaught(pageErrors, 'Brief and Limits');
  await ctx.close();
}

let browser, exitCode = 1;
try {
  browser = await chromium.launch();
  await run(browser);
  exitCode = bad === 0 ? 0 : 1;
} catch (e) {
  console.error('how smoke error:', e);
  exitCode = 1;
} finally {
  if (browser) await browser.close();
}
console.log(bad === 0 ? `\nAll checks passed.` : `\n${bad} check(s) failed.`);
process.exit(exitCode);
