#!/usr/bin/env node
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';
import { loadFixtures, seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { calendarHome, openAskSuggestions, openCalendarKind, openHoldTime } from './_desk-campaign-actions.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const origin = 'http://mc.smoke.test';
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const assets = loadStaticJsCss(root);
const fixturePictures = new Map([
  ['/assets/desk-thumb-campaign.png', 'image/png'],
  ['/assets/desk-thumb-calendar.png', 'image/png'],
  ['/assets/claydo-idle.webp', 'image/webp'],
]);
const shots = resolve(root, '_scratch', 'mc-1234-a2');
mkdirSync(shots, { recursive: true });

const campaign = (page, panel, campaignId = 'camp-1') =>
  page.evaluate(({ campaignId, panel }) => window.deskV1Nav('campaign', { campaignId, panel }), { campaignId, panel });
const click = (page, selector) => page.locator(selector).first().click();
const sizes = (box) => [Math.round(box.width), Math.round(box.height)];
const position = (box) => [Math.round(box.x), Math.round(box.y)];
const cases = [
  ['story', '.desk-v1-story-title', '[data-story-close]', async (page) => {
    await page.evaluate(() => window.deskV1Nav('storyboard', { campaignId: 'camp-1', familyId: 'fam-install-video' }));
    await click(page, '[data-story-expand]');
  }],
  ['add-piece', 'h2', '[data-what-modal-close]', async (page) => {
    await openCalendarKind(page, 'video');
  }],
  ['new-post', 'h2', '[data-sheet-close]', async (page) => (await calendarHome(page)).locator('.dc-new-post').click()],
  ['ask-suggestions', 'h2', '[data-sheet-close]', (page) => openAskSuggestions(page, 'camp-1')],
  ['hold-time', 'h2', '[data-sheet-close]', async (page) => {
    const home = await calendarHome(page);
    const day = await home.locator('[data-home-day][data-today]').getAttribute('data-home-day');
    await openHoldTime(page, day);
  }],
  ['existing-post', 'h2', '[data-sheet-close]', async (page) => {
    await openCalendarKind(page, 'post');
    await click(page, '[data-composer-reuse]');
  }],
  ['composer-media', 'h2', '[data-cm-close]', async (page) => {
    await page.evaluate(() => window.deskV1Nav('composer', { campaignId: 'camp-1' }));
    await click(page, '[data-composer-add-media]');
  }],
  ['autopilot-confirm', '.desk-v1-rules-sheet-title', '[data-confirm-decline]', async (page) => {
    await campaign(page, 'launch', 'camp-2');
    // The block keeps a read preview, so a second open starts at Activate.
    if (!(await page.locator('[data-ap-activate]:visible').count())) {
      await page.evaluate(() => {
        const f = window.DeskV1Fixtures;
        const camp = f.campaigns.find(({ id }) => id === 'camp-2');
        const project = f.projects.find(({ id }) => id === camp.projectId) || f.projects[0];
        camp.projectId = project.id;
        project.presence = { ...project.presence, desk_agent: 'global:posy' };
        camp.autopilot = null;
        camp.plan = { ...camp.plan, accounts: [f.channels[0].id], cadence: { per_week: 2 }, end: { date: '2031-01-31' } };
        // Demo data disables Preview. This case boots in demo mode (the other cases need
        // the fixtures), so the block alone is told the Desk is live; its one read is the
        // routed preview above and nothing else changes.
        window.DeskV1Store.live = () => true;
      });
      await campaign(page, 'brief', 'camp-2');
      await campaign(page, 'launch', 'camp-2');
      await click(page, '[data-ap-preview]');
    }
    await click(page, '[data-ap-activate]');
  }],
  ['raise-confirm', '.desk-v1-rules-sheet-title', '[data-confirm-decline]', async (page) => {
    await page.evaluate(() => {
      const camp = window.DeskV1Fixtures.campaigns.find(({ id }) => id === 'camp-1');
      camp.autopilot = { enabled: true, by: 'human', at: '2026-12-01T10:00:00Z', agent: 'global:posy' };
      camp.plan.cadence = { ...camp.plan.cadence, per_week: 2 };
      // A copy, as the server's JSON would be: the bounds helper returns live references.
      camp.approval = { bounds: structuredClone(window.deskV1CampaignBounds(camp)), bounds_hash: 'smoke', at: '2026-12-01T10:00:00Z' };
    });
    await campaign(page, 'brief');
    await campaign(page, 'limits');
    const input = page.locator('[data-how-limit="per_week"]:visible');
    await input.fill('9');
    await input.press('Tab');
  }],
  ['confirm', '.desk-v1-rules-sheet-title', '[data-confirm-decline]', async (page) => {
    await campaign(page, 'brief');
    await page.evaluate(() => window.DeskV1Kit.openConfirmSheet({ title: 'Archive campaign?', body: 'Archive this campaign.' }));
  }],
  ['file-explorer', 'h2', '[data-fe-close]', (page) => page.evaluate(() => {
    window.DeskV1FileExplorer.open({ id: 'window-smoke', title: 'Desk screenshots', files: 0, items: [] });
  })],
  ['library-picker', 'h2', '[data-lp-close]', (page) => page.evaluate(() =>
    window.DeskV1LibraryPicker.open({ kinds: ['image', 'video'] }))],
  ['library-video', '[data-lv-title]', '[data-lv-close]', (page) => page.evaluate(() =>
    window.DeskV1LibraryViewer.open([{ kind: 'video', title: 'Sample video', play: '/smoke.mp4' }], 0))],
  ['library-image', '.iv-title', '[data-iv="close"]', (page) => page.evaluate(() =>
    window.DeskV1LibraryViewer.open([{ kind: 'image', title: 'Sample image', src: '/smoke.svg' }], 0))],
  ['post-preview', '.desk-v1-pv-bar-title', '[data-pv-close]', async (page) => {
    await page.evaluate(() => window.deskV1JumpTo('home'));
    if (await page.locator('[data-home-tray-sheet]').isVisible()) await click(page, '[data-home-tray-sheet]');
    await click(page, '[data-cal-preview-family] [data-cal-info]');
    await click(page, '[data-cal-preview-expand]');
  }],
];
const approvals = new Set(['autopilot-confirm', 'raise-confirm', 'confirm']);
// The two Autopilot confirms are the kit's confirm sheet, so they share that window's key.
const windowKey = (kind) => 'desk-window:' + (['autopilot-confirm', 'raise-confirm'].includes(kind) ? 'confirm' : kind);
const bodyText = {
  'add-piece': '.desk-v1-what-source-hint',
  'composer-media': '[data-cm-tab]',
  'confirm': '.desk-v1-rules-confirmtext',
};

async function boot(browser, width, live) {
  const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 950 }, hasTouch: width === 390 });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    const path = url.pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (fixturePictures.has(path)) return route.fulfill({ contentType: fixturePictures.get(path), path: resolve(root, path.slice(1)) });
    if (path === '/smoke.mp4') return route.fulfill({ contentType: 'video/mp4', path: resolve(root, 'tests/fixtures/desk_stitch/clip_a.mp4') });
    if (path === '/smoke.svg') return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420"><rect width="640" height="420" fill="#a66c52"/></svg>' });
    if (path === '/api/config') return route.fulfill({ json: { desk_v1_live: live } });
    if (path === '/api/projects') return route.fulfill({ json: loadFixtures().projects.map(p => ({ ...p, status: 'active', roster: [] })) });
    if (path === '/api/characters') return route.fulfill({ json: [] });
    if (path === '/api/desk/explorer') {
      return route.fulfill({ json: {
        shortcuts: [{ title: 'Home', root: 'home', path: '' }, { title: 'Pictures', root: 'home', path: 'Pictures' }],
        breadcrumbs: [{ title: 'Home', path: '' }],
        items: [
          { title: 'Pictures', path: 'Pictures', directory: true },
          { title: 'Campaign.png', path: 'Campaign.png', selectable: true, src: '/assets/desk-thumb-campaign.png' },
          { title: 'Calendar.png', path: 'Calendar.png', selectable: true, src: '/assets/desk-thumb-calendar.png' },
        ],
      } });
    }
    if (path === '/api/desk/campaigns/camp-2/autopilot/preview') {
      return route.fulfill({ json: { versions: [], waiting: [], through: '2031-01-31T00:00:00Z', confirmation: 'smoke' } });
    }
    if (path === '/api/desk/pieces/fam-install-video/storyboard') {
      return route.fulfill({ json: { rev: 0, story: 'A builder opens the dashboard.', scenes: [], pending_edits: [] } });
    }
    return route.abort();
  });
  await seedDeskV1Fixtures(page);
  await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('[data-modal-id="__desk"] .desk-v1-shell').waitFor();
  return { page, context, errors };
}

