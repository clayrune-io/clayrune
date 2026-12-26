#!/usr/bin/env node
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { loadFixtures, seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const origin = 'http://mc.smoke.test';
const master = '412a8267';
const fixturePath = resolve(root, 'tools/smoke/fixtures/desk-v1-text-zoom-412a8267.json');
const capturing = process.argv.includes('--capture-master');
if (capturing) {
  const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
  assert.equal(git('rev-parse', '--short=8', 'HEAD'), master);
  assert.equal(git('status', '--porcelain', '--', 'static'), '', 'capture requires master static files');
}
const baseline = capturing ? { commit: master, viewports: {} } : JSON.parse(readFileSync(fixturePath, 'utf8'));
assert.equal(baseline.commit, master);
const shots = resolve(root, '_scratch/mc-1234-a3');
const assets = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const workspaceProject = 'clayrune';
const desk = '[data-modal-id="__desk"]';
const project = `[data-modal-id="${workspaceProject}"]`;
const home = '.desk-v1-home';
const campaign = { campaignId: 'camp-1' };
const projectSizes = [13, 16, 24];
const longNames = {
  campaign: 'Windows beta testers and the extended launch campaign for contributors across every release channel',
  agent: 'Alexandra Montgomery, community outreach and product adoption coordinator for all release channels',
  account: '@clayrune_release_updates_and_community_support_for_windows_beta_testers',
};

const nav = (page, route, params = {}) => page.evaluate(([r, p]) => window.deskV1Nav(r, p), [route, params]);
const click = (page, selector) => page.locator(selector).first().click();
const screens = [
  ['home', home, page => page.evaluate(() => window.deskV1PopTo('campaigns'))],
  ['calendar', '#desk-v1-body > .desk-v1-calendar-home', page => nav(page, 'calendar', campaign)],
  ['campaign', '[data-campaign-drawer] [data-campaign-only]', page => nav(page, 'campaign', campaign)],
  ...['goal', 'how', 'where', 'limits', 'launch'].map(panel =>
    [`campaign-${panel}`, `[data-panel="${panel}"] > *`, page => page.evaluate(
      ({ campaignId, panel }) => window.deskV1GotoCampaignPanel(panel, { campaignId }), { ...campaign, panel })]),
  ['composer', '[data-composer]', page => nav(page, 'composer', { ...campaign, familyId: 'fam-30-testers' })],
  ['studio', '[data-studio]', page => nav(page, 'studio')],
  ['storyboard', '[data-storyboard]', page => nav(page, 'studio-create', { kind: 'video' })],
  ['writer', '[data-writer-body]', async page => {
    await nav(page, 'studio-create', { kind: 'article' });
    await page.fill('[data-sa-topic]', 'Writing a quick setup guide');
    await click(page, '[data-sa-start]');
  }],
  ['brief', '[data-panel="how"] > *', page => nav(page, 'campaign', { campaignId: 'camp-2', panel: 'how' })],
  ['connections', '[data-connections]', page => nav(page, 'connections')],
  ['kit-agent-menu', '.desk-v1-agentlist-row', async page => {
    await nav(page, 'campaign', { ...campaign, panel: 'how' });
    await page.evaluate(() => {
      const trigger = document.querySelector('[data-campaign-drawer] button');
      window.DeskV1Kit.agentListPopover(trigger, [{ id: 'writer', name: 'Sample Desk agent', role: 'Writer' }], () => {}, { title: 'Desk agent' });
    });
  }, 'body > .desk-v1-agentlist-layer'],
  ['library', '[data-studio-folderview]', async page => {
    await nav(page, 'studio');
    await click(page, '[data-studio-folder]');
  }],
];

async function boot(browser, width, names) {
  const context = await browser.newContext({
    viewport: { width, height: width === 390 ? 844 : 950 },
    hasTouch: width === 390,
    timezoneId: 'America/Los_Angeles',
    locale: 'en-US',
  });
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.clock.setFixedTime(new Date('2026-12-07T19:35:00Z'));
  const fixtures = loadFixtures();
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.href === 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
      return route.fulfill({ contentType: 'text/javascript', body: 'export default { initialize() {}, run: async () => {} };' });
    }
    if (url.origin !== origin) return route.abort();
    const path = url.pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/config') return route.fulfill({ json: { desk_v1_live: false } });
    if (path === '/api/projects') return route.fulfill({ json: fixtures.projects.map(p => ({
      ...p, status: 'active', roster: [],
      ...(p.id === workspaceProject && { project_path: '/smoke/clayrune' }),
    })) });
    if (path === '/api/characters') return route.fulfill({
      json: names ? [{ scope: 'global', name: 'claydo', agent_name: names.agent }] : [],
    });
    if (path === '/api/local-auth/status') return route.fulfill({ json: { configured: true } });
    if (path === '/api/desk/connect/services') return route.fulfill({ json: { services: [] } });
    if (path.startsWith('/assets/')) {
      return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="90"/>' });
    }
    return route.abort();
  });
  await seedDeskV1Fixtures(page);
  await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.locator('#projects-col .card, #projects-col .mc-chat-row').first().waitFor();
  return { page, context, errors };
}

