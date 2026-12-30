#!/usr/bin/env node
// MC-1321. The real SPA and existing destination builders against an isolated
// loopback fixture. Optional MC_SMOKE_SHOT_DIR saves fictional screenshots.
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync } from 'node:fs';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const staticFiles = loadStaticJsCss(root, { lazyDesk: true });
staticFiles['/'] = ['text/html; charset=utf-8', readFileSync(resolve(root, 'static/index.html'))];
staticFiles['/assets/claydo-idle.webp'] = ['image/webp', readFileSync(resolve(root, 'assets/claydo-idle.webp'))];
const classic = ['dashboard', 'inbox', 'floor', 'incognito', 'new', 'backlog', 'social', 'scheduler', 'calendar', 'history', 'learn',
  'hivemind', 'skills', 'secrets', 'backup', 'usage-report', 'personas', 'media', 'shared-rules', 'processes', 'settings', 'power', 'feedback'];
const approvedMenu = ['dashboard', 'inbox', 'floor', 'work', 'social', 'tools', 'learn', 'settings'];
const projects = [
  ['orchard', 'Orchard Club', 'active', '🍐'], ['field_notes', 'Field Notes', 'waiting', '✏️'],
  ['lantern', 'Lantern Press', 'active', '📚'], ['trail_maps', 'Trail Maps', 'parked', '🗺️'],
].map(([id, name, status, emoji], display_order) => ({ id, name, status, emoji, display_order, domain: 'general',
  description: '', summary: '', current_task: '', next_action: '', last_updated_relative: 'today', live_agent: null,
  backlog: [], activity_log: [], roster: [], provider: 'claude', project_path: `/fixture/${id}` }));
const config = { setup_completed: true, default_provider: 'claude', user_name: 'Avery', quick_replies: [] };
const task = { id: 'fake-task', key: 'OC-01', text: 'Confirm harvest volunteers', status: 'open', priority: 'normal' };
projects[0].backlog_total_count = 1;
const notice = { id: 'orchard-notice', project_id: 'orchard', project_name: 'Orchard Club',
  session_id: 'harvest-chat', title: 'Harvest plan is ready', ts: 1798549200, kind: 'turn_complete' };
const responses = new Map([
  ['/api/config', config], ['/api/projects', [...projects, { ...projects[0], id: '_incognito', name: 'Incognito', _is_incognito_project: true }]],
  ['/api/domains', []], ['/api/schedules', []], ['/api/processes', []], ['/api/history', []],
  ['/api/notifications', { unread: 3, items: [notice] }], ['/api/floor', { rooms: [], quiet: [], bench: [] }],
  ['/api/project/orchard/session/harvest-chat/reconstruct', { task: 'Check the harvest plan', log_lines: [] }],
  ['/api/project/orchard/backlog', [task]],
  ['/api/project/_incognito', { ...projects[0], id: '_incognito', _is_incognito_project: true }],
  ['/api/system/restart/status', { active_sessions: [], active_hiveminds: [] }],
  ['/api/engine/preferences', { providers: [] }], ['/api/agent/providers', []],
  ['/api/update-ping/status', { disclosed: true, enabled: false }],
  ['/api/agent/claude/auth-status', { ok: true, last_probe_at: '2026-12-29T00:00:00Z' }],
  ['/api/addons', { catalogue_ok: true, pending: [], available: [], installed: [] }],
  ['/api/system/usage/background', { unexplained: [], groups: [], recent: [] }],
]);
const disallowed = [];
const expectedPosts = new Set(['/api/diag/viewport', '/api/project-open-timing', '/api/notifications/read',
  '/api/project/orchard/agent/split-send/harvest-chat/read', '/api/walkthrough/sample-project']);
