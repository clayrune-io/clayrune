#!/usr/bin/env node
// To review: one queue across campaigns and no campaign, Approve, Approve all, and
// an approved post that comes back after its text is saved. Live mode against a
// fake server; nothing here reaches a real workspace.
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
const PASS = 'fixture-passcode';
const png = readFileSync(new URL('./fixtures/tiny-thumb.png', import.meta.url));
const home = '.desk-v1-calendar-home';

function workspaceFixture() {
  const workspace = workspaceFromFixtures();
  const alpha = workspace.campaigns.find((campaign) => campaign.id === 'camp-1');
  alpha.plan.title = 'In their own words';
  alpha.plan.end = { date: '2026-12-31' };
  alpha.startedAt = '2026-11-08T12:00:00-08:00';
  alpha.approval = null;
  workspace.campaigns = [alpha];
  for (const account of workspace.accounts) {
    account.capability = 'api';
    account.health = 'ok';
    account.publish = { ready: true, reason: null, unattended_ok: true };
  }
  const piece = (id, campaignId, body, state, day) => ({
    id, campaignId, projectId: alpha.projectId, kind: 'post', title: `Title ${id}`, body, assets: [], versions: [
      { id: `${id}-v`, channelId: 'ch-x-ron', state, body: '', approvalDigest: `d:${body}`, mediaKey: 'm0', xPostPrice: 0.015,
        claims: [], claimsState: {},
        publishAt: day ? `2026-12-${day}T10:00:00-08:00` : null, approved: state === 'scheduled' ? { by: 'human' } : null },
    ],
  });
  workspace.pieces = [
    piece('one', alpha.id, 'First campaign post.\nSecond line.', 'needs_review', '09'),
    piece('loose', null, 'A post with no campaign.', 'needs_review', '10'),
    piece('two', alpha.id, 'Second campaign post.', 'needs_review', '11'),
    piece('three', null, 'Another loose post.', 'needs_review', '12'),
    piece('done', alpha.id, 'Already approved text.', 'scheduled', '12'),
  ];
  const [one, , two, three] = workspace.pieces;
  one.assets = [{ id: 'a1', kind: 'image', title: 'chart.png', src: '/api/serve-image?path=chart.png' }];
  two.versions[0].xPostPrice = 0.2;                    // a post with a link
  three.versions[0].failure = { code: 'changed_after_approval', reason: 'the picture or video was changed after this version was approved' };
  return workspace;
}

