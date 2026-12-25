#!/usr/bin/env node
/**
 * Desk v1 — a due post's notice and its one button (MC-1301 unit 2A: static/js/desk-post-link.js,
 * static/js/desk-v1-post-it.js), against a fake server, `desk_v1_live` ON. What the server raises
 * is pinned by tests/test_desk_due_notice.py; here: what a tap lands on and what Post it does.
 * NO real network and no real push: /api/* is answered here, other requests are aborted or blank.
 *
 *   1. A tap (cold load of the notice link, the push tap handler, an Inbox row) lands on that post.
 *   2. Post it: fills the post in (Instagram, a LinkedIn account with `fill_in`; a stop offers copy
 *      and open again), copies and opens the page (LinkedIn without it, an unknown
 *      service), presses Publish now (website), shows the repair step (failed, held).
 *   3. Exactly one main button; the other buttons are folded away, not removed.
 *
 * RUN   node tools/smoke/desk-v1-post-it.mjs            (SHOTS=<dir> for screenshots)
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
const STATIC = loadStaticJsCss(REPO_ROOT, { lazyDesk: true });      // as in production: the link loads the Desk

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, bad_) => (cond ? ok(good) : fail(bad_));

const BODY = 'A short note about restore points.';
const PAST = '2026-01-05T09:00:00Z';

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const acct = (id, platform, identity, capability, mode, extra = {}) => ({
    id, platform, identity, label: id.toUpperCase(), capability, voice: '', connected: true,
    publish: { ready: true, reason: null, secret: null, unattended_ok: null, assisted: capability === 'assisted' },
    posting: { mode }, ...extra,
  });
  const accounts = [
    acct('ch-ig', 'instagram', '@brand', 'assisted', 'post_it'),
    acct('ch-li', 'linkedin', 'Brand', 'manual', 'post_it', { organization_id: '777' }),
    acct('ch-lif', 'linkedin', 'Page', 'manual', 'post_it', { organization_id: '888', fill_in: true, browser_profile: 'linked' }),
    acct('ch-md', 'mastodon', 'https://social.example/@brand', 'manual', 'post_it'),
    acct('ch-web', 'blog', 'https://site.example/blog', 'direct', 'automatic', { account_kind: 'own_website' }),
    acct('ch-x', 'x', '@brand', 'direct', 'automatic'),
  ];
  const ver = (id, channelId, state, extra = {}) => ({
    id, channelId, state, revision: 0, body: '', claimsState: {}, approved: null, failure: null, claims: [], ...extra,
  });
  const due = (vid, account, platform) => ver(vid, account, 'approved', { approved: { by: 'human' },
    manual: { title: 'Post "Restore points"', platform, account_id: account, copy_text: BODY, share_url: null } });
  const piece = (id, version, assets = []) => ({ id, campaignId: 'camp-1', kind: 'post', title: `Restore points ${id}`, body: BODY, assets, versions: [version] });
  const image = [{ kind: 'image', title: 'picture.png', src: '/api/serve-image?path=picture.png' }];
  const pieces = [
    piece('p-ig', due('v-ig', 'ch-ig', 'instagram'), image),
    piece('p-li', due('v-li', 'ch-li', 'linkedin'), image),
    piece('p-lif', due('v-lif', 'ch-lif', 'linkedin'), image),
    piece('p-md', due('v-md', 'ch-md', 'mastodon')),
    piece('p-web', ver('v-web', 'ch-web', 'needs_review', { publishAt: PAST, approvalDigest: 'd1' })),
    piece('p-fail', ver('v-fail', 'ch-x', 'failed', { failure: { reason: 'The platform refused the post.', at: PAST } })),
    piece('p-held', ver('v-held', 'ch-x', 'held', { failure: { reason: 'the sign-in has expired', at: PAST } })),
    piece('p-unk', ver('v-unk', 'ch-x', 'unknown_outcome', { body: 'Words of its own.', failure: { reason: 'The platform did not answer', at: PAST } })),
  ];
  const ws = workspaceFromFixtures(fx);
  const camp = JSON.parse(JSON.stringify(ws.campaigns.find((c) => c.id === 'camp-1')));
  const srv = { log: [], fx, pieces, accounts, projects, camp, inbox: [] };
  srv.workspace = () => ({ ...ws, projects, accounts, campaigns: [JSON.parse(JSON.stringify(camp))], pieces: JSON.parse(JSON.stringify(pieces)) });
  return srv;
}

async function newPage(browser, srv, width, path = '/') {
  const ctx = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 900 } });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: ORIGIN }).catch(() => {});
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.addInitScript(() => {
    window.__clip = [];
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { window.__clip.push(t); } } });
    window.__proofs = [];
  });
  await ctx.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    const method = req.method();
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (url.origin !== ORIGIN) return route.fulfill({ status: 200, contentType: 'text/html', body: '<title>network</title>' });
    if (p === '/' || p === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (STATIC[p]) return route.fulfill({ status: 200, contentType: STATIC[p][0], body: STATIC[p][1] });
    if (p === '/api/projects') return J(srv.fx.projects.map((x) => ({
      id: x.id, name: x.name, status: 'active', domain: 'general', emoji: '🧪', description: '', summary: '', current_task: 'Idle',
      next_action: '', blocked: false, blocked_reason: null, activity_log: [], backlog: [], project_path: '/smoke/' + x.id,
      last_updated: '2026-09-09T00:00:00Z', last_updated_relative: 'today', last_completed: null, live_agent: null, display_order: 0,
      provider: 'claude', use_streaming_agent: true, distiller_mode: 'proposed', distiller_min_recurrence: 3,
      distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3, distiller_max_explorations_per_session: 3,
      distiller_min_turns: 5, distiller_skip_errors: true, roster: [],
    })));
    if (p === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (p === '/api/characters') return J([]);
    if (p === '/api/local-auth/status') return J({ configured: true });
    if (p === '/api/notifications') return J({ items: srv.inbox, unread: srv.inbox.length });
    if (p === '/api/notifications/read') return J({ ok: true });
    if (!p.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch (_) { /* none */ }
    srv.log.push({ method, path: p, body });
    if (p === '/api/desk/workspace') return J(srv.workspace());
    if (p === '/api/desk/pieces' && method === 'GET') return J(JSON.parse(JSON.stringify(srv.pieces)));
    let m = p.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/(assisted-post|approve|posted)$/);
    if (m && method === 'POST') {
      if (m[3] === 'assisted-post' && m[1] === 'p-lif' && srv.fillStops) {
        return J({ error: 'stopped at step 2 (click): no visible control. The pane is left where it is: finish this post by hand.', code: 'step_failed' }, 502);
      }
      if (m[3] === 'assisted-post') return J({ ok: true, message: 'Filled in. Check the post in the pane, then press Share yourself.', final_button_present: true });
      const piece = srv.pieces.find((x) => x.id === m[1]);
      const v = piece.versions.find((x) => x.id === m[2]);
      if (m[3] === 'posted') { v.state = 'you_reported'; delete v.manual; } else v.state = 'sending';
      return J(piece);
    }
    return route.abort();
  });
  await page.goto(ORIGIN + path, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { state: 'attached', timeout: 15000 });
  return { ctx, page, pageErrors };
}