async function pointerDrag(page, x, y, dx, dy, check) {
  await page.mouse.move(x, y);
  await page.mouse.down();
  try {
    await page.mouse.move(x + dx, y + dy, { steps: 5 });
    if (check) await check();
  } finally {
    await page.mouse.up();
  }
}

async function checkDesktop(page, kind, modal, panel, header, title, close, open) {
  const box = () => panel.boundingBox();
  const textSize = () => title.evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
  assert.equal(await modal.locator('.mc-resize-handle').count(), 8, 'all eight handles');
  const before = await box();
  const edge = await modal.locator('.mc-resize-e').boundingBox();
  await pointerDrag(page, edge.x + edge.width / 2, edge.y + edge.height / 2, -36, 0);
  const edged = await box();
  assert.equal(Math.round(edged.width - before.width), -36, 'edge changes width');
  const corner = await modal.locator('.mc-resize-nw').boundingBox();
  const maxHeight = await panel.evaluate((el) => parseFloat(getComputedStyle(el).maxHeight));
  await pointerDrag(page, corner.x + corner.width / 2, corner.y + corner.height / 2, 24, -32);
  const resized = await box();
  const expectedHeight = Math.min(edged.height + 32, maxHeight, edged.y + edged.height);
  assert.deepEqual(sizes(resized), [Math.round(edged.width - 24), Math.round(expectedHeight)], 'corner changes both dimensions within the work area');

  const button = await close.boundingBox();
  await pointerDrag(page, button.x + button.width / 2, button.y + button.height / 2, 0, button.height + 8, async () => {
    assert.deepEqual(position(await box()), position(resized), 'pressing a button does not drag');
  });
  const calendarSheet = (await modal.getAttribute('data-calendar-sheet')) !== null;
  const h = await (calendarSheet ? title : header).boundingBox();
  await pointerDrag(page, h.x + h.width / 2, h.y + h.height / 2, 35, 28);
  const moved = await box();
  const bar = await page.locator('.desk-v1-agent-bar').boundingBox();
  const expectedTop = Math.max(0, Math.min(resized.y + 28, bar.y - resized.height));
  assert.deepEqual(position(moved), [Math.round(resized.x + 35), Math.round(expectedTop)], 'title drag moves the panel within the work area');
  assert.ok(moved.y + moved.height <= bar.y + 1);

  const base = await textSize();
  const body = bodyText[kind] && panel.locator(bodyText[kind]).first();
  const sizeOf = locator => locator.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
  const bodyBase = body && await sizeOf(body);
  const preview = kind === 'post-preview' && panel.locator('.desk-v1-pv-card').first();
  const previewBase = preview && await sizeOf(preview);
  const zoom = async (delta, direction, count = 1) => {
    await title.hover();
    await page.keyboard.down('Control');
    try { for (let i = 0; i < count; i++) await page.mouse.wheel(0, delta); }
    finally { await page.keyboard.up('Control'); }
    await title.evaluate((el, { base, direction }) => new Promise((resolve, reject) => {
      const timeout = performance.now() + 1000;
      const tick = () => {
        const size = parseFloat(getComputedStyle(el).fontSize);
        if (direction === 'up' ? size > base : Math.abs(size - base) < 0.01) resolve();
        else if (performance.now() > timeout) reject(new Error(`Zoom ${direction}: ${size} from ${base}`));
        else requestAnimationFrame(tick);
      };
      tick();
    }), { base, direction });
  };
  await zoom(-120, 'up');
  await zoom(120, 'back');
  await zoom(-120, 'up', 3);
  const zoomed = await textSize();
  if (body) assert(Math.abs(await sizeOf(body) - bodyBase * zoomed / base) < 0.05, 'body text follows the popup zoom');
  if (preview) assert.equal(await sizeOf(preview), previewBase, 'network preview keeps its font size');
  if (['story', 'file-explorer', 'post-preview'].includes(kind)) {
    await page.screenshot({ path: resolve(shots, `${kind}-1440.png`) });
  }
  await page.waitForFunction(({ key, width, height }) => {
    const saved = JSON.parse(localStorage.getItem('mc_modal_prefs') || '{}')[key];
    return saved?.width === width && saved?.height === height;
  }, { key: windowKey(kind), width: Math.round(moved.width), height: Math.round(moved.height) });
  await close.click();
  await modal.waitFor({ state: 'hidden' });
  await open(page);
  await modal.waitFor();
  assert.deepEqual(sizes(await box()), sizes(moved), 'reopened size');
  assert.equal(await textSize(), zoomed, 'reopened text zoom');
}

