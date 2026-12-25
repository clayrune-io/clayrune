#!/usr/bin/env node
/**
 * A post with NO text on the review screen. Ron, 2026-12-25: Publish was offered on a
 * video post nobody had written text for, then came back "Publish failed", and Edit text
 * had nothing to type into. With no text, Approve and Publish now must be off and say why,
 * and a box must be there to write it in. Writing turns both on without replacing the box
 * being typed in; emptying it turns them off again. Desktop and phone.
 *
 * NO real network: every /api/desk/* call is answered here.
 *
 * RUN   cd tools/smoke && node desk-v1-review-no-text.mjs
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
    assets: [{ id: 'a1', kind: 'video', play: '/media/film.mp4', name: 'film.mp4' }],
    render: { jobId: 'j1', status: 'ready', revision: 0 },
    versions: [{ id: 'v-x', channelId: 'ch-x', state: 'needs_review', revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [] }],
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

const REASON = 'Write the post text first';
const BOX = '[data-review-notext-input]';
const patches = (srv) => srv.log.filter((r) => r.method === 'PATCH' && /\/versions\/v-x$/.test(r.path));
const stored = (srv) => srv.pieces[0].versions[0].body;
async function until(pred, ms = 6000) {
  const t0 = Date.now();
  while (!(await pred())) { if (Date.now() - t0 > ms) return false; await new Promise((r) => setTimeout(r, 25)); }
  return true;
}

async function run(browser, viewport) {
  const at = viewport.width + ': ';
  const check = (cond, good, wrong) => (cond ? ok(at + good) : fail(at + wrong));
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv, viewport);
  try {
    await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0);
    await page.click('[data-home-filter="review"]');
    await page.waitForSelector('[data-rq-approve="v-x"]', { timeout: 8000 });
    check(await page.locator('[data-rq-approve="v-x"]').isDisabled(), 'Desk home: its card cannot be approved', 'Desk home offers Approve with no text');
    check((await page.locator('#desk-v1-shell, .desk-v1-shell').first().innerText()).includes('This post has no text yet. Open Review to write it.'),
      'the card says what to do', 'the card does not say why');
    await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'v-x' }));
    await page.waitForSelector('.desk-v1-review');
    const off = () => page.evaluate(() => ['[data-act-primary]', '[data-publish-now]'].map((s) => document.querySelector(s)?.disabled));
    const both = (want) => async () => (await off()).every((v) => v === want);

    check(await both(true)(), 'Approve and Publish now are off with no text', 'a button is on with no text: ' + JSON.stringify(await off()));
    check((await page.locator('.desk-v1-review-rail').innerText()).includes(REASON), 'the rail says why', 'the rail does not say why');
    check(await page.locator(BOX).isVisible(), 'the text box is there in Review', 'no text box in Review');
    check((await page.locator('[data-review-notext]').innerText()).includes('CH-X'), 'it names the account', 'the account is not named');

    await page.click('[data-mode-btn="edit"]');
    check(await until(() => page.evaluate((s) => document.activeElement === document.querySelector(s), BOX)),
      'Edit text puts the cursor in the box', 'Edit text did not reach the box');
    check((await page.locator(BOX).count()) === 1, 'one box, not two', 'more than one box');

    await page.evaluate((s) => { document.querySelector(s).__same = true; }, BOX);
    await page.locator(BOX).pressSequentially('Three likes.');
    check(await until(both(false)), 'both buttons turn on as text is written', 'still off after writing: ' + JSON.stringify(await off()));
    check(!(await page.locator('.desk-v1-review-rail').innerText()).includes(REASON), 'the reason is gone', 'the reason is still shown');
    check(await until(() => stored(srv) === 'Three likes.'), 'the text is saved', 'server holds ' + JSON.stringify(stored(srv)));
    await page.locator(BOX).pressSequentially(' More.');
    check(await until(() => stored(srv) === 'Three likes. More.'), 'typing goes on after a save', 'server holds ' + JSON.stringify(stored(srv)));
    check(await page.evaluate((s) => document.querySelector(s)?.__same === true, BOX), 'the box was never replaced', 'the box was redrawn while typing');
    check(patches(srv).every((r) => JSON.stringify(Object.keys(r.body)) === '["body"]') && srv.pieces[0].body === '',
      "only this account's text was written", 'something else was written');
    check((await page.locator('[data-review-film]').innerText()).includes('Three likes. More.'), 'the preview shows it', 'the preview does not show it');
    check((await page.locator('[data-literal-text]').innerText()).includes('Three likes. More.'), 'the exact-text block shows it', 'the exact-text block does not show it');

    await page.locator(BOX).fill('   ');
    check(await until(both(true)), 'emptied again: both buttons are off', 'a button stayed on: ' + JSON.stringify(await off()));
    const wide = await page.evaluate((s) => document.querySelector(s).getBoundingClientRect().right <= innerWidth, BOX);
    check(wide, 'the box fits the screen', 'the box runs off the screen');
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${viewport.width}.png` });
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
