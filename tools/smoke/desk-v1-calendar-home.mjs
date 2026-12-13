#!/usr/bin/env node
// The real Desk landing route against a fixed-clock workspace fixture.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';
import { createFromSheet } from './_desk-new-label.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const viewportSizes = [{ width: 1440, height: 900 }, { width: 390, height: 844 }];
const home = '.desk-v1-calendar-home';
const phoneCampaign = 'camp-7'; // Collides with camp-1 in the old six-slot hash.
const longTitle = 'Phone check-in with a deliberately long title that would wrap across four or more lines in the default desktop week';

function workspaceFixture() {
  const workspace = workspaceFromFixtures();
  const alpha = workspace.campaigns.find((campaign) => campaign.id === 'camp-1');
  alpha.plan.title = 'In their own words';
  alpha.plan.accounts = ['ch-x-ron', 'ch-blog', 'ch-li-page'];
  alpha.plan.end = { date: '2026-12-31', post_cap: null };
  alpha.startedAt = '2026-11-08T12:00:00-08:00';
  const beta = { ...structuredClone(alpha), id: phoneCampaign, approval: null, plan: { ...alpha.plan, title: 'Mobile Test campaign' } };
  const later = { ...structuredClone(beta), id: 'camp-later', state: 'paused', startedAt: '2027-01-14T12:00:00-08:00',
    plan: { ...beta.plan, title: 'January campaign', end: { date: '2027-02-01' } } };
  alpha.approval = null;
  workspace.campaigns = [alpha, beta, later];
  const version = (id, channelId, state, day) => ({
    id, channelId, state, publishAt: `2026-12-${day}T10:00:00-08:00`, body: 'A fixture post.', revision: 1,
  });
  const piece = (id, title, campaignId, versions, fields = {}) => ({ id, title, campaignId, kind: 'post', assets: [], versions, ...fields });
  workspace.pieces = [
    piece('missed', 'A morning on the Floor', alpha.id, [version('missed-blog', 'ch-blog', 'drafting', '06')]),
    piece('messenger', 'The messenger', alpha.id, [
      version('messenger-x', 'ch-x-ron', 'needs_review', '08'),
      version('messenger-blog', 'ch-blog', 'scheduled', '08'),
      version('messenger-later', 'ch-li-page', 'scheduled', '21'),
    ]),
    piece('phone', longTitle, beta.id, [version('phone-x', 'ch-x-ron', 'approved', '10')]),
    piece('old-late', 'Earlier missed slot', beta.id, [version('old-late-x', 'ch-x-ron', 'drafting', '01')]),
    piece('future-review', 'Later review', beta.id, [
      version('future-review-x', 'ch-x-ron', 'needs_review', '16'),
      version('future-review-li', 'ch-li-page', 'needs_review', '17'),
    ]),
    piece('no-text', 'The messenger extra film', alpha.id, [
      { ...version('no-text-x', 'ch-x-ron', 'drafting', '12'), publishAt: null, body: '<p>&nbsp;</p>' },
      { ...version('no-text-blog', 'ch-blog', 'drafting', '12'), publishAt: null, body: '' },
    ], { kind: 'video', assets: [{ kind: 'video', play: '/fixture.mp4' }] }),
    piece('no-account', 'A new idea from the Floor', beta.id, [], { body: 'A written idea.' }),
    piece('undated-review', 'Review without a date', alpha.id, [
      { ...version('undated-review-x', 'ch-x-ron', 'needs_review', '12'), publishAt: null },
    ]),
  ];
  workspace.projects[0].presence.desk_agent = 'global:dave';
  return workspace;
}

