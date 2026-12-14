#!/usr/bin/env node
/**
 * Desk v1 Review — a video piece made from an UPLOADED film can be reviewed.
 *
 * Defect (2026-12-06): a live video piece has `render: null` (the server never sends
 * one) and one attached video asset. Review drew a dark placeholder, said the output
 * "hasn't rendered at the current revision yet", and disabled Approve, so a campaign's
 * uploaded films could never be reviewed. The rule is now desk-v1-review-video.js:
 * ready = a Studio render at THIS revision, or an attached film that can play.
 *
 *   A. uploaded film   -> the film is in a real player with controls (real Chrome decodes it),
 *                         the version's post text for that account is shown, Approve is enabled,
 *                         there is no placeholder box and no "hasn't rendered" note.
 *   B. no film, no render -> blocked exactly as before: placeholder, the same two sentences,
 *                         Approve disabled.
 *   C. Studio render   -> ready at this revision: Approve enabled, placeholder as before
 *                         (a render carries no file URL); a stale revision stays blocked.
 *   D. nothing about WHO approves changed: clicking Approve on the film piece opens the
 *                         passcode prompt once and POSTs /approve once.
 *
 * Runs at 1440 and 390. REAL Chrome (Playwright's bundled Chromium has no H.264); the film is
 * a real library mp4 served with Range from the fake origin. NO other network: every
 * /api/desk/* call is answered here, every other request is aborted.
 *
 * RUN   cd tools/smoke && node desk-v1-review-video.mjs        (env SMOKE_CHANNEL=chrome|msedge)
 */
import { readFileSync, readdirSync, mkdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const SHOTS = resolve(REPO_ROOT, '_scratch', 'review_video');
mkdirSync(SHOTS, { recursive: true });
const STATIC = loadStaticJsCss(REPO_ROOT);

// ── the real film, served with Range ────────────────────────────────────────
const dir = resolve(REPO_ROOT, 'data/uploads/desk/library/video/Folder-9baf8d221e8c48ebb40a6f359c2a29a4');
const MP4 = process.env.SMOKE_MP4 || resolve(dir, readdirSync(dir).find((f) => f.startsWith('promo-hand-it-over') && f.endsWith('.mp4')));
if (!existsSync(MP4)) { console.error('no film at ' + MP4); process.exit(2); }
const FILM = readFileSync(MP4);
const SIZE = FILM.length;
const FILM_URL = ORIGIN + '/film.mp4';

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, bad_) => (cond ? ok(good) : fail(bad_ || good));

const LI_TEXT = 'Hand it over. Your agent keeps working while you are away. (LinkedIn cut)';
const BLOCKED_WORDS = 'Render this version before it can be approved';
const NOTE_WORDS = 'This output hasn’t rendered at the current revision yet';

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const acct = (id, platform, capability) => ({
    id, platform, identity: '@' + id, label: id.toUpperCase(), capability, voice: '', connected: true,
    publish: { ready: true, reason: null, secret: null, unattended_ok: null },
  });
  const accounts = [acct('ch-li-hand', 'linkedin', 'manual'), acct('ch-x-api', 'x', 'direct')];
  const ver = (id, extra = {}) => ({ id, channelId: 'ch-li-hand', state: 'needs_review', revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [], format: '16:9', ...extra });
  const film = { id: 'a1', kind: 'video', title: 'promo-hand-it-over.mp4', path: 'x', src: null, play: FILM_URL };
  const pieces = [
    // A: uploaded film, render null (what the live server sends)
    { id: 'p-film', campaignId: 'camp-1', kind: 'video', title: 'In their own words', body: 'Piece-level copy.', assets: [film], render: null, versions: [ver('v-film', { body: LI_TEXT })] },
    // B: nothing attached, nothing rendered
    { id: 'p-bare', campaignId: 'camp-1', kind: 'video', title: 'Bare video', body: 'No film here.', assets: [], render: null, versions: [ver('v-bare', { channelId: 'ch-x-api', body: 'Bare text.' })] },
    // C: a Studio render, ready at this revision / stale
    { id: 'p-render', campaignId: 'camp-1', kind: 'video', title: 'Rendered video', body: 'Rendered.', assets: [], render: { jobId: 'job-1', status: 'ready', revision: 2 }, versions: [ver('v-render', { channelId: 'ch-x-api', revision: 2, body: 'Rendered text.' })] },
    { id: 'p-stale', campaignId: 'camp-1', kind: 'video', title: 'Stale video', body: 'Stale.', assets: [], render: { jobId: 'job-2', status: 'ready', revision: 1 }, versions: [ver('v-stale', { channelId: 'ch-x-api', revision: 2, body: 'Stale text.' })] },
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  const srv = { log: [], fx, pieces, accounts, projects, camp, approves: [] };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: JSON.parse(JSON.stringify(pieces)) });
  return srv;
}

