#!/usr/bin/env node
// Nothing is approved that was not on screen. Every approve call a page makes is
// compared with what its DOM showed for that post when the person pressed the
// button: the whole text, and every attached picture and video drawn. Live mode
// against a fake server; nothing here reaches a real workspace.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const png = readFileSync(new URL('./fixtures/tiny-thumb.png', import.meta.url));
const webm = readFileSync(new URL('./fixtures/tiny-poster.webm', import.meta.url));
const PASS = 'fixture-passcode';
const LONG = ['Line one of a long post.', 'Line two.', 'Line three.', 'Line four.', 'Line five.',
  'The sixth line is the one a clamped card hides.'].join('\n');

const picture = (id, name) => ({ id, kind: 'image', title: name, src: `/api/serve-image?path=${name}` });
const video = (id, name) => ({ id, kind: 'video', title: name, play: `/api/serve-file?inline=1&path=${name}` });

function server() {
  const workspace = workspaceFromFixtures();
  const campaign = workspace.campaigns.find((row) => row.id === 'camp-1');
  campaign.plan.title = 'In their own words';
  campaign.plan.end = { date: '2026-12-31' };
  campaign.approval = null;
  workspace.campaigns = [campaign];
  for (const account of workspace.accounts) {
    Object.assign(account, { capability: 'api', health: 'ok', publish: { ready: true, reason: null, unattended_ok: true } });
  }
  const texts = new Map();                              // digest -> the text it covers
  const stamp = (piece) => {
    const version = piece.versions[0];
    version.mediaKey = piece.assets.map((asset) => `${asset.id}.${asset.sha || 0}`).join('+') || 'none';
    version.approvalDigest = `d:${piece.body}|${version.mediaKey}`;
    texts.set(version.approvalDigest, piece.body);
  };
  const piece = (id, body, day, assets) => {
    const out = { id, campaignId: campaign.id, projectId: campaign.projectId, kind: 'post', title: `Title ${id}`, body, assets,
      versions: [{ id: `${id}-v`, channelId: 'ch-x-ron', state: 'needs_review', body: '', xPostPrice: 0.015,
        claims: [], claimsState: {}, publishAt: `2026-12-${day}T10:00:00-08:00`, approved: null }] };
    stamp(out);
    return out;
  };
  workspace.pieces = [
    piece('one', 'First line, which stays.\nSecond line as it was read.', '09', [picture('a1', 'chart.png')]),
    piece('long', LONG, '10', []),
    piece('film', 'A post with a film.', '11', [video('v1', 'clip.webm')]),
  ];
  const find = (id) => workspace.pieces.find((row) => row.id === id);
  const rewrite = (id, body) => { const row = find(id); row.body = body; stamp(row); };
  return { workspace, find, rewrite, stamp, texts, approved: [], broken: new Set(), loads: [] };
}

