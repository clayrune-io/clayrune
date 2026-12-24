#!/usr/bin/env node
/**
 * Desk v1 review: after a successful Approve the screen moves on.
 *
 * Ron approved a post and saw the same review screen again, and only after a few
 * tries understood he was still on that post. The decision (2026-12-11): a
 * scheduling approval advances to the next post in the To review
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
 *   5. Approve and publish now (the "..." menu) and a manual account keep the selected post open.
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

async function newPage(browser, srv, width = 1440) {
  const ctx = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 1400 } });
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
    if (srv.next[key]) { const msg = srv.next[key]; delete srv.next[key]; return J(typeof msg === 'string' ? { error: msg } : msg, 409); }
    if (path === '/api/desk/pieces/p-a/versions/v-a' && method === 'PATCH') {
      srv.pieces[0].versions[0].body = body.body;
      return J(srv.pieces[0]);
    }
    if (path === '/api/desk/campaigns/camp-1' && method === 'PATCH') {
      Object.assign(srv.camp, body);
      return J(srv.camp);
    }
    if (path === '/api/desk/workspace') return J(srv.workspace());
    if (path === '/api/desk/accounts') return J(srv.accounts);
    if (path === '/api/desk/connect/x/start-held' && srv.reconnect) {
      return J({ flow_id: 'fixture-signin', claim: 'fixture', profile: 'fixture', auth_url: '' }, 201);
    }
    if (path === '/api/desk/connect/flows/fixture-signin') return J({ status: 'done' });
    if (path === '/api/desk/pieces' && method === 'GET') return J(JSON.parse(JSON.stringify(srv.pieces)));
    if (path === '/api/desk/pieces/p-c/versions/v-c/posted' && method === 'POST') {
      const p = srv.pieces[2];
      p.versions[0].state = 'you_reported';
      return J(p);
    }
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/approve$/);
    if (m && method === 'POST') {
      if (srv.gate) await srv.gate;   // a slow answer: the screen can be re-painted before it comes
      const p = srv.pieces.find((x) => x.id === m[1]);
      const v = p.versions.find((x) => x.id === m[2]);
      const acc = srv.accounts.find((a) => a.id === v.channelId);
      if (!body.digest) return J({ error: 'say which version of the post you are approving' }, 400);
      if (srv.hold.has(v.id)) { v.state = 'held'; v.failure = { reason: 'the campaign is paused', at: '2026-10-01T00:00:00Z' }; return J(p); }
      if (srv.reconnect) {
        v.state = 'failed';
        v.failure = { reason: 'X was connected without permission to upload pictures and video.', code: 'reconnect', at: '2026-12-14T19:01:26Z' };
        v.approved = { by: 'human', publish_now: true, digest: v.approvalDigest };
        return J(p);
      }
      const future = !('scheduled_at' in body) && v.publishAt && Date.parse(v.publishAt) > Date.now();
      if (future) { v.state = 'scheduled'; v.approved = { by: 'human' }; }
      else if (acc.capability === 'manual' || body.by_hand) {
        v.state = 'approved'; v.approved = { by: 'human' };
        v.manual = { title: `Post "${p.title}"`, platform: acc.platform, account_id: acc.id, copy_text: v.body || p.body, share_url: null };
      } else { v.state = 'submitted'; v.approved = { by: 'human' }; v.receipt = { post_id: '1', permalink: 'https://x.com/i/status/1' }; }
      v.approvalDigest = `${v.approvalDigest}|approved`;   // what the poll sees change once it is approved
      return srv.loseApprovalReply ? route.abort() : J(p);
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
async function guided(browser, width) {
  const srv = makeServer();
  const selected = srv.pieces[0].versions[0];
  selected.state = 'scheduled';
  const { ctx, page } = await newPage(browser, srv, width);
  await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'v-a' }));
  await page.evaluate(() => {
    window.openVaultUnlock = () => window.dispatchEvent(new Event('vault-unlocked'));
  });
  srv.next['POST /api/desk/pieces/p-a/versions/v-a/approve'] = { code: 'vault_locked', error: 'Unlock the vault to publish this post.' };
  await page.click('[data-publish-now]');
  await page.click('[data-publish-fix="vault_locked"]');
  await page.locator('[data-review-result][data-state="submitted"]').waitFor();
  selected.state = 'verified_published';
  const confirmed = page.locator('[data-review-result][data-state="verified_published"]');
  await confirmed.waitFor({ timeout: 12000 });
  check(await confirmed.locator('a').getAttribute('href') === selected.receipt.permalink
    && calls(srv, /v-a\/approve$/).length === 2,
    'vault unlock resumes the selected scheduled post and confirmation keeps its receipt', 'unexpected receipt or create count');
  await ctx.close();
}

async function lostReply(browser) {
  const srv = makeServer();
  srv.loseApprovalReply = true;
  const { ctx, page } = await newPage(browser, srv);
  await openReview(page, 'v-a');
  await page.click('[data-publish-now]');
  const receipt = page.locator('[data-review-result][data-state="submitted"]');
  await receipt.waitFor({ timeout: 8000 });
  check(await receipt.locator('a').getAttribute('href') === srv.pieces[0].versions[0].receipt.permalink
    && calls(srv, /v-a\/approve$/).length === 1, 'lost response recovers the stored receipt without a second send', 'missing or duplicate send');
  await ctx.close();
}

async function reconnectX(browser, width) {
  const srv = makeServer();
  srv.reconnect = true;
  const { ctx, page, pageErrors } = await newPage(browser, srv, width);
  await openReview(page, 'v-a');
  await page.evaluate(() => { window.openBrowserPane = () => {}; window.__deskGuidePollMs = 30; });
  await page.click('[data-publish-now]');
  const result = page.locator('[data-review-result][data-state="failed"]');
  const alert = result.getByRole('alert');
  await alert.waitFor();
  const box = await alert.boundingBox();
  check(/Publish failed.*Nothing was posted/.test(await alert.innerText()) && box.y >= 0 && box.y < page.viewportSize().height
    && /without permission to upload/.test(await result.innerText()) && /First post/.test(await result.innerText()),
    'selected post announces the X media failure in view', 'failure is unclear or outside the viewport');
  await result.getByRole('button', { name: 'Reconnect account' }).click();
  await until(() => calls(srv, /start-held$/).length);
  const start = calls(srv, /start-held$/)[0].body;
  check(start.account_id === 'ch-x' && start.release.piece_id === 'p-a' && start.release.version_id === 'v-a'
    && start.release.digest === 'd-v-a', 'reconnect names the same approved release', 'wrong release');
  await until(() => srv.log.some(r => r.path.endsWith('/fixture-signin')));
  const selected = srv.pieces[0].versions[0];
  Object.assign(selected, { state: 'submitted', failure: null, receipt: { post_id: '123', permalink: 'https://x.com/i/status/123' } });
  await page.locator('[data-review-result][data-state="submitted"]').waitFor();
  selected.state = 'verified_published';
  const confirmed = page.locator('[data-review-result][data-state="verified_published"]');
  await confirmed.waitFor();
  check(await confirmed.locator('a').getAttribute('href') === selected.receipt.permalink
    && calls(srv, /approve$/).length === 1 && !realErrors(pageErrors).length,
    'one approval through reconnect, pending receipt and confirmed permalink', JSON.stringify(pageErrors));
  await ctx.close();
}

async function repairCases(browser, width) {
  for (const code of ['campaign_budget', 'campaign_held', 'edit_post', 'account_not_ready']) {
    const srv = makeServer();
    if (code === 'campaign_held') srv.camp.state = 'paused';
    if (code === 'account_not_ready') Object.assign(srv.accounts[0], { platform: 'linkedin', organization_id: '123' });
    const { ctx, page } = await newPage(browser, srv, width);
    await openReview(page, 'v-a');
    srv.next['POST /api/desk/pieces/p-a/versions/v-a/approve'] = { code, error: 'Resolve this publishing step.' };
    await page.click('[data-publish-now]');
    const repair = page.locator('[data-publish-fix]');
    await repair.click();
    if (code === 'campaign_budget') {
      await page.locator('[data-publish-step] input').fill('5000');
      await page.getByRole('button', { name: 'Save budget and continue' }).click();
    } else if (code === 'edit_post') {
      await page.locator('[data-publish-step] textarea').fill('Corrected caption');
      await page.locator('[data-publish-step] [data-save]').click();
    } else if (code === 'campaign_held') {
      await page.click('[data-confirm-accept]');
    }
    if (code === 'account_not_ready') {
      await page.locator('[data-review-task]').waitFor();
      check(await page.locator('[data-task-share]').getAttribute('href') === 'https://www.linkedin.com/company/123/admin/'
        && calls(srv, /v-a\/approve$/)[1]?.body.by_hand === true,
        'unavailable LinkedIn API offers the selected Page by hand', 'missing Page task');
    } else {
      await page.locator('[data-review-result][data-state="submitted"]').waitFor({ timeout: 8000 });
      check(calls(srv, /v-a\/approve$/).length === 2 && (code === 'edit_post' ? srv.pieces[0].versions[0].body === 'Corrected caption'
        : code === 'campaign_held' ? srv.camp.state === 'active' : srv.camp.how?.budget?.amount === 5000),
        code + ' resumes publication after saving the requested change', 'change or receipt missing');
    }
    await ctx.close();
  }
}

async function variants(browser, width = 1440) {
  const srv = makeServer();
  srv.accounts.find(a => a.id === 'ch-blog').identity = 'https://example.test/blog';
  srv.pieces[2].versions[0].publishAt = '2099-01-17T15:00:00Z';
  const { ctx, page } = await newPage(browser, srv, width);
  await openReview(page, 'v-a');
  await clearToasts(page);
  await page.click('[data-publish-now]');
  await page.locator('[data-review-result][data-state="submitted"]').waitFor();
  const body = calls(srv, /v-a\/approve$/)[0].body;
  check(body.scheduled_at === null && await page.locator('[data-result-posted]').isVisible(),
    'direct Publish now stays on the receipt until confirmed', 'receipt missing');
  await page.evaluate(() => window.deskV1Nav('review', {campaignId: 'camp-1', versionId: 'v-c'}));
  check(/Publish now by hand/.test(await primary(page).innerText()), 'the manual account is next, labelled as a publishing task', 'label: ' + await primary(page).innerText());
  await clearToasts(page);
  await primary(page).click();
  const task = page.locator('[data-review-task]');
  await task.waitFor();
  check(calls(srv, /v-c\/approve$/)[0]?.body.scheduled_at === null, 'by hand opens now despite the future time', 'manual approval retained its future time');
  check(await task.locator('[data-task-share]').getAttribute('href') === 'https://example.test/blog',
    'Open blog points to the configured destination', 'wrong destination');
  await page.evaluate(() => window.deskV1Nav('home'));
  await page.locator('[data-home-filter="tasks"]').click();
  await page.locator('[data-open-publishing-task="v-c"]').click();
  await task.waitFor();
  await page.click('[data-post-it-more] > summary');   // the rest of the task sits under Post it (MC-1301)
  check(await task.locator('[data-task-text]').inputValue() === 'The third post body.' && await task.locator('[data-task-copy]').isVisible(),
    'Publishing tasks reopens the approved copy', 'missing approved copy');
  await task.locator('[data-task-posted]').click();
  await settle(page, () => document.querySelector('[data-review-result]')?.dataset.state === 'you_reported');
  await page.evaluate(() => window.deskV1Nav('home'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  check(!await page.locator('[data-open-publishing-task="v-c"]').count() && await page.locator('[data-home-filter="tasks"] .dc-count').innerText() === '1',
    'recording completion removes only the completed task', 'completed task still listed');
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
  ['X release reconnect at 1440', browser => reconnectX(browser, 1440)],
  ['X release reconnect at 390', browser => reconnectX(browser, 390)],
  ['1. approve with more queued', advances],
  ['2. approve the last', lastOne],
  ['3-4. refused and cancelled stay', stays],
  ['5. publish now and manual at 1440', variants],
  ['5. publish now and manual at 390', browser => variants(browser, 390)],
  ['guided vault repair and receipt at 1440', browser => guided(browser, 1440)],
  ['guided vault repair and receipt at 390', browser => guided(browser, 390)],
  ['campaign and LinkedIn repairs at 1440', browser => repairCases(browser, 1440)],
  ['campaign and LinkedIn repairs at 390', browser => repairCases(browser, 390)],
  ['lost approval reply', lostReply],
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