async function checkPhone(page, kind, modal, panel, header, title) {
  const before = await panel.boundingBox();
  const bar = await page.locator('.desk-v1-agent-bar').boundingBox();
  assert.equal(Math.round(before.x), 0);
  assert.equal(Math.round(before.width), 390);
  if (approvals.has(kind)) {
    assert(before.height < bar.y && before.y > 0, 'compact bottom sheet');
  } else {
    assert.equal(Math.round(before.y), 0);
    assert.equal(Math.round(before.height), Math.round(bar.y));
  }
  assert.ok(before.y + before.height <= bar.y + 1, 'popup ends above the agent bar');
  assert.equal(await modal.locator('.mc-resize-handle:visible').count(), 0, 'no visible handles');
  const h = await header.boundingBox();
  await pointerDrag(page, h.x + h.width / 2, h.y + h.height / 2, 30, -24);
  assert.deepEqual(await panel.boundingBox(), before, 'title drag does not move on a phone');
  if (kind === 'library-image') {
    const zoom = () => title.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
    const initial = await zoom();
    const cdp = await page.context().newCDPSession(page);
    const x = h.x + h.width / 2, y = h.y + h.height / 2;
    const touch = (type, distance) => cdp.send('Input.dispatchTouchEvent', {
      type, touchPoints: distance ? [{ x: x - distance, y, id: 1 }, { x: x + distance, y, id: 2 }] : [],
    });
    await touch('touchStart', 30);
    await touch('touchMove', 60);
    await touch('touchEnd', 0);
    assert(await zoom() > initial, 'pinching the title increases window text size');
    assert(+await page.evaluate(() => JSON.parse(localStorage.getItem('mc_modal_zoom'))['desk-window:library-image']) > 13, 'phone zoom saved');
    await cdp.detach();
  }
  if (['add-piece', 'autopilot-confirm'].includes(kind)) {
    await page.screenshot({ path: resolve(shots, `${kind}-390.png`) });
  }
}

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    // The two Autopilot confirms share the kit's confirm window, so each gets a
    // browser of its own: no remembered size or zoom carried between cases.
    const own = ['autopilot-confirm', 'raise-confirm'];
    const groups = [
      [true, cases.filter(([kind]) => kind === 'story')],
      [false, cases.filter(([kind]) => kind !== 'story' && !own.includes(kind))],
      ...own.map((name) => [false, cases.filter(([kind]) => kind === name)]),
    ];
    for (const [live, group] of groups) {
      const { page, context, errors } = await boot(browser, width, live);
      try {
        for (const [kind, titleSelector, closeSelector, open] of group) {
          try {
            await open(page);
            const modal = page.locator(`[data-modal-pref-key="${windowKey(kind)}"]:visible`);
            const panel = modal.locator(':scope > .desk-v1-popup-content');
            const header = panel.locator('[data-modal-drag-handle]');
            const title = header.locator(titleSelector).or(header.and(page.locator(titleSelector)));
            const close = panel.locator(closeSelector);
            await modal.waitFor();
            if (kind === 'library-video') await page.waitForFunction(() => document.querySelector('[data-lv-video]')?.readyState >= 1);
            if (width === 1440) await checkDesktop(page, kind, modal, panel, header, title, close, open);
            else await checkPhone(page, kind, modal, panel, header, title);
            await close.click();
            await modal.waitFor({ state: 'hidden' });
            console.log(`PASS ${width} ${kind}`);
          } catch (error) {
            throw new Error(`${width} ${kind}: ${error.message}`, { cause: error });
          }
        }
        assert.deepEqual(errors, [], 'uncaught page errors');
      } finally {
        await context.close();
      }
    }
  }
  console.log(`PASS ${cases.length} Desk windows at 1440 and 390`);
} finally {
  await browser.close();
}