async function run(viewport, theme) {
  const { width } = viewport;
  const phone = width < 700;
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: 'America/Los_Angeles', isMobile: phone, hasTouch: phone,
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(6000);
    const errors = [], approvals = [], batches = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
    const workspace = workspaceFixture();
    const find = (id) => workspace.pieces.find((piece) => piece.id === id);
    await page.route('**/*', (route) => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
      const json = (body, status = 200) => route.fulfill({ status, json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/serve-image') return route.fulfill({ contentType: 'image/png', body: png });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/characters') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/desk/pieces' && method === 'GET') return json(workspace.pieces);
      const approve = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/approve$/);
      if (approve && method === 'POST') {
        if (req.postDataJSON().passcode !== PASS) return json({ error: 'bad_passcode' }, 403);
        const shown = req.postDataJSON().digest;
        if (!shown) return json({ error: 'say which version of the post you are approving' }, 400);
        approvals.push([approve[2], shown]);
        if (shown !== find(approve[1]).versions[0].approvalDigest) {
          return json({ error: 'this post changed since you looked: review it again', code: 'changed_since_shown' }, 409);
        }
        Object.assign(find(approve[1]).versions[0], { state: 'scheduled', approved: { by: 'human' } });
        return json(find(approve[1]));
      }
      if (path === '/api/desk/review/approve-all' && method === 'POST') {
        const sent = req.postDataJSON();
        if (sent.passcode !== PASS) return json({ error: 'bad_passcode' }, 403);
        batches.push(sent.items);
        return json({ results: sent.items.map((item) => {
          const version = find(item.piece_id).versions[0];
          const same = version.approvalDigest === item.digest;
          if (same) Object.assign(version, { state: 'scheduled', approved: { by: 'human' } });
          return { piece_id: item.piece_id, version_id: item.version_id,
            ...(same ? { result: 'approved' } : { result: 'skipped', reason: 'this post changed since you looked: review it again', code: 'changed_since_shown' }) };
        }) });
      }
      const patch = path.match(/^\/api\/desk\/pieces\/([^/]+)$/);
      if (patch && method === 'PATCH') {
        const post = find(patch[1]);
        const body = req.postDataJSON();
        if (body.body !== undefined && body.body !== post.body) {
          Object.assign(post.versions[0], { state: 'needs_review', approved: null, approvalDigest: `d:${body.body}` });
        }
        Object.assign(post, body);
        return json(post);
      }
      const versionPatch = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/[^/]+$/);
      if (versionPatch && method === 'PATCH') return json(find(versionPatch[1]));
      if (/\/chat(\/read)?$/.test(path)) return json({ agent: null, thread: [] });
      if (path.startsWith('/api/desk/') && method === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const calendar = page.locator(home);
    await calendar.waitFor();
    const filter = calendar.locator('[data-home-filter="review"]');
    const cards = calendar.locator('[data-rq-card]');
    const card = (id) => calendar.locator(`[data-rq-card="${id}-v"]`);
    const cardIds = () => cards.evaluateAll((nodes) => nodes.map((node) => node.dataset.rqCard));
    const results = calendar.locator('[data-rq-results] [data-rq-result]');
    const all = calendar.locator('[data-rq-all]');
    const tall = async (locator, name) => {
      if (!phone) return;
      const box = await locator.boundingBox();
      assert.ok(box && box.height >= 43.5 && box.width >= 43.5, `${name} is a 44px target: ${JSON.stringify(box)}`);
    };
    const passcode = async () => {
      const input = page.locator('[id^="hp-passcode-"]');
      await input.fill(PASS);
      await input.press('Enter');
      await input.waitFor({ state: 'detached' });
    };

    await filter.click();
    assert.deepEqual(await cardIds(), ['one-v', 'loose-v', 'two-v', 'three-v']);
    assert.equal(await card('one').locator('[data-rq-campaign]').textContent(), 'In their own words');
    assert.equal(await card('loose').locator('[data-rq-campaign]').textContent(), 'No campaign');
    assert.match(await card('one').locator('[data-rq-when]').textContent(), /Dec 9.*10:00/);
    assert.match(await card('one').locator('[data-rq-text]').textContent(), /First campaign post\./);
    assert.ok((await card('one').locator('[data-rq-account]').textContent()).trim());
    assert.equal(await card('one').locator('[data-am-name]').textContent(), 'chart.png');
    await page.waitForFunction(() => document.querySelector('[data-rq-card="one-v"] img')?.naturalWidth > 0);
    assert.equal(await card('one').locator('[data-rq-price]').textContent(), 'X charges about $0.015 to post this');
    assert.equal(await card('two').locator('[data-rq-price]').textContent(), 'X charges about $0.20 to post this');
    assert.equal(await card('three').locator('[data-rq-back]').textContent(),
      'Back in review: the picture or video was changed after this version was approved');
    assert.equal(await card('one').locator('[data-rq-back]').count(), 0);
    await tall(all, 'Approve all');
    await tall(card('one').locator('[data-rq-approve]'), 'Approve');
    await tall(card('one').locator('[data-rq-review]'), 'Review');
    assert.ok(await calendar.evaluate((el) => el.scrollWidth <= el.clientWidth + 1), 'no sideways scroll');
    await page.screenshot({ path: resolve(root, `_scratch/c12-queue-${width}-${theme}.png`) });
    console.log(`PASS ${width} ${theme} one queue across a campaign and no campaign`);

    if (phone) await calendar.locator('[data-home-filters]').click();
    await calendar.locator('[data-home-campaign=""]').uncheck();
    assert.deepEqual(await cardIds(), ['one-v', 'two-v']);
    assert.equal((await all.textContent()).trim(), 'Approve all (2)');
    await calendar.locator('[data-home-campaign=""]').check();
    if (phone) await calendar.locator('[data-home-filters]').click();
    console.log(`PASS ${width} ${theme} the campaign ticks narrow the queue and Approve all`);

    // The text is rewritten on the server after the card was painted.
    Object.assign(find('loose'), { body: 'Rewritten after the card was painted.' });
    find('loose').versions[0].approvalDigest = 'd:rewritten';
    await card('loose').locator('[data-rq-approve]').click();
    await passcode();
    await page.waitForFunction(() => /Not approved\. this post changed/.test(document.querySelector('[data-rq-results]')?.textContent || ''));
    assert.match(await card('loose').locator('[data-rq-text]').textContent(), /Rewritten after the card was painted\./);
    assert.deepEqual(approvals, [['loose-v', 'd:A post with no campaign.']]);
    assert.equal(find('loose').versions[0].state, 'needs_review');
    console.log(`PASS ${width} ${theme} a card painted before a rewrite approves nothing and shows the new text`);

    await card('loose').locator('[data-rq-approve]').click();
    await passcode();
    await card('loose').waitFor({ state: 'detached' });
    assert.deepEqual(approvals.at(-1), ['loose-v', 'd:rewritten']);
    assert.match(await results.first().textContent(), /Approved\. It goes out/);
    assert.equal(batches.length, 0);
    console.log(`PASS ${width} ${theme} Approve on one card asks for the passcode and calls the per-version route`);

    await all.click();
    const sheet = page.locator('.desk-v1-rules-sheet');
    await sheet.waitFor();
    const listed = sheet.locator('[data-rq-confirm]');
    assert.deepEqual(await listed.evaluateAll((nodes) => nodes.map((node) => node.dataset.rqConfirm)), ['one-v', 'two-v', 'three-v']);
    assert.match(await listed.first().textContent(), /Dec 9.*10:00.*First campaign post\./s);
    assert.match(await listed.first().textContent(), /Second line/);
    assert.equal(await listed.first().locator('[data-am-name]').textContent(), 'chart.png');
    await page.waitForFunction(() => document.querySelector('[data-rq-confirm="one-v"] img')?.naturalWidth > 0);
    assert.equal(await sheet.locator('[data-rq-total]').textContent(), '3 posts on X, about $0.23');
    const accept = sheet.locator('[data-confirm-accept]');
    await tall(accept, 'the confirm button');
    await page.screenshot({ path: resolve(root, `_scratch/c12-confirm-${width}-${theme}.png`) });
    // The text changes on the server while the list is on screen.
    Object.assign(find('two'), { body: 'Rewritten behind your back.' });
    find('two').versions[0].approvalDigest = 'd:Rewritten behind your back.';
    await accept.click();
    await passcode();
    await card('one').waitFor({ state: 'detached' });
    assert.equal(batches.length, 1);
    assert.deepEqual(batches[0].map((item) => [item.version_id, item.digest]), [
      ['one-v', 'd:First campaign post.\nSecond line.'], ['two-v', 'd:Second campaign post.'], ['three-v', 'd:Another loose post.'],
    ]);
    assert.deepEqual(await cardIds(), ['two-v']);
    assert.equal(await results.count(), 3);
    assert.match(await calendar.locator('[data-rq-result="two-v"]').textContent(), /changed since you looked/);
    assert.equal(await calendar.locator('[data-rq-result="two-v"]').getAttribute('data-result'), 'changed');
    console.log(`PASS ${width} ${theme} Approve all lists the posts, sends only those, and reports the changed one`);

    // An approved post is editable by the person; saving a change returns it to the queue.
    await page.evaluate(() => {
      const state = window.DeskV1Store.state();
      window.DeskV1Composer.open(state.campaigns[0], state.families.find((f) => f.id === 'done'), {});
    });
    const text = page.locator('[data-composer-text]');
    await text.waitFor();
    assert.equal(await text.getAttribute('readonly'), null);
    await page.locator('[data-composer-text-approved]').waitFor();
    await text.fill('Changed after approval.');
    await page.locator('[data-composer-save]').click();
    await page.getByText('Saved. It is back in To review.').waitFor();
    assert.equal(await page.locator('[data-composer-text-approved]').isVisible(), false);
    await page.evaluate(() => window.deskV1Nav('home'));
    await calendar.waitFor();
    if (await filter.getAttribute('aria-pressed') !== 'true') await filter.click();
    await card('done').waitFor();
    assert.match(await card('done').locator('[data-rq-text]').textContent(), /Changed after approval\./);
    await calendar.locator('[data-home-filter="all"]').click();
    assert.equal(await calendar.locator('[data-home-post="done"] [data-home-status]').textContent(), 'To review');
    console.log(`PASS ${width} ${theme} a saved change to an approved post puts it back in To review`);

    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

for (const theme of ['warm', 'dark']) {
  await run({ width: 1440, height: 900 }, theme);
  await run({ width: 390, height: 844 }, theme);
}
