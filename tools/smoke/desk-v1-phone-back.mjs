#!/usr/bin/env node
// Back inside the Desk on a phone (390x844, phone user agent): the header arrow,
// the page's own back crumb and the phone's Back button (history.back) each step
// ONE Desk page; only the first page's Back closes the Desk; × always closes;
// a PC pushes no history at all.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { loadFixtures, seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';

// SMOKE_ROOT points the page at another copy of static/, to see this fail there.
const root = process.env.SMOKE_ROOT || fileURLToPath(new URL('../../', import.meta.url));
const origin = 'http://mc.smoke.test';
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const assets = loadStaticJsCss(root);
const PHONE_UA = 'Mozilla/5.0 (Linux; Android 14; SM-F956B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Mobile Safari/537.36';

const desk = '[data-modal-id="__desk"]';
const browser = await chromium.launch();
const failures = [];

async function check(name, fn) {
  try { await fn(); console.log(`PASS ${name}`); } catch (error) {
    failures.push(name);
    console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`);
  }
}

async function boot(phone = true, now = null) {
  const context = await browser.newContext(phone
    ? { viewport: { width: 390, height: 844 }, userAgent: PHONE_UA, isMobile: true, hasTouch: true }
    : { viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    const path = url.pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/config') return route.fulfill({ json: { desk_v1_live: true } });
    if (path === '/api/projects') return route.fulfill({ json: loadFixtures().projects.map((p) => ({ ...p, status: 'active', roster: [], activity_log: [], backlog: [] })) });
    if (path === '/api/characters') return route.fulfill({ json: [] });
    return route.abort();
  });
  if (now) await page.clock.setFixedTime(new Date(now));
  await seedDeskV1Fixtures(page);
  await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await openDesk(page, phone);
  return { page, context, errors };
}

async function openDesk(page, phone = true) {
  if (phone) {
    await page.evaluate(() => window.openMobileDrawer());
    await page.locator('.mobile-drawer-item[data-nav="social"]').click();
  } else await page.evaluate(() => window.sidebarNav('social'));
  await page.locator(`${desk} .desk-v1-calendar-home`).waitFor();
}

// 'closed' when the Desk is gone, else the title of the page it shows.
const where = (page) => page.evaluate(() => {
  if (!document.querySelector('[data-modal-id="__desk"]')) return 'closed';
  if (document.querySelector('#desk-v1-body [data-composer]')) return 'composer';
  return document.querySelector('.desk-v1-crumb-title')?.textContent.trim();
});

const settle = (page) => page.evaluate(() => new Promise((done) => setTimeout(done, 150)));

const controls = {
  'header ←': async (page) => { await page.locator(`${desk} .modal-minimize`).click(); },
  'page crumb': async (page) => {
    const crumb = page.locator('#desk-v1-body [data-composer-crumb="home"]:visible, #desk-v1-crumb .desk-v1-back:visible').first();
    if (!await crumb.count()) return 'none';
    await crumb.click();
  },
  'phone Back': async (page) => { await page.evaluate(() => history.back()); },
};

async function press(page, control) {
  const result = await controls[control](page);
  await settle(page);
  return result;
}

// Real taps along the reported path: Home -> Campaign table -> a campaign.
async function walk(page, depth) {
  if (depth >= 2) {
    const entry = page.locator(`${desk} [data-home-route="campaigns"]`).first();
    if (!await entry.isVisible()) await page.locator(`${desk} [data-home-filters]`).click(); // the left menu
    await entry.click();
  }
  if (depth >= 3) await page.locator(`${desk} .desk-v1-home-row[data-campaign-id="camp-1"] .desk-v1-home-row-title`).click();
  await settle(page);
  return where(page);
}

// The history is back where it was before the Desk opened: no dead entry left
// to swallow the next Back press.
async function assertUnwound(page) {
  await settle(page);
  assert.equal(await page.evaluate(() => history.state), null, 'a Desk history entry is left over');
}

// ── 1. The table: three controls at three depths ───────────────────────────
const table = [];
for (const control of Object.keys(controls)) {
  const row = { control };
  for (const depth of [1, 2, 3]) {
    const { page, context } = await boot();
    await walk(page, depth);
    const had = await press(page, control);
    row[`depth ${depth}`] = had === 'none' ? '(no control)' : await where(page);
    await context.close();
  }
  table.push(row);
}
console.table(table);
for (const row of table) {
  await check(`${row.control}: campaign -> Campaign table`, () => assert.equal(row['depth 3'], 'Campaign table'));
  await check(`${row.control}: Campaign table -> Desk`, () => assert.equal(row['depth 2'], 'Desk'));
  await check(`${row.control}: first page`, () => assert.equal(row['depth 1'], row.control === 'page crumb' ? '(no control)' : 'closed'));
}

// ── 2. The whole path in one session, then close, reopen, close ────────────
for (const control of ['header ←', 'phone Back']) {
  await check(`${control}: the reported path all the way out, and again after reopening`, async () => {
    const { page, context, errors } = await boot();
    try {
      for (let round = 0; round < 2; round++) {
        if (round) await openDesk(page);
        await walk(page, 3);
        for (const expected of ['Campaign table', 'Desk', 'closed']) {
          await press(page, control);
          assert.equal(await where(page), expected);
        }
        await assertUnwound(page);
      }
      assert.deepEqual(errors, []);
    } finally { await context.close(); }
  });
}

await check('on-screen back, then phone Back: no extra presses to leave', async () => {
  const { page, context } = await boot();
  try {
    await walk(page, 3);
    await press(page, 'page crumb');
    await press(page, 'page crumb');
    assert.equal(await where(page), 'Desk');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
  } finally { await context.close(); }
});

await check('on-screen back, forward again, phone Back steps one page', async () => {
  const { page, context } = await boot();
  try {
    await walk(page, 3);
    await press(page, 'page crumb');
    await page.locator(`${desk} .desk-v1-home-row[data-campaign-id="camp-1"] .desk-v1-home-row-title`).click();
    await press(page, 'phone Back');
    assert.equal(await where(page), 'Campaign table');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'Desk');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
  } finally { await context.close(); }
});

await check('× at depth 3 closes the Desk and leaves no history behind', async () => {
  const { page, context } = await boot();
  try {
    await walk(page, 3);
    await page.locator(`${desk} .modal-close`).click();
    await settle(page);
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
    await openDesk(page);
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
  } finally { await context.close(); }
});

// ── 3. Home -> a post's composer ───────────────────────────────────────────
const openComposer = async (page) => {
  await page.locator(`${desk} [data-home-new-post]:visible`).first().click();
  await page.locator('[data-new-kind="post"]').click();
  await page.locator(`${desk} [data-composer]`).waitFor();
  await settle(page);
};
for (const control of Object.keys(controls)) {
  await check(`composer: ${control} returns to the Desk, Back then closes it`, async () => {
    const { page, context, errors } = await boot();
    try {
      await openComposer(page);
      await press(page, control);
      assert.equal(await where(page), 'Desk');
      await press(page, 'phone Back');
      assert.equal(await where(page), 'closed');
      await assertUnwound(page);
      assert.deepEqual(errors, []);
    } finally { await context.close(); }
  });
}

await check('unsaved agent text: Back asks, Keep editing stays, Discard steps back one page', async () => {
  const { page, context } = await boot();
  try {
    await openComposer(page);
    await page.evaluate(() => {
      let unsaved = true;
      window.DeskV1PostTextEdit.leaving = () => unsaved;
      window.DeskV1PostTextEdit.discard = () => { unsaved = false; };
    });
    await press(page, 'phone Back');
    await page.locator('[data-confirm-decline]').click();
    await settle(page);
    assert.equal(await where(page), 'composer');
    await press(page, 'phone Back');
    await page.locator('[data-confirm-accept]').click();
    await settle(page);
    assert.equal(await where(page), 'Desk');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
  } finally { await context.close(); }
});

// ── 3b. An open popup takes the Back before the page does ──────────────────
const sheet = '.desk-v1-rules-confirm-overlay';
const menu = '.desk-v1-post-actions-menu';
const WEEK = '2026-09-29T09:00:00-07:00'; // the fixtures' dated posts are on the calendar
const openMore = async (page, wanted) => {
  const trigger = page.locator(`${desk} [data-post-actions${wanted ? `="${wanted}"` : ''}]:visible`).first();
  const id = await trigger.getAttribute('data-post-actions');
  await trigger.click();
  await page.locator(menu).waitFor();
  return id;
};
const kept = (page, id) => page.evaluate((familyId) => {
  const family = window.DeskV1Store.state().families.find((f) => f.id === familyId);
  return !!family && !family.archivedAt;
}, id);

await check('More menu: Back closes the menu only, the next Back closes the Desk', async () => {
  const { page, context, errors } = await boot(true, WEEK);
  try {
    await openMore(page);
    await press(page, 'phone Back');
    assert.equal(await where(page), 'Desk');
    assert.equal(await page.locator(menu).count(), 0, 'the menu is still open');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

await check('New post menu: phone Back closes the menu and leaves Calendar Home open', async () => {
  const { page, context, errors } = await boot(true, WEEK);
  try {
    await page.locator('.dc-new-post').click();
    const picker = page.locator('[data-calendar-sheet="new-post"]');
    await picker.waitFor();
    await press(page, 'phone Back');
    await picker.waitFor({ state: 'detached' });
    assert.equal(await where(page), 'Desk');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

// One calendar entry asks to confirm; more than one asks which to remove.
for (const [name, versions, popup] of [['confirm', 1, sheet], ['scope choice', 2, '[data-calendar-sheet="delete-scope"]']]) {
  await check(`Delete post: Back on the ${name} never deletes, the next Back closes the Desk`, async () => {
    const { page, context, errors } = await boot(true, WEEK);
    try {
      const visible = await page.locator(`${desk} [data-post-actions]:visible`)
        .evaluateAll((nodes) => nodes.map((node) => node.dataset.postActions));
      // Trim a shown post to the entries this case needs: one day, or two.
      const [wanted, before] = await page.evaluate(([ids, count]) => {
        const family = window.DeskV1Store.state().families.find((f) => f.id === ids[0]);
        const first = family.versions[0];
        family.versions = Array.from({ length: count }, (_, i) => ({ ...first, id: `${first.id}-${i}`,
          state: 'drafting', publishedAt: null, publishAt: `2026-10-0${1 + i}T16:00:00Z` }));
        return [family.id, JSON.stringify(family.versions)];
      }, [visible, versions]);
      const id = await openMore(page, wanted);
      await page.locator(`${menu} [data-menu-delete-piece]`).click();
      await page.locator(popup).waitFor();
      await press(page, 'phone Back');
      await page.locator(popup).waitFor({ state: 'detached' });
      assert.equal(await where(page), 'Desk');
      assert.equal(await kept(page, id), true, 'the post is gone');
      assert.equal(await page.evaluate((familyId) => JSON.stringify(window.DeskV1Store.state().families
        .find((f) => f.id === familyId).versions), id), before, 'an entry changed');
      await press(page, 'phone Back');
      assert.equal(await where(page), 'closed');
      await assertUnwound(page);
      assert.deepEqual(errors, []);
    } finally { await context.close(); }
  });
}

await check('any confirm sheet: Back runs Cancel, never Confirm, then steps exactly one page', async () => {
  const { page, context } = await boot();
  try {
    await walk(page, 3);
    for (let round = 0; round < 3; round++) {
      await page.evaluate(() => {
        window.__answers = [];
        window.DeskV1Kit.openConfirmSheet({ title: 'Delete?', body: 'x',
          onConfirm: () => window.__answers.push('confirm'), onDecline: () => window.__answers.push('decline') });
      });
      await press(page, 'phone Back');
      assert.deepEqual(await page.evaluate(() => window.__answers), ['decline']);
      assert.equal(await page.locator(sheet).count(), 0);
      assert.equal(await where(page), await page.evaluate(() => document.querySelector('.desk-v1-crumb-title').textContent.trim()));
      assert.equal(await page.evaluate(() => window.deskV1Depth()), 3, 'the page under the sheet moved');
    }
    for (const expected of ['Campaign table', 'Desk', 'closed']) {
      await press(page, 'phone Back');
      assert.equal(await where(page), expected);
    }
    await assertUnwound(page);
  } finally { await context.close(); }
});

await check('Discard ask: Back means Keep editing, however often, and Discard still leaves cleanly', async () => {
  const { page, context, errors } = await boot();
  try {
    await openComposer(page);
    await page.evaluate(() => {
      let unsaved = true;
      window.__discarded = 0;
      window.DeskV1PostTextEdit.leaving = () => unsaved;
      window.DeskV1PostTextEdit.discard = () => { unsaved = false; window.__discarded++; };
    });
    for (const opener of ['phone Back', 'phone Back', 'header ←']) {
      await press(page, opener);
      assert.equal(await page.locator(sheet).count(), 1, `${opener}: no ask`);
      await press(page, 'phone Back');
      assert.equal(await page.locator(sheet).count(), 0, `${opener}: the ask is still open`);
      assert.equal(await where(page), 'composer');
    }
    assert.equal(await page.evaluate(() => window.__discarded), 0);
    await press(page, 'phone Back');
    await page.locator('[data-confirm-accept]').click();
    await settle(page);
    assert.equal(await where(page), 'Desk');
    await press(page, 'phone Back');
    assert.equal(await where(page), 'closed');
    await assertUnwound(page);
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

// ── 4. Every Desk route ────────────────────────────────────────────────────
const camp = { campaignId: 'camp-1' };
const routes = [
  ['campaigns', {}], ['project', { projectId: 'clayrune' }], ['campaign', camp],
  ['piece', { ...camp, familyId: 'fam-30-testers' }], ['composer', camp], ['connections', {}],
  ['engagement', {}], ['review', camp], ['video', camp], ['studio', {}],
  ['storyboard', { ...camp, familyId: 'fam-install-video' }], ['studio-create', { kind: 'image' }],
];
await check('every route: phone Back steps one page, from the page under it', async () => {
  const { page, context } = await boot();
  try {
    for (const [route, params] of routes) {
      await page.evaluate(() => window.deskV1Nav('campaigns'));
      await page.evaluate(([r, p]) => window.deskV1Nav(r, { ...p }), [route, params]);
      await settle(page);
      await press(page, 'phone Back');
      assert.equal(await where(page), 'Campaign table', `${route}: one Back`);
      await press(page, 'phone Back');
      assert.equal(await where(page), 'Desk', `${route}: two Backs`);
    }
  } finally { await context.close(); }
});

// ── 5. PC ──────────────────────────────────────────────────────────────────
await check('PC: no history entries, crumb steps one page, minimize still minimizes', async () => {
  const { page, context, errors } = await boot(false);
  try {
    const before = await page.evaluate(() => history.length);
    await walk(page, 3);
    assert.equal(await page.evaluate(() => history.length), before);
    await press(page, 'page crumb');
    assert.equal(await where(page), 'Campaign table');
    assert.equal(await page.locator(`${desk} .modal-minimize`).getAttribute('title'), 'Minimize');
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
});

await browser.close();
if (failures.length) { console.log(`${failures.length} FAILED`); process.exit(1); }
console.log('PASS Desk back on a phone');
