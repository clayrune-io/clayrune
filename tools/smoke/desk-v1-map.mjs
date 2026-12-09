import assert from 'node:assert/strict';
import { readFileSync, readdirSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { screensDir } from './_screens.mjs';
import { chromium } from 'playwright';
import { createServer } from 'node:http';
import { seedDeskV1Fixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';
import { createFromSheet } from './_desk-new-label.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const ASSETS_DIR = resolve(REPO_ROOT, 'assets');
const SHOT_DIR = screensDir(REPO_ROOT, 'docs/desk_v1/screens');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
let ORIGIN;
// Run the complete flow at either requested width, not just the stepper checks.
const WIDTH = Number(process.env.DESK_MAP_WIDTH || 1440);
if (![1440, 390].includes(WIDTH)) throw new Error('DESK_MAP_WIDTH must be 1440 or 390');
const VIEWPORT = { width: WIDTH, height: 950 };

const MIME = { '.webp': 'image/webp', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml' };

const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));
for (const f of readdirSync(ASSETS_DIR)) {
  const ext = f.slice(f.lastIndexOf('.'));
  if (MIME[ext]) STATIC[`/assets/${f}`] = [MIME[ext], readFileSync(resolve(ASSETS_DIR, f))];
}

const PID = 'smoke_deskv1map';
const PROJECTS = [{
  id: PID, name: 'Desk v1 map smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-09-09T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3,
  distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
  distiller_max_explorations_per_session: 3, distiller_min_turns: 5,
  distiller_skip_errors: true, roster: [],
}];

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };

function serveSmoke(req, res) {
  const path = new URL(req.url, ORIGIN).pathname;
  const send = (type, body) => { res.writeHead(200, { 'Content-Type': type }); res.end(body); };
  const J = (body) => send('application/json', JSON.stringify(body));
  if (path === '/' || path === '/index.html') return send('text/html; charset=utf-8', INDEX_HTML);
  const hit = STATIC[path];
  if (hit) return send(hit[0], hit[1]);
  if (path === '/api/projects') return J(PROJECTS);
  if (path === '/api/config') return J({ desk_v1: true, user_timezone: '' });
  if (path === '/api/characters') return J([]);
  if (path === '/api/floor') return J({ bench: [] });
  res.writeHead(404); res.end();
}

async function newBootedPage(browser, viewport) {
  const ctx = await browser.newContext({ viewport: viewport || VIEWPORT });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', route => new URL(route.request().url()).origin === ORIGIN ? route.fallback() : route.abort());

  await seedDeskV1Fixtures(page);
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.locator('.desk-v1-calendar-home').waitFor();
  await page.evaluate(() => window.deskV1Nav('campaigns'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors };
}

function reportUncaught(pageErrors, tag) {
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  if (uncaught.length) uncaught.forEach((e) => fail(`${tag} uncaught page error: ${e}`));
}

async function openProject(page, projectId) {
  await page.click(`.desk-v1-home-block-name[data-project-id="${projectId}"]`);
  await page.waitForSelector('.desk-v1-project', { timeout: 4000 });
}

async function newCampaign(page, projectId) {
  await openProject(page, projectId);
  await page.click('.desk-v1-project-newcamp-btn');
  const id = await createFromSheet(page);
  await page.click(`.desk-v1-project-camp-card[data-campaign-id="${id}"]`);
  await page.waitForSelector('[data-campaign-drawer]', { timeout: 4000 });
  return id;
}


async function runDrawerNavigation(browser, width) {
  const { ctx, page, pageErrors } = await newBootedPage(browser, { width, height: 900 });
  try {
    page.setDefaultTimeout(5000);
    const id = await newCampaign(page, 'clayrune');
    const drawer = page.locator('[data-campaign-drawer]');
    const edit = (key) => drawer.locator('[data-stop="' + key + '"]');
    assert.deepEqual(await drawer.locator('[data-stop]').evaluateAll((items) => items.map((node) => node.dataset.stop)),
      ['how', 'goal', 'where', 'limits', 'launch']);
    assert.equal(await edit('how').getAttribute('aria-expanded'), 'true');
    await edit('launch').click();
    const block = drawer.locator('[data-ap]');
    assert.equal(await block.locator('[data-ap-state="off"]').count(), 1, 'a new campaign reads Off');
    assert.equal(await drawer.getByRole('button', { name: /Start campaign/ }).count(), 0, 'there is no Start step');
    // Demo data cannot be previewed: the button is disabled and says why. Settings
    // validation is read against the server's rules in desk-v1-autopilot.mjs.
    assert.equal(await block.locator('[data-ap-preview]').isDisabled(), true, 'demo mode disables Preview');
    assert.equal(await block.locator('[data-ap-demo]').count(), 1, 'demo mode says Autopilot cannot be previewed here');
    await edit('where').click();
    await drawer.locator('[data-where-source][data-channel-id="ch-x-ron"]').click();
    await edit('limits').click();
    const perWeek = drawer.locator('[data-how-limit="per_week"]');
    await perWeek.fill('2');
    await perWeek.press('Tab');
    const cap = drawer.locator('[data-how-limit="post_cap"]');
    await cap.fill('12');
    await cap.press('Tab');
    await edit('goal').click();
    await drawer.locator('[data-campaign-close]').click();
    await page.locator('.desk-v1-project-camp-card[data-campaign-id="' + id + '"]').click();
    assert.equal(await edit('goal').getAttribute('aria-expanded'), 'true', 'Draft resumes at the last edited section');
    await edit('launch').click();
    // The block reads what Where and Limits saved.
    assert.equal(await block.locator('[data-ap-account="ch-x-ron"]').isChecked(), true);
    assert.equal(await block.locator('[data-ap-field="per_week"]').inputValue(), '2');
    assert.equal(await block.locator('[data-ap-field="post_cap"]').inputValue(), '12');
    assert.match(await drawer.locator('#desk-v1-camp-summary').textContent(), /Draft/);
    await page.evaluate((id) => {
      window.DeskV1Store.state().campaigns.find((item) => item.id === id).state = 'active';
      window.deskV1Render();
    }, id);
    assert.equal(await drawer.locator('[data-setup-project]').count(), 0);
    assert.match(await drawer.locator('[data-launch-project-ro]').textContent(), /Clayrune/);
    await page.evaluate((id) => window.deskV1Nav('results', { campaignId: id }), id);
    await drawer.locator('[data-campaign-editor="goal"]:visible').waitFor();
    await page.evaluate((id) => window.deskV1Nav('calendar', { campaignId: id }), id);
    const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
    await home.waitFor();
    assert.equal(await drawer.count(), 0);
    assert.equal(await home.locator('[data-home-campaign]:checked').count(), 1);
    assert.equal(await home.locator('[data-home-campaign]:checked').getAttribute('data-home-campaign'), id);
    await home.locator('[data-home-restore-campaigns]').click();
    assert.ok(await home.locator('[data-home-campaign]:checked').count() > 1);
    assert.deepEqual(pageErrors, []);
    ok(width + ' campaign sections, Autopilot settings, draft resume and calendar/goal links');
  } finally {
    await ctx.close();
  }
}

async function main() {
  const server = createServer(serveSmoke);
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  ORIGIN = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch();
  try {
    await runDrawerNavigation(browser, 1440);
    await runDrawerNavigation(browser, 390);
  } finally {
    await browser.close();
    server.close();
  }
}
await main();
