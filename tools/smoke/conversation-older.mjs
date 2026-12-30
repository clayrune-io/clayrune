// The actual Chats rail at desktop and phone widths, with isolated history.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'https://conversation-older.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const project = { ...fixture, project_path: '/smoke/project', name: 'Studio', default_character: 'global:elm' };
const assets = loadStaticJsCss(root);
const mascot = readFileSync(join(root, 'assets/claydo-idle.webp'));
const baseline = process.env.CHAT_OLDER_BASELINE;
const capture = process.env.CHAT_OLDER_SCREENSHOTS;
const read = path => baseline
  ? execFileSync('git', ['show', baseline + ':' + path], { cwd: root, encoding: 'utf8' })
  : readFileSync(join(root, path), 'utf8');
const html = read('static/index.html');
if (baseline) {
  for (const path of ['conversation.js', 'conversation-forget.js', 'rollover-history.js']) {
    assets['/static/js/' + path][1] = read('static/js/' + path);
  }
}
if (capture) mkdirSync(capture, { recursive: true });

const row = (id, provider, label, mtime) => ({
  provider, label, mtime, turns: 2, status: 'completed',
  first_user: label, last_user: 'Please share the next draft', ts_relative: '2 days ago',
  claude_session_id: provider === 'claude' ? id : '',
  provider_session_id: provider === 'codex' ? id : '',
});
const recent = Array.from({ length: 20 }, (_, i) => row('recent-' + i, 'claude', 'Planning note ' + (i + 1), 200 - i));
Object.assign(recent[0], { character, mc_session_id: 'main' });
const older = Array.from({ length: 14 }, (_, i) => row('older-' + i, 'claude', 'Earlier draft ' + (i + 1), 100 - i));
const codex = Array.from({ length: 5 }, (_, i) => row('codex-' + i, 'codex', 'Codex project chat ' + (i + 1), 80 - i));
Object.assign(codex[3], { app_title: 'Name from the app', resume_mode: 'live' });
Object.assign(codex[4], { label: 'ok', first_user: 'ok', last_user: 'ok', turns: 1 });
const apps = ['claude', 'codex'];
const next = (activity, id) => [activity, id, 'fixture'];

