#!/usr/bin/env node
/**
 * An article draft with a time on it. Ron, 2026-12-25: he set 11:05 on a blog post nobody
 * had approved. The sheet closed without a word, nothing was posted, and an article had no
 * button that sends it to review. A website post also never goes out by the clock. Setting a time on a draft must say it will not post, and
 * Send to review must open the review screen on it, from the calendar sheet and from the
 * piece page. A drag, an approved post and an Autopilot draft get no warning.
 *
 * NO real network: every /api/desk/* call is answered here.
 *
 * RUN   cd tools/smoke && node desk-v1-draft-review.mjs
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
    id: 'ch-blog', platform: 'blog', identity: 'https://site.example/blog', label: 'Site blog', account_kind: 'own_website', capability: 'direct', voice: '', connected: true,
    publish: { ready: true, reason: null, secret: null, unattended_ok: true },
  }, {
    id: 'ch-x', platform: 'x', identity: '@x', label: 'X account', capability: 'direct', voice: '', connected: true,
    publish: { ready: true, reason: null, secret: null, unattended_ok: true },
  }];
  const past = new Date(Date.now() - 60 * 60000).toISOString();
  const ahead = new Date(Date.now() + 26 * 3600000).toISOString();
  const v = (id, state, extra) => ({ id, channelId: 'ch-blog', state, revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [], ...extra });
  const article = (id, title, campaignId, version) => ({ id, campaignId, projectId: projects[0].id, kind: 'article', title, body: 'The whole article.', assets: [], versions: [version] });
  const pieces = [
    article('p-late', 'Late article', null, v('v-late', 'drafting', { publishAt: past })),
    article('p-page', 'Page article', null, v('v-page', 'drafting', { publishAt: past })),
    article('p-ok', 'Approved article', null, v('v-ok', 'scheduled', { channelId: 'ch-x', publishAt: ahead, approved: { at: past, by: 'ron' } })),
    article('p-auto', 'Autopilot article', 'camp-1', v('v-auto', 'drafting', { channelId: 'ch-x', publishAt: ahead })),
    article('p-x', 'Draft for X', null, v('v-x', 'drafting', { channelId: 'ch-x', publishAt: ahead })),
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  camp.autopilot = { enabled: true };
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
      if (srv.refuse) return J({ error: 'the store is read-only' }, 409);
      if ('scheduled_at' in body) v.publishAt = body.scheduled_at;
      if (body.state) v.state = body.state;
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

const patches = (srv, id) => srv.log.filter((r) => r.method === 'PATCH' && r.path.endsWith('/versions/' + id)).map((r) => r.body);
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
    const toasts = () => page.evaluate(() => document.body.innerText);
    const NOTE = 'It will not post on its own. The time is saved, but a website post waits for you to press Publish now. Send it to review to get a reminder.';
    const open = (id) => page.evaluate((vid) => {
      const { families } = window.DeskV1Store.state();
      const fam = families.find((f) => f.versions.some((x) => x.id === vid));
      window.DeskV1CalendarDetail.open(document.querySelector('.desk-v1-calendar button'), fam, fam.versions[0], () => {});
    }, id);

    // the calendar's own control, on the late chip
    await page.click('[data-home-filter="passed"]');
    await page.locator('[data-cal-move-it="v-late"]:visible').click();
    const sheet = page.locator('[data-cal-detail]');
    check((await sheet.innerText()).includes('Nothing was posted at this time. Posts to your website go out when you press Publish now, never on their own. This is still a draft: send it to review first.'),
      'the sheet says why nothing was posted', 'sheet reads: ' + await sheet.innerText());
    const box = await sheet.locator('[data-draft-to-review]').boundingBox();
    check(box.x >= 0 && box.x + box.width <= viewport.width && (viewport.width > 960 || box.height >= 44), 'Send to review fits', 'button box ' + JSON.stringify(box));
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-sheet-${viewport.width}.png` });
    const soon = await page.evaluate(() => { const d = new Date(Date.now() + 2 * 3600000); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); });
    await sheet.locator('[data-kbd-when]').fill(soon);
    await sheet.locator('[data-kbd-move]').click();
    check(await until(async () => (await toasts()).includes(NOTE)), 'setting a time says it will not post yet', 'no notice after Set time');
    check(JSON.stringify(patches(srv, 'v-late').map((x) => Object.keys(x))) === '[["scheduled_at"]]', 'only the time was saved', JSON.stringify(patches(srv, 'v-late')));
    if (process.env.SHOT) await page.waitForTimeout(600);
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-toast-${viewport.width}.png` });
    await page.getByRole('button', { name: 'Send to review' }).last().click();
    await page.waitForSelector('.desk-v1-review-title', { timeout: 8000 });
    check((await page.innerText('.desk-v1-review-title')).trim() === 'Late article', 'it opens the review of that article', 'another review opened');
    check(srv.pieces[0].versions[0].state === 'needs_review' && !!srv.pieces[0].versions[0].publishAt, 'in review, time kept', JSON.stringify(srv.pieces[0].versions[0]));
    check(await page.evaluate(() => document.querySelector('[data-publish-now]')?.disabled === false), 'and Publish now is there to press', 'Publish now is off');
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-review-${viewport.width}.png` });

    // the piece page
    await page.evaluate(() => window.deskV1Nav('piece', { familyId: 'p-page' }));
    const row = page.locator('[data-piece-section="versions"] [data-draft-to-review="v-page"]');
    await row.waitFor();
    if (process.env.SHOT) { await row.scrollIntoViewIfNeeded(); await page.screenshot({ path: `${process.env.SHOT}-piece-${viewport.width}.png` }); }
    srv.refuse = true;
    await row.click();
    check(await until(async () => (await toasts()).includes('Not sent to review: ')), 'a refusal is said', 'a refusal was silent');
    check(await page.evaluate(() => window.DeskV1Store.state().families.find((f) => f.id === 'p-page').versions[0].state) === 'drafting', 'and it stays a draft', 'the page shows it in review');
    srv.refuse = false;
    await row.click();
    await page.waitForFunction(() => document.querySelector('.desk-v1-review-title')?.innerText.trim() === 'Page article', null, { timeout: 8000 });
    ok(at + 'the piece page sends an article to review');

    // no warning where the post will go out without this step
    await page.evaluate(() => window.sidebarNav('social'));
    await page.evaluate(() => window.deskV1Nav('calendar', {}));
    await page.waitForSelector('.desk-v1-calendar button');
    await open('v-late');
    const note = page.locator('[data-draft-review]');
    check((await note.innerText()).trim() === 'Posts to your website go out when you press Publish now, never on their own. You get a reminder at the set time.',
      'a website post in review says it waits for Publish now', 'reads: ' + await note.innerText());
    await open('v-x');
    check((await note.innerText()).includes('This is still a draft. It will not post until you approve it, even with a time set.'),
      'a draft for another account asks for approval', 'reads: ' + await note.innerText());
    for (const id of ['v-ok', 'v-auto']) {
      await open(id);
      check(await page.locator('[data-cal-detail]').count() === 1 && await page.locator('[data-draft-review]').count() === 0, id + ': no warning', id + ': a warning is shown');
    }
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