async function desk(viewport, theme, work) {
  const phone = viewport.width < 700;
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: 'America/Los_Angeles', isMobile: phone, hasTouch: phone,
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
    const fake = server();
    const { workspace, find } = fake;
    const answer = (pieceId, digest) => {
      const version = find(pieceId).versions[0];
      if (digest !== version.approvalDigest) return false;
      Object.assign(version, { state: 'scheduled', approved: { by: 'human' } });
      fake.approved.push([version.id, digest]);
      return true;
    };
    await page.route('**/*', (route) => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
      const json = (body, status = 200) => route.fulfill({ status, json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/serve-image' || path === '/api/serve-file') {
        const name = url.searchParams.get('path');
        fake.loads.push(`${name}?${url.searchParams.get('k') || ''}`);
        if (fake.broken.has(name)) return route.fulfill({ status: 404, body: '' });
        return route.fulfill(path === '/api/serve-image' ? { contentType: 'image/png', body: png } : { contentType: 'video/webm', body: webm });
      }
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/characters') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/desk/pieces' && method === 'GET') return json(workspace.pieces);
      const attach = path.match(/^\/api\/desk\/pieces\/([^/]+)\/assets$/);
      if (attach && method === 'POST') {
        const row = find(attach[1]);
        row.assets.push(picture(req.postDataJSON().id, req.postDataJSON().title));
        fake.stamp(row);
        return json(row);
      }
      const approve = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/[^/]+\/approve$/);
      if (approve && method === 'POST') {
        return answer(approve[1], req.postDataJSON().digest) ? json(find(approve[1]))
          : json({ error: 'this post changed since you looked: review it again', code: 'changed_since_shown' }, 409);
      }
      if (path === '/api/desk/review/approve-all' && method === 'POST') {
        return json({ results: req.postDataJSON().items.map((item) => ({ piece_id: item.piece_id, version_id: item.version_id,
          ...(answer(item.piece_id, item.digest) ? { result: 'approved' }
            : { result: 'skipped', reason: 'this post changed since you looked', code: 'changed_since_shown' }) })) });
      }
      if (/\/chat(\/read)?$/.test(path)) return json({ agent: null, thread: [] });
      if (path.startsWith('/api/desk/') && method === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home [data-home-filter="review"]').click();
    await page.locator('[data-rq-card="one-v"]').waitFor();
    await work(page, fake);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

const card = (page, id) => page.locator(`[data-rq-card="${id}-v"]`);
const sheet = (page) => page.locator('.desk-v1-rules-sheet');
async function passcode(page) {
  const input = page.locator('[id^="hp-passcode-"]');
  await input.fill(PASS);
  await input.press('Enter');
  await input.waitFor({ state: 'detached' });
}
// Every attachment under `node` has been drawn.
const drawn = (page, selector) => page.waitForFunction((sel) => {
  const media = [...document.querySelectorAll(`${sel} img, ${sel} video`)];
  return media.length && media.every((el) => (el.tagName === 'IMG' ? el.complete && el.naturalWidth > 0 : el.readyState >= 2));
}, selector);
// For a check that must reach its assertion on a page with no thumbnails at all.
const settle = (page, selector) => drawn(page, selector).catch(() => {});
// The text a person could read: the element's own, and none of it clamped away.
const onScreen = (locator) => locator.evaluate((el) => (el.scrollHeight <= el.clientHeight + 1 ? el.textContent : ''));
const rowsShown = async (page) => {
  const out = new Map();
  for (const row of await sheet(page).locator('[data-rq-confirm]').all()) {
    out.set(await row.getAttribute('data-rq-confirm'), await row.evaluate((el) => {
      const text = el.querySelector('[data-rq-confirm-text]');
      return text ? text.textContent : el.textContent;
    }));
  }
  return out;
};
function nothingUnseen(fake, shown) {
  for (const [versionId, digest] of fake.approved) {
    const text = fake.texts.get(digest);
    assert.ok((shown.get(versionId) || '').includes(text),
      `approved text of ${versionId} that the page never showed: ${JSON.stringify(text)} / shown ${JSON.stringify(shown.get(versionId))}`);
  }
}

const SCENARIOS = {
  async 'a line rewritten after the cards were read is not approved by Approve all'(page, fake) {
    await settle(page, '[data-rq]');
    fake.rewrite('one', 'First line, which stays.\nSecond line, rewritten behind the page.');
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await settle(page, '.desk-v1-rules-sheet');
    const shown = await rowsShown(page);
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="one-v"]').waitFor();
    nothingUnseen(fake, shown);
    assert.ok(!fake.approved.some(([id]) => id === 'one-v'));
    assert.match(await card(page, 'one').locator('[data-rq-text]').textContent(), /rewritten behind the page/);
  },

  async 'Approve all lists every post whole, with account, time, campaign and its files drawn'(page, fake) {
    await drawn(page, '[data-rq]');
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await drawn(page, '.desk-v1-rules-sheet');
    for (const [id, name] of [['one', 'chart.png'], ['film', 'clip.webm']]) {
      const row = sheet(page).locator(`[data-rq-confirm="${id}-v"]`);
      assert.equal(await row.locator('[data-am-name]').textContent(), name);
      assert.match(await row.textContent(), /In their own words/);
      assert.match(await row.textContent(), /Dec \d+.*10:00/);
    }
    assert.equal(await sheet(page).locator('[data-rq-confirm="film-v"] video').count(), 1);
    assert.equal(await onScreen(sheet(page).locator('[data-rq-confirm="long-v"] [data-rq-confirm-text]')), LONG);
    const shown = await rowsShown(page);
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="long-v"]').waitFor();
    assert.equal(fake.approved.length, 3);
    nothingUnseen(fake, shown);
  },

  async 'a card approves only once it shows its whole text'(page, fake) {
    const long = card(page, 'long');
    assert.ok(await long.locator('[data-rq-approve]').isDisabled(), 'a clamped card cannot be approved');
    assert.equal(await card(page, 'one').locator('[data-rq-cut]').isVisible(), false);
    await long.locator('[data-rq-expand]').click();
    assert.equal(await onScreen(long.locator('[data-rq-text]')), LONG);
    const shown = new Map([['long-v', await onScreen(long.locator('[data-rq-text]'))]]);
    await long.locator('[data-rq-approve]').click();
    await passcode(page);
    await long.waitFor({ state: 'detached' });
    assert.equal(fake.approved.length, 1);
    nothingUnseen(fake, shown);
  },

  async 'a picture that did not load is not approved'(page, fake) {
    fake.broken.add('chart.png');
    await page.evaluate(() => window.deskV1Render());
    await card(page, 'one').locator('img').waitFor();
    await card(page, 'one').locator('[data-rq-approve]').click();
    await page.getByText('“chart.png” has not shown here').first().waitFor();
    assert.equal(await page.locator('[id^="hp-passcode-"]').count(), 0);
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await drawn(page, '.desk-v1-rules-sheet [data-rq-confirm="film-v"]');
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="one-v"]').waitFor();
    assert.match(await page.locator('[data-rq-result="one-v"]').textContent(), /Not approved\. “chart\.png” has not shown here/);
    assert.deepEqual(fake.approved.map(([id]) => id).sort(), ['film-v', 'long-v']);
  },

  async 'an open confirm closes when the posts are painted again with a change'(page, fake) {
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await page.evaluate(() => {
      const family = window.DeskV1Store.state().families.find((row) => row.id === 'one');
      Object.assign(family, { body: 'A newer text.' });
      family.versions[0].approvalDigest = 'd:newer';
      window.deskV1Render();
    });
    await sheet(page).waitFor({ state: 'detached' });
    await page.getByText('This post changed, read it again.').first().waitFor();
    assert.deepEqual(fake.approved, []);
  },

  async 'a file swapped before the person attaches another is not approved unseen'(page, fake) {
    await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'one-v' }));
    const primary = page.locator('[data-act-primary]');
    await primary.waitFor();
    // Someone else replaces the picture's bytes, then the person adds a second file.
    Object.assign(fake.find('one').assets[0], { sha: 1 });
    fake.stamp(fake.find('one'));
    await page.evaluate(async () => {
      const family = window.DeskV1Store.state().families.find((row) => row.id === 'one');
      family.assets.push({ id: 'a2', kind: 'image', title: 'second.png', src: '/api/serve-image?path=second.png' });
      await window.DeskV1Store.api('POST', '/api/desk/pieces/one/assets', { id: 'a2', title: 'second.png' });
      await new Promise((done) => setTimeout(done, 20));
    });
    await primary.click();
    const asked = page.locator('[id^="hp-passcode-"]');
    const refused = page.getByText(/Not approved:/).first();
    await asked.or(refused).first().waitFor();
    if (await asked.count()) await passcode(page);
    await page.waitForTimeout(200);
    assert.deepEqual(fake.approved, [], 'a digest for a file the page never drew was approved');
    assert.match(await refused.textContent(), /This post changed, read it again\./);
    // The screen now draws what is stored, and that can be approved.
    await drawn(page, '.desk-v1-review');
    assert.deepEqual(await page.locator('.desk-v1-review [data-am-name]').allTextContents(), ['chart.png', 'second.png']);
    assert.ok(fake.loads.some((load) => load.startsWith('chart.png?a1.1')), `the new bytes were asked for: ${fake.loads}`);
    await primary.click();
    await passcode(page);
    await page.locator('[data-review-result], .desk-v1-review-result').first().waitFor();
    assert.equal(fake.approved.length, 1);
  },
};

let failed = 0;
const only = process.argv[2];
for (const theme of ['warm', 'dark']) {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    for (const [name, work] of Object.entries(SCENARIOS)) {
      if (only && !name.includes(only)) continue;
      try {
        await desk(viewport, theme, work);
        console.log(`PASS ${viewport.width} ${theme} ${name}`);
      } catch (error) {
        failed += 1;
        console.log(`FAIL ${viewport.width} ${theme} ${name}: ${String(error.message).split('\n')[0]}`);
      }
    }
  }
}
process.exit(failed ? 1 : 0);