async function newPage(browser, srv, width) {
  const ctx = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 1100 }, hasTouch: width === 390, isMobile: width === 390 });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript(() => { window.__deskV1ReviewPollMs = 60; window.prompt = (_m, d) => d; });
  await page.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/film.mp4') {
      const rg = /bytes=(d+)-(d*)/.exec(req.headers().range || '');
      if (!rg) return route.fulfill({ status: 200, headers: { 'content-type': 'video/mp4', 'accept-ranges': 'bytes' }, body: FILM });
      const from = +rg[1], to = rg[2] ? +rg[2] : SIZE - 1;
      return route.fulfill({ status: 206, headers: { 'content-type': 'video/mp4', 'accept-ranges': 'bytes', 'content-range': `bytes ${from}-${to}/${SIZE}` }, body: FILM.subarray(from, to + 1) });
    }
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
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/approve$/);
    if (m && method === 'POST') {
      const p = srv.pieces.find((x) => x.id === m[1]);
      const v = p.versions.find((x) => x.id === m[2]);
      srv.approves.push({ vid: v.id, body });
      v.state = 'approved'; v.approved = { by: 'human' };
      v.manual = { title: `Post "${p.title}"`, platform: 'linkedin', account_id: 'ch-li-hand', copy_text: v.body, share_url: null };
      return J(p);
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

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 10000 });
async function open(page, versionId) {
  await settle(page, () => window.DeskV1Store.state().campaigns.length > 0 && window.DeskV1Store.state().families.length >= 4);
  await page.evaluate((v) => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: v }), versionId);
  await settle(page, (v) => !!document.querySelector('.desk-v1-review .desk-v1-review-video') && !!document.querySelector('[data-act-primary]'), versionId);
}
const primaryState = (page) => page.evaluate(() => {
  const b = document.querySelector('[data-act-primary]');
  return { disabled: b.disabled, reason: ((document.querySelector('.desk-v1-review-reason') || {}).innerText || '').trim() };
});

