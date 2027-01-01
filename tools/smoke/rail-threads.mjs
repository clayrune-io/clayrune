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
const helper = { name: 'ash', scope: 'global', agent_name: 'Ash' };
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
  chat('n-run', 'run', 'From Dave (some_project session 4ad1d0337775), 2026-12-30. Check the links', 5, run),
  chat('n-joined', 'joined', 'Morning report', 6, { trigger_type: 'schedule', human_joined: true }),
  chat('n-nightly', 'nightly', 'Nightly check', 7, { trigger_type: 'schedule', waiting_for_question: true }),
  chat('n-solo', 'solo', 'Draft three concepts', 8, { ...run, character: helper }),
];
const topic = (id, title, native = 'n-' + id) => ({ id, title, session: id, native_id: native, provider: 'claude',
  live: false, working: false, waiting: false, time: now });
const item = (sid, id, who, text, at) => ({ id, topic_id: sid, topic_title: 'Check the links', who, text, time: now + at,
  needs_reply: false });
const runs = {
  run: { topic: { ...topic('run', 'Check the links'), run: true },
    items: [item('run', 'r2', 'agent', 'All links work.', 1), item('run', 'r1', 'task', 'Check the links on the site', 0)] },
  nightly: { topic: { ...topic('nightly', 'Nightly check'), run: true }, items: [item('nightly', 's1', 'agent', 'All quiet.', 0)] },
  solo: { topic: { ...topic('solo', 'Draft three concepts'), run: true, working: true, step: 'Editing concept.html', note: '**Two of three** are drawn.' }, items: [item('solo', 'c1', 'agent', 'Reading the sample.', 0)] },
  fresh: { topic: { ...topic('fresh', 'Compare the two drafts'), run: true }, items: [] },
};

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 915 } });
  page.setDefaultTimeout(10000);
  const errors = [];
  let feed = true, live = [], slowLists = false;
  page.on('pageerror', error => {
    if (!/cdn\.jsdelivr\.net\/npm\/mermaid/.test(error.message)) errors.push(error.message);  // CDN is blocked here
  });
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname;
    if (url.origin !== origin) return route.abort();
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/projects') return route.fulfill({ json: [project] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true } });
    if (path.endsWith('/conversations') && slowLists) await new Promise(done => setTimeout(done, 3000));
    if (path.endsWith('/conversations')) return route.fulfill({ json: chats });
    if (path.endsWith('/agent/status')) return route.fulfill({ json: { sessions: live } });
    if (path.endsWith('/agent/log') || path === '/api/characters') return route.fulfill({ json: [] });
    if (path.endsWith('/agent-timeline') && feed) {
      const asked = runs[url.searchParams.get('run')], sid = url.searchParams.get('topic');
      if (url.searchParams.get('agent') === 'global:ash') return route.fulfill({ json: { main_id: '', next_cursor: null, threads: [],
        items: asked && sid === asked.topic.id ? asked.items : [], topics: asked ? [asked.topic] : [] } });
      return route.fulfill({ json: { main_id: 'main', next_cursor: null, threads: [],
        items: asked && sid === asked.topic.id ? asked.items : [],
        topics: [topic('main', 'hello there'), topic('build', 'Red build on Windows'),
          topic('split', 'Its own chat'), topic('joined', 'Morning report'), ...(asked ? [asked.topic] : [])] } });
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
  const expected = ['Main chat', 'Nightly check', 'Red build on Windows', 'Its own chat', 'Morning report'];

  await open('timeline');
  await row('Main chat').waitFor();
  assert.deepEqual(await names(threads), expected, 'main first, then a run that waits for an answer, one row per session, no finished runs');
  assert.equal(await rail.locator('.channel-expanded .conv-face:visible, .channel-expanded .conv-sub:visible').count(), 0,
    'the person is not repeated on every row');
  assert.equal(await row('Red build on Windows').locator('.conv-time').textContent(), '1m');
  assert.equal(await row('Main chat').getAttribute('class').then(c => c.includes('active')), true);

  const tabs = rail.locator('.rail-mode [role="tab"]');
  assert.deepEqual((await tabs.allTextContents()).map(t => t.trim()), ['Chats', 'Channel'], 'threads replace the Topics tab');
  const fold = rail.locator('.rail-runs');
  assert.equal(await fold.count(), 0, 'Channel has no Scheduled runs group');

  // A chat another agent starts while the page is open reaches the list through
  // the status poll, before the server's own row does.
  live = [{ session_id: 'fresh', claude_session_id: 'n-fresh', status: 'running', started_at: new Date().toISOString(),
    task: 'Compare the two drafts', trigger_type: 'dispatch', source: 'agent', spawned_by_session_id: 'main', character,
    log_lines: [], provider: 'claude' }];
  await page.evaluate(pid => window.fetchAgentStatus(pid), project.id);
  await page.waitForFunction(pid => conversationsCache[pid].some(c => c.mc_session_id === 'fresh'), project.id);
  await page.evaluate(pid => window.refreshModalById(pid), project.id);
  assert.deepEqual(await names(threads), ['Main chat', 'Nightly check', 'Compare the two drafts', ...expected.slice(2)],
    'a run is listed under its person while it works');

  // A person whose only chat is a run another agent started.
  const solo = { ...live[0], session_id: 'solo', claude_session_id: 'n-solo', task: 'Draft three concepts', character: helper };
  const settle = async sessions => {
    live = sessions;
    await page.evaluate(pid => window.fetchAgentStatus(pid), project.id);
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
  };
  const ash = rail.locator('.channel-row').filter({ hasText: 'Ash' }), elm = rail.locator('.channel-row').filter({ hasText: 'Elm' });
  // Opened before the run is known: it is shown once it starts, but not over a draft.
  const fed = () => page.waitForResponse(r => r.url().includes('/agent-timeline?agent=global%3Aash'));
  const side = page.locator('mc-agent-timeline.has-detail');
  await ash.click();
  await page.getByText('Send a message to start Main.').waitFor();
  const box = page.locator('mc-agent-timeline textarea').first();
  await box.fill('half a thought');
  await settle([live[0], solo]);
  await fed();
  await fed();
  assert.equal(await side.count(), 0, 'a run that starts does not take over a draft');
  assert.equal(await box.inputValue(), 'half a thought');
  await box.fill('');
  await side.getByText('Reading the sample.').waitFor();
  await elm.click();
  await row('Main chat').waitFor();
  await ash.click();
  await row('Draft three concepts').waitFor();
  await page.locator('mc-agent-timeline.has-detail').filter({ has: page.getByText('Automatic run by Ash') })
    .getByText('Reading the sample.').waitFor();
  await page.locator('.timeline-side [data-note]').getByText('Two of three are drawn.').waitFor();
  if (process.env.SHOT_RUN) await page.screenshot({ path: process.env.SHOT_RUN });
  await settle([live[0], { ...solo, status: 'idle' }]);
  assert.deepEqual(await names(threads), ['Draft three concepts'], 'a run that ends while it is read stays listed');
  await elm.click();
  await row('Main chat').waitFor();
  await ash.click();
  await rail.locator('.rail-runs-note').getByText('1 chat started by a timer or another agent is in').waitFor();
  assert.equal(await threads.count(), 0, 'a finished run is only in Chats');
  if (process.env.SHOT_NOTE) await page.screenshot({ path: process.env.SHOT_NOTE });
  await rail.locator('.rail-runs-note button').click();
  await rail.locator('.conv-row').filter({ has: page.getByText('Draft three concepts', { exact: true }) }).waitFor();
  await tabs.filter({ hasText: 'Channel' }).click();
  await elm.click();
  await row('Main chat').waitFor();

  // Chats lists them all, and each one opens in the same layout.
  await tabs.filter({ hasText: 'Chats' }).click();
  const chatRow = title => rail.locator('.conv-row').filter({ has: page.getByText(title, { exact: true }) });
  await chatRow('Check the links').waitFor();
  assert.equal(await chatRow('Compare the two drafts').count(), 1, 'a new run is named after its task');
  assert.equal(await rail.getByText('(empty conversation)').count(), 0);
  assert.equal(await chatRow('Main chat').count(), 1, 'Chats has one row per session too');
  assert.match(await fold.locator('summary').textContent(), /Scheduled runs\s*1/);
  assert.equal(await fold.locator('.conv-row').first().isVisible(), false);
  assert.equal(await fold.locator('summary').evaluate(el => getComputedStyle(el, '::after').content), '"Waiting for you"',
    'a folded run that asks something says so');
  await fold.locator('summary').click();
  await page.evaluate(pid => window.refreshModalById(pid), project.id);
  assert.equal(await fold.locator('.conv-row').first().isVisible(), true, 'a refresh keeps the fold open');
  for (const [title, text] of [['Check the links', 'All links work.'], ['Nightly check', 'All quiet.'], ['Compare the two drafts', '']]) {
    await chatRow(title).locator('.conv-main').click();
    const pane = page.locator('mc-agent-timeline.has-detail').filter({ has: page.getByText('Automatic run by Elm') });
    await pane.filter({ has: page.locator('[data-pane-title]', { hasText: title }) }).waitFor();
    if (text) await pane.getByText(text).waitFor();
    assert.equal(await page.locator('.timeline-work-back').count(), 0, `${title} keeps the layout`);
  }
  await chatRow('Check the links').locator('.conv-main').click();
  await page.locator('.timeline-task').getByText('Check the links on the site').waitFor();
  assert.equal(await page.locator('.timeline-message.is-human').count(), 0, 'its instructions are not shown as typed by the user');
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
  live = [];
  await tabs.filter({ hasText: 'Channel' }).click();
  await row('Main chat').waitFor();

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

  // The same click before the chat lists have loaded.
  slowLists = true;
  live = [solo];
  await page.goto(origin);
  await page.waitForFunction(() => typeof window.openProjectModal === 'function' && document.querySelector('[data-id="smoke_alpha"]'));
  await page.evaluate(pid => { window.openProjectModal(pid); window.setRailMode(pid, 'channel'); }, project.id);
  await ash.click();
  assert.equal(await page.evaluate(pid => !!conversationsCache[pid]?.some(c => c.trigger_type === 'manual'), project.id), false, 'the lists are still loading');
  await page.locator('mc-agent-timeline.has-detail').getByText('Reading the sample.').waitFor();
  slowLists = false;
  live = [];

  feed = false;
  await open('timeline');
  await row('Main chat').waitFor();
  assert.deepEqual(await names(threads), expected, 'known names are used before the feed answers');

  await open('classic');
  await rail.locator('.channel-row').first().click();
  await rail.locator('.channel-expanded .conv-row').first().waitFor();
  assert.equal(await rail.locator('.rail-runs').count(), 0, 'the classic list is unchanged');
  assert.equal(await tabs.filter({ hasText: 'Topics' }).count(), 1, 'classic keeps Topics');
  assert.ok((await rail.locator('.channel-expanded .conv-label').allTextContents()).includes('hello there'));
  assert.ok(await rail.locator('.channel-expanded .conv-sub:visible').count() > 0);
  assert.deepEqual(errors, []);
  console.log('PASS thread list: names, main first, live runs under their person, finished ones only in Chats, in the same layout, no Topics tab, hover and keyboard buttons, hide, saved names, classic unchanged.');
} finally {
  await browser.close();
}
