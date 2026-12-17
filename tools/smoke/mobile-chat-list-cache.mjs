import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const pid = 'smoke_alpha';
const staticFiles = loadStaticJsCss(fileURLToPath(new URL('../..', import.meta.url)));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const projects = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
projects.find(project => project.id === pid).project_path = '/smoke/project';
const row = i => ({ claude_session_id: `c${i}`, mc_session_id: `m${i}`, label: `Question ${i}`,
  first_user: `Question ${i}`, last_user: `Follow-up ${i}`, status: 'completed', turns: 2 });
const conv = Array.from({ length: 30 }, (_, i) => row(i));
const log = [{ session_id: 'old-session', claude_session_id: 'old-chat', task: 'Older chat', status: 'completed' }];

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true });
  let convGate = Promise.resolve();
  let logGate = Promise.resolve();
  let convRows = [...conv, { ...row('private'), off_record: true }];
  const requests = [];
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const { pathname } = new URL(route.request().url());
    if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
    const asset = staticFiles[pathname];
    if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
    const json = value => route.fulfill({ json: value });
    requests.push(pathname);
    if (pathname === '/api/projects') return json(projects);
    if (pathname === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
    if (pathname.endsWith('/conversations')) { await convGate; return json(convRows); }
    if (pathname.endsWith('/agent/log')) { await logGate; return json(log); }
    if (pathname.endsWith('/agent/status')) return json({ sessions: [] });
    if (pathname === '/api/characters') return json([]);
    return route.abort();
  });
  await page.route('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs', route =>
    route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
      body: 'export default {initialize() {}};' }));

  const open = () => page.evaluate(id => openProjectModal(id), pid);
  const ready = () => page.waitForFunction(id => allProjects.some(p => p.id === id), pid);
  const chat = id => page.locator(`.conv-list-scroll .conv-row[data-csid="${id}"]`);
  const list = page.locator('.conv-list-scroll');
  let releaseConv, releaseLog;
  convGate = new Promise(resolve => { releaseConv = resolve; });
  logGate = new Promise(resolve => { releaseLog = resolve; });

  await page.goto('http://mobile-chat-list.smoke/');
  await ready();
  await open();
  assert.deepEqual(await page.locator('.mconv-mode [role="tab"]').allTextContents(), ['Chats', 'Topics', 'Channel']);
  assert.match(await list.textContent(), /Loading conversations/);
  releaseLog();
  await chat('old-chat').waitFor();
  assert.equal(await chat('c0').count(), 0);
  releaseConv();
  await chat('c0').waitFor();
  assert.equal(await chat('old-chat').count(), 1);
  assert.ok(!requests.some(url => url.endsWith('/backlog') || url.endsWith('/test-runs')));
  console.log('PASS cold shell, log-first paint, merged list and deferred project reads');

  await page.evaluate(id => closeModalById(id), pid);
  convRows = [row('new'), ...conv];
  convGate = new Promise(resolve => { releaseConv = resolve; });
  logGate = new Promise(resolve => { releaseLog = resolve; });
  await page.reload();
  await ready();
  await open();
  assert.equal(await chat('c0').getAttribute('aria-disabled'), 'true');
  assert.equal(await chat('c0').getAttribute('onclick'), null);
  assert.equal(await chat('c0').locator('button').count(), 0);
  assert.equal(await chat('cprivate').count(), 0);
  const search = page.locator('.mconv-search');
  await search.evaluate(input => { input.value = 'Question'; input.focus(); input.setSelectionRange(1, 4); });
  await list.evaluate(el => { el.scrollTop = el.querySelector('[data-csid="c15"]').offsetTop - el.offsetTop; });
  const offset = target => target.evaluate(row =>
    row.getBoundingClientRect().top - row.closest('.conv-list-scroll').getBoundingClientRect().top);
  const before = await offset(chat('c15'));
  assert.ok(Math.abs(before) < 100, `scroll fixture put anchor at ${before}px`);
  releaseConv();
  await chat('cnew').waitFor();
  assert.equal(await chat('old-chat').getAttribute('aria-disabled'), 'true');
  const after = await offset(chat('c15'));
  assert.ok(Math.abs(after - before) < 2, `scroll anchor moved from ${before}px to ${after}px`);
  assert.deepEqual(await search.evaluate(input => [input.value, input.selectionStart, input.selectionEnd]), ['Question', 1, 4]);
  releaseLog();
  await page.locator('.conv-list-scroll [data-csid="old-chat"][onclick]').waitFor();
  assert.equal(await chat('old-chat').count(), 1);
  assert.equal(await page.locator('[data-cached-chat]').count(), 0);
  assert.deepEqual(errors, []);
  console.log('PASS cached reload, stale controls, off-record exclusion, conversation-first merge, scroll and selection');
} finally {
  await browser.close();
}
