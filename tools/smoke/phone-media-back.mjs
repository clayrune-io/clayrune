// A chat video, sound or picture on a phone: X and Back both return to the chat.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'http://media-back.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(root, { lazyDesk: true });
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project' };
const chats = ['one', 'two'].map(id => ({
  provider: 'codex', provider_session_id: id, label: `Chat ${id}`, first_user: `Chat ${id}`, turns: 2,
}));
chats.push({ claude_session_id: 'search-fixture', label: 'Search fixture', first_user: 'Search fixture', turns: 2 });

let failMedia = false;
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
    if (pathname === '/api/serve-file') return failMedia ? route.fulfill({ status: 404, body: '' }) : undefined; // left pending: still loading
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
  await chat.tap();
  const transcript = modal.getByText('Fixture transcript', { exact: false }).first();
  await transcript.waitFor({ timeout: 4_000 });
  const url = page.url();
  const depth = () => page.evaluate(() => history.state?.mc);
  const inChat = await depth();
  const player = page.locator('.media-viewer');
  const picture = page.locator('.image-viewer');
  await page.evaluate(() => {
    const host = document.createElement('div');
    host.id = 'links';
    host.style.cssText = 'position:fixed;top:120px;left:10px;z-index:9000';
    host.innerHTML = window.formatAgentText('[file:C:/film/clip.mp4|Clip]') + window.formatAgentText('[file:C:/film/voice.mp3|Voice]');
    document.body.appendChild(host);
  });
  const stillInChat = async (label) => {
    await page.waitForFunction(want => history.state?.mc === want, inChat);
    assert.ok(await transcript.isVisible(), label + ': the chat is still showing');
    assert.equal(page.url(), url, label);
    assert.equal(page.context().pages().length, 1, label + ': no new tab');
    console.log('PASS 412px: ' + label);
  };

  for (const [name, tag] of [['Clip', 'video'], ['Voice', 'audio']]) {
    const link = page.locator('#links a', { hasText: name });
    await link.tap();
    await player.locator(tag).waitFor({ state: 'attached' });
    const x = await player.locator('.media-viewer-close').boundingBox();
    assert.ok(x.width >= 44 && x.height >= 44 && x.x + x.width <= 412 && x.y >= 0, name + ': X is on screen and thumb sized');
    assert.ok(!(await player.locator('a').getAttribute('href')).includes('inline'), name + ': Download saves the file');
    await player.locator('.media-viewer-close').tap();
    await player.waitFor({ state: 'detached' });
    await stillInChat(`X closes the ${tag} and stays in the chat`);
    await link.tap();
    await player.waitFor();
    await back();
    await player.waitFor({ state: 'detached' });
    await stillInChat(`Back closes the ${tag} and stays in the chat`);
  }

  failMedia = true;
  await page.locator('#links a', { hasText: 'Clip' }).tap();
  await player.locator('[role=alert]').waitFor();
  console.log('PASS 412px: a file that cannot play says so');
  await back();
  await player.waitFor({ state: 'detached' });

  const pixel = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
  for (const [label, close] of [['X', () => picture.locator('[data-iv=close]').tap()], ['Back', back]]) {
    await page.evaluate(src => { window._openImageViewer(src); }, pixel);
    await picture.waitFor();
    await close();
    await picture.waitFor({ state: 'detached' });
    await stillInChat(`${label} closes a picture and stays in the chat`);
  }

  await back();
  await chat.waitFor({ timeout: 4_000 });
  await back();
  await modal.waitFor({ state: 'detached', timeout: 4_000 });
  await bottomBar.waitFor({ state: 'visible' });
  console.log('PASS 412px: Back then walks out of the chat as before');
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
