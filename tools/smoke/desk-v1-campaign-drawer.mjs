#!/usr/bin/env node
import { openHoldTime } from './_desk-campaign-actions.mjs';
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
const campaignId = 'camp-1';
const day = '2026-12-08';
const at = (hour) => `${day}T${hour}:00-08:00`;
const slot = (id, hour, fields = {}) => ({ id, at: at(hour), origin: 'user', ...fields });
const channel = (id, workspace) => workspace.accounts.find((account) => account.id === id);

function fixture() {
  const workspace = workspaceFromFixtures();
  const campaign = workspace.campaigns.find((item) => item.id === campaignId);
  const project = workspace.projects.find((item) => item.id === campaign.projectId);
  campaign.plan = { ...campaign.plan, title: 'In their own words',
    brief: 'Seven short films about problems people describe in their own words.',
    accounts: ['ch-x-ron', 'ch-blog'], cadence: { per_week: 12, min_gap_h: 0 },
    end: { date: '2027-02-09' } };
  campaign.startedAt = '2026-11-08T17:00:00Z';
  campaign.goal = { metric: 'Returning users', target: 10, current: 3, source: 'manual' };
  campaign.log = [{ at: '2026-11-08T17:00:00Z', text: 'Created the campaign' }];
  campaign.approval = null;
  campaign.when = { slots: [
    slot('open', '10:30', { channelId: 'ch-x-ron' }),
    slot('legacy', '11:30'),
    slot('accepted', '12:30', { origin: 'agent', state: 'accepted' }),
    slot('proposed', '13:30', { origin: 'agent', state: 'suggested', channelId: 'ch-blog' }),
    slot('dismiss', '14:30', { origin: 'agent', state: 'suggested' }),
    slot('filled', '15:30', { filled: { versionId: 'already-v', channelId: 'ch-blog', title: 'Already filled' } }),
  ] };
  workspace.campaigns = [campaign, {
    ...structuredClone(campaign), id: 'camp-beta', plan: { ...campaign.plan, title: 'Mobile Test campaign' },
    when: { slots: [slot('other', '16:30')] },
  }];
  const piece = (id, title, campaignId, channelId, date, state = 'drafting') => ({
    id, title, campaignId, projectId: project.id, kind: 'post', assets: [],
    versions: [{ id: id + '-v', channelId, state, publishAt: date, revision: 0 }],
  });
  workspace.pieces = [
    piece('already', 'Already filled', campaignId, 'ch-blog', at('15:30')),
    piece('messenger', 'The messenger', campaignId, 'ch-x-ron', at('09:00'), 'needs_review'),
    piece('undated', 'Waiting for a date', campaignId, 'ch-x-ron', null),
    piece('beta', 'Phone follow-up', 'camp-beta', 'ch-blog', at('12:00')),
  ];
  project.presence.desk_agent = 'global:dave';
  return { workspace, campaign };
}

