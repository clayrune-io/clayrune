#!/usr/bin/env node
/**
 * Desk v1 review: after a successful Approve the screen moves on.
 *
 * Ron approved a post and saw the same review screen again, and only after a few
 * tries understood he was still on that post. The decision (2026-12-11): a
 * successful approve (any variant) advances to the next post in the To review
 * queue, in the order the queue shows; with nothing left it returns to where the
 * review was opened from. A toast says what was approved and what is next. A
 * failed or cancelled approve stays where it is, as before.
 *
 *   1. Two queued, approve the first -> the second is on screen, with a toast
 *      "Approved: <title>, scheduled <when>" and "Next: <title>".
 *   2. Approve the last              -> back to the calendar home (the To review
 *      queue), with the toast "All reviewed".
 *   3. A refused approve             -> stays on the same post, no advance.
 *   4. Cancelled passcode            -> stays on the same post, no advance.
 *   5. Approve and publish now (the "..." menu) and a manual account advance too.
 *   6. A post the server HELD (nothing posted) keeps the result panel with its reason.
 *   7. The screen is re-painted while the approve is still in flight (the Desk does
 *      that on its own): the answer still moves the screen on, instead of leaving
 *      the approved post's old review, with its Approve button, on screen.
 *
 * NO real network: every /api/desk/* call is answered here, every other request is
 * aborted, and the passcode prompt is a stub that forwards to the same fake server.
 *
 * RUN   cd tools/smoke && node desk-v1-review-advance.mjs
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
const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, bad_) => (cond ? ok(good) : fail(bad_));

const FUTURE = '2099-01-15T15:00:00Z';
const FUTURE_LATER = '2099-01-16T15:00:00Z';

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const acct = (id, platform, capability, publish) => ({
    id, platform, identity: '@' + id, label: id.toUpperCase(), capability, voice: '', connected: publish.ready, publish,
  });
  const accounts = [
    acct('ch-x', 'x', 'direct', { ready: true, reason: null, secret: 'x.oauth-token', unattended_ok: true }),
    acct('ch-blog', 'blog', 'manual', { ready: true, reason: null, secret: null, unattended_ok: null }),
  ];
  const ver = (id, channelId, extra = {}) => ({
    id, channelId, state: 'needs_review', revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [],
    approvalDigest: `d-${id}`, mediaKey: 'm0', ...extra,
  });
  const piece = (id, title, body, versions) => ({ id, campaignId: 'camp-1', kind: 'post', title, body, assets: [], versions });
  const pieces = [
    piece('p-a', 'First post', 'The first post body.', [ver('v-a', 'ch-x', { publishAt: FUTURE })]),
    piece('p-b', 'Second post', 'The second post body.', [ver('v-b', 'ch-x', { publishAt: FUTURE_LATER })]),
    piece('p-c', 'Third post', 'The third post body.', [ver('v-c', 'ch-blog')]),
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  const srv = { log: [], next: {}, fx, pieces, accounts, projects, camp, gate: null, hold: new Set() };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: JSON.parse(JSON.stringify(pieces)) });
  return srv;
}

async function newPage(browser, srv) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1400 } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript(() => { window.__deskV1ReviewPollMs = 60; });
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
    const key = `${method} ${path}`;
    if (srv.next[key]) { const msg = srv.next[key]; delete srv.next[key]; return J({ error: msg }, 409); }
    if (path === '/api/desk/workspace') return J(srv.workspace());
    if (path === '/api/desk/pieces' && method === 'GET') return J(JSON.parse(JSON.stringify(srv.pieces)));
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/approve$/);
    if (m && method === 'POST') {
      if (srv.gate) await srv.gate;   // a slow answer: the screen can be re-painted before it comes
      const p = srv.pieces.find((x) => x.id === m[1]);
      const v = p.versions.find((x) => x.id === m[2]);
      const acc = srv.accounts.find((a) => a.id === v.channelId);
      if (!body.digest) return J({ error: 'say which version of the post you are approving' }, 400);
      if (srv.hold.has(v.id)) { v.state = 'held'; v.failure = { reason: 'the campaign is paused', at: '2026-10-01T00:00:00Z' }; return J(p); }
      const future = !('scheduled_at' in body) && v.publishAt && Date.parse(v.publishAt) > Date.now();
      if (future) { v.state = 'scheduled'; v.approved = { by: 'human' }; }
      else if (acc.capability === 'manual') {
        v.state = 'approved'; v.approved = { by: 'human' };
        v.manual = { title: `Post "${p.title}"`, platform: acc.platform, account_id: acc.id, copy_text: v.body || p.body, share_url: null };
      } else { v.state = 'submitted'; v.approved = { by: 'human' }; v.receipt = { post_id: '1', permalink: 'https://x.com/i/status/1' }; }
      v.approvalDigest = `${v.approvalDigest}|approved`;   // what the poll sees change once it is approved
      return J(p);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  // The passcode prompt is a modal a human types into. Here it forwards the call to the
  // fake server; `__cancel` answers it the way closing the prompt does (null).
  await page.evaluate(() => {
    window.__proofs = [];
    window.__cancel = false;
    window.humanProofFetch = async (url, init, proof) => {
      window.__proofs.push({ url, title: proof && proof.title });
      if (window.__cancel) return null;
      const r = await fetch(url, init);
      let b = null; try { b = await r.json(); } catch (_) { /* none */ }
      return { ok: r.ok, status: r.status, body: b };
    };
  });
  return { ctx, page, pageErrors };
}

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 8000 });
const calls = (srv, re) => srv.log.filter((r) => r.method === 'POST' && re.test(r.path));
const primary = (page) => page.locator('[data-act-primary]');
const realErrors = (errs) => errs.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
const toasts = (page) => page.evaluate(() => [...document.querySelectorAll('.toast')].map((t) => t.innerText).join(' | '));
const clearToasts = (page) => page.evaluate(() => document.querySelectorAll('.toast').forEach((t) => t.remove()));
const title = (page) => page.locator('.desk-v1-review-title').innerText();

