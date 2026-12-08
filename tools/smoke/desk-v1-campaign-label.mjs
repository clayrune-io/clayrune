#!/usr/bin/env node
// "+ New campaign" makes a label in one small sheet, and a campaign's colour is
// stored and can be changed. 1440 and 390, warm and dark.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const day = '2026-12-09';

function fixture() {
  const projects = ['Clayrune', 'Second'].map((name, i) => ({
    id: 'p' + i, name, state: 'active', status: 'active', activity_log: [], backlog: [], presence: {},
  }));
  const accounts = [{ id: 'a0', platform: 'x', label: 'X · Clayrune', identity: 'X · Clayrune', connected: true, capability: 'manual' }];
  const campaigns = [{
    id: 'camp-old', projectId: 'p0', state: 'active', rules: {}, goal: { current: 0 },
    plan: { title: 'Older campaign', accounts: ['a0'], goal: {}, cadence: {}, end: {} },
    when: { slots: [{ id: 'slot-old', at: day + 'T14:00:00-08:00', origin: 'user', channelId: 'a0' }] },
  }];
  const pieces = [{
    id: 'old-post', title: 'An older post', campaignId: 'camp-old', projectId: 'p0', kind: 'post', assets: [],
    versions: [{ id: 'old-v', channelId: 'a0', state: 'drafting', publishAt: day + 'T10:00:00-08:00', revision: 0 }],
  }];
  return { projects, accounts, campaigns, pieces };
}

