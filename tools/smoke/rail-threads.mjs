// The chat list beside "Main chat and threads" on a wide window, through the
// real dashboard with isolated API fixtures.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'https://rail-threads.smoke.test';
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(fileURLToPath(new URL('../../', import.meta.url)), { lazyDesk: true });
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project', name: 'Studio', default_character: 'global:elm' };
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const now = Math.floor(Date.now() / 1000);
const chat = (native, sid, text, age, extra = {}) => ({ claude_session_id: native, mc_session_id: sid, label: text,
  first_user: text, last_user: 'Stop hook feedback', character, turns: 3, mtime: now - age,
  ts_relative: `${age}m ago`, trigger_type: 'manual', status: 'completed', ...extra });
const run = { trigger_type: 'dispatch', spawned_by_session_id: 'main', source: 'agent' };
const chats = [
  chat('n-build', 'build', 'can you look at why the build is red', 1),
  chat('n-main', 'main', 'hello there', 2),
  chat('n-main-old', 'main', '(empty)', 3),
  chat('n-split', 'split', 'move this to its own chat', 4, { spawned_by_session_id: 'main', source: 'split-send' }),
  chat('n-run', 'run', 'Check the links', 5, run),
  chat('n-joined', 'joined', 'Morning report', 6, { trigger_type: 'schedule', human_joined: true }),
  chat('n-ask', 'ask', 'Weekly review', 7, { ...run, waiting_for_question: true }),
];
const topic = (id, title, native = 'n-' + id) => ({ id, title, session: id, native_id: native, provider: 'claude',
  live: false, working: false, waiting: false, time: now });

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 915 } });
  page.setDefaultTimeout(10000);
  const errors = [];
  let feed = true;
  page.on('pageerror', error => {
    if (!/cdn\.jsdelivr\.net\/npm\/mermaid/.test(error.message)) errors.push(error.message);  // CDN is blocked here
  });
  await page.route('**/*', route => {
    const url = new URL(route.request().url()), path = url.pathname;
    if (url.origin !== origin) return route.abort();
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/projects') return route.fulfill({ json: [project] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true } });
    if (path.endsWith('/conversations')) return route.fulfill({ json: chats });
    if (path.endsWith('/agent/status')) return route.fulfill({ json: { sessions: [] } });
    if (path.endsWith('/agent/log') || path === '/api/characters') return route.fulfill({ json: [] });
    if (path.endsWith('/agent-timeline') && feed) {
      return route.fulfill({ json: { main_id: 'main', next_cursor: null, items: [], threads: [],
        topics: [topic('main', 'hello there'), topic('build', 'Red build on Windows'),
          topic('split', 'Its own chat'), topic('joined', 'Morning report')] } });
    }
    return route.abort();
  });
  const open = async view => {
    await page.goto(origin);
    await page.waitForFunction(() => typeof window.openProjectModal === 'function' && document.querySelector('[data-id="smoke_alpha"]'));
    await page.evaluate(([pid, view]) => {
      window.setConversationView(view);
      window.openProjectModal(pid);
      window.setRailMode(pid, 'channel');
    }, [project.id, view]);
    await page.waitForFunction(pid => conversationsCache[pid]?.length > 0, project.id);
  };
  const rail = page.locator('.agent-3pane .agent-rail');
  const threads = rail.locator('.channel-expanded > .conv-list > .conv-row');
  const names = rows => rows.locator('.conv-label').allTextContents();
  const row = title => threads.filter({ has: page.getByText(title, { exact: true }) });
  const expected = ['Main chat', 'Red build on Windows', 'Its own chat', 'Morning report'];

  await open('timeline');
  await row('Main chat').waitFor();
  assert.deepEqual(await names(threads), expected, 'main first, one row per session, a flat list of named threads');
  assert.equal(await rail.locator('.channel-expanded .conv-face:visible, .channel-expanded .conv-sub:visible').count(), 0,
    'the person is not repeated on every row');
  assert.equal(await row('Red build on Windows').locator('.conv-time').textContent(), '1m');
  assert.equal(await row('Main chat').getAttribute('class').then(c => c.includes('active')), true);

  const fold = rail.locator('.rail-runs');
  assert.match(await fold.locator('summary').textContent(), /Automatic runs\s*2/);
  assert.equal(await fold.locator('.conv-row').first().isVisible(), false);
  assert.equal(await fold.locator('summary').evaluate(el => getComputedStyle(el, '::after').content), '"Waiting for you"',
    'a folded run that asks something says so');
  await fold.locator('summary').click();
  await page.evaluate(pid => window.refreshModalById(pid), project.id);
  assert.equal(await fold.locator('.conv-row').first().isVisible(), true, 'a refresh keeps the fold open');
  assert.deepEqual((await names(fold.locator('.conv-row'))).sort(), ['Check the links', 'Weekly review']);

  const build = row('Red build on Windows');
  const buttons = build.locator('> button');
  assert.equal(await buttons.first().isVisible(), false, 'row buttons stay out of the way');
  await build.hover();
  assert.equal(await buttons.count(), 2);
  for (const button of await buttons.all()) assert.equal(await button.isVisible(), true);
  await build.locator('.conv-main').click();
  await page.locator('mc-agent-timeline.has-detail').waitFor();
  await page.mouse.move(900, 500);
  assert.equal(await buttons.first().isVisible(), false, 'a click does not leave the buttons showing');
  await page.waitForFunction(() => document.querySelector('.agent-rail .conv-row.active .conv-label')?.textContent === 'Red build on Windows');
  await page.keyboard.press('Tab');
  await build.locator('.conv-main').focus();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowUp');
  assert.equal(await buttons.first().isVisible(), true, 'the keyboard reaches the buttons');

  await build.hover();
  await build.getByRole('button', { name: 'Hide' }).click();
  await build.waitFor({ state: 'detached' });
  await rail.getByRole('button', { name: 'Show 1 hidden' }).click();
  await build.waitFor();
  await build.hover();
  await build.getByRole('button', { name: 'Unhide' }).click();

  feed = false;
  await open('timeline');
  await row('Main chat').waitFor();
  assert.deepEqual(await names(threads), expected, 'known names are used before the feed answers');

  await open('classic');
  await rail.locator('.channel-row').first().click();
  await rail.locator('.channel-expanded .conv-row').first().waitFor();
  assert.equal(await rail.locator('.rail-runs').count(), 0, 'the classic list is unchanged');
  assert.ok((await rail.locator('.channel-expanded .conv-label').allTextContents()).includes('hello there'));
  assert.ok(await rail.locator('.channel-expanded .conv-sub:visible').count() > 0);
  assert.deepEqual(errors, []);
  console.log('PASS thread list: names, main first, folded runs, hover and keyboard buttons, hide, saved names, classic unchanged.');
} finally {
  await browser.close();
}