// The way Ron gets there: Calendar home, "To review", the card's Review button.
async function openReview(page, versionId) {
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
  await page.waitForSelector('[data-home-filter="review"]', { timeout: 8000 });
  await page.click('[data-home-filter="review"]');
  await page.waitForSelector(`[data-rq-review="${versionId}"]`, { timeout: 8000 });
  await page.click(`[data-rq-review="${versionId}"]`);
  await settle(page, () => !!document.querySelector('.desk-v1-review .desk-v1-review-title'));
}

// ── 1: approve with two more queued ─────────────────────────────────────────
async function advances(browser) {
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  check((await title(page)) === 'First post', 'the first post is on screen', 'start: ' + await title(page));
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => /Second post/.test((document.querySelector('.desk-v1-review-title') || {}).innerText || ''));
  check(calls(srv, /v-a\/approve$/).length === 1 && (await page.evaluate(() => window.__proofs)).length === 1,
    'one POST /approve for the first post, through the passcode prompt', 'approve POSTs: ' + JSON.stringify(calls(srv, /approve$/).map((r) => r.path)));
  check((await title(page)) === 'Second post', 'the screen is now the second post', 'title: ' + await title(page));
  check(await page.locator('[data-review-result]').count() === 0, 'no stale result panel is left on screen', 'result panel still present');
  const kind = await page.locator('.desk-v1-review-kind').innerText();
  check(/1 of 2 to review/.test(kind), 'the counter says 1 of 2 to review', 'counter: ' + kind);
  const t = await toasts(page);
  check(/Approved: First post/.test(t) && /scheduled/i.test(t) && /Next: Second post/.test(t),
    'a toast says what was approved, when, and what is next', 'toast: ' + t);
  // Whatever the page does next (the revision poll), it stays on the second post.
  await page.waitForTimeout(400);
  check((await title(page)) === 'Second post', 'it stays on the second post after the poll ticks', 'later title: ' + await title(page));
  check(realErrors(pageErrors).length === 0, 'no uncaught page errors', 'page errors: ' + realErrors(pageErrors).join(' | '));
  await ctx.close();
}

// ── 2: approve the last one ─────────────────────────────────────────────────
async function lastOne(browser) {
  const srv = makeServer();
  // Leave only v-b to review.
  for (const id of ['p-a', 'p-c']) srv.pieces.find((p) => p.id === id).versions[0].state = 'scheduled';
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-b');
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => !document.querySelector('.desk-v1-review') && !document.querySelector('[data-review-result]') && !!document.querySelector('.dc-rq, [data-rq]'));
  check(await page.locator('[data-rq]').count() === 1, 'with none left, the To review queue is on screen', 'no queue on screen');
  const t = await toasts(page);
  check(/Approved: Second post/.test(t) && /All reviewed/.test(t), 'the toast says what was approved and "All reviewed"', 'toast: ' + t);
  await page.waitForTimeout(400);   // the review's revision poll must not paint over the queue after it left
  check(await page.locator('[data-rq]').count() === 1 && await page.locator('.desk-v1-review, [data-review-result]').count() === 0,
    'the queue stays on screen after the review poll ticks', 'review came back over the queue');
  check(await page.locator('[data-rq-card]').count() === 0, 'the approved post is gone from the queue', 'cards left: ' + await page.locator('[data-rq-card]').count());
  await ctx.close();
}