async function run(browser, width, tone) {
  const context = await browser.newContext({
    viewport: { width, height: width === 390 ? 844 : 900 },
    isMobile: width === 390, hasTouch: width === 390, timezoneId: 'America/Los_Angeles',
  });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [], writes = [];
    const { projects, accounts, campaigns, pieces } = fixture();
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00-08:00'));
    await page.addInitScript((value) => localStorage.setItem('mc_tone', value), tone);
    await page.route('**/*', (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const method = req.method();
      const json = (body, status = 200) => route.fulfill({ json: body, status });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/update-ping/status') return json({ disclosed: true, enabled: false });
      if (path === '/api/projects') return json(projects);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json({ projects, campaigns, accounts, pieces });
      if (/^\/api\/desk\/projects\/[^/]+\/chat\/read$/.test(path)) return json({ thread: [] });
      if (method === 'GET' && path.startsWith('/api/')) return json([]);
      if (!path.startsWith('/api/desk/')) return route.abort();
      const body = req.postDataJSON();
      writes.push({ method, path, body });
      if (method === 'POST' && path === '/api/desk/campaigns') {
        campaigns.push(structuredClone(body));
        return json(body, 201);
      }
      const camp = path.match(/^\/api\/desk\/campaigns\/([^/]+)$/);
      if (method === 'PATCH' && camp) {
        const found = campaigns.find((item) => item.id === camp[1]);
        Object.assign(found, body);
        if (found.color === null) delete found.color;
        return json(found);
      }
      if (method === 'POST' && path === '/api/desk/pieces') {
        const piece = { id: body.id, projectId: body.project_id || 'p0', campaignId: body.campaign_id, kind: body.kind,
          title: 'A labelled post', body: body.body, versions: [], assets: [] };
        pieces.push(piece);
        return json(piece, 201);
      }
      const [, id, versionPath, vid] = path.match(/^\/api\/desk\/pieces\/([^/]+)(\/versions)?(?:\/([^/]+))?$/) || [];
      const piece = pieces.find((item) => item.id === id);
      if (!piece) return json({ thread: [], library: [], entries: [] });
      if (versionPath && method === 'POST') {
        piece.versions.push({ id: body.id, channelId: body.account_id, state: 'drafting', revision: 0 });
      } else if (versionPath) {
        const version = piece.versions.find((item) => item.id === vid);
        if ('scheduled_at' in body) version.publishAt = body.scheduled_at;
      }
      return json(piece);
    });

    const home = page.locator('#desk-v1-body .desk-v1-calendar-home:not(.dc-campaign-backdrop .desk-v1-calendar-home)').first();
    const sheet = page.locator('[data-campaign-sheet]');
    const drawer = page.locator('[data-campaign-drawer]');
    const editor = page.locator('[data-composer]');
    const openDesk = async () => {
      await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
      await deskLoaded(page);
      await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
      await page.evaluate(() => window.sidebarNav('social'));
      await home.waitFor();
      if (width === 1440) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
    };
    const rail = async () => {
      if (width === 390 && !await home.locator('[data-home-new-campaign]').isVisible()) {
        await home.locator('[data-home-filters]').click();
      }
    };
    const colourOf = (locator) => locator.first().evaluate((el) => el.style.getPropertyValue('--dc-campaign').trim());
    const tick = (id) => home.locator('.dc-campaign-choice', { has: page.locator(`[data-home-campaign="${id}"]`) });
    const showDay = async () => {
      if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
    };
    const hexOf = (name) => page.evaluate((value) => window.DeskV1CampaignPalette.hex(value), name);

    await openDesk();
    await rail();
    const derived = await colourOf(tick('camp-old'));
    assert.match(derived, /^(#|hsl)/);

    // Back from the sheet returns to the calendar and nothing is made.
    await home.locator('[data-home-new-campaign]').click();
    await sheet.waitFor();
    if (width === 390) await page.evaluate(() => history.back());
    else await sheet.locator('[data-cs-cancel]').click();
    await sheet.waitFor({ state: 'detached' });
    assert.ok(await home.isVisible(), 'the calendar is still open');
    assert.equal(writes.length, 0);

    // A name is all it takes.
    await rail();
    await home.locator('[data-home-new-campaign]').click();
    await sheet.waitFor();
    const box = await sheet.locator('.desk-v1-popup-content').boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= width + 1, `sheet fits ${width}: ${JSON.stringify(box)}`);
    await sheet.locator('[data-cs-create]').click();
    assert.match(await sheet.locator('[data-cs-error]').textContent(), /name/i);
    assert.equal(writes.length, 0);
    await sheet.locator('[data-cs-name]').fill('Launch week');
    const preselected = await sheet.locator('[data-palette][aria-pressed="true"]').getAttribute('data-palette');
    assert.equal(preselected, 'red', 'the first unused colour is preselected');
    await sheet.locator('[data-palette="blue"]').click();
    assert.equal(await sheet.locator('[data-cs-colour]').textContent(), 'Blue');
    await sheet.locator('[data-cs-project]').selectOption('p0');
    await sheet.locator('[data-cs-create]').click();
    await sheet.waitFor({ state: 'detached' });
    await home.waitFor();
    const made = writes.filter((w) => w.method === 'POST' && w.path === '/api/desk/campaigns');
    assert.equal(made.length, 1);
    const label = made[0].body;
    assert.equal(label.color, 'blue');
    assert.equal(label.plan.title, 'Launch week');
    assert.equal(label.projectId, 'p0');
    assert.deepEqual(label.plan.accounts, []);
    assert.equal(label.plan.end.date, null);
    assert.equal(label.term, undefined);
    assert.equal(label.approval, undefined);
    assert.equal(label.when, undefined);
    assert.equal(writes.length, 1, 'creating a label writes the campaign and nothing else');

    const blue = await hexOf('blue');
    assert.ok(await home.locator(`[data-home-campaign="${label.id}"]`).isChecked(), 'the new label is ticked');
    assert.equal(await colourOf(tick(label.id)), blue);
    assert.equal(await colourOf(tick('camp-old')), derived, 'adding a label does not repaint an older campaign');

    // It can be picked in the composer straight away, and the card takes its colour.
    await showDay();
    await home.locator(`[data-home-new-post="${day}"]`).click();
    await page.locator('[data-new-kind="post"]').click();
    await editor.waitFor();
    await editor.locator('[data-composer-campaign]').click();
    await editor.locator(`[data-composer-campaign-choice="${label.id}"]`).click();
    assert.match(await editor.locator('[data-composer-campaign]').textContent(), /Launch week/);
    await editor.locator('[data-composer-channel="a0"]').click();
    await editor.locator('[data-composer-text]').fill('Posted under the new label.');
    await editor.locator('[data-composer-save]').click();
    await page.waitForFunction(() => document.querySelector('[data-composer-status]')?.textContent === 'Saved');
    await editor.locator('[data-composer-close]').click();
    await editor.waitFor({ state: 'detached' });
    const labelled = pieces.find((item) => item.campaignId === label.id);
    assert.ok(labelled, 'the post carries the label');
    await showDay();
    assert.equal(await colourOf(home.locator(`[data-home-post="${labelled.id}"]`)), blue);
    assert.equal(await colourOf(home.locator('[data-home-post="old-post"]')), derived);

    // The stored colour is what a reload paints; the drawer shows the same one.
    await openDesk();
    await rail();
    assert.equal(await colourOf(tick(label.id)), blue);
    await home.locator(`[data-home-open-campaign="${label.id}"]`).click();
    await drawer.waitFor();
    assert.equal(await colourOf(drawer.locator('button.dc-campaign-swatch')), blue);
    assert.equal(await drawer.locator('button.dc-campaign-swatch').getAttribute('aria-label'), 'Campaign colour: Blue. Change colour');
    await drawer.locator('[data-campaign-close]').click();
    await drawer.waitFor({ state: 'detached' });

    // The drawer's picker changes it everywhere, with no reload.
    await page.evaluate(() => { window.__noReload = true; });
    await rail();
    await home.locator('[data-home-open-campaign="camp-old"]').click();
    await drawer.waitFor();
    const swatch = drawer.locator('button.dc-campaign-swatch');
    assert.equal(await colourOf(swatch), derived, 'no stored colour keeps the derived one');
    await swatch.click();
    assert.equal(await drawer.locator('.dc-campaign-palette [data-palette]').count(), 10);
    const square = await swatch.boundingBox();
    assert.ok(Math.abs(square.width - square.height) <= 1, `the swatch is square: ${JSON.stringify(square)}`);
    await page.screenshot({ path: resolve(root, `_scratch/campaign-label-picker-${width}-${tone}.png`) });
    await drawer.locator('.dc-campaign-palette [data-palette="teal"]').click();
    const teal = await hexOf('teal');
    await page.waitForFunction(() => window.DeskV1Store.state().campaigns.find((c) => c.id === 'camp-old').color === 'teal');
    assert.equal(await colourOf(swatch), teal);
    assert.deepEqual(writes.at(-1), { method: 'PATCH', path: '/api/desk/campaigns/camp-old', body: { color: 'teal' } });
    const behind = page.locator('.dc-campaign-backdrop');
    if (width === 1440) {
      assert.equal(await colourOf(behind.locator('.dc-campaign-choice', { has: page.locator('[data-home-campaign="camp-old"]') })), teal);
      assert.equal(await colourOf(behind.locator('[data-home-post="old-post"]')), teal);
    }
    await page.screenshot({ path: resolve(root, `_scratch/campaign-label-drawer-${width}-${tone}.png`) });
    await drawer.locator('[data-campaign-close]').click();
    await drawer.waitFor({ state: 'detached' });
    await rail();
    assert.equal(await colourOf(tick('camp-old')), teal);
    assert.equal(await colourOf(tick(label.id)), blue, 'the other campaign keeps its own');
    await showDay();
    assert.equal(await colourOf(home.locator('[data-home-post="old-post"]')), teal);
    assert.equal(await colourOf(home.locator('[data-home-slot="slot-old"]')), teal);
    assert.equal(await page.evaluate(() => window.__noReload), true);
    await page.screenshot({ path: resolve(root, `_scratch/campaign-label-home-${width}-${tone}.png`) });

    // The next label is offered a colour nobody has taken, and dates are kept.
    await rail();
    await home.locator('[data-home-new-campaign]').click();
    await sheet.waitFor();
    assert.equal(await sheet.locator('[data-palette][aria-pressed="true"]').getAttribute('data-palette'), 'red');
    await page.screenshot({ path: resolve(root, `_scratch/campaign-label-sheet-${width}-${tone}.png`) });
    await sheet.locator('[data-cs-name]').fill('Dated label');
    await sheet.locator('[data-cs-starts]').fill('2026-12-20');
    await sheet.locator('[data-cs-ends]').fill('2026-12-10');
    await sheet.locator('[data-cs-project]').selectOption('p1');
    await sheet.locator('[data-cs-create]').click();
    assert.match(await sheet.locator('[data-cs-error]').textContent(), /Ends is before Starts/);
    await sheet.locator('[data-cs-ends]').fill('2027-01-10');
    await sheet.locator('[data-cs-create]').click();
    await sheet.waitFor({ state: 'detached' });
    const dated = writes.at(-1).body;
    assert.deepEqual(dated.plan.start, { date: '2026-12-20' });
    assert.equal(dated.plan.end.date, '2027-01-10');
    assert.equal(dated.projectId, 'p1');

    assert.equal(writes.some((w) => /approve|start|publish/.test(w.path)), false);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width} ${tone}: label sheet, stored colour on tick/card/slot/drawer, picker, composer, Back`);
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