async function run(browser, width) {
  console.log(`\n== ${width}px ==`);
  const srv = makeServer();
  const { ctx, page, pageErrors } = await newPage(browser, srv, width);

  // A. uploaded film
  await open(page, 'v-film');
  await settle(page, () => { const v = document.querySelector("[data-review-film] video"); return v && v.readyState >= 2; }).catch(async (e) => { console.log(JSON.stringify(await page.evaluate(() => { const v = document.querySelector("[data-review-film] video"); return { html: (document.querySelector(".desk-v1-review-main") || {}).innerHTML, rs: v && v.readyState, ns: v && v.networkState, err: v && v.error && v.error.message, src: v && v.currentSrc }; }))); throw e; });
  await page.waitForTimeout(800);
  const a = await page.evaluate(() => {
    const v = document.querySelector('[data-review-film] video');
    const card = document.querySelector('[data-review-film]');
    return {
      hasVideo: !!v, controls: v && v.hasAttribute('controls'), src: v && v.getAttribute('src'),
      vw: v && v.videoWidth, err: v && v.error && v.error.code, t: v && v.currentTime,
      text: card ? card.innerText : '', placeholder: !!document.querySelector('.desk-v1-review-videobox'),
      note: ((document.querySelector('.desk-v1-review-videonote') || {}).innerText || ''),
      box: v && { w: Math.round(v.getBoundingClientRect().width), h: Math.round(v.getBoundingClientRect().height) },
      scrollW: document.documentElement.scrollWidth,
    };
  });
  check(a.hasVideo && a.controls, 'A: the film is in a real <video> with controls');
  check(a.src === FILM_URL, 'A: the player points at the attached asset\'s play URL');
  check(a.err == null && a.vw > 0, `A: Chrome decoded the film (${a.vw}px wide, no media error)`);
  check(a.text.includes(LI_TEXT), 'A: the version\'s own post text for that account is shown (not the piece copy)');
  check(!a.text.includes('Piece-level copy.'), 'A: the piece-level copy is not shown in place of the version text');
  check(!a.placeholder && !a.note.includes(NOTE_WORDS), 'A: no placeholder box and no "hasn\'t rendered" note');
  check(a.box && a.box.w > 100 && a.box.h > 50, `A: the player has a real size (${a.box && a.box.w}x${a.box && a.box.h})`);
  check(a.scrollW <= width + 1, `A: no horizontal overflow (scrollWidth ${a.scrollW})`);
  check(a.t > 0.5, `A: the opening frame is not the dark one (shared late frame, t=${(a.t || 0).toFixed(1)}s)`);
  const pa = await primaryState(page);
  check(!pa.disabled && !pa.reason.includes('Render this version'), 'A: Approve is enabled');
  await page.screenshot({ path: resolve(SHOTS, `film-${width}.png`) });

  // D. who approves is unchanged: one passcode prompt, one POST
  srv.log.length = 0;
  await page.click('[data-act-primary]');
  await settle(page, () => window.__proofs.length === 1);
  await page.waitForTimeout(300);
  const proofs = await page.evaluate(() => window.__proofs);
  const posts = srv.log.filter((r) => r.method === 'POST' && /\/approve$/.test(r.path));
  check(proofs.length === 1 && /\/versions\/v-film\/approve$/.test(proofs[0].url) && posts.length === 1,
    'D: Approve goes through the passcode prompt once and POSTs /approve once');

  // B. neither film nor render
  await open(page, 'v-bare');
  const b = await page.evaluate(() => ({
    placeholder: !!document.querySelector('.desk-v1-review-videobox'), film: !!document.querySelector('[data-review-film]'),
    note: ((document.querySelector('.desk-v1-review-videonote') || {}).innerText || '').trim(),
  }));
  const pb = await primaryState(page);
  check(b.placeholder && !b.film && b.note.startsWith(NOTE_WORDS), 'B: no film, no render: placeholder and the same note words');
  check(pb.disabled && pb.reason === BLOCKED_WORDS, `B: Approve is disabled with "${pb.reason}"`);
  await page.screenshot({ path: resolve(SHOTS, `blocked-${width}.png`) });

  // C. Studio render
  await open(page, 'v-render');
  const c = await page.evaluate(() => ({ placeholder: !!document.querySelector('.desk-v1-review-videobox'), film: !!document.querySelector('[data-review-film]'), note: !!document.querySelector('.desk-v1-review-videonote') }));
  const pc = await primaryState(page);
  check(c.placeholder && !c.film && !c.note && !pc.disabled, 'C: a Studio render ready at this revision: placeholder as before, no note, Approve enabled');
  await open(page, 'v-stale');
  const ps = await primaryState(page);
  check(ps.disabled && ps.reason === BLOCKED_WORDS, 'C: a render at an older revision stays blocked with the same words');

  const errs = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  check(errs.length === 0, 'no page errors', 'page errors: ' + JSON.stringify(errs));
  await ctx.close();
}

const channel = process.env.SMOKE_CHANNEL || 'chrome';
const browser = await chromium.launch({ channel, headless: true });
console.log(`real ${channel} ${browser.version()}; film ${MP4.split(/[\\/]/).pop()}`);
try {
  for (const w of [1440, 390]) await run(browser, w);
} finally {
  await browser.close();
}
console.log(bad ? `\nFAIL: ${bad} check(s)` : '\nall review-video checks hold');
process.exit(bad ? 1 : 0);
