#!/usr/bin/env node
/**
 * Desk v1 (MC-1021 R1-W S2) — Campaign shell + Brief + Launch against a fake
 * server, `desk_v1_live` ON, plus the flag-OFF contract.
 *
 * The approval the publisher checks is written by the SERVER, only on a human
 * action, so what is under test here is which requests the browser makes:
 *   1. Start          -> the Brief bounds are PATCHed (never `state`, `approval`,
 *                        `approvals` or `startedAt`), then POST .../start with the
 *                        policy record; the campaign takes the SERVER's term and
 *                        approval; no Undo is offered. A refusal rolls it back.
 *   2. Pause / Resume -> PATCH {state}; a refused Resume rolls back and toasts the
 *                        server's reason.
 *   3. Brief edit     -> a widening (posts a week up) on a started campaign asks,
 *                        then PATCHes plan + how; a refused save rolls it back.
 *   4. Approve        -> Launch shows "Awaiting approval" with an Approve button;
 *                        it saves the bounds then POSTs .../approve and takes the
 *                        server's approval.
 *   5. Renew          -> POST .../renew; the server's term replaces the local one.
 *   6. Flag OFF       -> Start, Pause, Resume and a Brief edit make 0 /api/desk/*
 *                        requests (and no passcode prompt).
 *   7. Human proof    -> (MC-995) Start / Approve / Renew each open the shared
 *                        passcode modal and send the passcode in the POST body; a
 *                        wrong one shows the server's error in the modal and
 *                        changes nothing; Cancel rolls the action back.
 *
 * RUN   cd tools/smoke && node desk-v1-live-campaign.mjs
 */
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures, installDemoFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';

const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };

// The server's own approval record, with values the browser could not have made
// up (the hash, the dates) so "took the server's answer" is checkable.
const SRV_APPROVAL = (bounds, term) => ({ bounds, bounds_hash: 'srv-hash-' + term, at: '2031-02-03T04:05:06Z', by: 'human', term });

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const campaigns = fx.campaigns.map((c) => JSON.parse(JSON.stringify(c)));
  // camp-4: a long-horizon campaign whose term has ended, so Renew is open.
  const long = campaigns.find((c) => c.id === 'camp-4');
  long.goal = { ...long.goal, horizon: 'long', deadline: '2031-12-31' };
  long.term = { index: 1, starts: '2020-01-01', ends: '2020-03-01', post_cap: null };
  // A campaign that ran a term was approved to run it; a plain Renew assumes that approval
  // (the legacy one with none is desk-v1-autopilot-followups.mjs's scenario 13).
  long.approval = SRV_APPROVAL(boundsOf(long), 1); long.approvals = [long.approval];
  // camp-2 (proposed) is made startable: its goal needs a target and a source.
  const prop = campaigns.find((c) => c.id === 'camp-2');
  prop.goal = { current: 0, metric: 'signups', target: 10, source: 'manual', baseline: 0, unit: 'signups', horizon: 'short', deadline: '2026-10-20' };
  // `refusedProof`: the POSTs that reached the three approval routes with a wrong
  // or missing passcode (kept out of `log` so "the POST" below is the accepted one).
  const srv = { log: [], next: {}, campaigns, fx, refusedProof: [] };
  srv.workspace = () => ({ ...workspaceFromFixtures(fx), projects, campaigns: campaigns.map((c) => JSON.parse(JSON.stringify(c))) });
  return srv;
}

// MC-995: the fake server's idea of the dashboard passcode.
const PASSCODE = 'smoke-pass';
// Types into the shared passcode modal (human-proof-modal.js) and submits.
const enterPasscode = async (page, code) => {
  await page.waitForSelector('[id^="hp-passcode-"]', { timeout: 8000 });
  await page.fill('[id^="hp-passcode-"]', code);
  await page.press('[id^="hp-passcode-"]', 'Enter');
};

const boundsOf = (c) => ({ accounts: c.plan.accounts, cadence: c.plan.cadence, end: c.plan.end, term: c.term || {}, budget: (c.how && c.how.budget) || {} });