async function run(browser, width, tone) {
  const context = await browser.newContext({
    viewport: { width, height: width === 390 ? 844 : 900 },
    isMobile: width === 390, hasTouch: width === 390, timezoneId: 'Asia/Tokyo',
  });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T17:00:00Z'));
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), tone);
    const { workspace, campaign } = fixture();
    const writes = [];
    await page.route('**/*', async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/projects') return json(workspace.projects.map((item) => ({ ...item, status: 'active', backlog: [] })));
      if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' }]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/assets/claydo-idle.webp' || path === '/api/avatars/guard') {
        const asset = path === '/api/avatars/guard' ? 'assets/avatars/guard.webp' : 'assets/claydo-idle.webp';
        return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, asset)) });
      }
      if (/^\/api\/desk\/projects\/[^/]+\/chat\/read$/.test(path)) {
        return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
      }
      if (req.method() === 'PATCH' && path === '/api/desk/campaigns/' + campaignId) {
        const fields = req.postDataJSON();
        writes.push(fields);
        Object.assign(campaign, fields);
        return json(campaign);
      }
      if (req.method() === 'POST' && path === '/api/desk/pieces') {
        const item = req.postDataJSON();
        const piece = { id: item.id, title: 'Filled from calendar', body: item.body, campaignId: item.campaign_id,
          projectId: item.project_id, kind: 'post', assets: [], versions: [] };
        workspace.pieces.push(piece);
        return json(piece);
      }
      const version = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions(?:\/([^/]+))?$/);
      if (version) {
        const post = workspace.pieces.find((item) => item.id === version[1]);
        const { id, account_id, scheduled_at } = req.postDataJSON();
        if (req.method() === 'POST') post.versions.push({ id, channelId: account_id, state: 'drafting' });
        else post.versions.find((item) => item.id === version[2]).publishAt = scheduled_at;
        return json(post);
      }
      if (path.startsWith('/api/desk/')) return json({ thread: [], library: [], entries: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.evaluate(() => window.sidebarNav('social'));
    const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
    const drawer = page.locator('[data-campaign-drawer]');
    await home.waitFor();
    if (width === 1440) await page.getByRole('button', { name: 'Maximize', exact: true }).click();
    const openCampaign = async () => {
      if (width === 390 && !await home.locator('[data-home-open-campaign="camp-1"]').isVisible()) {
        await home.locator('[data-home-filters]').click();
      }
      await home.locator('[data-home-open-campaign="camp-1"]').click();
      await drawer.waitFor();
    };
    await openCampaign();
    assert.equal(await page.locator('.dc-campaign-backdrop').isVisible(), width === 1440);
    assert.equal(await drawer.locator('[data-campaign-name]').textContent(), 'In their own words');
    for (const section of ['label', 'how', 'goal', 'where', 'limits', 'launch', 'log']) {
      assert.equal(await drawer.locator(`[data-campaign-section="${section}"]`).count(), 1, section);
    }
    // A live campaign has no conversation of its own: the Desk agent window is it (Unit 17).
    assert.equal(await drawer.locator('[data-campaign-section="conversation"]').count(), 0);
    assert.match(await drawer.locator('[data-campaign-counts]').textContent(), /2 dated posts · 1 to review · 1 with no date/);
    assert.match(await drawer.locator('[data-campaign-preview="goal"]').textContent(), /3 \/ 10/);
    assert.equal(await drawer.locator('[data-what-row], [data-what-filter], [data-stop="when"], [data-stop="what"], .desk-v1-calendar, [data-home-new-post], [data-home-filter="review"]').count(), 0);
    const contrasting = await drawer.locator('[data-campaign-preview="how"]').evaluate((el) => {
      const luminance = (css) => css.match(/[\d.]+/g).slice(0, 3).map(Number).map((value) => {
        const x = value / 255;
        return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
      const a = luminance(getComputedStyle(el).color);
      const b = luminance(getComputedStyle(el.closest('.dc-campaign-card')).backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });
    assert.ok(contrasting >= 4.5, `brief text contrast ${contrasting}`);
    if (tone === 'warm') await page.screenshot({ path: resolve(root, `docs/desk_v1/screens/campaign-drawer-${width}.png`) });

    await drawer.locator('[data-stop="how"]').click();
    const brief = drawer.locator('[data-how-plan="brief"]');
    await brief.fill('Edited campaign brief');
    await brief.press('Tab');
    await page.waitForFunction(() => document.querySelector('[data-campaign-preview="how"]').textContent === 'Edited campaign brief');
    await drawer.locator('[data-stop="goal"]').click();
    const target = drawer.locator('input[data-goal-field="target"]');
    await target.fill('14');
    await target.press('Tab');
    await page.waitForFunction(() => document.querySelector('[data-campaign-preview="goal"]').textContent.includes('14'));
    await drawer.locator('[data-campaign-close]').click();
    const sheet = await openHoldTime(page, day);
    await sheet.locator('[name="hour"]').fill('18:15');
    await sheet.locator('[name="account"]').selectOption('ch-blog');
    await Promise.all([
      page.waitForResponse((res) => res.request().method() === 'PATCH' && res.request().postDataJSON().when),
      sheet.getByRole('button', { name: 'Hold time' }).click(),
    ]);
    const saved = campaign.when.slots.find((item) => item.at === '2026-12-09T02:15:00.000Z');
    assert.ok(saved, 'reserved time reaches the campaign write path');
    assert.equal(saved.channelId, 'ch-blog');

    await openCampaign();
    await drawer.locator('[data-campaign-only]').click();
    await home.waitFor();
    assert.equal(await home.locator('[data-home-campaign]:checked').count(), 1);
    assert.equal(await home.locator('[data-home-slot="other"]').count(), 0);
    await home.locator('[data-home-restore-campaigns]').click();
    assert.equal(await home.locator('[data-home-campaign]:checked').count(), 3);
    assert.equal(await home.locator('[data-home-slot="other"]').count(), 1);

    const chip = (id) => home.locator(`[data-home-slot="${id}"]`);
    for (const view of ['week', 'month', 'list']) {
      await home.locator(`[data-home-view="${view}"]`).click();
      if (width === 390 && view !== 'list') await home.locator(`[data-home-day-pick="${day}"]`).click();
      assert.ok(await chip('open').isVisible());
      assert.ok((await chip('open').textContent()).includes(channel('ch-x-ron', workspace).label));
      assert.equal(await chip('open').evaluate((el) => getComputedStyle(el).borderTopStyle), 'dashed');
      assert.match(await chip('legacy').textContent(), /Any account/);
      assert.ok(await chip('accepted').isVisible());
      assert.ok(await chip('proposed').isVisible());
      assert.equal(await chip('filled').locator('[data-slot-open]').count(), 0);
      assert.ok(await chip('filled').getByRole('button', { name: 'Remove hold' }).isVisible());
      assert.equal(await home.locator('[data-home-post="already"]').count(), 1);
    }
    await chip('proposed').locator('[data-slot-accept]').click();
    await chip('proposed').locator('[data-slot-open]').waitFor();
    await chip('dismiss').locator('[data-slot-dismiss]').click();
    await chip('dismiss').waitFor({ state: 'detached' });
    await chip('open').locator('[data-slot-open]').click();
    assert.equal(await page.locator('[data-composer-day]').inputValue(), day);
    assert.equal(await page.locator('[data-composer-hour]').inputValue(), '10:30');
    assert.equal(await page.locator('[data-composer-channel="ch-x-ron"]').getAttribute('aria-pressed'), 'true');
    await page.locator('[data-composer-text]').fill('This post fills the reservation.');
    await page.locator('[data-composer-save]').click();
    await page.locator('[data-composer-save][data-state="saved"]').waitFor();
    assert.ok(writes.some((fields) => fields.when?.slots.find((item) => item.id === 'open')?.filled?.versionId));
    await page.locator('[data-composer-close]').click();
    assert.equal(await chip('open').locator('[data-slot-open]').count(), 0);
    await chip('open').getByRole('button', { name: 'Remove hold' }).click();
    await chip('open').waitFor({ state: 'detached' });
    assert.equal(await home.locator('[data-home-post]').filter({ hasText: 'Filled from calendar' }).count(), 1);
    await openCampaign();
    if (width === 390) await page.evaluate(() => history.back());
    else await drawer.locator('[data-campaign-close]').click();
    await home.waitFor();
    assert.equal(await drawer.count(), 0);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width} ${tone} drawer, filters, editing, Week/Month/List slots, fill, and Back`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try {
  for (const tone of ['warm', 'dark']) {
    for (const width of [1440, 390]) await run(browser, width, tone);
  }
} finally {
  await browser.close();
}
