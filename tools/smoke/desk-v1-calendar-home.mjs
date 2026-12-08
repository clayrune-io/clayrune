#!/usr/bin/env node
// The real Desk landing route against a fixed-clock workspace fixture.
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
const viewportSizes = [{ width: 1440, height: 900 }, { width: 390, height: 844 }];
const home = '.desk-v1-calendar-home';

function workspaceFixture() {
  const workspace = workspaceFromFixtures();
  const alpha = workspace.campaigns.find((campaign) => campaign.id === 'camp-1');
  alpha.plan.title = 'In their own words';
  alpha.plan.accounts = ['ch-x-ron', 'ch-blog', 'ch-li-page'];
  alpha.plan.end = { date: '2026-12-31', post_cap: null };
  alpha.startedAt = '2026-11-08T12:00:00-08:00';
  const beta = { ...structuredClone(alpha), id: 'camp-phone', approval: null, plan: { ...alpha.plan, title: 'Mobile Test campaign' } };
  const later = { ...structuredClone(beta), id: 'camp-later', startedAt: '2027-01-14T12:00:00-08:00',
    plan: { ...beta.plan, title: 'January campaign', end: { date: '2027-02-01' } } };
  alpha.approval = null;
  workspace.campaigns = [alpha, beta, later];
  const version = (id, channelId, state, day) => ({
    id, channelId, state, publishAt: `2026-12-${day}T10:00:00-08:00`, body: 'A fixture post.', revision: 1,
  });
  const piece = (id, title, campaignId, versions) => ({ id, title, campaignId, kind: 'post', assets: [], versions });
  workspace.pieces = [
    piece('missed', 'A morning on the Floor', alpha.id, [version('missed-blog', 'ch-blog', 'drafting', '06')]),
    piece('messenger', 'The messenger', alpha.id, [
      version('messenger-x', 'ch-x-ron', 'needs_review', '08'),
      version('messenger-blog', 'ch-blog', 'scheduled', '08'),
      version('messenger-later', 'ch-li-page', 'scheduled', '21'),
    ]),
    piece('phone', 'Phone check-in', beta.id, [version('phone-x', 'ch-x-ron', 'approved', '10')]),
  ];
  workspace.projects[0].presence.desk_agent = 'global:dave';
  return workspace;
}