async function newPage(browser, { live, srv, now = '2026-10-01T12:00:00Z' }) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 } });
  const page = await ctx.newPage();
  // Existing success cases use October fixtures. Freeze their clock so Resume
  // reaches the fake API instead of refusing an expired plan before the PATCH.
  await page.clock.setFixedTime(new Date(now));
  if (!live) await installDemoFixtures(page);   // demo mode is the harness's: the page ships no fixtures (S10)
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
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
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: live, user_timezone: '' });
    if (path === '/api/characters') return J([{ name: 'claydo', scope: 'global', agent_name: 'Claydo', avatar: '' }, { name: 'posy', scope: 'global', agent_name: 'Posy', avatar: '' }]);
    if (path === '/api/local-auth/status') return J({ configured: true });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch (_) { /* no body */ }
    if (method === 'POST' && /^\/api\/desk\/campaigns\/[^/]+\/(start|approve|renew)$/.test(path)
        && !(body && body.passcode === PASSCODE)) {
      srv.refusedProof.push({ path, body });
      return J({ error: 'bad_passcode' }, 403);
    }
    srv.log.push({ method, path, search: url.search, body });
    const key = `${method} ${path}`;
    const refuse = Object.keys(srv.next).find((k) => key === k || key.startsWith(k));
    if (refuse) { const msg = srv.next[refuse]; delete srv.next[refuse]; return J({ error: msg }, 409); }
    if (path === '/api/desk/workspace') return J(srv.workspace());
    let m = path.match(/^\/api\/desk\/campaigns\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const c = srv.campaigns.find((x) => x.id === m[1]);
      if (!c) return J({ error: 'campaign not found' }, 404);
      Object.assign(c, body);
      // MC-1125: a fixture-selected authoritative term returned on plan saves.
      // Backend derivation itself is covered against the real API in pytest.
      if (body.plan && srv.termOnPlanSave) c.term = { ...srv.termOnPlanSave };
      return J(c);
    }
    m = path.match(/^\/api\/desk\/campaigns\/([^/]+)\/(start|approve|renew)$/);
    if (m && method === 'POST') {
      const c = srv.campaigns.find((x) => x.id === m[1]);
      if (!c) return J({ error: 'campaign not found' }, 404);
      if (m[2] === 'start') {
        c.state = 'active'; c.startedAt = '2031-02-03T04:05:06Z';
        c.term = { index: 1, starts: '2031-02-03', ends: (c.plan.end && c.plan.end.date) || null, post_cap: null };
        c.policyRecord = body && body.policy_record;
        c.approval = SRV_APPROVAL(boundsOf(c), 1); c.approvals = [c.approval];
      } else if (m[2] === 'approve') {
        c.approval = SRV_APPROVAL(boundsOf(c), (c.term && c.term.index) || 1); c.approvals = (c.approvals || []).concat([c.approval]);
      } else {
        c.term = { index: (c.term.index || 1) + 1, starts: '2020-03-01', ends: '2020-05-30', post_cap: null };
        c.terms = [c.term]; c.approval = SRV_APPROVAL(boundsOf(c), c.term.index); c.approvals = [c.approval];
      }
      return J(c);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors };
}

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 8000 });
const calls = (srv, method, pathRe) => srv.log.filter((r) => r.method === method && pathRe.test(r.path));
const camp = (page, id) => page.evaluate((cid) => JSON.parse(JSON.stringify(window.DeskV1Store.state().campaigns.find((c) => c.id === cid))), id);
const openLaunch = async (page, id) => {
  await page.evaluate((cid) => window.deskV1Nav('campaign', { campaignId: cid }), id);
  await settle(page, () => !!document.querySelector('[data-campaign-drawer]'));
  await page.evaluate((cid) => window.deskV1GotoCampaignPanel('launch', { campaignId: cid }), id);
  await settle(page, () => !!document.querySelector('[data-ap]'));
};
const openLimits = async (page, id) => {
  await page.evaluate((cid) => window.deskV1Nav('campaign', { campaignId: cid }), id);
  await settle(page, () => !!document.querySelector('[data-campaign-drawer]'));
  await page.evaluate((cid) => window.deskV1GotoCampaignPanel('limits', { campaignId: cid }), id);
  await settle(page, () => !!document.querySelector('[data-how-limit="per_week"]'));
};
// "No Undo offered" = no Undo button on any toast. (The Desk header's Undo is always on screen.)
const noUndo = (page) => page.evaluate(() => !document.querySelector('.toast .toast-btn'));

