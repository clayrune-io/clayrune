#!/usr/bin/env node
// C1 browser contract against a stateful fake of the existing piece routes.
// Real markup, modules, events, workspace reload and both viewport widths.
import { calendarHome, openCampaignComposer } from './_desk-campaign-actions.mjs';
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures, installDemoFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const files = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const shots = resolve(root, '_scratch/composer_c1');
mkdirSync(shots, { recursive: true });

async function boot(browser, width, live = true) {
  const fx = loadFixtures();
  const campaign = fx.campaigns.find((c) => c.id === 'camp-1');
  // Use fixture identities instead of assuming names in the connected workspace.
  const x = fx.channels.find((c) => c.platform === 'x');
  const li = fx.channels.find((c) => c.platform === 'linkedin');
  campaign.plan.accounts = [x.id, li.id];
  const ctx = await browser.newContext({ viewport: { width, height: 950 }, hasTouch: width === 390, isMobile: width === 390 });
  const page = await ctx.newPage();
  page.setDefaultTimeout(7000);
  const errors = [], writes = [];
  const control = { fail: null, delay: 0 };
  page.on('pageerror', (e) => errors.push(e.message));
  if (!live) await installDemoFixtures(page);
  await page.route('**/*', async (route) => {
    const req = route.request(), path = new URL(req.url()).pathname, method = req.method();
    const json = (v, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(v) });
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: index });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path.startsWith('/static/desk-icons/')) return route.fulfill({ contentType: path.endsWith('.svg') ? 'image/svg+xml' : 'image/png', body: readFileSync(resolve(root, path.slice(1))) });
    if (path === '/api/config') return json({ desk_v1: true, desk_v1_live: live });
    if (path === '/api/projects') return json(fx.projects.map((p) => ({ ...p, status: 'active', activity_log: [], backlog: [], roster: [] })));
    if (path === '/api/characters') return json([]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/desk/workspace') return json(workspaceFromFixtures(fx));
    if (path === '/api/desk/materials') return json({ library: {}, projects: [], articles: [] });
    if (path.startsWith('/api/desk/engagement/coverage/')) return json({ coverage: [] });
    if (path === '/api/desk/services') return json([]);
    if (path === '/api/desk/connect/services') return json({ services: [] });
    if (path.startsWith('/api/desk/') && method !== 'GET') {
      const body = req.postDataJSON();
      writes.push({ method, path, body });
      if (control.delay) await new Promise((r) => setTimeout(r, control.delay));
      if (control.fail && control.fail(path, body)) { control.fail = null; return json({ error: 'injected refusal' }, 409); }
      if (path === '/api/desk/pieces' && method === 'POST') {
        const f = { id: body.id, campaignId: body.campaign_id, kind: body.kind, title: body.title || 'Post' + (1 + fx.families.filter((p) => p.campaignId === body.campaign_id && p.kind === body.kind).length), body: body.body, assets: [], versions: [] };
        assert(!('title' in body), 'the client never sends a placeholder title: the server names the post');
        assert(!fx.families.some((p) => p.id === f.id), 'create id is unique');
        fx.families.push(f); return json(f);
      }
      const m = path.match(/^\/api\/desk\/pieces\/([^/]+)(?:\/versions(?:\/([^/]+))?)?$/);
      if (m) {
        const fam = fx.families.find((f) => f.id === m[1]);
        if (!fam) return json({ error: 'piece not found' }, 404);
        if (!path.includes('/versions')) { Object.assign(fam, body); return json(fam); }
        if (method === 'POST') {
          assert(!fam.versions.some((v) => v.channelId === body.account_id && !['archived', 'skipped'].includes(v.state)));
          fam.versions.push({ id: body.id, channelId: body.account_id, state: 'drafting', revision: 0 });
        } else {
          const v = fam.versions.find((v) => v.id === m[2]);
          if (body.scheduled_at) v.publishAt = body.scheduled_at;
          if (body.state) { v.state = body.state; if (body.state === 'needs_review') v.approved = null; }
        }
        return json(fam);
      }
      return json({ ok: true });
    }
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await deskLoaded(page);
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length);
  await page.evaluate(() => window.deskV1GotoCampaignPanel('how', { campaignId: 'camp-1' }));
  await page.waitForSelector('[data-campaign-drawer]');
  return { ctx, page, fx, campaign, x, li, writes, errors, control };
}
const created = (s) => s.writes.filter((w) => w.method === 'POST' && w.path === '/api/desk/pieces');
const saved = (page) => page.waitForFunction(() => /^Saved/.test(document.querySelector('[data-composer-status]')?.textContent || ''));
const brief = async (page) => { await page.evaluate(() => window.deskV1GotoCampaignPanel('how', { campaignId: 'camp-1' })); };
const open = openCampaignComposer;