const server = createServer((req, res) => {
  const { pathname } = new URL(req.url, 'http://fixture');
  if (req.method !== 'GET' && !(req.method === 'POST' && expectedPosts.has(pathname))) disallowed.push(`${req.method} ${pathname}`);
  const hit = staticFiles[pathname];
  if (hit) { res.writeHead(200, { 'Content-Type': hit[0] }).end(hit[1]); return; }
  if (pathname.startsWith('/api/')) {
    const fallback = /^\/api\/project\/[^/]+\/backlog$/.test(pathname) ? [] : {};
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(responses.get(pathname) ?? fallback));
    return;
  }
  res.writeHead(404).end();
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const origin = `http://127.0.0.1:${server.address().port}`;
const shots = process.env.MC_SMOKE_SHOT_DIR;
if (shots) mkdirSync(shots, { recursive: true });
let browser;

async function exercise(width) {
  const phone = width === 412;
  const context = await browser.newContext({ viewport: { width, height: phone ? 915 : 900 }, hasTouch: phone, isMobile: phone,
    reducedMotion: 'reduce', serviceWorkers: 'block' });
  await context.addInitScript(() => {
    localStorage.setItem('walkthrough_done', '1');
    localStorage.setItem('mc_tone', 'warm');
    localStorage.setItem('mc_accent', 'sunset');
  });
  await context.route('**/*', route => route.request().url().startsWith(`${origin}/`) ? route.continue() : route.abort());
  await context.route('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs', route => route.fulfill({
    contentType: 'text/javascript', body: 'export default { initialize() {}, run: async () => {} };',
  }));
  const page = await context.newPage();
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.stack || error.message));
  const snap = async name => { if (shots) await page.screenshot({ path: resolve(shots, `${name}.png`), animations: 'disabled' }); };
  const modal = id => page.locator(`[data-modal-id="${id}"]`);
  const shown = async (selector, why) => {
    const loc = typeof selector === 'string' ? page.locator(selector) : selector;
    await loc.waitFor({ state: 'visible' }).catch(cause => { throw new Error(`${width}px ${why}`, { cause }); });
    return loc;
  };
  const burger = page.locator('#mc-hamburger-btn');
  const drawer = page.locator('#mobile-drawer');
  const menu = page.locator(`${phone ? '#mobile-drawer' : '#sidebar'} > [data-grouped-menu]`);
  const go = async id => {
    if (phone) await burger.click();
    await menu.locator(`[data-nav="${id}"]`).click();
    reached.add(id);
  };
  const close = async id => {
    await modal(id).locator('.modal-close').first().click();
    await modal(id).waitFor({ state: 'hidden' });
    if (phone) await page.waitForFunction(() => !_mcSuppressPop);
  };
  const back = async id => {
    if (phone) await page.goBack({ waitUntil: 'commit' });
    else await modal(id).locator('.modal-close').first().click();
    await modal(id).waitFor({ state: 'hidden' });
  };
  const reached = new Set();

  try {
    await page.goto(origin);
    await page.waitForFunction(() => !!window.GroupedSideMenu && !!window.openFloor);
    if (!phone) await shown('.card[data-id="orchard"]', 'fictional grid');
    assert.equal(await page.evaluate(() => localStorage.getItem('mc_side_menu')), null, 'fresh devices default to Classic');
    assert.deepEqual(await page.locator('#sidebar .sidebar-item[data-nav]').evaluateAll(rows => rows.map(el => el.dataset.nav)), classic);
    const drawerHTML = await drawer.locator('.mobile-drawer-list').innerHTML();
    const dock = await page.locator('#bottom-tab-bar').innerHTML();
    const tiles = () => page.locator('#projects-col [data-id]').evaluateAll(els => els.map(el => el.dataset.id));
    const originalTiles = await tiles();
    if (!phone) {
      await page.locator('#sidebar .sidebar-logo').hover();
      await snap('classic-1440');
      await page.locator('#sidebar [data-nav="settings"]').click();
    } else await page.locator('#bottom-tab-bar [data-nav="you"]').click();
    const settings = modal('__settings');
    await settings.getByRole('button', { name: /^Appearance/ }).click();
    await settings.locator('.settings-sub-title').getByText('Interface', { exact: true }).click();
    await settings.getByRole('button', { name: 'Grouped', exact: true }).click();
    await settings.locator('button[aria-pressed="true"]').getByText('Grouped').waitFor();
    await close('__settings');
    assert.deepEqual(await tiles(), originalTiles);
    assert.equal(await page.locator('#bottom-tab-bar').innerHTML(), dock);

    const records = await page.evaluate(async () => {
      const { destinations } = await import('/static/js/side-menu-destinations.js');
      return destinations.map(entry => ({ ...entry, works: typeof window[entry.opener] === 'function',
        worksOnPhone: !entry.phoneOpener || typeof window[entry.phoneOpener] === 'function' }));
    });
    const registry = new Map(records.map(entry => [entry.id, entry]));
    assert.equal(registry.size, records.length, 'destination IDs are unique');
    const rootMessage = 'To add a root, replace an existing root and record the decision in APP_LAYOUT_DESIGN.md.';
    assert.deepEqual(records.filter(entry => entry.parent === null && entry.section !== 'shortcut').map(entry => entry.id),
      approvedMenu.filter(id => id !== 'learn'), rootMessage);
    assert.deepEqual(records.filter(entry => entry.parent === null && entry.section === 'shortcut').map(entry => entry.id), ['learn']);
    for (const entry of records) {
      assert.ok(entry.parent === null || registry.has(entry.parent), `${entry.id} needs exactly one parent`);
      assert.ok(entry.works && entry.worksOnPhone, `${entry.id} needs a callable opener`);
      for (let ancestor = entry.parent, depth = 0; ancestor; ancestor = registry.get(ancestor)?.parent) {
        assert.ok(depth++ < records.length, `${entry.id} has a cyclic parent`);
      }
    }
    if (phone) await burger.click();
    assert.deepEqual(await menu.locator('[data-nav]').evaluateAll(rows => rows.map(el => el.dataset.nav)), approvedMenu,
      `Keep the approved roots and Learn shortcut. ${rootMessage}`);
    await shown(menu.locator('[data-nav="inbox"] .side-menu-unread'), 'unread badge');
    assert.equal(await menu.locator('.side-menu-unread').textContent(), '3');
    assert.deepEqual(await menu.locator('[data-side-menu-projects] :is(.sp-name, .mdi-label)').allTextContents(), projects.map(p => p.name));
    const lowContrast = await menu.locator('[data-nav="dashboard"]').evaluate(selected => {
      const failures = [];
      selected.style.transition = 'none';
      const luminance = rgb => rgb.match(/[\d.]+/g).slice(0, 3).map(Number).map(n => n / 255)
        .map(n => n <= .04045 ? n / 12.92 : ((n + .055) / 1.055) ** 2.4)
        .reduce((sum, n, i) => sum + n * [.2126, .7152, .0722][i], 0);
      for (const tone of ['dark', 'warm', 'editorial']) {
        setTone(tone);
        for (const accent of ['', 'sunset', 'rose', 'lilac', 'lagoon', 'ink']) {
          setAccent(accent);
          const style = getComputedStyle(selected);
          const [dark, light] = [luminance(style.color), luminance(style.backgroundColor)].sort((a, b) => a - b);
          if ((light + .05) / (dark + .05) < 4.5) failures.push([tone, accent]);
        }
      }
      setTone('warm');
      setAccent('sunset');
      selected.style.removeProperty('transition');
      return failures;
    });
    assert.deepEqual(lowContrast, [], 'selected menu text passes 4.5:1 in every built-in tone and accent');
    await snap(phone ? 'drawer-412' : 'menu-1440');
    if (phone) { await drawer.getByRole('button', { name: 'Close menu' }).click(); await page.waitForFunction(() => !_mcSuppressPop); }
    else {
      await page.getByRole('button', { name: 'Collapse side menu' }).click();
      await page.mouse.move(900, 90);
      await page.locator('#grouped-sidebar-toggle').blur();
      await page.waitForFunction(() => document.getElementById('sidebar').getBoundingClientRect().width === 52);
      await menu.locator('[data-nav="dashboard"]').focus();
      await page.waitForFunction(() => document.getElementById('sidebar').getBoundingClientRect().width === 238);
      await page.getByRole('button', { name: 'Expand side menu' }).click();
    }
    await go('dashboard');
    await go('inbox');
    await page.locator(`${phone ? '#mobile-inbox .mib-row' : '#desktop-inbox-list .dib-row'}[data-id="${notice.id}"]`).click();
    await shown(modal('orchard'), 'notification opened the project');
    await page.waitForFunction(() => activeAgentTab.orchard === 'harvest-chat');
    if (phone) {
      await back('orchard');
      await shown('#mobile-inbox.open', 'phone Back returns to the Inbox');
      await page.locator('#mobile-inbox .mib-back').click();
      await page.waitForFunction(() => !_mcSuppressPop);
    } else await close('orchard');
    await go('floor');
    await modal('__floor').getByRole('button', { name: 'Agent teams' }).click();
    await shown(modal('__all_hivemind'), 'Agent teams opened its real window');
    await back('__all_hivemind');
    await shown(modal('__floor'), 'return to the Floor');
    reached.add('hivemind');
    await close('__floor');
    if (await page.locator('#lrn-offer').isVisible()) await page.locator('[data-offer="no"]').click();
    await go('social');
    await shown(modal('__desk'), 'Desk opened');
    await close('__desk');
    await go('learn');
    await shown(modal('__learn'), 'Learn opened');
    await close('__learn');

    for (const id of ['work', 'tools']) {
      const parent = registry.get(id).modal;
      await go(id);
      if (!phone) {
        assert.ok((await modal(parent).boundingBox()).x > 238, 'Windows floats over the dashboard');
        await page.evaluate(() => setSurfaceMode('pages'));
        assert.equal(Math.round((await modal(parent).boundingBox()).x), 238, 'Pages docks beside the grouped rail');
        await snap(`${id}-1440`);
      }
      const leaves = records.filter(entry => entry.parent === id);
      assert.equal(leaves.length, 6);
      for (const leaf of leaves) {
        const row = modal(parent).locator(`[data-destination="${leaf.id}"]`);
        assert.equal(await row.getByText(leaf.label, { exact: true }).count(), 1);
        await row.click();
        const opened = await shown(modal(leaf.modal), `${leaf.label} opened its real surface`);
        if (!phone) assert.equal(await menu.locator('[aria-current="page"]').getAttribute('data-nav'), id);
        if (leaf.modal === '__extensions') await opened.locator(`.ext-tab.active[data-tab="${leaf.id}"]`).waitFor();
        if (phone && leaf.id === 'backlog') {
          await opened.locator('.backlog-item').filter({ hasText: task.text }).click();
          await shown(modal('orchard'), 'Tasks can drill into a project');
          await back('orchard');
          await shown(opened, 'Back from a project task returns to Tasks');
          await opened.getByRole('button', { name: 'Back', exact: true }).click();
          await opened.waitFor({ state: 'hidden' });
        } else {
          if (phone && leaf.id === 'calendar') {
            await opened.getByRole('button', { name: 'Manage' }).click();
            await shown(modal('__scheduler'), 'Manage opens Schedules from Run calendar');
            await back('__scheduler');
            await shown(opened, 'Back from Manage returns to Run calendar');
          }
          await back(leaf.modal);
        }
        if (phone) assert.ok(await row.evaluate(el => el === document.activeElement), `${leaf.label} returned focus to its row`);
        reached.add(leaf.id);
      }
      await (phone ? back(parent) : close(parent));
      if (!phone) await page.evaluate(() => setSurfaceMode('windows'));
    }

    await go('settings');
    await settings.getByRole('button', { name: /^Backup & restore/ }).click();
    for (const tab of ['backup', 'restore', 'import']) {
      await modal('__backup').locator(`.ext-tab[data-tab="${tab}"]`).click();
      await modal('__backup').locator(`.ext-tab.active[data-tab="${tab}"]`).waitFor();
    }
    await back('__backup');
    reached.add('backup');
    await settings.getByRole('button', { name: /^Help/ }).click();
    await settings.getByRole('button', { name: 'Send feedback' }).click();
    await shown(modal('__feedback'), 'feedback form');
    await back('__feedback');
    reached.add('feedback');
    await settings.locator('#settings-back-btn').click();
    if (phone) await page.waitForFunction(() => !_mcSuppressPop);
    await settings.getByRole('button', { name: /^System/ }).click();
    await settings.locator('.settings-sub-title').getByText('Server', { exact: true }).click();
    await settings.getByRole('button', { name: 'Restart / shut down…' }).click();
    await shown(modal('__restart_confirm'), 'Power opens the confirmation');
    await close('__restart_confirm');
    reached.add('power');
    await close('__settings');

    const newProject = phone ? page.locator('#bottom-tab-bar [data-nav="new"]') : page.locator('.toolbar .btn-new');
    await newProject.click();
    await shown(modal('__new_project'), 'existing New project button');
    await close('__new_project');
    reached.add('new');
    await page.locator('#grouped-dashboard-links [data-destination="incognito"]').click();
    await shown(modal('_incognito'), 'dashboard Incognito chat');
    await close('_incognito');
    reached.add('incognito');
    if (phone) {
      await page.locator('#grouped-dashboard-links [data-destination="usage"]').click();
      await shown(modal('__usage'), 'phone Usage & limits');
      await close('__usage');
    }
    assert.deepEqual(classic.filter(id => !reached.has(id)), [], `${width}px: every Classic desktop destination has a grouped path`);

    if (!phone) {
      await page.keyboard.press('Control+k');
      await page.locator('#cmd-input').fill('Automation');
      await page.locator('#cmd-results').getByText('Schedules', { exact: true }).click();
      await shown(modal('__scheduler'), 'old Automation alias opens Schedules');
      await close('__scheduler');
    }

    await page.evaluate(() => startWalkthrough());
    const tour = page.locator('#wt-overlay');
    const titles = phone ? ['Project Tiles', 'Tabs & Menu', 'Agent Dispatch', 'Mobile navigation'] : [
      'Sidebar Navigation', 'Header & Toolbar', 'Project Tiles', 'Tabs & Menu', 'Agent Dispatch',
      'The Floor — every agent, at a glance', 'The Desk — marketing & social', '🐝 Hivemind — multi-agent runs', 'Schedules for recurring work',
    ];
    for (const [index, title] of titles.entries()) {
      if (index) await tour.getByRole('button', { name: 'Next' }).click();
      await tour.locator('.wt-title').getByText(title, { exact: true }).waitFor();
      if (title.includes('Hivemind')) await shown(modal('__floor').locator('[data-destination="hivemind"]'), 'tour opens the Floor to show Agent teams');
    }
    if (!phone) await shown(modal('__side_menu_work').locator('[data-destination="scheduler"]'), 'tour opens Work to show Schedules');
    await tour.getByRole('button', { name: 'Skip', exact: true }).click();

    await go('learn');
    await modal('__learn').locator('[data-lesson="timer-v1"] .lrn-card-go').click();
    await page.locator('.lrn-copy').getByText(/“Work”, then “Schedules”/).waitFor();
    await go('work');
    await modal('__side_menu_work').locator('[data-destination="scheduler"]').click();
    await shown(modal('__scheduler'), 'timer lesson opens Schedules from Work');
    await page.locator('.lrn-copy').getByText(/Add Schedule/).waitFor();
    await back('__scheduler');
    await page.evaluate(() => LearnEngine.leave(true));
    await close('__side_menu_work');

    await page.goto(`${origin}/?project=orchard&session=harvest-chat`);
    await page.waitForFunction(() => window.GroupedSideMenu?.enabled());
    await shown(modal('orchard'), 'cold link reopens the project');
    await page.waitForFunction(() => activeAgentTab.orchard === 'harvest-chat');
    if (phone) {
      await page.goBack({ waitUntil: 'commit' });
      await page.waitForFunction(() => !activeAgentTab.orchard);
      await back('orchard');
    } else {
      await close('orchard');
      await page.getByRole('button', { name: 'Collapse side menu' }).click();
    }
    await go('settings');
    await settings.getByRole('button', { name: /^Appearance/ }).click();
    await settings.locator('.settings-sub-title').getByText('Interface', { exact: true }).click();
    await settings.getByRole('button', { name: 'Classic', exact: true }).click();
    await settings.locator('button[aria-pressed="true"]').getByText('Classic').waitFor();
    await close('__settings');
    assert.equal(await drawer.locator('.mobile-drawer-list').innerHTML(), drawerHTML);
    assert.equal(await menu.isVisible(), false);
    assert.equal(await page.locator('body.side-menu-collapsed').count(), 0, 'Classic has no grouped collapse state');
    assert.deepEqual(errors, [], `${width}px uncaught browser errors: ${errors.join('; ')}`);
    console.log(`PASS ${width}px: all 23 paths, registry, Classic, and live preference switching`);
  } finally { await context.close(); }
}

try {
  browser = await chromium.launch();
  const results = await Promise.allSettled([exercise(1440), exercise(412)]);
  const failures = results.filter(result => result.status === 'rejected').map(result => result.reason);
  if (failures.length) throw new AggregateError(failures, 'Grouped side menu smoke failed');
  assert.deepEqual(disallowed, [], 'opening a screen must not mutate fixture projects, schedules, config or archives');
} finally {
  await browser?.close();
  server.close();
}