// ── 1: no Start ────────────────────────────────────────────────────────────
// Start and Approve are gone: a campaign that has not started shows the
// Autopilot switch, off, and sends nothing. Activation (passcode, wrong
// passcode, Cancel) is desk-v1-autopilot.mjs's.
async function noStart(browser) {
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, { live: true, srv });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(page, 'camp-2');
  const seen = await page.evaluate(() => ({
    state: document.querySelector('[data-ap-state]').dataset.apState,
    old: document.querySelectorAll('[data-map-start-btn], [data-approve-bounds]').length,
    preview: !!document.querySelector('[data-ap-preview]'),
  }));
  (seen.state === 'off' && seen.old === 0 && seen.preview)
    ? ok('a campaign that never started shows Autopilot off, with Preview and no Start or Approve') : fail('block: ' + JSON.stringify(seen));
  const writes = srv.log.filter((r) => r.method !== 'GET' && !/\/chat(\/read)?$/.test(r.path));
  writes.length === 0 ? ok('opening it writes nothing') : fail('writes on open: ' + JSON.stringify(writes));
  const real = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  real.length ? real.forEach((e) => fail('page error: ' + e)) : ok('no uncaught page errors');
  await ctx.close();
}

// ── 2: pause / resume ──────────────────────────────────────────────────────
async function pauseResume(browser) {
  const srv = makeServer();
  srv.campaigns.find((c) => c.id === 'camp-1').startedAt = '2026-09-01T00:00:00Z';
  const { ctx, page } = await newPage(browser, { live: true, srv });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(page, 'camp-1');

  await page.click('[data-pause-btn]');
  await settle(page, () => !!document.querySelector('[data-resume-btn]'));
  const p = calls(srv, 'PATCH', /^\/api\/desk\/campaigns\/camp-1$/);
  (p.length === 1 && JSON.stringify(p[0].body) === '{"state":"paused"}' && p[0].search === '?shape=v1')
    ? ok('Pause is one PATCH {state:"paused"}') : fail('pause calls: ' + JSON.stringify(p));

  srv.next['PATCH /api/desk/campaigns/camp-1'] = 'no human approval on file';
  await page.click('[data-resume-btn]');
  await page.click('[data-confirm-accept]');
  await settle(page, () => /was not saved: no human approval on file/.test(document.body.innerText));
  const still = await camp(page, 'camp-1');
  still.state === 'paused' ? ok("a refused Resume rolls back to paused and shows the server's reason") : fail('state after refused resume: ' + still.state);

  await page.evaluate(() => window.deskV1Render());
  await settle(page, () => !!document.querySelector('[data-resume-btn]'));
  await page.click('[data-resume-btn]');
  await page.click('[data-confirm-accept]');
  await settle(page, () => !!document.querySelector('[data-pause-btn]'));
  const r = calls(srv, 'PATCH', /^\/api\/desk\/campaigns\/camp-1$/).pop();
  JSON.stringify(r.body) === '{"state":"active"}' ? ok('Resume is one PATCH {state:"active"}') : fail('resume body: ' + JSON.stringify(r.body));
  await ctx.close();
}

// ── 3: Limits edits ───────────────────────────────────────────────────────
// With Autopilot off a raise holds no grant, so it saves like any edit.
async function limitEdits(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, { live: true, srv });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLimits(page, 'camp-1');
  const before = (await camp(page, 'camp-1')).plan.cadence.per_week;

  // A refused save of a NARROWING edit rolls the field back.
  srv.next['PATCH /api/desk/campaigns/camp-1'] = 'store locked';
  await page.fill('[data-how-limit="per_week"]', String(before - 1));
  await page.press('[data-how-limit="per_week"]', 'Tab');
  await settle(page, () => /was not saved: store locked/.test(document.body.innerText));
  const rolled = (await camp(page, 'camp-1')).plan.cadence.per_week;
  rolled === before ? ok('a refused Brief save puts the old value back and says why') : fail(`per_week after refusal: ${rolled} (was ${before})`);

  srv.log.length = 0;
  await page.fill('[data-how-limit="per_week"]', String(before + 4));
  await page.press('[data-how-limit="per_week"]', 'Tab');
  await page.waitForTimeout(300);
  const patch = calls(srv, 'PATCH', /^\/api\/desk\/campaigns\/camp-1$/)[0];
  (patch && patch.body.plan && patch.body.plan.cadence.per_week === before + 4 && 'how' in patch.body && !('approval' in patch.body))
    ? ok('a raise with Autopilot off PATCHes plan + how at once (and no approval)') : fail('raise PATCH: ' + JSON.stringify(patch && patch.body && Object.keys(patch.body)));
  calls(srv, 'POST', /\/(approve|start)$/).length === 0 ? ok('nothing is approved or started by an edit') : fail('an edit called approve or start');
  await ctx.close();
}