const browser = await chromium.launch({ headless: true });
try {
  for (const width of [1440, 390]) {
    const s = await boot(browser, width);
    const { page, x, li } = s;
    await open(page);
    assert.equal(created(s).length, 0, 'tile click creates no empty piece');
    assert.equal(await page.locator('[data-what-add-modal]').count(), 0);
    assert.equal(await page.locator('[data-composer-channel][aria-pressed="true"]').count(), 2);
    assert.equal(await page.locator('[data-composer-review]').isDisabled(), true);
    await brief(page); await open(page);
    assert.equal(created(s).length, 0, 'leaving empty composer creates no piece');
    await page.fill('[data-composer-text]', '   ');
    assert.equal(created(s).length, 0, 'whitespace creates no piece');
    s.control.delay = 40;
    await page.fill('[data-composer-text]', 'First content');
    await page.fill('[data-composer-text]', "Draft updated while creation runs: Ron's post <script>");
    await saved(page);
    assert.equal(created(s).length, 1, 'only one create during typing');
    const id = created(s)[0].body.id;
    const fam = s.fx.families.find((f) => f.id === id);
    assert.equal(fam.versions.length, 2);
    assert.equal(fam.body, "Draft updated while creation runs: Ron's post <script>");
    s.control.delay = 0;
    await page.fill('[data-composer-text]', 'A'.repeat(281));
    assert.match(await page.locator('[data-composer-count]').innerText(), /281\/280.*over limit/);
    await page.click('[data-composer-save]'); await saved(page);
    // The button itself acknowledges the click, then returns to its label.
    assert.equal(await page.textContent('[data-composer-save]'), 'Saved ✓');
    assert.equal(await page.getAttribute('[data-composer-save]', 'data-state'), 'saved');
    await page.waitForFunction(() => document.querySelector('[data-composer-save]').textContent === 'Save draft', null, { timeout: 4000 });
    await page.fill('[data-composer-text]', 'A small release, one thoughtful update at a time.');
    s.control.fail = (path, body) => path === `/api/desk/pieces/${id}` && !!body.body;
    await page.click('[data-composer-save]');
    await page.waitForFunction(() => document.querySelector('[data-composer-status]').textContent.includes('injected refusal'));
    assert.equal(await page.textContent('[data-composer-save]'), 'Not saved');
    assert.equal(await page.inputValue('[data-composer-text]'), 'A small release, one thoughtful update at a time.');
    assert.equal(fam.body.length, 281, 'failed text write leaves saved copy intact');
    await page.click('[data-composer-save]'); await saved(page);
    // Ticks mutate only versions; deselect/reselect doesn't duplicate live ones.
    await page.click(`[data-composer-channel="${li.id}"]`); await saved(page);
    assert.equal(fam.versions.filter((v) => v.state !== 'archived').length, 1);
    assert.deepEqual(s.campaign.plan.accounts, [x.id, li.id]);
    await page.click(`[data-composer-channel="${li.id}"]`); await saved(page);
    assert.equal(fam.versions.filter((v) => v.state !== 'archived').length, 2);
    assert.equal(await page.locator('[data-composer-channel]').count(),
      s.fx.channels.filter((channel) => channel.connected !== false).length, 'all workspace destinations are shown');
    await page.click('[data-composer-when]');
    const v = fam.versions.find((v) => v.channelId === x.id && v.state !== 'archived');
    await page.fill(`[data-composer-time="${v.id}"]`, '2026-11-02T10:15');
    await page.click(`[data-composer-time-save="${v.id}"]`);
    await page.waitForFunction(() => document.querySelector('[data-composer-time-status]').textContent === 'Time saved');
    assert.equal(s.writes.findLast((w) => w.body.scheduled_at)?.body.scheduled_at, v.publishAt);
    const firstTime = v.publishAt;
    s.control.fail = (path, body) => !!body.scheduled_at;
    await page.fill(`[data-composer-time="${v.id}"]`, '2026-11-02T11:15');
    await page.click(`[data-composer-time-save="${v.id}"]`);
    await page.waitForFunction(() => document.querySelector('[data-composer-time-status]').textContent.includes('injected refusal'));
    assert.equal(v.publishAt, firstTime, 'schedule refusal rolls back the calendar field');
    // An approved post moved to another day keeps its approval: no prompt, and
    // only the time is sent. Both times are ahead of now, as the server requires.
    const ahead = (days) => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10) + 'T10:15';
    const setTime = async (value) => {
      await page.fill(`[data-composer-time="${v.id}"]`, value);
      await page.evaluate(() => { document.querySelector('[data-composer-time-status]').textContent = ''; });
      await page.click(`[data-composer-time-save="${v.id}"]`);
      await page.waitForFunction(() => document.querySelector('[data-composer-time-status]').textContent === 'Time saved');
    };
    await setTime(ahead(20));
    const approve = ([vid, state, approved]) => {
      const fam = window.DeskV1Store.state().families.find((f) => f.versions.some((v) => v.id === vid));
      Object.assign(fam.versions.find((v) => v.id === vid), { state, approved });
    };
    Object.assign(v, { state: 'scheduled', approved: { by: 'human' } });
    await page.evaluate(approve, [v.id, v.state, v.approved]);
    const noPrompt = (dialog) => { s.errors.push('unexpected dialog: ' + dialog.message()); dialog.dismiss(); };
    page.on('dialog', noPrompt);
    await setTime(ahead(21));
    page.off('dialog', noPrompt);
    await page.locator('#toast-container .toast', { hasText: 'Still approved' }).waitFor();
    assert.equal(v.state, 'scheduled', 'another day keeps the approval');
    assert.deepEqual(Object.keys(s.writes.findLast((w) => w.body.scheduled_at).body), ['scheduled_at']);
    // Back to a draft so the Review hand-off below covers both versions.
    Object.assign(v, { state: 'drafting', approved: null });
    await page.evaluate(approve, [v.id, v.state, v.approved]);
    await page.click('[data-composer-when]');
    await page.screenshot({ path: resolve(shots, `composer-${width}.png`), fullPage: true });
    const overflow = await page.locator('[data-composer]').evaluate((e) => e.scrollWidth > e.clientWidth);
    assert(!overflow, `${width}: no composer horizontal overflow`);
    await page.click('[data-composer-review]');
    await page.waitForFunction(() => !document.querySelector('[data-composer]'));
    assert(fam.versions.filter((v) => v.state !== 'archived').every((v) => v.state === 'needs_review'));
    assert.equal(fam.draft_status, 'in_review');
    assert(!s.writes.some((w) => /approve|publish/.test(w.path)), 'human gates never called');
    await calendarHome(page, { tray: true });
    await page.locator('[data-home-tray-edit="' + id + '"]').click();
    await page.waitForSelector('[data-composer]');
    assert.equal(await page.inputValue('[data-composer-text]'), fam.body, 'post card opens saved copy');
    await page.reload();
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length);
    await calendarHome(page, { tray: true });
    await page.locator('[data-home-tray-edit="' + id + '"]').click();
    await page.waitForSelector('[data-composer]');
    assert.equal(await page.inputValue('[data-composer-text]'), fam.body, 'fresh workspace reopens same text');
    assert.deepEqual(s.errors, []);
    console.log(`PASS composer C1 ${width}: empty/create/race, text retry, account ticks, schedule gate, Review, reload, layout`);
    await s.ctx.close();
  }
  const s = await boot(browser, 1440);
  s.control.fail = (path) => path === '/api/desk/pieces';
  await open(s.page); await s.page.fill('[data-composer-text]', 'Retain this failed first draft');
  await s.page.waitForFunction(() => document.querySelector('[data-composer-status]').textContent.includes('injected refusal'));
  assert.equal(s.fx.families.filter((f) => f.body === 'Retain this failed first draft').length, 0);
  await s.page.click('[data-composer-save]'); await saved(s.page);
  assert.equal(s.fx.families.filter((f) => f.body === 'Retain this failed first draft').length, 1);
  console.log('PASS failed first-content create retains text and retries');
  await brief(s.page); await open(s.page);
  s.control.fail = (path, body) => path.endsWith('/versions') && body.account_id === s.li.id;
  await s.page.fill('[data-composer-text]', 'Partial destination write');
  await s.page.waitForFunction(() => document.querySelector('[data-composer-status]').textContent.includes('injected refusal'));
  const partial = s.fx.families.find((f) => f.body === 'Partial destination write');
  assert.equal(partial.versions.length, 1, 'first destination remains saved on second refusal');
  await s.page.click('[data-composer-save]'); await saved(s.page);
  assert.equal(partial.versions.length, 2, 'retry creates only the missing destination');
  console.log('PASS partial destination failure retries without duplicating successful destinations');
  // Breadcrumb: Desk and the campaign are links; the post title is the current page.
  s.control.fail = null;
  const crumbText = (page) => page.evaluate(() => document.querySelector('#desk-v1-crumb')?.innerText);
  await brief(s.page);
  const campaignCrumb = await crumbText(s.page);
  await open(s.page);
  assert.equal(await s.page.locator('.desk-v1-composer-breadcrumb [aria-current="page"]').count(), 1);
  await s.page.click('[data-composer-crumb="campaign"]');
  await s.page.waitForSelector('[data-campaign-drawer]');
  assert.equal(await s.page.locator('[data-composer]').count(), 0, 'campaign crumb leaves the composer');
  assert.equal(await crumbText(s.page), campaignCrumb, 'campaign crumb pops to the same campaign entry, Back reads as before');
  await open(s.page);
  await s.page.click('[data-composer-crumb="home"]');
  await s.page.waitForFunction(() => !document.querySelector('[data-composer]') && !window.deskV1CanGoBack());
  // Deep link (no campaign entry on the stack): the campaign crumb pushes the campaign page.
  await s.page.evaluate(() => window.deskV1Nav('composer', { campaignId: 'camp-1', familyId: 'fam-post-crumb' }));
  await s.page.waitForSelector('[data-composer]');
  await s.page.click('[data-composer-crumb="campaign"]');
  await s.page.waitForSelector('[data-campaign-drawer]');
  assert.equal(await s.page.locator('[data-composer]').count(), 0);
  assert.deepEqual(s.errors, []);
  console.log('PASS breadcrumb: campaign pops to the campaign page, Desk returns Home, deep link pushes the campaign');
  await s.ctx.close();
  const demo = await boot(browser, 390, false);
  await open(demo.page); await demo.page.fill('[data-composer-text]', 'Demo text only'); await saved(demo.page);
  assert.equal(demo.writes.length, 0, 'demo writes no API mutations');
  console.log('PASS demo draft remains local');
  await demo.ctx.close();
} finally { await browser.close(); }