async function stubProof(page) {
  await page.evaluate(() => {
    window.humanProofFetch = async (url, init, proof) => {
      window.__proofs.push({ url, title: proof && proof.title });
      const r = await fetch(url, init);
      let b = null; try { b = await r.json(); } catch (_) { /* none */ }
      return { ok: r.ok, status: r.status, body: b };
    };
  });
}

const realErrors = (e) => e.filter((x) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(x));
const sends = (srv) => srv.log.filter((r) => r.method === 'POST' && /\/(approve|assisted-post|posted|publish[^/]*)$/.test(r.path));
const tap = (page, vid) => page.evaluate((v) => window._handleDeepLinkFromUrl(`/?desk_post=${v}`), vid);
const card = (vid) => `[data-post-it="${vid}"]`;

async function shot(page, name) {
  if (!process.env.SHOTS) return;
  await page.screenshot({ path: `${process.env.SHOTS}/post-it-${name}.png` });
}

// The main button is one, on screen, big enough for a thumb, and nothing else competes with it.
async function mainButton(page, vid, width, what) {
  await page.waitForSelector(`${card(vid)} [data-post-it-go]`, { state: 'visible', timeout: 15000 });
  const seen = await page.$eval(card(vid), (el) => {
    el.scrollIntoView({ block: 'center' });
    const go = el.querySelector('[data-post-it-go]');
    const r = go.getBoundingClientRect();
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    const root = el.closest('[data-review-result], .desk-v1-review');
    const primaries = [...root.querySelectorAll('.desk-v1-review-primary, [data-task-posted], [data-task-copy], [data-task-share], [data-assisted-fill], [data-publish-now]')]
      .filter((n) => n.checkVisibility()).map((n) => n.textContent.trim());
    const style = getComputedStyle(go);
    return { text: go.textContent.trim(), w: r.width, color: style.color, fill: style.backgroundColor, h: r.height, left: r.left, right: r.right, hit: at === go || go.contains(at),
      primaries, more: el.parentElement.querySelectorAll('[data-post-it-more]').length + root.querySelectorAll('[data-post-it-more]').length,
      count: document.querySelectorAll('[data-post-it-go]').length };
  });
  check(seen.hit && seen.h >= 44 && seen.left >= 0 && seen.right <= width && seen.count === 1,
    `${what} @${width}: one "${seen.text}" button, on screen`, `${what} @${width}: ${JSON.stringify(seen)}`);
  const light = (rgb) => rgb.match(/\d+/g).slice(0, 3).map((n) => n / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
    .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const [hi, lo] = [light(seen.color), light(seen.fill)].sort((a, b) => b - a);
  const contrast = (hi + 0.05) / (lo + 0.05);
  check(seen.w >= 300 && contrast >= 3, `${what} @${width}: a wide button with readable text`,
    `${what} @${width}: width ${seen.w}, contrast ${contrast.toFixed(1)} (${seen.color} on ${seen.fill})`);
  check(seen.primaries.length === 1 && seen.more > 0, `${what} @${width}: the other actions are folded away`,
    `${what} @${width}: competing buttons ${JSON.stringify(seen.primaries)}`);
  return seen.text;
}

async function run(browser, width) {
  console.log(`\n@${width}`);

  // ── a tap on the notice, cold: the dashboard was not open ─────────────────
  let srv = makeServer();
  let { ctx, page, pageErrors } = await newPage(browser, srv, width, '/?desk_post=v-li&project=mission_control');
  await page.waitForSelector(card('v-li'), { timeout: 30000 });
  await stubProof(page);
  check(!/desk_post/.test(page.url()), 'a cold tap lands on the post and clears the address', 'url: ' + page.url());
  check(await mainButton(page, 'v-li', width, 'LinkedIn') === 'Post it', 'it says Post it', 'label');
  await shot(page, `linkedin-${width}`);
  const hrefLi = await page.getAttribute(`${card('v-li')} [data-post-it-go]`, 'href');
  check(hrefLi === 'https://www.linkedin.com/company/777/admin/', 'it opens the network page', 'href: ' + hrefLi);
  check(await page.locator('[data-task-file] a').isVisible(), 'the file is offered', 'no file link');
  check(!(await page.locator('[data-task-posted]').isVisible()), '"I posted it" waits for Post it', 'confirm shown early');
  const popup = ctx.waitForEvent('page', { timeout: 8000 });
  await page.click(`${card('v-li')} [data-post-it-go]`);
  await (await popup).close();
  check(JSON.stringify(await page.evaluate(() => window.__clip)) === JSON.stringify([BODY]), 'the text is copied', 'clipboard empty');
  await page.locator('[data-task-posted]').waitFor({ state: 'visible' });
  check(sends(srv).length === 0, 'Post it itself sends nothing', JSON.stringify(sends(srv)));
  await shot(page, `linkedin-confirm-${width}`);
  await page.click('[data-task-posted]');
  await page.waitForFunction(() => document.querySelector('[data-review-result]')?.dataset.state === 'you_reported', null, { timeout: 8000 });
  ok('"I posted it" records it');
  check(realErrors(pageErrors).length === 0, 'no page errors', realErrors(pageErrors).join(' | '));
  await ctx.close();

  // ── LinkedIn that Post it fills in ───────────────────────────────────────
  for (const stops of [false, true]) {
    srv = makeServer();
    srv.fillStops = stops;
    ({ ctx, page, pageErrors } = await newPage(browser, srv, width));
    await stubProof(page);
    await tap(page, 'v-lif');
    check(await mainButton(page, 'v-lif', width, 'LinkedIn fill') === 'Post it', 'it says Post it', 'label');
    check(await page.getAttribute(card('v-lif'), 'data-post-it-route') === 'fill', 'it fills the post in', 'route is not fill');
    await shot(page, `linkedin-fill-${width}`);
    await page.click(`${card('v-lif')} [data-post-it-go]`);
    await page.waitForFunction((s) => document.querySelector('[data-assisted-status]')?.dataset.state === s,
      stops ? 'failed' : 'ready', { timeout: 8000 });
    check(sends(srv).length === 1 && /v-lif\/assisted-post$/.test(sends(srv)[0].path), 'Post it asks for the fill-in only', JSON.stringify(sends(srv)));
    check(JSON.stringify(await page.evaluate(() => window.__clip)) === '[]', 'nothing is copied by the press', 'clipboard touched');
    const byHand = page.locator('[data-post-it-byhand]');
    if (stops) {
      await byHand.waitFor({ state: 'visible' });
      check(await byHand.getAttribute('href') === 'https://www.linkedin.com/company/888/admin/'
        && await page.locator('[data-task-file] a').isVisible(), 'a stop offers copy, the file and the page on the card', 'fallback missing');
      await byHand.scrollIntoViewIfNeeded();
      await shot(page, `linkedin-fill-stopped-${width}`);
      const popup = ctx.waitForEvent('page', { timeout: 8000 });
      await byHand.click();
      await (await popup).close();
      check(JSON.stringify(await page.evaluate(() => window.__clip)) === JSON.stringify([BODY]), 'the text is copied', 'clipboard empty');
    } else {
      check(!(await byHand.isVisible()), 'no by-hand button when the fill-in worked', 'fallback shown');
      await shot(page, `linkedin-filled-${width}`);
    }
    check(await page.locator('[data-task-posted]').isVisible(), '"I posted it" is there', 'confirm missing');
    check(realErrors(pageErrors).length === 0, 'no page errors', realErrors(pageErrors).join(' | '));
    await ctx.close();
  }

  // ── the Inbox row ────────────────────────────────────────────────────────
  srv = makeServer();
  srv.inbox = [{ id: 'n1', ts: 1767600000, title: 'Time to post on Mastodon', body: 'Open it and press Post it.', url: '/?desk_post=v-md&project=mission_control', project_id: 'mission_control', project_name: 'Mission Control', session_id: '', kind: 'agent', read: false }];
  ({ ctx, page, pageErrors } = await newPage(browser, srv, width));
  await page.evaluate((w) => (w <= 960 ? window.openInbox() : window.openInboxSurface()), width);
  const row = width <= 960 ? '.mib-row' : '.dib-row';
  await page.waitForSelector(row, { timeout: 8000 });
  await page.click(row);
  await page.waitForSelector(card('v-md'), { timeout: 30000 });
  await stubProof(page);
  ok('an Inbox row lands on the post');
  await mainButton(page, 'v-md', width, 'unknown service');
  const href = await page.getAttribute(`${card('v-md')} [data-post-it-go]`, 'href');
  check(href === 'https://social.example/@brand', "an unknown service opens the account's own page", 'href: ' + href);
  await shot(page, `unknown-service-${width}`);
  check(await page.locator('.mib-row:visible, .dib-row:visible').count() === 0, 'the Inbox is out of the way', 'inbox still open');

  // ── the push tap, with the Desk already open ────────────────────────────
  await tap(page, 'v-ig');
  await mainButton(page, 'v-ig', width, 'Instagram');
  await shot(page, `instagram-${width}`);
  await page.click(`${card('v-ig')} [data-post-it-go]`);
  await page.waitForFunction(() => document.querySelector('[data-assisted-status]')?.dataset.state === 'ready', null, { timeout: 8000 });
  check(sends(srv).length === 1 && /v-ig\/assisted-post$/.test(sends(srv)[0].path), 'Post it fills the post in', JSON.stringify(sends(srv)));
  await page.locator('[data-task-posted]').waitFor({ state: 'visible' });

  srv.log.length = 0;
  await tap(page, 'v-web');
  check(await mainButton(page, 'v-web', width, 'website') === 'Post it', 'a due website post says Post it', 'label');
  await shot(page, `website-${width}`);
  await page.click(`${card('v-web')} [data-post-it-go]`);
  await page.waitForFunction(() => window.__proofs.some((p) => /v-web\/approve$/.test(p.url)), null, { timeout: 8000 })
    .then(() => ok('it is the existing Publish now, passcode and all'))
    .catch(async () => fail('publish now not reached: ' + await page.evaluate(() => JSON.stringify(window.__proofs) + ' ' + document.body.innerText.slice(0, 600))));

  for (const [vid, what, words] of [['v-fail', 'failed', /refused the post/], ['v-held', 'held', /sign-in has expired/]]) {
    await tap(page, vid);
    await mainButton(page, vid, width, what);
    const text = await page.locator('.desk-v1-review').innerText();
    check(words.test(text), `${what}: the reason is on screen`, `${what}: ${text.slice(0, 300)}`);
    await shot(page, `${what}-${width}`);
  }

  srv.log.length = 0;
  await tap(page, 'v-unk');
  await page.waitForSelector('[data-review-result][data-state="unknown_outcome"]', { timeout: 8000 });
  const unk = await page.locator('[data-review-result]').innerText();
  check(/may already be live/.test(unk) && await page.locator('[data-result-posted]').isVisible() && await page.locator('[data-post-it]').count() === 0,
    'an unknown outcome asks to check, and offers no send', unk.slice(0, 300));
  check(sends(srv).length === 0, 'and sends nothing', JSON.stringify(sends(srv)));
  await shot(page, `unknown-outcome-${width}`);

  await tap(page, 'v-gone');
  await page.getByText('That post is no longer waiting.').first().waitFor({ timeout: 8000 })
    .then(() => ok('a post that is gone says so')).catch(() => fail('no message for a missing post'));
  check(realErrors(pageErrors).length === 0, 'no page errors', realErrors(pageErrors).join(' | '));
  await ctx.close();
}

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) await run(browser, width);
} finally {
  await browser.close();
}
console.log(bad ? `\n${bad} FAILED` : '\nall passed');
process.exit(bad ? 1 : 0);