// ── 5: renew ───────────────────────────────────────────────────────────────
async function renew(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, { live: true, srv });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(page, 'camp-4');
  await page.click('[data-renew-term]');
  await enterPasscode(page, PASSCODE);
  await settle(page, () => (window.DeskV1Store.state().campaigns.find((c) => c.id === 'camp-4').approval || {}).bounds_hash === 'srv-hash-2');
  const post = calls(srv, 'POST', /^\/api\/desk\/campaigns\/camp-4\/renew$/);
  post.length === 1 ? ok('Renew POSTs /renew once') : fail('renew calls: ' + JSON.stringify(post));
  const c = await camp(page, 'camp-4');
  (c.term.ends === '2020-05-30' && c.approval.bounds_hash === 'srv-hash-2')
    ? ok("the campaign takes the server's next term and approval") : fail('after renew: ' + JSON.stringify({ t: c.term, a: c.approval && c.approval.bounds_hash }));
  await ctx.close();
}

// MC-1125: the real Brief edit -> Launch approval path with a stale browser
// term, and a short-horizon campaign's formerly missing Renew action.
async function shortTermRecovery(browser) {
  const srv = makeServer();
  const serverCamp = srv.campaigns.find((c) => c.id === 'camp-1');
  serverCamp.goal = { current: 0, horizon: 'short' };
  serverCamp.plan.end.date = '2026-10-28';
  serverCamp.term = { index: 1, starts: '2026-10-15', ends: '2026-10-28', post_cap: null };
  serverCamp.approval = SRV_APPROVAL(JSON.parse(JSON.stringify(boundsOf(serverCamp))), 1);
  const { ctx, page } = await newPage(browser, { live: true, srv, now: '2026-10-29T12:00:00Z' });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(page, 'camp-1');
  // Its plan end has passed too, so Renew would change nothing: Launch names the end-date fix instead
  // (covered at 1440 and 390 by desk-v1-campaign-ended.mjs).
  ((await page.locator('[data-renew-term]').count()) === 0 && (await page.locator('[data-extend-end-date]').count()) === 1)
    ? ok('a short campaign whose plan end passed offers Extend end date, not Renew term') : fail('ended short campaign: renew/extend buttons wrong');

  // The server has changed since this tab loaded, just as in Ron's incident.
  serverCamp.term.ends = '2026-11-05';
  srv.termOnPlanSave = { ...serverCamp.term, ends: '2026-11-28' };
  await openLimits(page, 'camp-1');
  srv.log.length = 0;
  await page.fill('[data-how-limit="end_date"]', '2026-11-28');
  await page.press('[data-how-limit="end_date"]', 'Tab');
  await settle(page, () => window.DeskV1Store.state().campaigns.find((c) => c.id === 'camp-1').term?.ends === '2026-11-28');
  const saves = calls(srv, 'PATCH', /^\/api\/desk\/campaigns\/camp-1$/);
  (saves.length === 1 && saves[0].body.plan.end.date === '2026-11-28' && !('term' in saves[0].body))
    ? ok('Brief end-date edit omits the stale term and adopts the server one') : fail('end-date saves: ' + JSON.stringify(saves));
  await ctx.close();
}