// The Desk's destinations are on the phone's landing page with Filters closed,
// and every screen they lead to has a way back.
async function checkPhoneNav(page, calendar, shots) {
  const filters = calendar.locator('[data-home-filters]');
  // A real tap target: on screen, and the thing a finger at its centre would hit.
  const tappable = (locator) => locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return r.height >= 34 && el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
  });
  assert.equal(await filters.getAttribute('aria-expanded'), 'false');
  mkdirSync(shots, { recursive: true });
  await page.screenshot({ path: resolve(shots, 'phone_nav_390.png'), animations: 'disabled' });
  const links = calendar.locator('.dc-rail-links > button');
  assert.equal(await links.count(), 5);
  for (let index = 0; index < 5; index++) {
    assert.ok(await links.nth(index).isVisible(), `Desk link ${index + 1} shows with Filters closed`);
    assert.ok(await tappable(links.nth(index)), `Desk link ${index + 1} is one tap away`);
  }
  await calendar.locator('[data-home-ask-suggestions]').tap();
  const ask = page.getByRole('dialog', { name: 'Ask for suggestions' });
  await ask.waitFor();
  await ask.locator('[data-sheet-close]').tap();
  await ask.waitFor({ state: 'hidden' });
  for (const route of ['studio', 'connections', 'engagement', 'campaigns']) {
    await calendar.locator(`[data-home-route="${route}"]`).tap();
    await calendar.waitFor({ state: 'detached' });
    const back = page.locator('.desk-v1-back');
    await back.waitFor();
    assert.ok(await tappable(back), `${route} has a tappable Back`);
    await page.screenshot({ path: resolve(shots, `phone_${route}_390.png`), animations: 'disabled' });
    await back.tap();
    await calendar.waitFor();
  }
  await calendar.locator('[data-home-post="messenger"] [data-chip-version]').tap();
  const close = page.locator('[data-composer-close]');
  await close.waitFor();
  assert.ok(await tappable(close), 'a post has a tappable way out');
  await page.screenshot({ path: resolve(shots, 'phone_post_390.png'), animations: 'disabled' });
  await close.tap();
  await calendar.waitFor();
  console.log('PASS 390 five Desk destinations reachable without Filters, each with a way back');
}

