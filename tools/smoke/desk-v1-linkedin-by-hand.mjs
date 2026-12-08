#!/usr/bin/env node
/**
 * Desk v1 — post the LinkedIn Company Page by hand while the API review is pending
 * (static/js/desk-v1-linkedin-by-hand.js) against a fake server, `desk_v1_live` ON. The
 * route itself is pinned by tests/test_desk_linkedin_by_hand.py; what is under test here is
 * what the person sees, which request the browser makes, and that Channels and Launch give
 * the SAME answer for the same account. NO real network: every /api/desk/* call is answered
 * here, every other request is aborted, the passcode prompt is a stub that forwards the call.
 *
 *   1. Channels (direct, review pending) -> the tile says "Waiting on LinkedIn" (not "Ready"),
 *      the detail shows the server's reason and ONE choice, "Post by hand until LinkedIn approves".
 *   2. Launch (same account)             -> lists LinkedIn as not connected and Start is disabled:
 *      the same answer as Channels.
 *   3. The choice                        -> one PATCH {capability:'manual'} through the passcode
 *      prompt; the tile now says "Ready", the detail says it is posted by hand and offers the way
 *      back; Launch no longer lists it and Start is enabled.
 *   4. The way back                      -> PATCH {capability:'direct'}; Waiting again, offer again.
 *   5. A personal LinkedIn account / X   -> no by-hand offer.
 *
 * Screenshots (1440 and 390) go to _scratch/linkedin_by_hand/.
 * RUN   cd tools/smoke && node desk-v1-linkedin-by-hand.mjs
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
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);
const SHOTS = resolve(REPO_ROOT, '_scratch', 'linkedin_by_hand');
mkdirSync(SHOTS, { recursive: true });

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, bad_) => (cond ? ok(good) : fail(bad_));

const PENDING = { ready: false, reason: 'LinkedIn app review pending (w_organization_social)', secret: null, unattended_ok: null };
const READY = { ready: true, reason: null, secret: null, unattended_ok: null };

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const acct = (id, platform, capability, publish, extra = {}) => ({
    id, platform, identity: id, label: id, capability, voice: '', connected: publish.ready, publish, ...extra,
  });
  const accounts = [
    acct('ch-x', 'x', 'direct', READY),
    // The live shape: organisation Company Page, API posting, review pending, a verified browser read profile.
    acct('ch-li', 'linkedin', 'direct', PENDING, { account_kind: 'organization', organization_id: '143770116', browser_profile: 'li-page', read_via: 'pane' }),
    acct('ch-li-me', 'linkedin', 'direct', PENDING, { account_kind: 'member' }),
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-2')));
  Object.assign(camp, { id: 'camp-li', state: 'draft', projectId: 'clayrune', title: 'Company page test' });
  camp.plan.accounts = ['ch-x', 'ch-li'];
  camp.plan.goal.tracked = true;          // the fixture goal has no measurement source, which would hold Start for its own reason
  const srv = { log: [], fx, accounts, projects, camp };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: [] });
  return srv;
}

async function newPage(browser, srv, width, height) {
  const ctx = await browser.newContext({ viewport: { width, height } });
  const page = await ctx.newPage();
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
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (path === '/api/characters') return J([]);
    if (path === '/api/local-auth/status') return J({ configured: true });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch (_) { /* none */ }
    srv.log.push({ method, path, body });
    if (path === '/api/desk/workspace') return J(srv.workspace());
    if (path === '/api/desk/accounts' && method === 'GET') return J(srv.accounts);
    if (path.startsWith('/api/desk/connect/permissions/') && method === 'GET') return J({ policy: { state: 'legacy', read: null, post: null, scopes: [], fingerprint: null } });
    if (path.startsWith('/api/desk/engagement/coverage/')) return J({ coverage: [] });
    if (path === '/api/desk/engines' && method === 'GET') return J({ engines: [] });
    if (path === '/api/desk/services' && method === 'GET') return J([]);
    const m = path.match(/^\/api\/desk\/accounts\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const a = srv.accounts.find((x) => x.id === m[1]);
      a.capability = body.capability;                       // the server's own rule is pinned in pytest
      a.publish = body.capability === 'manual' ? READY : PENDING;
      a.connected = a.publish.ready;
      return J(a);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  await page.evaluate(() => {
    window.__proofs = [];
    window.humanProofFetch = async (url, init, proof) => {
      window.__proofs.push({ url, title: proof && proof.title });
      const r = await fetch(url, init);
      let b = null; try { b = await r.json(); } catch (_) { /* none */ }
      return { ok: r.ok, status: r.status, body: b };
    };
  });
  return { ctx, page, pageErrors };
}

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 8000 });
const realErrors = (e) => e.filter((x) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(x));
const patches = (srv) => srv.log.filter((r) => r.method === 'PATCH');
const tileWord = (page, id) => page.locator(`[data-conn-tile="${id}"] [data-conn-tile-status]`).innerText().then((t) => t.trim());

async function openChannels(page, id) {
  await settle(page, () => window.DeskV1Store.state().channels.length > 0);
  await page.evaluate(() => window.deskV1Nav('home', {}));
  await page.locator('.desk-v1-calendar-home').waitFor();
  if (await page.locator('[data-home-filters]:visible[aria-expanded="false"]').count()) await page.locator('[data-home-filters]').click();
  await page.waitForSelector('[data-home-route="connections"]', { timeout: 8000 });
  await page.click('[data-home-route="connections"]');
  await page.waitForSelector('[data-connections] [data-conn-tile]', { timeout: 8000 });
  if (id && !(await page.locator('[data-connection-details] > summary').count())) await page.click(`[data-conn-tile="${id}"]`);   // a tile already selected toggles off
}

