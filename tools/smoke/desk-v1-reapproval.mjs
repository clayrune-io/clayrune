#!/usr/bin/env node
/**
 * Desk v1 (MC-1116, rewritten for unit 14b): what raising a limit does.
 *
 * The old second approval is gone: a post is approved on its own, and a raise
 * only matters to Autopilot. Against a fake server, `desk_v1_live` ON:
 *
 *   1. Autopilot off  -> raising the Budget saves at once: no confirm, no note,
 *                        no "Awaiting approval" badge, nothing approved.
 *   2. Autopilot on   -> lowering saves at once; raising asks first, Cancel
 *                        writes nothing, confirming saves and Autopilot is off.
 *   3. Review refusal -> the server's own sentence, no campaign approval link,
 *                        0 writes to /api/desk/campaigns.
 *   4. Piece page     -> no approval badge, however far a limit moved.
 *
 * RUN   cd tools/smoke && node desk-v1-reapproval.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, otherwise) => (cond ? ok(good) : fail(otherwise));

const BODY = 'Every run now gets a restore point.';

function makeServer() {
  const fx = loadFixtures();
  const ws = workspaceFromFixtures(fx);
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const accounts = [{ id: 'ch-x', platform: 'x', identity: '@ch-x', label: 'CH-X', capability: 'direct', voice: '', connected: true, publish: { ready: true, reason: null, secret: 'x.oauth-token', unattended_ok: true } }];
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  const pieces = [{ id: 'p-1', campaignId: 'camp-1', kind: 'post', title: 'Restore points', body: BODY, assets: [], versions: [
    { id: 'v-1', channelId: 'ch-x', state: 'needs_review', revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [] },
  ] }];
  // `refusal` is what the version approve route answers, when set.
  const srv = { log: [], fx, camp, pieces, accounts, projects, refusal: '' };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: JSON.parse(JSON.stringify(pieces)) });
  return srv;
}

async function newPage(browser, srv) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1400 } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript(() => { window.__deskV1ReviewPollMs = 600000; });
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
    if (path === '/api/desk/pieces' && method === 'GET') return J(JSON.parse(JSON.stringify(srv.pieces)));
    if (path === '/api/desk/review') return J([]);
    if (path === '/api/desk/campaigns/camp-1' && method === 'PATCH') {
      // As the server: the save lands, and a raised budget switches Autopilot off.
      const { approval, approved, autopilot, ...rest } = body || {};
      const raised = (rest.how?.budget?.amount || 0) > (srv.camp.how.budget.amount || 0);
      Object.assign(srv.camp, rest);
      if (raised && srv.camp.autopilot?.enabled) srv.camp.autopilot = { enabled: false, off: { reason: 'A limit went up.' } };
      return J(srv.camp);
    }
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/approve$/);
    if (m && method === 'POST') {
      if (srv.refusal) return J({ error: srv.refusal, problems: [srv.refusal] }, 409);
      return J(srv.pieces[0]);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  await page.evaluate(() => {
    window.humanProofFetch = async (url, init) => {
      const r = await fetch(url, init);
      let b = null; try { b = await r.json(); } catch (_) { /* none */ }
      return { ok: r.ok, status: r.status, body: b };
    };
  });
  await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0, null, { timeout: 8000 });
  return { ctx, page, pageErrors };
}

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 8000 });
const realErrors = (e) => e.filter((x) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(x));
const writes = (srv, re) => srv.log.filter((r) => r.method !== 'GET' && re.test(r.path));
const clean = (pageErrors) => {
  const errs = realErrors(pageErrors);
  errs.length === 0 ? ok('no uncaught page errors') : errs.forEach((e) => fail('page error: ' + e));
};

const openLimits = async (page) => {
  await page.locator('[data-home-open-campaign="camp-1"]').click();
  await page.getByRole('button', { name: 'Edit limits' }).click();
  await settle(page, () => !!document.querySelector('[data-how-budget-btn]'));
};
const noApprovalMarks = async (page) => (await page.locator('[data-reapproval-note], [data-reapproval-badge]').count()) === 0
  && !/Awaiting approval/.test(await page.locator('.modal-window[data-modal-id="__desk"]').innerText());
const setBudget = async (page, amount) => {
  if (!(await page.locator('[data-how-budget-amount]').count())) await page.click('[data-how-budget-btn="own"]');
  await settle(page, () => !!document.querySelector('[data-how-budget-amount]'));
  await page.fill('[data-how-budget-amount]', String(amount));
  await page.press('[data-how-budget-amount]', 'Tab');
};

