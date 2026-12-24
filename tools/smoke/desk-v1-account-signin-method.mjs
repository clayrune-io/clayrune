#!/usr/bin/env node
/**
 * MC-1105: "How you sign in" can be changed on an account that is already saved.
 *
 * Real SPA and real type projection; the server is a stub (its refusals are tested for real in
 * tests/test_desk_signin_method_edit.py). No real account, sign-in or passcode.
 *
 *   1. Edit shows the saved method with the same four choices as setup; arriving and choosing write nothing.
 *   2. Review names the choice; Save asks for the passcode and sends only the method and the revision.
 *   3. The same Save can also change the browser profile: the method goes first, neither is refused.
 *   4. Cancelling the passcode sends nothing; an account changed since Edit opened is refused and said so.
 *   5. A failed read says so and offers Try again.
 *
 * RUN   cd tools/smoke && node desk-v1-account-signin-method.mjs
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { execFileSync } from 'node:child_process';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = resolve(REPO_ROOT, '_scratch', 'mc1105_signin_method');
mkdirSync(SHOT_DIR, { recursive: true });
const STATIC = loadStaticJsCss(REPO_ROOT);
const PASSCODE = 'right-passcode';

let bad = 0;
const check = (cond, good, badMsg) => {
  if (cond) console.log('  ✓ ' + good);
  else { console.error('  ✗ ' + (badMsg || good)); bad++; }
};

const TYPES = JSON.parse(execFileSync(process.env.MC_PYTHON || 'python', ['-c', `
import json, sys
sys.path.insert(0, ${JSON.stringify(REPO_ROOT)})
from mc.desk_connect import registry, resolve, type_view
got = resolve.resolve('https://x.com', own_hosts=('mc.smoke.test',))
svc = got.pop('service') or registry.lookup(got['host'])
print(json.dumps({**got, **type_view.project_service(svc['id'] if svc else None)}))
`], { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }));

const ACCOUNT = () => ({ id: 'acct-browser', platform: 'x', identity: 'BrowserOnly', label: '𝕏 · BrowserOnly', capability: 'direct',
  connected: true, voice: '', publish: { ready: true, reason: null, secret: null, unattended_ok: true }, browser_profile: 'main',
  browser_setup: { account_kind: 'account', route_id: 'x-browser', service: 'x', refs: { browser_profile: 'main', login: 'x.com' } } });

function makeServer() {
  const fx = loadFixtures();
  const srv = { log: [], fx, accounts: [ACCOUNT()], held: { signin_method: 'other', revision: 'rev-1' }, stale: false, viewFails: 0 };
  srv.workspace = () => ({ ...workspaceFromFixtures(fx), projects: fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [],
    presence: { replies: 'drafts', desk_agent: null, state: 'active' } })), accounts: srv.accounts, pieces: [] });
  return srv;
}

async function newPage(browser, srv, width, height) {
  const ctx = await browser.newContext({ viewport: { width, height } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname, method = req.method();
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return J(srv.fx.projects.map((p) => ({
      id: p.id, name: p.name, status: 'active', domain: 'general', emoji: '🧪', description: '', summary: '', current_task: 'Idle',
      next_action: '', blocked: false, blocked_reason: null, activity_log: [], backlog: [], project_path: '/smoke/' + p.id,
      last_updated: '2026-09-09T00:00:00Z', last_updated_relative: 'today', last_completed: null, live_agent: null, display_order: 0,
      provider: 'claude', use_streaming_agent: true, roster: [],
    })));
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (path === '/api/characters') return J([]);
    if (path === '/api/local-auth/status') return J({ configured: true });
    if (path === '/api/secrets/vault-lock' && method === 'GET') return J({ state: 'unlocked', configured: true });
    if (path === '/api/secrets' && method === 'GET') return J({ secrets: [] });
    if (path === '/api/browser/profiles') return J({ profiles: ['main', 'other'].map((name) => ({ name, size_mb: 1, last_used: null, in_use_by: null })) });
    if (path === '/api/browser/agent-read') return J({ profiles: {} });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch (_) { /* none */ }
    srv.log.push({ method, path, body });
    if (path === '/api/desk/workspace') return J(srv.workspace());
    if (path === '/api/desk/engines' && method === 'GET') return J({ engines: [] });
    if (path === '/api/desk/services' && method === 'GET') return J([]);
    if (path === '/api/desk/accounts' && method === 'GET') return J(srv.accounts);
    const patch = path.match(/^\/api\/desk\/accounts\/([^/]+)$/);
    if (patch && method === 'PATCH') { const a = srv.accounts.find((x) => x.id === patch[1]); Object.assign(a, body); return J(a); }
    if (path === '/api/desk/connect/types' && method === 'POST') return J(TYPES);
    if (path === '/api/desk/connect/purposes') return J({ service: 'x', accounts: [] });
    if (path === '/api/desk/connect/status') return J({ higgsfield: { state: 'not_connected' }, x: { state: 'connected', app: { client_id: true }, scopes: ['tweet.read'] }, gemini: { saved: false }, openai: { saved: false } });
    if (/^\/api\/desk\/engagement\/coverage\//.test(path)) return J({ coverage: [] });
    if (/^\/api\/desk\/connect\/permissions\/[^/]+$/.test(path) && method === 'GET') return J({ account_id: 'acct-browser', policy: { state: 'legacy', read: null, post: null, scopes: [], fingerprint: null } });
    if (path === '/api/desk/connect/signin-method/acct-browser') {
      if (method === 'GET') {
        if (srv.viewFails > 0) { srv.viewFails--; return J({ error: 'the store is busy' }, 500); }
        return J({ account_id: 'acct-browser', ...srv.held });
      }
      if (!body || body.passcode !== PASSCODE) return J({ error: 'bad_passcode' }, 403);
      if (srv.stale || body.revision !== srv.held.revision) return J({ error: 'this account changed since you opened Edit. Close Edit and open it again.', code: 'account_changed' }, 409);
      srv.held = { signin_method: body.signin_method, revision: 'rev-2' };
      return J({ account_id: 'acct-browser', ...srv.held, unchanged: false });
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  await page.locator('.desk-v1-calendar-home').waitFor();
  if (await page.locator('[data-home-filters]:visible[aria-expanded="false"]').count()) await page.locator('[data-home-filters]').click();
  await page.click('[data-home-route="connections"]');
  await page.waitForSelector('[data-connections] [data-conn-tile]', { timeout: 6000 });
  return { ctx, page, pageErrors };
}

const FIELD = '[data-signin-method-setting] [data-signin-method]';
const realErrors = (e) => e.filter((x) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(x));
const text = (page, sel) => page.$eval(sel, (e) => e.textContent.replace(/\s+/g, ' ').trim());
const READS = ['/api/desk/connect/types', '/api/desk/connect/purposes', '/api/desk/connect/custom/connections'];   // POSTs that only read
const writes = (srv) => srv.log.filter((r) => r.method !== 'GET' && !READS.includes(r.path));
const signinPosts = (srv) => writes(srv).filter((r) => r.path.includes('/signin-method/'));
const waitPrompt = (page) => page.waitForSelector('input[id^="hp-passcode-"]', { timeout: 4000 });
const answer = async (page, code) => { await waitPrompt(page); await page.fill('input[id^="hp-passcode-"]', code); await page.click('.modal-content .btn-add'); };
const cancel = async (page) => { await waitPrompt(page); await page.click('.modal-content .btn-secondary'); };
const toReview = async (page) => {
  await page.click('[data-cfw-primary]');
  await page.waitForSelector('[data-cfw][data-cfw-step="review"]', { timeout: 4000 });
};

async function open(browser, srv, width, height) {
  const got = await newPage(browser, srv, width, height);
  const { page } = got, id = 'acct-browser';
  if ((await page.getAttribute(`[data-conn-tile="${id}"]`, 'aria-pressed')) !== 'true') await page.click(`[data-conn-tile="${id}"]`);
  await page.click(`[data-conn-account="${id}"] [data-cs-reopen]`);
  await page.waitForSelector('[data-conn-detail="add"] [data-cfw-step="permissions"]', { timeout: 4000 });
  await page.waitForSelector(`${FIELD}, [data-signin-method-setting] [role="alert"]`, { timeout: 4000 });
  await page.waitForFunction(() => !document.querySelector('[data-cfp-loading]'), null, { timeout: 4000 });
  return got;
}
const done = async ({ ctx, pageErrors }) => {
  check(realErrors(pageErrors).length === 0, 'no uncaught page errors', JSON.stringify(realErrors(pageErrors)));
  await ctx.close();
};

async function run(browser, width, height) {
  console.log(`\n== ${width}px ==`);
  {
    const srv = makeServer();
    const got = await open(browser, srv, width, height), { page } = got;
    const choices = await page.locator(`${FIELD} option`).allTextContents();
    check(choices.join('|') === 'Sign in with Google|Phone code|Username and password|Other sign-in', 'Edit offers the four sign-in choices of setup', choices.join('|'));
    check(await page.inputValue(FIELD) === 'other', 'it shows the saved method');
    await page.selectOption(FIELD, 'google');
    check(writes(srv).length === 0, 'arriving and choosing wrote nothing', JSON.stringify(writes(srv).map((r) => r.path)));
    await page.locator(FIELD).scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(SHOT_DIR, `edit_${width}.png`) });
    check(await page.$eval(FIELD, (e) => { const r = e.getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth && r.height > 20; }), 'the field is inside the window', 'the field is clipped');
    await toReview(page);
    const review = await text(page, '[data-cfw][data-cfw-step="review"]');
    check(/How you sign in: Sign in with Google/.test(review) && /A sign-in change asks for your passcode\./.test(review), 'Review names the choice and says it asks for the passcode', review);
    await page.screenshot({ path: resolve(SHOT_DIR, `review_${width}.png`) });
    await page.click('[data-cfw-primary]');
    await answer(page, PASSCODE);
    await page.locator('[data-sum-perm-state="saved"]').waitFor({ timeout: 4000 });
    const posts = signinPosts(srv), sent = posts[0]?.body || {};
    check(posts.length === 1 && Object.keys(sent).sort().join() === 'passcode,revision,signin_method' && sent.signin_method === 'google' && sent.revision === 'rev-1',
      'one write, carrying only the method, the revision and the passcode', JSON.stringify(Object.keys(sent)));
    check(writes(srv).length === 1, 'account, permissions and reading were not written', JSON.stringify(writes(srv).map((r) => r.path)));
    await page.screenshot({ path: resolve(SHOT_DIR, `saved_${width}.png`) });
    await done(got);
  }
  {
    const srv = makeServer();
    const got = await open(browser, srv, width, height), { page } = got;
    await page.selectOption(FIELD, 'phone_code');
    await page.fill('[data-reading-profile]', 'other');
    await toReview(page);
    await page.click('[data-cfw-primary]');
    await answer(page, PASSCODE);
    await page.locator('[data-sum-perm-state="saved"]').waitFor({ timeout: 4000 });
    const order = writes(srv).map((r) => (r.path.includes('/signin-method/') ? 'method' : r.method === 'PATCH' ? 'reading' : r.path));
    check(order.join('|') === 'method|reading' && srv.held.signin_method === 'phone_code', 'a sign-in and a profile change in one Save both land, method first', order.join('|'));
    await done(got);
  }
  for (const mode of ['cancel', 'stale']) {
    const srv = makeServer();
    const got = await open(browser, srv, width, height), { page } = got;
    srv.stale = mode === 'stale';
    await page.selectOption(FIELD, 'browser_password');
    await toReview(page);
    await page.click('[data-cfw-primary]');
    if (mode === 'cancel') await cancel(page); else await answer(page, PASSCODE);
    await page.locator('[data-sum-perm-state="not_applied"]').waitFor({ timeout: 4000 });
    const said = (await page.locator('[data-sum-perm-line]').allTextContents()).join(' ');
    if (mode === 'cancel') check(signinPosts(srv).length === 0 && /How you sign in is unchanged: the passcode was not entered\./.test(said), '[cancel] nothing was sent and the result says so', said);
    else check(/How you sign in was not changed: this account changed since you opened Edit/.test(said) && srv.held.signin_method === 'other', '[stale] the refusal is shown and nothing changed', said);
    await page.screenshot({ path: resolve(SHOT_DIR, `${mode}_${width}.png`) });
    await done(got);
  }
  {
    const srv = makeServer();
    srv.viewFails = 1;
    const got = await open(browser, srv, width, height), { page } = got;
    check(/How you sign in could not be read\. /.test(await text(page, '[data-signin-method-setting]')) && !(await page.$(FIELD)), 'a failed read says so and shows no guessed value', 'no error shown');
    await page.click('[data-signin-retry]');
    await page.waitForSelector(FIELD, { timeout: 4000 });
    check(await page.inputValue(FIELD) === 'other', 'Try again reads it');
    check(writes(srv).length === 0, 'none of that wrote');
    await done(got);
  }
}

const browser = await chromium.launch();
try {
  await run(browser, 1440, 950);
  await run(browser, 390, 844);
} finally { await browser.close(); }
if (bad) { console.error(`\n${bad} check(s) failed`); process.exit(1); }
console.log('\nall checks passed');
