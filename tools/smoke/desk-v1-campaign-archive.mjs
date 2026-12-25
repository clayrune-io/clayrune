#!/usr/bin/env node
/**
 * Ron, 2026-12-25: "I cannot find where to archive" old campaigns, and "I published it
 * using Publish now, but the calendar is not showing it". The campaign panel ends in an
 * Archive card; an archived campaign leaves the calendar's list and its unsent posts leave
 * To review and the tray, while what it sent stays. A calendar left open shows a post that
 * finished publishing, and one whose approved time came, without a reload.
 *
 * NO real network: every /api/desk/* call is answered here.
 *
 * RUN   cd tools/smoke && node desk-v1-campaign-archive.mjs
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);

function fixture() {
  const workspace = workspaceFromFixtures();
  const base = structuredClone(workspace.campaigns.find((c) => c.id === 'camp-1'));
  const camp = (id, title, state) => ({ ...structuredClone(base), id, state, startedAt: '2026-11-08T17:00:00Z',
    when: { slots: [] }, plan: { ...base.plan, title, accounts: ['ch-blog'], end: { date: '2027-02-09' } } });
  workspace.campaigns = [camp('camp-old', 'Old campaign', 'active'), camp('camp-new', 'New campaign', 'active')];
  const now = Date.now(), at = (ms) => new Date(now + ms).toISOString();
  const piece = (id, title, campaignId, state, publishAt = null) => ({ id, title, campaignId, projectId: base.projectId, kind: 'post',
    body: 'Words.', assets: [], versions: [{ id: id + '-v', channelId: 'ch-blog', state, publishAt, revision: 0, body: 'Words.',
      ...(state === 'scheduled' ? { approved: { at: at(-9e6), by: 'ron' } } : {}) }] });
  workspace.pieces = [
    piece('old-sent', 'Sent long ago', 'camp-old', 'verified_published', at(0)),
    piece('old-review', 'Never approved', 'camp-old', 'needs_review'),
    piece('old-tray', 'Never dated', 'camp-old', 'drafting'),
    piece('new-review', 'Still wanted', 'camp-new', 'needs_review'),
    piece('going', 'Going out now', null, 'sending'),
    piece('timed', 'Due just now', null, 'scheduled', at(-20000)),
    piece('later', 'Due next year', null, 'scheduled', at(300 * 864e5)),
  ];
  return workspace;
}

async function run(browser, width) {
  const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 900 }, isMobile: width === 390, hasTouch: width === 390 });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [], writes = [];
    let reads = 0;
    page.on('pageerror', (error) => errors.push(error.message));
    await page.addInitScript(() => { window.__deskV1SendingPollMs = 150; });
    const workspace = fixture();
    await page.route('**/*', async (route) => {
      const req = route.request(), path = new URL(req.url()).pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: '' });
      if (path === '/api/projects') return json(workspace.projects.map((item) => ({ ...item, status: 'active', backlog: [] })));
      if (path === '/api/characters') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/desk/pieces' && req.method() === 'GET') { reads++; return json(workspace.pieces); }
      const camp = workspace.campaigns.find((c) => path === '/api/desk/campaigns/' + c.id);
      if (camp && req.method() === 'PATCH') {
        writes.push([camp.id, req.postDataJSON()]);
        Object.assign(camp, req.postDataJSON());
        return json(camp);
      }
      if (path.startsWith('/api/desk/') && req.method() === 'GET') return json({ thread: [], library: [], entries: [], campaigns: {}, versions: [] });
      if (path.endsWith('/chat/read')) return json({ ok: true });      // opening the panel marks its chat read
      if (path.startsWith('/api/desk/')) throw new Error('unexpected write ' + req.method() + ' ' + path);
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
    await home.waitFor();
    const chip = (id) => home.locator(`[data-home-post="${id}"]`);
    const shot = async (name) => { if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}-${width}.png` }); };

    // a post finishes publishing while the calendar is open
    assert.equal(await chip('going').count(), 0, 'a post with no date is not on the calendar while it is being sent');
    const set = (id, fields) => Object.assign(workspace.pieces.find((p) => p.id === id).versions[0], fields);
    // The server sends the receipt's time as `publishedAt` (mc/desk_pieces.py): the calendar places a post by it.
    const publishedAt = new Date().toISOString();
    const receipt = { posted_at: publishedAt, permalink: 'https://site.example/blog-a.html' };
    set('going', { state: 'verified_published', publishedAt, receipt });
    await chip('going').first().waitFor({ state: 'attached' });
    assert.match(await chip('timed').first().innerText(), /Time passed|Scheduled/);
    set('timed', { state: 'verified_published', publishedAt, receipt });
    await page.waitForFunction(() => /Published/.test(document.querySelector('#desk-v1-body [data-home-post="timed"]')?.innerText || ''));
    await page.waitForTimeout(400);
    const settled = reads;
    await page.waitForTimeout(700);
    assert.equal(reads, settled, 'nothing is going out: the reads stop');
    console.log(`PASS ${width}: an open calendar shows a post that went out, then stops reading`);

    // archive from the panel
    const filters = async () => { if (width === 390 && !await home.locator('[data-home-new-campaign]').isVisible()) await home.locator('[data-home-filters]').click(); };
    const rail = (id) => home.locator(`[data-home-open-campaign="${id}"]`);
    const count = (filter) => home.locator(`[data-home-filter="${filter}"] .dc-count`).innerText();
    assert.equal(await count('review'), '2');
    await filters();
    await rail('camp-old').click();
    const drawer = page.locator('[data-campaign-drawer]');
    const card = drawer.locator('[data-campaign-section="archive"]');
    const button = card.locator('[data-stop-campaign]');
    await button.scrollIntoViewIfNeeded();
    assert.equal((await button.innerText()).trim(), 'Archive campaign');
    const box = await button.boundingBox();
    assert(box.x >= 0 && box.x + box.width <= width, 'the button fits');
    await shot('panel');
    await button.click();
    await page.getByRole('button', { name: 'Cancel', exact: true }).last().click();
    assert.equal(writes.length, 0, 'Cancel changes nothing');
    await button.click();
    await page.getByRole('button', { name: 'Archive', exact: true }).last().click();
    await page.waitForFunction(() => document.querySelector('[data-stop-campaign]')?.innerText.trim() === 'Restore campaign');
    assert.deepEqual(writes, [['camp-old', { state: 'archived' }]]);
    await drawer.locator('[data-campaign-close]').click();
    await home.waitFor();
    await filters();
    assert.equal(await rail('camp-old').count(), 0, 'it left the campaign list');
    assert.equal(await rail('camp-new').count(), 1);
    assert.equal(await count('review'), '1', 'its unapproved post left To review');
    assert.equal(await count('archived'), '2', 'its unsent posts are under Archived');
    assert.equal(await home.locator('[data-home-tray-post="old-tray"]').count(), 0, 'and out of the tray');
    assert(await chip('old-sent').count() > 0, 'what it sent stays on the calendar');
    const toggle = home.locator('[data-home-archived-campaigns]');
    assert.match(await toggle.innerText(), /Archived campaigns \(1\)/);
    await toggle.click();
    await rail('camp-old').waitFor();
    await toggle.scrollIntoViewIfNeeded();
    await shot('rail');

    // and back
    await rail('camp-old').click();
    await button.click();
    await page.waitForFunction(() => document.querySelector('[data-stop-campaign]')?.innerText.trim() === 'Archive campaign');
    assert.equal(writes.at(-1)[1].state, 'active');
    await drawer.locator('[data-campaign-close]').click();
    await home.waitFor();
    assert.equal(await count('review'), '2');
    assert.equal(await home.locator('[data-home-archived-campaigns]').count(), 0);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}: archive and restore from the panel; the calendar follows`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try { await Promise.all([1440, 390].map((width) => run(browser, width))); } finally { await browser.close(); }