// Snapshot hidden descendants too. Tag and classes identify a mismatch.
async function measure(page, scope) {
  return page.locator(scope).evaluate(async root => {
    await new Promise(requestAnimationFrame);
    await Promise.allSettled(root.getAnimations({ subtree: true }).filter(a => a instanceof CSSTransition).map(a => a.finished));
    return [root, ...root.querySelectorAll('*')].map(el => {
      const { fontSize, display, visibility } = getComputedStyle(el);
      const classNames = el.getAttribute('class')?.replace(/(?:^| )desk-v1-ask-header(?= |$)/, '');
      const onScreen = !el.closest('[inert]') && display !== 'none' && visibility === 'visible'
        && (el.getClientRects().length > 0 || el.matches('option'));
      const nativeField = el.matches('input:not([type="hidden"]), select, textarea, [contenteditable="true"]');
      const hasText = Array.from(el.childNodes).some(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
      return {
        id: el.localName + (classNames ? '.' + classNames.replaceAll(' ', '.') : ''),
        px: parseFloat(fontSize),
        agentBar: !!el.closest('.desk-v1-agent-bar'),
        ask: !!el.closest('.desk-v1-agent-button'),
        mediaPrompt: el.matches('[data-composer-render-brief] textarea'),
        text: onScreen && (nativeField || hasText),
        fixed: !!el.closest('.desk-v1-pv-card, [data-pv-cut], .desk-v1-svc-icon[data-icon-kind="monogram"]'),
      };
    });
  });
}

const sizes = rows => rows.map(({ id, px }) => [id, px]);
const composerType = new Set([
  'section.desk-v1-composer', 'nav.desk-v1-composer-breadcrumb',
  'button.btn-secondary.desk-v1-composer-preview-toggle', 'textarea', 'aside.desk-v1-composer-preview',
]);

function compareDefault(rows, expected, name) {
  assert.equal(rows.length, expected.length, `${name}: element count`);
  for (const [i, { id, px }] of rows.entries()) {
    assert.deepEqual([id, px], expected[i], `${name} element ${i}`);
  }
}

function scalingErrors(normal, scaled, zoom, label) {
  assert.equal(scaled.length, normal.length, `${label}: element count`);
  return normal.flatMap(({ id, px, text, fixed }, i) => {
    if (!text) return [];
    const expected = fixed ? px : px * zoom / 13;
    const actual = scaled[i].px;
    assert.equal(scaled[i].id, id, `${label}: element ${i}`);
    return Math.abs(expected - actual) > 0.5 ? [`${label}: ${id} ${actual}px, expected ${expected.toFixed(2)}px`] : [];
  });
}

async function clippedControls(page, scope, label) {
  const clipped = await page.locator(scope).evaluate(root => {
    const rule = 'button, input:not([type="hidden"]), select, textarea, [role="button"], [role="option"]';
    const hardClip = value => value === 'hidden' || value === 'clip';
    const scrolling = value => value === 'auto' || value === 'scroll';
    return [...root.querySelectorAll(rule)].flatMap(el => {
      const box = el.getBoundingClientRect();
      const control = getComputedStyle(el);
      if (!box.width || !box.height || control.visibility !== 'visible' || el.closest('[inert]')) return [];
      const name = `${el.localName}.${el.classList[0] || ''} ${el.textContent.trim().replace(/\s+/g, ' ').slice(0, 70)}`;
      if (el.matches('button, [role="button"], [role="option"]')) {
        const text = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        const range = document.createRange();
        for (let node = text.nextNode(); node; node = text.nextNode()) {
          if (!node.textContent.trim()) continue;
          let ellipsised = false;
          for (let span = node.parentElement; el.contains(span); span = span.parentElement) {
            if (getComputedStyle(span).textOverflow === 'ellipsis') { ellipsised = true; break; }
          }
          range.selectNodeContents(node);
          for (const ink of range.getClientRects()) {
            const outX = ink.left < box.left - 2 || ink.right > box.right + 2;
            if ((!ellipsised && outX) || ink.top < box.top - 2 || ink.bottom > box.bottom + 2) {
              return [`${name} has text outside its ${Math.round(box.width)}×${Math.round(box.height)} box`];
            }
          }
        }
      }
      let xScrollable = false;
      let yScrollable = false;
      for (let ancestor = el.parentElement; ancestor && root.contains(ancestor); ancestor = ancestor.parentElement) {
        const bounds = ancestor.getBoundingClientRect();
        const { display, overflowX, overflowY } = getComputedStyle(ancestor);
        const outX = box.left < bounds.left - 2 || box.right > bounds.right + 2;
        const outY = box.top < bounds.top - 2 || box.bottom > bounds.bottom + 2;
        if ((outX && !xScrollable && hardClip(overflowX)) || (outY && !yScrollable && hardClip(overflowY))) {
          return [`${name} is clipped by ${ancestor.classList[0] || ancestor.localName}`];
        }
        const inFlow = control.position === 'static' || control.position === 'relative';
        if (ancestor === el.parentElement && inFlow && /flex|grid/.test(display) && outX && overflowX === 'visible') {
          return [`${name} extends outside ${ancestor.classList[0] || ancestor.localName}`];
        }
        xScrollable ||= scrolling(overflowX);
        yScrollable ||= scrolling(overflowY);
      }
      for (const [x, y] of [[0.15, 0.15], [0.85, 0.15], [0.5, 0.5], [0.15, 0.85], [0.85, 0.85]]) {
        const clientX = box.left + box.width * x;
        const clientY = box.top + box.height * y;
        const hits = document.elementsFromPoint(clientX, clientY);
        const covering = hits[0]?.closest(rule);
        if (!hits.includes(el) || !covering || el.contains(covering) || covering.contains(el) || !root.contains(covering)) continue;
        const tray = covering.closest('.desk-v1-what-tray');
        // The sticky tray deliberately scrolls over the cards. Check overlaps within it.
        if (tray && !tray.contains(el) && getComputedStyle(tray).position === 'sticky') continue;
        if (covering.matches('[data-home-tray-sheet]') && !el.closest('.dc-tray')) continue;
        const bounds = covering.getBoundingClientRect();
        if (clientX <= bounds.left || clientX >= bounds.right || clientY <= bounds.top || clientY >= bounds.bottom) continue;
        return [`${name} is overlapped by ${covering.classList[0] || covering.localName}`];
      }
      return [];
    });
  });
  return [...new Set(clipped)].map(message => `${label}: ${message}`);
}

async function openDesk(page) {
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.evaluate(() => window.deskV1Nav('campaigns'));
  await page.locator(`${desk} ${home}`).waitFor();
}

async function measureLongNames(browser, width) {
  const { page, context, errors } = await boot(browser, width, longNames);
  try {
    await page.evaluate(names => {
      const { campaigns, channels } = window.DeskV1Store.state();
      campaigns.find(c => c.id === 'camp-1').plan.title = names.campaign;
      channels.find(ch => ch.id === 'ch-x-ron').identity = names.account;
    }, longNames);
    const boxFor = async (selector, value) => {
      const element = page.locator(selector).filter({ hasText: value }).first();
      await element.waitFor();
      await page.evaluate(() => document.fonts.ready);
      const { x, y, width, height } = await element.boundingBox();
      return [x, y, width, height];
    };
    await openDesk(page);
    const agent = await boxFor('.desk-v1-home-block-agent', longNames.agent);
    await nav(page, 'campaign', { ...campaign, panel: 'where' });
    const account = await boxFor('.desk-v1-where-source-handle', longNames.account);
    await nav(page, 'composer', { ...campaign, familyId: 'fam-30-testers' });
    const breadcrumb = await boxFor('.desk-v1-back', longNames.campaign);
    assert.deepEqual(errors, [], 'uncaught page errors with long names');
    return [agent, account, breadcrumb];
  } finally {
    await context.close();
  }
}

async function setZoom(page, modal, target) {
  const value = () => page.locator(modal).evaluate((el, desk) => Number.parseFloat(
    el.firstElementChild.style.getPropertyValue(desk ? '--desk-zoom-font' : '--mc-zoom-font')) || 13, modal === desk);
  const current = await value();
  for (let i = 0; i < Math.abs(target - current); i++) {
    await page.locator(`${modal} .modal-header`).first().dispatchEvent('wheel', {
      bubbles: true, ctrlKey: true, deltaY: target > current ? -120 : 120,
    });
  }
  assert.equal(await value(), target, `zoom for ${modal}`);
}

async function checkProjectChat(page, width) {
  const sid = 'text-zoom-chat';
  await page.evaluate(({ pid, sid }) => {
    const csid = 'text-zoom-conversation';
    const startedAt = new Date().toISOString();
    const task = 'Check project chat text zoom';
    agentHistory.unshift({ projectId: pid, sessionId: sid, task, status: 'idle', startedAt });
    agentStatusCache[sid] = { projectId: pid, task, status: 'idle', startedAt, claudeSessionId: csid };
    agentOutputBuffers[sid] = ['> Ron: Check project chat text zoom', 'The project chat is ready.'];
    window.openProjectModal(pid);
    return window.openConversation(pid, csid, sid, true);
  }, { pid: workspaceProject, sid });
  const output = page.locator(`${project} #agent-output-${sid}`);
  const prompt = output.locator('.agent-line-prompt');
  const reply = output.locator('.agent-line').filter({ hasText: 'The project chat is ready.' });
  const composer = page.locator(`${project} #agent-followup-${sid}`);
  const fontSize = locator => locator.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
  await composer.fill('A follow-up message');

  // The project menu and palette can change independently of chat zoom.
  // Exercise the transcript and composer with the same gesture as the Desk.
  for (const zoom of projectSizes) {
    await setZoom(page, project, zoom);
    const label = `${width} project chat, zoom ${zoom}`;
    const actual = await Promise.all([prompt, reply, composer].map(fontSize));
    const expected = [zoom, zoom === 13 ? 12.5 : zoom, zoom];
    assert.deepEqual(actual, expected, `${label}: prompt, reply and composer font sizes`);
    if (zoom === 24) {
      const clipped = await clippedControls(page, `${project} .agent-chat-input`, label);
      assert.deepEqual(clipped, [], `${label}: composer controls fit`);
    }
    console.log(`PASS ${label}: prompt, reply and composer at ${actual.join('/')}px`);
  }
  await page.evaluate(id => window.closeModalById(id), workspaceProject);
}

async function closeMenu(page, scope) {
  if (scope !== desk) await page.keyboard.press('Escape');
}

async function checkZoom(page, { width, name, scope, show, normal }) {
  const failures = [];
  const screenshot = (zoom) => page.screenshot({ path: resolve(shots, `${name}-${width}-zoom-${zoom}.png`) });
  const takeShot = (width === 1440 ? ['home', 'campaign', 'composer'] : ['home', 'composer']).includes(name);
  if (takeShot) await screenshot(13);
  for (const zoom of width === 1440 ? [16, 24, 8] : [16, 24, 18]) {
    await closeMenu(page, scope);
    await setZoom(page, desk, zoom);
    if (scope !== desk) {
      await show(page);
      assert.equal(await page.locator(`${scope} .mc-resize-handle`).count(), 0, 'a Desk menu has no resize handles');
    }
    const label = `${width} ${name}, zoom ${zoom}`;
    if ([16, 24].includes(zoom)) failures.push(...scalingErrors(normal, await measure(page, scope), zoom, label));
    if ([8, 24].includes(zoom)) failures.push(...await clippedControls(page, scope, label));
    if (width === 390 && zoom === 18 && takeShot) failures.push(...await clippedControls(page, scope, label));
    if (takeShot && (width === 1440 ? [16, 24].includes(zoom) : zoom === 18)) await screenshot(zoom);
  }
  await closeMenu(page, scope);
  await setZoom(page, desk, 13);
  return [...new Set(failures)];
}

async function checkPersistence(page, width) {
  await nav(page, 'campaigns');
  const title = page.locator(`${desk} .modal-header > span`).first();
  const initial = await title.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
  if (width === 390) {
    const header = await page.locator(`${desk} .modal-header`).boundingBox();
    const cdp = await page.context().newCDPSession(page);
    const x = header.x + 95;
    const y = header.y + header.height / 2;
    const touch = (type, spread) => cdp.send('Input.dispatchTouchEvent', {
      type, touchPoints: spread ? [{ x: x - spread, y, id: 1 }, { x: x + spread, y, id: 2 }] : [],
    });
    await touch('touchStart', 30);
    await touch('touchMove', 37);
    await touch('touchEnd', 0);
    await cdp.detach();
  } else {
    await title.hover();
    await page.keyboard.down('Control');
    try {
      for (let i = 0; i < 3; i++) await page.mouse.wheel(0, -120);
    } finally {
      await page.keyboard.up('Control');
    }
  }
  await page.waitForFunction(() => JSON.parse(localStorage.getItem('mc_modal_zoom') || '{}')['desk-window:main'] === 16);
  const check = async () => assert(Math.abs(await title.evaluate(el => parseFloat(getComputedStyle(el).fontSize)) - initial * 16 / 13) < 0.01);
  await check();
  await page.evaluate(() => window.closeModalById('__desk'));
  await openDesk(page);
  await check();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await openDesk(page);
  await check();
  console.log(`PASS ${width} ${width === 390 ? 'pinch' : 'Ctrl+wheel'} zoom survives close, reopen, and reload`);
}

function writeBaseline() {
  // Keep one viewport and screen per line group. Each compact row is one DOM
  // element, so any change to the fixture is reviewable by screen.
  const viewports = Object.entries(baseline.viewports).map(([width, screens]) => {
    const entries = Object.entries(screens).map(([name, rows]) =>
      `      ${JSON.stringify(name)}: ${JSON.stringify(rows)}`);
    return `    "${width}": {\n${entries.join(',\n')}\n    }`;
  });
  writeFileSync(fixturePath, `{\n  "commit": "${master}",\n  "viewports": {\n${viewports.join(',\n')}\n  }\n}\n`);
}

const browser = await chromium.launch();
try {
  const failures = [];
  if (!capturing) mkdirSync(shots, { recursive: true });
  for (const width of [1440, 390]) {
    const { page, context, errors } = await boot(browser, width);
    try {
      const fixtures = capturing ? (baseline.viewports[width] = {}) : baseline.viewports[width];
      if (!capturing) await checkProjectChat(page, width);
      await openDesk(page);
      for (const [name, ready, show, scope = desk] of screens) {
        await show(page);
        await page.locator(ready).first().waitFor({ state: 'attached' });
        const rows = await measure(page, scope);
        if (capturing) {
          fixtures[name] = sizes(rows);
          await closeMenu(page, scope);
        } else {
          // The historical fixture pins elements present before the agent bar.
          // The new row also runs through the scaling and clipping checks below.
          const expected = fixtures[name]?.slice();
          if (name === 'home') {
            // Calendar is the root. The table retains its entire baseline and gains Back before its title.
            const title = expected.findIndex(([id]) => id === 'span.desk-v1-crumb-title');
            assert.ok(title >= 0, 'table breadcrumb title is in the captured baseline');
            expected.splice(title, 0, ['button.desk-v1-back', 12]);
          }
          const existing = rows.filter((row) => !row.agentBar && !row.ask);
          if (name === 'composer') {
            // C11 rearranges this screen and adds project, campaign and account controls.
            // Pin retained type to master; check scaling and clipping for the entire new form.
            compareDefault(existing.filter(({ id, mediaPrompt }) => composerType.has(id) && !mediaPrompt),
              expected.filter(([id]) => composerType.has(id)), `${width} ${name}`);
          } else if (name !== 'calendar' && name !== 'brief' && !name.startsWith('campaign')) {
            compareDefault(existing, expected, `${width} ${name}`);
          }
          failures.push(...await checkZoom(page, { width, name, scope, show, normal: rows }));
        }
        console.log(`PASS ${width} ${name}: ${rows.length} elements at default zoom`);
      }
      if (!capturing) await checkPersistence(page, width);
      assert.deepEqual(errors, [], 'uncaught page errors');
    } finally {
      await context.close();
    }
    const boxes = await measureLongNames(browser, width);
    const fixtures = baseline.viewports[width];
    if (capturing) fixtures['long-names'] = boxes;
    else {
      for (const [index, name] of ['agent chip'].entries()) {
        // The Ask header can add vertical room. The original name controls
        // keep their width, height and horizontal alignment.
        assert(boxes[index].every((value, axis) => axis === 1 || Math.abs(value - fixtures['long-names'][index][axis]) <= 0.5),
          `${width} ${name} box ${boxes[index]} differs from ${master}: ${fixtures['long-names'][index]}`);
      }
      for (const [x, , w, h] of boxes.slice(1)) {
        assert.ok(x >= 0 && w > 0 && h > 0 && x + w <= width + 1, 'long campaign and account labels fit');
      }
    }
    console.log(`PASS ${width} default zoom long-name boxes for agent, account and campaign`);
  }
  if (capturing) writeBaseline();
  else {
    assert.equal(failures.length, 0, [...new Set(failures)].join('\n'));
    console.log('PASS Desk and project chat text scale at 16 and 24, and Desk clip checks pass');
  }
} finally {
  await browser.close();
}