async function launchState(page) {
  await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-li' }));
  await page.waitForSelector('.desk-v1-map-stop[data-stop="launch"]', { timeout: 8000 });
  await page.click('.desk-v1-map-stop[data-stop="launch"]');
  await page.waitForSelector('[data-map-start-btn]', { timeout: 8000 });
  return page.evaluate(() => ({
    startDisabled: document.querySelector('[data-map-start-btn]').disabled,
    need: (document.querySelector('[data-launch-need]') || {}).textContent || '',
    missing: Array.from(document.querySelectorAll('.desk-v1-launch-row[data-missing]')).map((r) => r.textContent.replace(/\s+/g, ' ').trim()),
  }));
}

async function run(browser, width, height) {
  const tag = `${width}`;
  console.log(`viewport ${width}x${height}`);
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv, width, height);

  // 1. Channels, review pending
  await openChannels(page, 'ch-li');
  const word = await tileWord(page, 'ch-li');
  check(word === 'Waiting on LinkedIn', `Channels says "${word}" for a direct Company Page with the review pending`, `tile word: ${word}`);
  const offer = await page.locator('[data-linkedin-hand-enable]').innerText().catch(() => '');
  check(offer === 'Post by hand until LinkedIn approves', 'the one choice is offered', `offer: ${JSON.stringify(offer)}`);
  await page.click('[data-connection-details] > summary');
  const reason = await page.locator('[data-conn-publish]').first().innerText().catch(() => '');
  check(/review pending/i.test(reason), `the server's reason is shown (${reason.trim()})`, `reason: ${reason}`);
  await page.screenshot({ path: resolve(SHOTS, `channels_pending_${tag}.png`), fullPage: false });

  // 2. Launch agrees
  const before = await launchState(page);
  check(before.startDisabled && before.missing.some((t) => /ch-li/.test(t) && /not connected/.test(t)),
    'Launch lists the Company Page as not connected and Start is disabled: the same answer', `launch: ${JSON.stringify(before)}`);
  await page.screenshot({ path: resolve(SHOTS, `launch_pending_${tag}.png`), fullPage: false });

  // 3. take the choice
  await openChannels(page, 'ch-li');
  srv.log.length = 0;
  await page.click('[data-linkedin-hand-enable]');
  await settle(page, () => !!document.querySelector('[data-linkedin-by-hand="on"]'));
  const p = patches(srv);
  check(p.length === 1 && p[0].path === '/api/desk/accounts/ch-li' && Object.keys(p[0].body).join() === 'capability' && p[0].body.capability === 'manual',
    'one PATCH, capability manual only', `patch: ${JSON.stringify(p)}`);
  const proofs = await page.evaluate(() => window.__proofs);
  check(proofs.length === 1 && proofs[0].title === 'Post this Company Page by hand', 'through the passcode prompt', `proofs: ${JSON.stringify(proofs)}`);
  const after = await tileWord(page, 'ch-li');
  check(after === 'Posted by hand', `Channels now says "${after}"`, `tile word: ${after}`);
  const line = await page.locator('[data-linkedin-by-hand="on"]').innerText();
  check(/post to this Company Page yourself/.test(line) && /Post through LinkedIn again/.test(line), 'the detail says it is posted by hand and offers the way back', `line: ${line}`);
  await page.screenshot({ path: resolve(SHOTS, `channels_by_hand_${tag}.png`), fullPage: false });

  const now = await launchState(page);
  check(!now.startDisabled && now.missing.length === 0, 'Launch no longer lists it and Start is enabled', `launch: ${JSON.stringify(now)}`);
  await page.screenshot({ path: resolve(SHOTS, `launch_by_hand_${tag}.png`), fullPage: false });

  // 4. the way back
  await openChannels(page, 'ch-li');
  srv.log.length = 0;
  await page.click('[data-linkedin-hand-back]');
  await settle(page, () => !!document.querySelector('[data-linkedin-hand-enable]'));
  const q = patches(srv);
  check(q.length === 1 && q[0].body.capability === 'direct' && Object.keys(q[0].body).length === 1, 'the way back PATCHes capability direct only', `patch: ${JSON.stringify(q)}`);
  const back = await tileWord(page, 'ch-li');
  check(back === 'Waiting on LinkedIn', `and the tile says "${back}" again`, `tile word: ${back}`);

  // 5. no offer where it does not apply
  for (const id of ['ch-li-me', 'ch-x']) {
    await page.click(`[data-conn-tile="${id}"]`);
    await page.waitForSelector(`[data-cs-account="${id}"]`, { timeout: 8000 });
    const n = await page.locator('[data-linkedin-by-hand]').count();
    check(n === 0, `${id}: no by-hand offer`, `${id}: ${n} offer(s)`);
  }

  const errs = realErrors(pageErrors);
  check(errs.length === 0, 'no uncaught page errors', 'page errors: ' + errs.join(' | '));
  await ctx.close();
}

const browser = await chromium.launch();
try {
  await run(browser, 1440, 1000);
  await run(browser, 390, 844);
} catch (e) {
  fail('threw: ' + (e && e.stack || e));
} finally {
  await browser.close();
}
console.log(bad ? `\nFAIL — ${bad} check(s) failed` : '\nPASS — LinkedIn Company Page by hand');
process.exit(bad ? 1 : 0);
