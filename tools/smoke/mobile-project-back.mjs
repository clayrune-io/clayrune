import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'http://project-back.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(root, { lazyDesk: true });
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project' };
const chats = ['one', 'two'].map(id => ({
  provider: 'codex', provider_session_id: id, label: `Chat ${id}`, first_user: `Chat ${id}`, turns: 2,
}));
chats.push({ claude_session_id: 'search-fixture', label: 'Search fixture', first_user: 'Search fixture', turns: 2 });

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ ...devices['Pixel 7'], viewport: { width: 412, height: 915 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const { pathname, origin: requestOrigin } = new URL(route.request().url());
    if (pathname === '/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
      return route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
        body: 'export default {initialize() {}};' });
    }
    if (requestOrigin !== origin) return route.abort();
    if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
    const asset = assets[pathname];
    if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
    const json = value => route.fulfill({ json: value });
    if (pathname === '/api/projects') return json([project]);
    if (pathname === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
    if (pathname === '/api/search/global') return json({ query: 'Test', results: [{ project_id: project.id,
      project: project.name, csid: 'search-fixture', label: 'Search fixture' }] });
    if (pathname.endsWith('/conversations')) return json(chats);
    if (pathname.endsWith('/transcript/one')) return json({ messages: [{ role: 'user', text: 'Fixture transcript' }] });
    if (pathname.endsWith('/transcript/search-fixture')) return json({ messages: [{ role: 'user', text: 'Search preview' }] });
    if (pathname.endsWith('/agent/status')) return json({ sessions: [] });
    if (pathname.endsWith('/agent/log') || pathname === '/api/characters') return json([]);
    return route.abort();
  });

  await page.goto(origin);
  const tile = page.locator(`.mc-chat-row[data-id="${project.id}"]`);
  const modal = page.locator(`.modal-window[data-modal-id="${project.id}"]`);
  const chat = modal.locator('.conv-list-scroll .conv-row[data-csid="one"]');
  const bottomBar = page.locator('#bottom-tab-bar');
  const back = () => page.evaluate(() => history.back());

  await tile.waitFor();
  // A newly opened Android app has no page before the dashboard to return to.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Page.resetNavigationHistory');

  await tile.tap();
  await chat.waitFor({ timeout: 4_000 });
  await back();
  await modal.waitFor({ state: 'detached', timeout: 4_000 });
  await bottomBar.waitFor({ state: 'visible' });
  console.log('PASS 412px: Back from project Agents returns to the dashboard');

  await bottomBar.locator('[data-nav="search"]').tap();
  await page.locator('#global-search-input').fill('Test');
  await page.locator('#global-search-list .mib-row').tap();
  await modal.locator('.mobile-compose-view').waitFor({ timeout: 4_000 });
  await back();
  await chat.waitFor({ timeout: 4_000 });
  console.log('PASS 412px: Back from a search result preview returns to project Agents');
  await back();
  await modal.waitFor({ state: 'detached', timeout: 4_000 });
  await bottomBar.waitFor({ state: 'visible', timeout: 4_000 });
  console.log('PASS 412px: Back from project Agents after search returns to the dashboard');

  await tile.tap();
  await chat.tap();
  await modal.getByText('Fixture transcript', { exact: false }).first().waitFor({ timeout: 4_000 });
  await back();
  await chat.waitFor({ timeout: 4_000 });
  await back();
  await modal.waitFor({ state: 'detached', timeout: 4_000 });
  await bottomBar.waitFor({ state: 'visible' });
  assert.deepEqual(errors, []);
  console.log('PASS 412px: Back from chat returns to Agents, then to the dashboard');
} finally {
  await browser.close();
}