async function raiseWhileOff(browser) {
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv);
  await openLimits(page);
  await setBudget(page, 1);
  await page.waitForTimeout(300);
  check((await page.locator('.desk-v1-rules-confirm-overlay').count()) === 0,
    'with Autopilot off a raise asks nothing', 'a confirm opened with Autopilot off');
  check(srv.camp.how.budget.amount === 1, 'and is saved', 'budget not saved: ' + JSON.stringify(srv.camp.how.budget));
  check(await noApprovalMarks(page), 'no re-approval note and no "Awaiting approval" badge', 'an approval mark is still shown');
  check(writes(srv, /\/(approve|activate)$/).length === 0, 'nothing was approved or activated', 'an approve or activate POST was sent');
  clean(pageErrors);
  await ctx.close();
}

async function raiseWhileOn(browser) {
  const srv = makeServer();
  srv.camp.autopilot = { enabled: true, by: 'human', at: '2026-09-09T10:00:00Z', agent: '' };
  const { ctx, page, pageErrors } = await newPage(browser, srv);
  await openLimits(page);

  await page.fill('[data-how-limit="per_week"]', '2');
  await page.press('[data-how-limit="per_week"]', 'Tab');
  await settle(page, () => window.DeskV1Store.state().campaigns.find((c) => c.id === 'camp-1').plan.cadence.per_week === 2);
  check((await page.locator('.desk-v1-rules-confirm-overlay').count()) === 0, 'lowering a limit asks nothing', 'a confirm opened for a lower limit');
  // Choosing "own" saves by itself; count writes only after that has landed.
  if (!(await page.locator('[data-how-budget-amount]').count())) await page.click('[data-how-budget-btn="own"]');
  await page.waitForTimeout(500);

  const before = writes(srv, /\/campaigns\//).length;
  await setBudget(page, 1);
  await settle(page, () => !!document.querySelector('.desk-v1-rules-confirm-overlay'));
  const sheet = (await page.locator('.desk-v1-rules-confirm-overlay').innerText()).replace(/\s+/g, ' ');
  check(/turns Autopilot off/.test(sheet) && /Budget \$0 to \$1/.test(sheet) && !/—/.test(sheet),
    'raising names the change and that Autopilot turns off', 'sheet: ' + sheet);
  await page.click('[data-confirm-decline]');
  check(await page.locator('[data-how-budget-amount]').inputValue() === '0' && writes(srv, /\/campaigns\//).length === before,
    'keeping the old limit restores it and writes nothing', 'the cancelled raise stayed or was written');

  await setBudget(page, 1);
  await page.locator('[data-confirm-accept]').click();
  await page.waitForTimeout(500);
  check(srv.camp.how.budget.amount === 1 && srv.camp.autopilot.enabled === false,
    'confirming saves the raise and the server switches Autopilot off',
    'server state: ' + JSON.stringify([srv.camp.how.budget, srv.camp.autopilot]));
  check(writes(srv, /\/(approve|activate)$/).length === 0, 'nothing was approved or activated', 'an approve or activate POST was sent');
  clean(pageErrors);
  await ctx.close();
}

async function reviewRefusal(browser) {
  const srv = makeServer();
  srv.refusal = 'cannot approve: this post has no time';
  const { ctx, page, pageErrors } = await newPage(browser, srv);
  await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'v-1' }));
  await settle(page, () => !!document.querySelector('.desk-v1-review [data-act-primary]'));
  await page.click('[data-act-primary]');
  await settle(page, () => /this post has no time/.test(document.body.innerText));
  ok('a refused approval says why, in the server\'s words');
  check(!/Open campaign approval/.test(await page.locator('.modal-window[data-modal-id="__desk"]').innerText()),
    'and offers no campaign approval link', 'a campaign approval link is shown');
  check(writes(srv, /^\/api\/desk\/campaigns\//).length === 0, 'Review made 0 writes to /api/desk/campaigns', 'Review wrote to a campaign route');
  clean(pageErrors);
  await ctx.close();
}

async function noBadges(browser) {
  const srv = makeServer();
  srv.camp.how.budget = { source: 'own', amount: 5 };
  srv.camp.plan.how = srv.camp.how;
  const { ctx, page, pageErrors } = await newPage(browser, srv);
  await page.evaluate(() => window.deskV1Nav('piece', { campaignId: 'camp-1', familyId: 'p-1' }));
  await settle(page, () => !!document.querySelector('.desk-v1-piece-title'));
  check(await noApprovalMarks(page), 'the piece page carries no approval badge', 'an approval mark is on the piece page');
  clean(pageErrors);
  await ctx.close();
}

const browser = await chromium.launch();
try {
  console.log('1. a raise with Autopilot off');
  await raiseWhileOff(browser);
  console.log('2. a raise with Autopilot on');
  await raiseWhileOn(browser);
  console.log('3. Review refusal');
  await reviewRefusal(browser);
  console.log('4. no approval badges');
  await noBadges(browser);
} catch (e) {
  fail('harness error: ' + (e && e.stack || e));
} finally {
  await browser.close();
}
console.log(bad ? `\n${bad} check(s) FAILED` : '\nAll checks passed.');
process.exit(bad ? 1 : 0);