// ── 7: human proof (MC-995) on Renew ──────────────────────────────────────
async function humanProof(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, { live: true, srv });
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(page, 'camp-4');
  const serverTerm = () => srv.campaigns.find((c) => c.id === 'camp-4').term.index;
  const first = serverTerm();

  // A wrong passcode: the modal stays open with the server's error, the server
  // changed nothing, and a retry with the right one then goes through.
  await page.click('[data-renew-term]');
  await enterPasscode(page, 'not-the-passcode');
  await settle(page, () => /Wrong dashboard passcode/.test(document.body.innerText));
  ok('a wrong passcode shows "Wrong dashboard passcode." in the modal');
  (serverTerm() === first && srv.refusedProof.length === 1 && srv.refusedProof[0].body.passcode === 'not-the-passcode')
    ? ok('the wrong-passcode POST was refused and the server campaign is unchanged') : fail('after wrong passcode: ' + JSON.stringify({ t: serverTerm(), r: srv.refusedProof.length }));
  (await page.$('[id^="hp-passcode-"]')) ? ok('the modal is still open for a retry') : fail('modal closed after a wrong passcode');
  await enterPasscode(page, PASSCODE);
  await settle(page, () => window.DeskV1Store.state().campaigns.find((c) => c.id === 'camp-4').approval?.bounds_hash === 'srv-hash-2');
  serverTerm() === first + 1 ? ok('the right passcode on retry renews the term') : fail('server term after retry: ' + serverTerm());
  await ctx.close();

  // Cancel: the optimistic Renew is rolled back and the server never sees an accepted POST.
  const srv2 = makeServer();
  const second = await newPage(browser, { live: true, srv: srv2 });
  await settle(second.page, () => window.DeskV1Store.state().campaigns.length > 0);
  await openLaunch(second.page, 'camp-4');
  await second.page.click('[data-renew-term]');
  await second.page.waitForSelector('[id^="hp-passcode-"]', { timeout: 8000 });
  await second.page.click('.modal-window[data-modal-id^="__human-proof-"] .btn-secondary');
  await settle(second.page, () => /nothing was changed/.test(document.body.innerText));
  const back = await camp(second.page, 'camp-4');
  (back.term.index === first && calls(srv2, 'POST', /\/renew$/).length === 0 && srv2.refusedProof.length === 0)
    ? ok('Cancel rolls the Renew back, says nothing was changed, and sends no POST') : fail('after cancel: ' + JSON.stringify({ t: back.term, p: srv2.refusedProof.length }));
  await second.ctx.close();
}

// ── 6: flag OFF → no Desk route is ever called ─────────────────────────────
async function demoCallsNothing(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, { live: false, srv });
  await settle(page, () => window.DeskV1Store.demo());
  // Renew opens only once a term has ended: give the demo campaign such a term.
  await page.evaluate(() => {
    const c = window.DeskV1Fixtures.campaigns.find((x) => x.id === 'camp-4');
    c.goal = { ...c.goal, horizon: 'long', deadline: '2031-12-31' };
    c.term = { index: 1, starts: '2020-01-01', ends: '2020-03-01', post_cap: null };
    // A campaign that ran a term was approved to run it; a plain Renew assumes that.
    c.approval = { bounds: structuredClone(window.deskV1CampaignBounds(c)), bounds_hash: 'demo', at: '2020-01-01T00:00:00Z', term: 1 };
    c.approvals = [c.approval];
  });
  await openLaunch(page, 'camp-4');
  await page.click('[data-renew-term]');
  await settle(page, () => window.DeskV1Fixtures.campaigns.find((c) => c.id === 'camp-4').term.index === 2);
  await openLaunch(page, 'camp-1');
  await page.click('[data-pause-btn]');
  await settle(page, () => !!document.querySelector('[data-resume-btn]'));
  await page.click('[data-resume-btn]');
  await page.click('[data-confirm-accept]');
  await openLimits(page, 'camp-1');
  await page.fill('[data-how-limit="per_week"]', '1');
  await page.press('[data-how-limit="per_week"]', 'Tab');
  await page.waitForTimeout(300);
  srv.log.length === 0 ? ok('flag OFF: Renew, Pause, Resume and a Brief edit made 0 /api/desk/* requests') : fail('demo mode called the server: ' + JSON.stringify(srv.log.map((r) => r.method + ' ' + r.path)));
  await ctx.close();
}

const browser = await chromium.launch();
try {
  console.log('live ON: no Start'); await noStart(browser);
  console.log('live ON: pause / resume'); await pauseResume(browser);
  console.log('live ON: limit edits'); await limitEdits(browser);
  console.log('live ON: renew'); await renew(browser);
  console.log('live ON: short campaign term recovery'); await shortTermRecovery(browser);
  console.log('live ON: human proof'); await humanProof(browser);
  console.log('live OFF: demo'); await demoCallsNothing(browser);
} catch (e) { fail('harness error: ' + (e && e.stack || e)); }
await browser.close();
if (bad) { console.error(`\n❌ FAIL — ${bad} case(s)`); process.exit(1); }
console.log('\n✅ PASS — S2 Pause / Resume / Brief edits / Renew call the Desk routes live, no Start or Approve remains, roll back refusals, and demo mode calls nothing.');