async function run(viewport) {
  const { width } = viewport;
  // Playwright creates and cleans a private Chromium user-data directory.
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: width === 390 ? 'Asia/Tokyo' : 'America/Los_Angeles',
    isMobile: width < 700, hasTouch: width < 700,
  });
  try {
    const page = context.pages()[0];
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    const workspace = workspaceFixture();
    const destinationWrites = [];
    await page.route('**/*', (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' }]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      const addDestination = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions$/);
      if (req.method() === 'POST' && addDestination) {
        const post = workspace.pieces.find((piece) => piece.id === addDestination[1]);
        const { id, account_id: channelId } = req.postDataJSON();
        const campaign = workspace.campaigns.find((item) => item.id === post.campaignId);
        assert.ok(campaign.plan.accounts.includes(channelId));
        destinationWrites.push({ post: post.id, channelId });
        post.versions.push({ id, channelId, state: 'drafting' });
        return json(post);
      }
      const versionMove = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)$/);
      if (req.method() === 'PATCH' && versionMove) {
        const post = workspace.pieces.find((piece) => piece.id === versionMove[1]);
        const version = post.versions.find((item) => item.id === versionMove[2]);
        version.publishAt = req.postDataJSON().scheduled_at;
        return json(post);
      }
      if (path === '/assets/claydo-idle.webp') {
        return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/claydo-idle.webp')) });
      }
      if (path === '/api/avatars/guard') {
        return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/avatars/guard.webp')) });
      }
      if (path === '/api/desk/projects/' + workspace.projects[0].id + '/chat/read') {
        return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
      }
      if (path === '/api/desk/library/folders') return json({ folders: [] });
      if (path.startsWith('/api/desk/')) return json({ thread: [], library: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const calendar = page.locator(home);
    await calendar.waitFor();
    const day = (date) => calendar.locator(`[data-home-day="2026-12-${date}"]`);
    const post = (id) => calendar.locator(`[data-home-post="${id}"]`);
    const checkbox = (id) => calendar.locator(`[data-home-campaign="${id}"]`);
    const filters = calendar.locator('[data-home-filters]');
    const banners = calendar.locator('[data-home-banner], .dc-banners');
    assert.equal(await day('06').locator('[data-home-post="missed"]').count(), 1);
    assert.equal(await day('08').locator('[data-home-post="messenger"]').count(), 1);
    assert.equal(await day('10').locator('[data-home-post="phone"]').count(), 1);
    assert.equal(await banners.count(), 0);
    if (width < 700) {
      const tops = await calendar.locator('.dc-rail > .dc-filter-nav > button')
        .evaluateAll((tabs) => tabs.map((tab) => Math.round(tab.getBoundingClientRect().top)));
      assert.equal(tops.length, 5, 'four views and Filters');
      assert.equal(new Set(tops).size, 1, 'the phone keeps them on one line');
    }
    assert.equal(await post('messenger').locator('[data-home-status]').textContent(), 'To review');
    assert.equal(await post('messenger').locator('.dc-account-mark').count(), 2);
    console.log(`PASS ${width} landing, days and mixed accounts without campaign banners`);
    if (width < 700) await checkPhoneNav(page, calendar, resolve(root, '_scratch'));

    const tray = calendar.locator('.dc-tray');
    const trayPost = (id) => tray.locator(`[data-home-tray-post="${id}"]`);
    const group = (id) => tray.locator(`[data-home-tray-campaign="${id}"]`);
    const colour = (selector) => calendar.locator(selector).evaluate((el) => getComputedStyle(el).getPropertyValue('--dc-campaign'));
    if (width < 700) {
      assert.ok(await filters.isVisible(), 'the phone shows the existing Filters button');
      assert.equal(await checkbox(phoneCampaign).isVisible(), false);
      await filters.click();
    }
    assert.ok(await checkbox(phoneCampaign).isVisible());
    const colours = await Promise.all(['camp-1', phoneCampaign, 'camp-later'].map((id) => colour(`[data-home-campaign="${id}"]`)));
    assert.equal(new Set(colours).size, 3);
    for (const [id, postId, expected] of [['camp-1', 'messenger', colours[0]], [phoneCampaign, 'phone', colours[1]]]) {
      const stripe = await post(postId).locator('[data-chip-version]').evaluate((el) => getComputedStyle(el).borderInlineStartColor);
      assert.equal(await checkbox(id).evaluate((el) => getComputedStyle(el).backgroundColor), stripe);
      assert.equal(await colour(`[data-home-tray-campaign="${id}"]`), expected);
    }
    const pausedRow = checkbox('camp-later').locator('../..');
    const datesLabel = 'January campaign · Paused · Since Jan 14, 2027 · Ends Feb 1, 2027';
    assert.equal(await pausedRow.getAttribute('title'), datesLabel);
    assert.equal(await pausedRow.getAttribute('aria-label'), datesLabel);
    assert.equal(await pausedRow.getByText('Paused', { exact: true }).isVisible(), true);
    assert.doesNotMatch(await pausedRow.innerText(), /Since|Ends/);
    if (width < 700) await filters.click();
    const longChip = post('phone').locator('[data-chip-version]');
    assert.equal(await longChip.getAttribute('title'), `${longTitle} · Mobile Test campaign`);
    const titleLines = await longChip.locator('.desk-v1-cal-chip-title').evaluate((el) => {
      const css = getComputedStyle(el);
      return { clamp: css.webkitLineClamp, lines: Math.round(el.clientHeight / parseFloat(css.lineHeight)),
        clipped: el.scrollHeight > el.clientHeight };
    });
    assert.equal(titleLines.clamp, '2');
    assert.ok(titleLines.lines <= 2);
    if (width === 1440) {
      assert.ok(titleLines.clipped, 'the long title is clipped in the default Desk window');
      await longChip.focus();
      assert.equal(await longChip.evaluate((el) => getComputedStyle(el, '::after').content), JSON.stringify(`${longTitle} · Mobile Test campaign`));
    }
    console.log(`PASS ${width} tick colours match the card stripes, tray colours agree, and paused dates are in the row labels`);

    if (width >= 700) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
    const bar = page.locator('.desk-v1-agent-bar');
    assert.ok(await bar.isVisible());
    await bar.locator('[data-bar-project]').selectOption(workspace.projects[0].id);
    await bar.getByText('Dave', { exact: true }).waitFor();
    // Renaming the Ask row for the chosen agent must leave its icon in place.
    const askRow = calendar.locator('[data-home-ask-suggestions]');
    await askRow.locator('.dc-rail-label', { hasText: 'Ask Dave for suggestions' }).waitFor({ state: 'attached' });
    assert.equal(await askRow.locator('.dc-rail-icon[aria-hidden="true"] svg').count(), 1);
    const bodyBounds = await page.locator('#desk-v1-body').boundingBox();
    const barBounds = await bar.boundingBox();
    assert.ok(bodyBounds.y + bodyBounds.height <= barBounds.y + 1);
    assert.ok(await bar.evaluate((row) => {
      const rect = row.getBoundingClientRect();
      return row.contains(document.elementFromPoint(rect.right - 28, rect.top + rect.height / 2));
    }), 'the agent bar is the hit target at its lower-right controls');
    assert.ok(await page.locator('#desk-v1-body').evaluate((body) => body.scrollWidth <= body.clientWidth + 1));
    const range = calendar.locator('[data-home-range]');
    const baselineFont = await range.evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
    await range.dispatchEvent('wheel', { ctrlKey: true, deltaY: -120, bubbles: true });
    assert.ok(await range.evaluate((el) => parseFloat(getComputedStyle(el).fontSize)) > baselineFont);
    await range.dispatchEvent('wheel', { ctrlKey: true, deltaY: 120, bubbles: true });
    const shot = resolve(root, 'docs/desk_v1/screens', `calendar_home_${width}.png`);
    await page.screenshot({ path: shot, animations: 'disabled' });
    console.log(`PASS ${width} agent bar stays outside calendar body and body fits viewport`);

    const sheet = tray.locator('[data-home-tray-sheet]');
    if (width === 390) {
      await sheet.click();
      const panel = await tray.locator('.dc-tray-panel').boundingBox();
      assert.ok(panel.y >= bodyBounds.y && panel.y + panel.height <= barBounds.y);
      assert.ok(await bar.evaluate((el) => {
        const r = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + 8));
      }));
    }
    assert.equal(await tray.locator('[data-home-tray-count]:visible').textContent(), '3');
    assert.equal(await group('camp-1').locator('[data-home-tray-post]').count(), 2);
    assert.equal(await group(phoneCampaign).locator('[data-home-tray-post]').count(), 1);
    assert.equal(await trayPost('no-text').locator('.dc-tray-missing').textContent(), 'Missing: text, date +1');
    assert.equal(await trayPost('no-account').locator('.dc-tray-missing').textContent(), 'Missing: account, date +1');
    assert.equal(await trayPost('no-account').locator('.dc-tray-missing').getAttribute('title'), 'Missing: account, date, time');
    assert.equal(await trayPost('messenger').count(), 0);
    if (width === 390) await tray.locator('[data-home-tray-close]').click();
    console.log(`PASS ${width} grouped Unscheduled counts and missing text/account; phone sheet clears agent bar`);

    await calendar.locator('[data-home-shift="1"]').click();
    assert.equal(await post('messenger').count(), 0);
    await calendar.locator('[data-home-shift="-1"]').click();
    await calendar.locator('[data-home-view="month"]').click();
    assert.equal(await calendar.getAttribute('data-home-view-mode'), 'month');
    assert.equal(await banners.count(), 0);
    assert.match(await calendar.locator('[data-home-range]').textContent(), /December 2026/);
    if (width < 700) {
      await calendar.locator('[data-home-day-pick="2026-12-21"]').click();
      assert.ok(await day('21').locator('[data-home-post="messenger"]').isVisible());
      assert.equal(await banners.count(), 0);
    }
    assert.equal(await day('21').locator('[data-home-post="messenger"]').count(), 1);
    await calendar.locator('[data-home-view="list"]').click();
    assert.equal(await calendar.getAttribute('data-home-view-mode'), 'list');
    assert.equal(await banners.count(), 0);
    assert.ok(await post('phone').isVisible());
    await calendar.locator('[data-home-shift="0"]').click();
    await calendar.locator('[data-home-view="week"]').click();
    console.log(`PASS ${width} previous, next, Today, Week, Month and List`);

    if (width < 700) await filters.click();
    const phoneTick = checkbox(phoneCampaign);
    const phoneColour = await phoneTick.evaluate((el) => getComputedStyle(el).backgroundColor);
    await phoneTick.uncheck();
    assert.equal(await post('phone').count(), 0);
    assert.equal(await post('messenger').count(), 1);
    assert.equal(await phoneTick.evaluate((el) => getComputedStyle(el).borderTopColor), phoneColour);
    assert.equal(await group(phoneCampaign).count(), 0);
    assert.equal(await tray.locator('[data-home-tray-count]:visible').textContent(), '2');
    await phoneTick.check();
    assert.ok(await post('phone').isVisible());
    await calendar.locator('[data-home-account="ch-x-ron"]').uncheck();
    assert.equal(await post('phone').count(), 0);
    assert.equal(await post('messenger').locator('[data-home-status]').textContent(), 'Scheduled');
    assert.equal(await calendar.locator('[data-home-filter="review"] .dc-count').textContent(), '1');
    await calendar.locator('[data-home-account="ch-x-ron"]').check();
    // To review is one card for each version waiting, so a post for two accounts is there twice.
    for (const [filter, ids] of [['review', ['messenger', 'future-review', 'future-review', 'undated-review']], ['passed', ['old-late', 'missed']]]) {
      const button = calendar.locator(`[data-home-filter="${filter}"]`);
      assert.equal(await button.locator('.dc-count').textContent(), String(ids.length));
      await button.click();
      assert.equal(await calendar.getAttribute('data-home-view-mode'), 'list');
      assert.deepEqual(await calendar.locator('[data-home-post]').evaluateAll((cards) => cards.map((entry) => entry.dataset.homePost)), ids);
    }
    await calendar.locator('[data-home-filter="all"]').click();
    if (width < 700) await filters.click();
    console.log(`PASS ${width} account and campaign filters, attention filters and counts`);

    await post('messenger').locator('[data-chip-version]').click();
    await page.getByRole('dialog', { name: 'The messenger' }).waitFor();
    await page.locator('[data-composer-close]').click();
    await post('missed').locator('[data-cal-move-it]').click();
    await page.locator('[data-kbd-when]').fill(width === 390 ? '2026-12-10T03:00' : '2026-12-09T10:00');
    await page.locator('[data-kbd-move]').click();
    await day('09').locator('[data-home-post="missed"]').waitFor();
    await page.locator('[data-cal-detail]').waitFor({ state: 'detached' });
    assert.equal(await calendar.locator('[data-home-filter="passed"] .dc-count').textContent(), '1');

    if (width === 390) await sheet.click();
    await trayPost('no-account').getByRole('button', { name: /Place/ }).press('Enter');
    const picker = page.getByRole('dialog', { name: 'Place A new idea from the Floor' });
    await picker.locator('[data-cal-tray-time]').fill(width === 390 ? '2026-12-10T04:00' : '2026-12-09T11:00');
    const keyboardWrite = page.waitForResponse((response) => response.request().method() === 'PATCH' && response.url().includes('/pieces/no-account/versions/'));
    await picker.locator('[data-cal-tray-save]').press('Enter');
    assert.ok((await keyboardWrite).ok());
    await day('09').locator('[data-home-post="no-account"]').waitFor();
    assert.equal(await trayPost('no-account').count(), 0);
    assert.equal(destinationWrites.length, 1);
    assert.equal(destinationWrites[0].post, 'no-account');

    const dragCard = trayPost('no-text').getByRole('button', { name: /Place/ });
    const target = calendar.locator('[data-home-day-pick="2026-12-11"]');
    await dragCard.scrollIntoViewIfNeeded();
    const start = await dragCard.boundingBox();
    const end = await target.boundingBox();
    const dragWrite = page.waitForResponse((response) => response.request().method() === 'PATCH' && response.url().includes('/pieces/no-text/versions/no-text-x'));
    const from = { x: start.x + start.width / 2, y: start.y + start.height / 2 };
    const to = { x: end.x + end.width / 2, y: end.y + end.height / 2 };
    if (width === 390) {
      const cdp = await context.newCDPSession(page);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] });
      await page.locator('body.pd-drag-active').waitFor();
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [to] });
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await cdp.detach();
    } else {
      await page.mouse.move(from.x, from.y);
      await page.mouse.down();
      await page.mouse.move(to.x, to.y, { steps: 12 });
      await page.mouse.up();
    }
    const placed = await dragWrite;
    assert.ok(placed.ok());
    assert.equal(placed.request().postDataJSON().scheduled_at, '2026-12-11T20:00:00.000Z');
    await day('11').locator('[data-home-post="no-text"]').waitFor();
    assert.equal(await trayPost('no-text').count(), 1);
    assert.match(await trayPost('no-text').locator('.dc-tray-meta').last().textContent(), /Undated accounts:.*Blog/i);
    assert.equal(destinationWrites.length, 1, 'drag prefers the existing compatible account');
    assert.equal(await tray.locator('[data-home-tray-count]:visible').textContent(), '2');
    if (width === 390) await tray.locator('[data-home-tray-close]').press('Escape');
    console.log(`PASS ${width} keyboard Place and drag use campaign destinations, with mixed dates staying in Unscheduled`);

    if (width < 700) await filters.click();
    await calendar.getByRole('button', { name: 'Open Mobile Test campaign', exact: true }).click();
    await page.locator('[data-campaign-drawer]').waitFor();
    assert.match(await page.locator('.desk-v1-crumb-title').textContent(), /Mobile Test campaign/);
    await page.locator('.desk-v1-back').click();
    await calendar.waitFor();
    if (width < 700 && await filters.getAttribute('aria-expanded') === 'true') await filters.click();
    for (const trigger of [calendar.locator('[data-home-new-post=""]'), day('10').locator('[data-home-new-post]')]) {
      await trigger.click();
      await page.locator('[data-new-kind="post"]').click();
      await page.locator('[data-composer]').waitFor();
      assert.equal(await page.getByRole('menuitem', { name: /Mobile Test campaign/ }).count(), 0);
      await page.locator('[data-composer-close]').click();
    }
    if (width === 1440) {
      const collapse = tray.locator('[data-home-tray-collapse]');
      await collapse.click();
      assert.equal(await collapse.getAttribute('aria-expanded'), 'false');
      assert.equal(await trayPost('undated-review').isVisible(), false);
      assert.equal(await tray.locator('[data-home-tray-count]:visible').textContent(), '2');
      await page.reload({ waitUntil: 'domcontentloaded' });
      await deskLoaded(page);
      await page.evaluate(() => window.sidebarNav('social'));
      await calendar.waitFor();
      assert.equal(await collapse.getAttribute('aria-expanded'), 'false');
      assert.equal(await colour(`[data-home-campaign="${phoneCampaign}"]`), colours[1]);
      await collapse.click();
      assert.ok(await trayPost('undated-review').isVisible());
      console.log('PASS 1440 tray collapse and campaign colours survive reload');
    }
    const connect = calendar.locator('.dc-rail-heading').filter({ hasText: 'Accounts' }).getByRole('button', { name: '+ Connect', exact: true });
    if (width < 700) await filters.click();
    await connect.click();
    const connections = page.locator('[data-connections]');
    const addPanel = connections.getByRole('region', { name: 'Add service details' });
    await addPanel.locator('[data-cfw-input]').waitFor();
    assert.equal(await connections.locator('[data-conn-add-tile]').getAttribute('aria-pressed'), 'true');
    await page.waitForFunction(() => {
      const scroller = document.querySelector('[data-connections]');
      const field = scroller?.querySelector('[data-cfw-input]');
      if (!field) return false;
      const content = scroller.getBoundingClientRect();
      const input = field.getBoundingClientRect();
      return input.top >= content.top && input.bottom <= content.bottom;
    });
    await page.locator('.desk-v1-back').click();
    await calendar.waitFor();

    const campaignSetup = calendar.locator('[data-home-new-campaign]');
    if (width < 700 && await filters.getAttribute('aria-expanded') === 'false') await filters.click();
    await campaignSetup.click();
    // The sheet starts on the project the agent bar is on; with several
    // projects and none chosen there, the person picks one.
    assert.equal(await page.locator('[data-campaign-sheet] [data-cs-project]').inputValue(),
      await page.evaluate(() => window.DeskV1AgentBar.projectId() || ''));
    const labelId = await createFromSheet(page, { name: 'From the rail', project: workspace.projects[0].id });
    await calendar.waitFor();
    assert.equal(await page.locator('[data-campaign-drawer]').count(), 0);
    assert.ok(await calendar.locator(`[data-home-campaign="${labelId}"]`).isChecked());
    await calendar.locator(`[data-home-open-campaign="${labelId}"]`).click();
    await page.locator('[data-campaign-drawer]').waitFor();
    const setupAsk = page.locator('[data-modal-id="__desk"] > .modal-content > .modal-header > .desk-v1-agent-button');
    await setupAsk.waitFor();
    assert.ok((await setupAsk.getAttribute('aria-label')).startsWith('Ask '));
    console.log(`PASS ${width} card detail and reschedule, campaign rail arrow, both composer entries, campaign setup, no page errors`);

    workspace.accounts = [];
    workspace.pieces = [];
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    await calendar.waitFor();
    if (width < 700) await filters.click();
    assert.ok(await connect.isVisible());
    assert.ok(await calendar.getByText('No accounts connected yet.', { exact: true }).isVisible());
    assert.equal(await calendar.locator('[data-home-account]').count(), 0);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width} + Connect lands on Add service with its first field visible and remains available with no accounts`);
  } finally {
    await context.close();
  }
}

for (const viewport of viewportSizes) await run(viewport);