// ── 3 + 4: refused, cancelled ───────────────────────────────────────────────
async function stays(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  srv.next['POST /api/desk/pieces/p-a/versions/v-a/approve'] = 'cannot approve: the campaign is not active (it is paused): start it first';
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => /Not approved/.test([...document.querySelectorAll('.toast')].map((x) => x.innerText).join(' ')));
  await page.waitForTimeout(300);
  check((await title(page)) === 'First post' && /the campaign is not active/.test(await toasts(page)) && !/Approved: /.test(await toasts(page)),
    'a refused approve stays on the same post with the reason shown', 'refused: ' + await title(page) + ' / ' + await toasts(page));

  await page.evaluate(() => { window.__cancel = true; });
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => /Not approved/.test([...document.querySelectorAll('.toast')].map((x) => x.innerText).join(' ')));
  await page.waitForTimeout(300);
  check((await title(page)) === 'First post' && !/Approved: /.test(await toasts(page)),
    'a cancelled passcode prompt stays on the same post', 'cancelled: ' + await title(page) + ' / ' + await toasts(page));
  await ctx.close();
}

// ── 5: publish now, and a manual account ────────────────────────────────────
async function variants(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  await clearToasts(page);
  await page.click('[data-more-btn]');
  await page.click('[data-publish-now]');
  await settle(page, () => /Second post/.test((document.querySelector('.desk-v1-review-title') || {}).innerText || ''));
  const body = calls(srv, /v-a\/approve$/)[0].body;
  check(body.scheduled_at === null && /Approved: First post/.test(await toasts(page)),
    'Publish now advances too, and still sends scheduled_at:null', 'publish now: ' + JSON.stringify(body) + ' / ' + await toasts(page));

  // The remaining ones: v-b then the manual v-c.
  await page.evaluate(() => { window.__cancel = false; });
  await primary(page).click();
  await settle(page, () => /Third post/.test((document.querySelector('.desk-v1-review-title') || {}).innerText || ''));
  check(/Approve and create publishing task/.test(await primary(page).innerText()), 'the manual account is next, labelled as a publishing task', 'label: ' + await primary(page).innerText());
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => !!document.querySelector('[data-rq]'));
  const t = await toasts(page);
  check(/Approved: Third post/.test(t) && /publishing task/i.test(t) && /All reviewed/.test(t),
    'approving the manual one says a publishing task was created, then "All reviewed"', 'toast: ' + t);
  await page.click('.toast [class*="toast-btn"]');   // "Open the task": the text to post is not lost by moving on
  await settle(page, () => !!document.querySelector('[data-review-task]'));
  check(await page.locator('[data-task-text]').inputValue() === 'The third post body.', 'the toast\'s "Open the task" opens the text to post', 'task text missing');
  await ctx.close();
}

// ── 6: the server held it ───────────────────────────────────────────────────
async function held(browser) {
  const srv = makeServer();
  srv.hold.add('v-a');
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  await clearToasts(page);
  await primary(page).click();
  await settle(page, () => !!document.querySelector('[data-review-result]'));
  const r = await page.locator('[data-review-result]').innerText();
  check(/Held/.test(r) && /the campaign is paused/.test(r) && !/Approved: /.test(await toasts(page)),
    'a held answer keeps the result panel with the reason and does not move on', 'held: ' + r + ' / ' + await toasts(page));
  await ctx.close();
}

// ── 7: re-painted while the approve is in flight ───────────────────────────
async function racing(browser) {
  const srv = makeServer();
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  let release;
  srv.gate = new Promise((r) => { release = r; });
  await clearToasts(page);
  await primary(page).click();
  await until(() => calls(srv, /v-a\/approve$/).length === 1);
  await page.evaluate(() => window.deskV1Render());   // the Desk repaints the review route mid-flight
  await settle(page, () => !!document.querySelector('.desk-v1-review .desk-v1-review-title'));
  check((await title(page)) === 'First post', 'while the answer is awaited the first post is on screen', 'mid-flight: ' + await title(page));
  release();
  await page.waitForTimeout(600);
  const label = await title(page).catch(() => '(none)');
  const btn = await primary(page).count() ? (await primary(page).innerText()).trim() : '(no button)';
  check(label === 'Second post', 'the approved answer still moves the screen to the second post', `after the answer: "${label}" with button "${btn}"`);
  check(/Approved: First post/.test(await toasts(page)), 'and says what was approved', 'toast: ' + await toasts(page));
  await ctx.close();
}

async function until(pred, ms = 8000) {
  const t0 = Date.now();
  while (!pred()) { if (Date.now() - t0 > ms) throw new Error('timed out waiting for the request'); await new Promise((r) => setTimeout(r, 25)); }
}

const SCENARIOS = [
  ['1. approve with more queued', advances],
  ['2. approve the last', lastOne],
  ['3-4. refused and cancelled stay', stays],
  ['5. publish now and manual', variants],
  ['6. held keeps the panel', held],
  ['7. re-painted while in flight', racing],
];
const only = process.env.ONLY;
const browser = await chromium.launch();
try {
  for (const [name, fn] of SCENARIOS) {
    if (only && !name.includes(only)) continue;
    console.log(name);
    try { await fn(browser); } catch (e) { fail(`${name} did not finish: ${String(e.message || e).split('\n')[0]}`); }
  }
} finally {
  await browser.close();
}
if (bad) { console.error(`\n✗ ${bad} check(s) failed`); process.exit(1); }
console.log('\nAll checks passed.');