const browser = await chromium.launch();
try {
  for (const width of [1440, 412]) {
    const phone = width === 412;
    const page = await browser.newPage({ ...(phone ? devices['Pixel 7'] : {}), viewport: { width, height: 915 } });
    await page.addInitScript(() => localStorage.setItem('mc_conversation_view', 'timeline'));
    let requests = 0, fail = false, refresh = false;
    const errors = [], sends = [];
    page.setDefaultTimeout(10000);
    page.on('pageerror', error => errors.push(error.stack || error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      if (path === '/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
        return route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
          body: 'export default { initialize() {} }' });
      }
      if (url.origin !== origin) return route.abort();
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp', body: mascot });
      const asset = assets[path];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = (value, status = 200) => route.fulfill({ json: value, status });
      if (path === '/api/projects') return json([project]);
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path === '/api/engine/preferences') return json({ providers: [] });
      if (path === '/api/agent/providers') return json({ providers: [
        { name: 'claude', display_name: 'Claude Code', installed: true },
        { name: 'codex', display_name: 'Codex', installed: true },
      ] });
      if (path.endsWith('/conversations')) return json(refresh ? [row('new', 'claude', 'New planning note', 300), ...recent] : recent);
      if (path.endsWith('/conversation-pages')) {
        requests++;
        if (fail) {
          fail = false;
          return json({ error: 'History read failed' }, 503);
        }
        const cursor = JSON.parse(url.searchParams.get('cursor') || 'null');
        if (url.searchParams.get('apps')) return json({ rows: [], apps, next_cursor: null });
        if (url.searchParams.get('provider') === 'codex') {
          return json(cursor ? { rows: codex.slice(2), next_cursor: null }
            : { rows: codex.slice(0, 2), next_cursor: next(79, 'codex:codex-1') });
        }
        if (cursor?.[1] === 'claude:older-13') return json({ rows: codex, next_cursor: null });
        if (cursor) return json({ rows: older, next_cursor: next(87, 'claude:older-13') });
        return json({ rows: recent, next_cursor: next(181, 'claude:recent-19') });
      }
      if (path.endsWith('/agent/status')) return json({ sessions: [] });
      if (path.endsWith('/agent/log')) return json([]);
      if (path === '/api/characters') return json([character]);
      if (path.endsWith('/agent-timeline')) return json({
        main_id: 'main', topics: [], threads: [], items: [], next_cursor: null,
      });
      if (path.endsWith('/transcript/codex-4') && url.searchParams.get('provider') === 'codex') {
        return json({ provider: 'codex', messages: [{ role: 'assistant', text: 'The Codex transcript opens here.' }] });
      }
      if (path.endsWith('/agent/send')) {
        sends.push(route.request().postDataJSON());
        return json({ ok: true, session_id: 'resumed-codex', route: 'resume-native' });
      }
      return json({});
    });
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openProjectModal === 'function'
      && document.querySelector('[data-id="smoke_alpha"]'));
    await page.evaluate(pid => window.openProjectModal(pid), project.id);
    const list = page.locator(phone ? '.conv-list-scroll' : '.agent-rail-list');
    const chat = id => list.locator(`[data-csid="${id}"]`);
    await chat('recent-19').waitFor({ state: 'attached' });
    assert.equal(requests, 0);

    if (baseline) {
      assert.equal(await list.getByRole('button', { name: 'Load older chats' }).count(), 0);
      await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
      if (capture) await page.screenshot({ path: join(capture, `before-${width}.png`) });
      assert.deepEqual(errors, []);
      await page.close();
      console.log(`PASS baseline Chats at ${width}px`);
      continue;
    }

    const more = list.getByRole('button', { name: 'Load older chats' });
    await more.click();
    await chat('older-13').waitFor({ state: 'attached' });
    assert.equal(await chat('recent-19').count(), 1, 'recent rows are not duplicated');
    await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
    if (capture) await page.screenshot({ path: join(capture, `after-older-${width}.png`) });

    // Put an older row at the top, then add a new recent row through a normal
    // poll. A stable anchor has the same screen position even as scrollTop grows.
    const offset = locator => locator.evaluate(el => el.getBoundingClientRect().top
      - el.closest('.agent-rail-list, .conv-list-scroll').getBoundingClientRect().top);
    await chat('older-0').evaluate(el => {
      const parent = el.closest('.agent-rail-list, .conv-list-scroll');
      parent.scrollTop += el.getBoundingClientRect().top - parent.getBoundingClientRect().top;
    });
    const anchorBefore = await offset(chat('older-0'));
    refresh = true;
    const pageCount = requests;
    await page.evaluate(pid => window.loadConversations(pid), project.id);
    await chat('new').waitFor({ state: 'attached' });
    assert.equal(await chat('older-13').count(), 1, 'regular refresh retains older rows');
    assert.ok(Math.abs(await offset(chat('older-0')) - anchorBefore) <= 2, 'refresh keeps the reading position');
    assert.equal(requests, pageCount, 'regular refresh does not fetch older pages');

    fail = true;
    await more.click();
    await list.getByText('Could not load chats.').waitFor();
    assert.equal(await chat('older-13').count(), 1);
    await list.getByRole('button', { name: 'Retry' }).click();
    await list.getByText('No more chats.').waitFor();
    assert.equal(await chat('codex-4').count(), 1);

    await page.getByRole('button', { name: 'Filter by app, All apps' }).click();
    await page.getByRole('button', { name: 'Codex', exact: true }).click();
    await chat('codex-1').waitFor();
    assert.equal(await list.locator('.conv-row').count(), 2);
    await more.click();
    await list.getByText('No more chats.').waitFor();
    assert.equal(await list.locator('.conv-row').count(), 5);
    assert.equal(await chat('recent-0').count(), 0);
    assert.equal(await chat('codex-3').locator('.conv-label').innerText(), 'Name from the app');
    assert.equal(await list.locator('.conv-readonly-tag').count(), 0);

    const overflows = await list.evaluate(el => {
      const modal = el.closest('.modal-window');
      const listBox = el.getBoundingClientRect();
      const modalBox = modal.getBoundingClientRect();
      const nodes = [el, document.documentElement].filter(node => node.scrollWidth > node.clientWidth + 1);
      if (listBox.right > modalBox.right + 1 || listBox.left < modalBox.left - 1) nodes.push(modal);
      return nodes.map(node => node.className);
    });
    assert.deepEqual(overflows, [], 'the Chats list stays within the viewport');
    if (capture) await page.screenshot({ path: join(capture, `after-codex-${width}.png`) });

    await chat('codex-4').click();
    await page.getByText('The Codex transcript opens here.', { exact: true }).waitFor();
    const composer = page.locator('textarea[id^="agent-followup-"]:visible');
    await composer.fill('Continue this Codex chat');
    const sent = page.waitForResponse(r => r.url().endsWith('/agent/send'));
    await composer.press('Control+Enter');
    await sent;
    assert.equal(sends[0]?.provider_session_id, 'codex-4');
    assert.equal(sends[0]?.provider, 'codex');
    assert.deepEqual(errors, []);
    await page.close();
    console.log(`PASS paging, scroll, retry, app filtering and native resume at ${width}px`);
  }
} finally {
  await browser.close();
}
