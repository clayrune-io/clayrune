#!/usr/bin/env node
/**
 * The same film twice on one account. Ron, 2026-12-25: a post in the review queue held a
 * film he had already put on that account from another post, and nothing said so. The
 * queue card and the review screen must say it was posted, with the send buttons off,
 * until he chooses to post it again. A film sent to a DIFFERENT account, or a post that
 * was deleted, must not trigger it. Desktop and phone.
 *
 * NO real network: every /api/desk/* call is answered here.
 *
 * RUN   cd tools/smoke && node desk-v1-already-posted.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(REPO_ROOT);
const ORIGIN = 'http://mc.smoke.test';

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const accounts = [{
    id: 'ch-x', platform: 'x', identity: '@ch-x', label: 'CH-X', capability: 'direct', voice: '', connected: true,
    publish: { ready: true, reason: null, secret: 'x.oauth-token', unattended_ok: true },
  }];
  const pieces = [{
    id: 'p-1', campaignId: 'camp-1', kind: 'video', title: 'A video', body: '',
    assets: [{ id: 'a1', kind: 'video', path: 'lib/film.mp4', play: '/media/film.mp4', name: 'film.mp4' }],
    render: { jobId: 'j1', status: 'ready', revision: 0 },
    versions: [{ id: 'v-x', channelId: 'ch-x', state: 'needs_review', revision: 0, body: 'New words.', claimsState: {}, approved: null, failure: null, claims: [] }],
  }, {
    // The same film in another post, already up on the same account.
    id: 'p-2', campaignId: 'camp-1', kind: 'video', title: 'A video (copy)', body: '',
    assets: [{ id: 'a2', kind: 'video', path: 'lib/film.mp4', play: '/media/film.mp4', name: 'film.mp4' }],
    versions: [{ id: 'v-sent', channelId: 'ch-x', state: 'you_reported', revision: 0, body: 'Old words.', claimsState: {}, approved: null, failure: null, claims: [],
      publishedAt: '2026-12-18T22:10:29Z', receipt: { permalink: 'https://x.com/a/status/1', reported: true } }],
  }];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  const srv = { log: [], fx, pieces, projects };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: JSON.parse(JSON.stringify(pieces)) });
  return srv;
}

async function newPage(browser, srv, viewport) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript(() => { window.__deskV1ReviewPollMs = 60000; });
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
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const p = srv.pieces.find((x) => x.id === m[1]);
      const v = p.versions.find((x) => x.id === m[2]);
      if ('body' in body) v.body = body.body;
      return J(p);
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

async function run(browser, viewport) {
  const at = viewport.width + ': ';
  const check = (cond, good, wrong) => (cond ? ok(at + good) : fail(at + wrong));
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv, viewport);
  try {
    await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0);
    await page.click('[data-home-filter="review"]');
    const approve = page.locator('[data-rq-approve="v-x"]');
    await approve.waitFor({ timeout: 8000 });
    check(await approve.isDisabled(), 'the queue card cannot be approved', 'the queue offers Approve on a film already posted');
    const why = await page.locator('[data-rq-card="v-x"] [data-rq-blocked]').innerText();
    check(/already posted to CH-X on .*18/.test(why), 'the card says when it was posted', 'the card says ' + JSON.stringify(why));

    // Only the same account counts, and a deleted post does not.
    const variants = await page.evaluate(() => {
      const all = window.DeskV1Store.state().families;
      const mine = all.find((f) => f.id === 'p-1');
      const sent = all.find((f) => f.id === 'p-2').versions[0];
      const look = (change) => {
        const was = { ...sent };
        Object.assign(sent, change);
        const hit = !!window.DeskV1AlreadyPosted.find(mine, mine.versions[0]);
        Object.keys(change).forEach((key) => delete sent[key]);
        Object.assign(sent, was);
        return hit;
      };
      return { same: look({}), other: look({ channelId: 'ch-y' }), deleted: look({ deleted: true }), draft: look({ state: 'drafting' }), unsure: look({ state: 'unknown_outcome' }) };
    });
    check(JSON.stringify(variants) === JSON.stringify({ same: true, other: false, deleted: false, draft: false, unsure: true }),
      'other accounts, deleted posts and drafts do not count', 'matching is wrong: ' + JSON.stringify(variants));

    await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'v-x' }));
    const notice = page.locator('[data-already-posted]');
    await notice.waitFor({ timeout: 8000 });
    const off = () => page.evaluate(() => ['[data-act-primary]', '[data-publish-now]'].map((s) => document.querySelector(s)?.disabled));
    check((await off()).every((v) => v === true), 'Approve and Publish now are off', 'a button is on: ' + JSON.stringify(await off()));
    check((await page.locator('.desk-v1-review-rail').innerText()).includes('Already posted to this account'), 'the rail says why', 'the rail does not say why');
    check(await page.locator('[data-already-posted-link]').getAttribute('href') === 'https://x.com/a/status/1', 'it links to the post', 'no link to the post');
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${viewport.width}.png` });

    await page.click('[data-already-posted-again]');
    check((await notice.count()) === 0 && (await off()).every((v) => v === false), 'Post it again anyway turns them on', 'still held: ' + JSON.stringify(await off()));
    check(srv.log.every((r) => r.method === 'GET'), 'nothing was sent by asking', 'something was written');
    check(pageErrors.length === 0, 'no page errors', 'page errors: ' + pageErrors.join(' | '));
  } finally {
    await ctx.close();
  }
}

const browser = await chromium.launch();
try {
  await Promise.all([{ width: 1440, height: 1000 }, { width: 390, height: 844 }].map((v) => run(browser, v)));
} finally {
  await browser.close();
}
if (bad) { console.error(`\n✗ ${bad} check(s) failed`); process.exit(1); }
console.log('\nall checks passed');