async function run(viewport) {
  const { width } = viewport;
  // Playwright creates and cleans a private Chromium user-data directory.
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: 'America/Los_Angeles', isMobile: width < 700, hasTouch: width < 700,
  });
  try {
    const page = context.pages()[0];
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    const workspace = workspaceFixture();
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
      if (path === '/api/desk/projects/' + workspace.projects[0].id + '/chat') {
        return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
      }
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
    assert.equal(await day('06').locator('[data-home-post="missed"]').count(), 1);
    assert.equal(await day('08').locator('[data-home-post="messenger"]').count(), 1);
    assert.equal(await day('10').locator('[data-home-post="phone"]').count(), 1);
    assert.equal(await calendar.locator('[data-home-banner]').count(), 2);
    assert.equal(await post('messenger').locator('[data-home-status]').textContent(), 'To review');
    assert.equal(await post('messenger').locator('.dc-account-mark').count(), 2);
    console.log(`PASS ${width} landing, days, mixed accounts, campaign banners`);

    if (width >= 700) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
    const bar = page.locator('.desk-v1-agent-bar');
    assert.ok(await bar.isVisible());
    await bar.locator('[data-bar-project]').selectOption(workspace.projects[0].id);
    await bar.getByText('Dave', { exact: true }).waitFor();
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

    await calendar.locator('[data-home-shift="1"]').click();
    assert.equal(await post('messenger').count(), 0);
    await calendar.locator('[data-home-shift="-1"]').click();
    await calendar.locator('[data-home-view="month"]').click();
    assert.equal(await calendar.getAttribute('data-home-view-mode'), 'month');
    assert.match(await calendar.locator('[data-home-range]').textContent(), /December 2026/);
    if (width < 700) {
      await calendar.locator('[data-home-day-pick="2026-12-21"]').click();
      assert.ok(await day('21').locator('[data-home-post="messenger"]').isVisible());
    }
    assert.equal(await day('21').locator('[data-home-post="messenger"]').count(), 1);
    await calendar.locator('[data-home-view="list"]').click();
    assert.equal(await calendar.getAttribute('data-home-view-mode'), 'list');
    assert.ok(await post('phone').isVisible());
    await calendar.locator('[data-home-shift="0"]').click();
    await calendar.locator('[data-home-view="week"]').click();
    console.log(`PASS ${width} previous, next, Today, Week, Month and List`);

    if (width < 700) await calendar.locator('[data-home-filters]').click();
    await calendar.locator('[data-home-campaign="camp-phone"]').uncheck();
    assert.equal(await post('phone').count(), 0);
    assert.equal(await calendar.locator('[data-home-banner="camp-phone"]').count(), 0);
    await calendar.locator('[data-home-campaign="camp-phone"]').check();
    await calendar.locator('[data-home-account="ch-x-ron"]').uncheck();
    assert.equal(await post('phone').count(), 0);
    assert.equal(await post('messenger').locator('[data-home-status]').textContent(), 'Scheduled');
    await calendar.locator('[data-home-account="ch-x-ron"]').check();
    for (const [filter, id] of [['review', 'messenger'], ['passed', 'missed']]) {
      const button = calendar.locator(`[data-home-filter="${filter}"]`);
      assert.equal(await button.locator('.dc-count').textContent(), '1');
      await button.click();
      assert.deepEqual(await calendar.locator('[data-home-post]').evaluateAll((cards) => cards.map((entry) => entry.dataset.homePost)), [id]);
    }
    await calendar.locator('[data-home-filter="all"]').click();
    if (width < 700) await calendar.locator('[data-home-filters]').click();
    console.log(`PASS ${width} account and campaign filters, attention filters and counts`);

    await post('messenger').locator('[data-chip-version]').click();
    await page.getByRole('dialog', { name: 'When: The messenger' }).waitFor();
    await page.locator('[data-cal-detail-close]').click();
    await post('missed').locator('[data-cal-move-it]').click();
    await page.locator('[data-kbd-when]').fill('2026-12-09T10:00');
    await page.locator('[data-kbd-move]').click();
    await day('09').locator('[data-home-post="missed"]').waitFor();
    await page.locator('[data-cal-detail]').waitFor({ state: 'detached' });
    assert.equal(await calendar.locator('[data-home-filter="passed"] .dc-count').textContent(), '0');
    await calendar.locator('[data-home-banner="camp-phone"]').click();
    await page.locator('.desk-v1-campaign').waitFor();
    assert.match(await page.locator('.desk-v1-crumb-title').textContent(), /Mobile Test campaign/);
    await page.locator('.desk-v1-back').click();
    await calendar.waitFor();
    for (const trigger of [calendar.locator('[data-home-new-post=""]'), day('10').locator('[data-home-new-post]')]) {
      await trigger.click();
      await page.getByRole('menuitem', { name: /Mobile Test campaign/ }).click();
      await page.locator('[data-composer]').waitFor();
      await page.locator('.desk-v1-back').click();
    }
    const campaignSetup = calendar.locator('[data-home-new-campaign]');
    if (width < 700) await calendar.locator('[data-home-filters]').click();
    await campaignSetup.click();
    await page.locator('.desk-v1-campaign').waitFor();
    assert.deepEqual(errors, []);
    console.log(`PASS ${width} card detail and reschedule, campaign banner, both composer entries, campaign setup, no page errors`);
  } finally {
    await context.close();
  }
}

for (const viewport of viewportSizes) await run(viewport);
