// Exercise project-open instrumentation with the real SPA and delayed chat data.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const staticAssets = loadStaticJsCss(root);
const [fixture] = JSON.parse(readFileSync(new URL('fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project-open-timing' };
const origin = 'http://mc.smoke.test';
const endpoint = '/api/project-open-timing';
const chatRows = ['one', 'two'].map(label => ({
  claude_session_id: 'fixture-' + label, label, source: 'ui', trigger_type: 'manual',
  last_user: 'Fixture chat', provider: 'claude', turns: 2,
}));

const browser = await chromium.launch();
try {
  await Promise.all([
    verify({ ...devices['Pixel 7'], viewport: { width: 412, height: 840 } }, '2.12.3', true),
    verify({ viewport: { width: 1280, height: 900 } }, null, true),
    verify({ viewport: { width: 1280, height: 900 } }, null, false),
  ]);
} finally {
  await browser.close();
}

async function verify(options, apkVersion, enabled) {
  const context = await browser.newContext(options);
  try {
    const page = await context.newPage();
    const records = [];
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    await page.addInitScript(version => {
      localStorage.setItem('walkthrough_done', '1');
      if (version) window.__clayruneAPK = { version, bridge: true };
    }, apkVersion);
    await page.route('**/*', async route => {
      const { pathname } = new URL(route.request().url());
      const json = (data, status = 200) => route.fulfill({ status, json: data });
      if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
      const asset = staticAssets[pathname];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      if (pathname === endpoint) {
        records.push(route.request().postDataJSON());
        return json({ id: records.length }, 201);
      }
      if (pathname === '/api/projects') return json([project]);
      if (pathname === '/api/config') return json({ project_open_timing_enabled: enabled, setup_completed: true });
      if (pathname === '/api/characters') return json([]);
      if (pathname === `/api/project/${project.id}/agent/status`) return json({ sessions: [] });
      if (['agent/log', 'terminal/status', 'backlog', 'social-queue']
        .some(suffix => pathname === `/api/project/${project.id}/${suffix}`)) return json([]);
      if (pathname === '/api/project/' + project.id + '/conversations') {
        await new Promise(resolve => setTimeout(resolve, 300));
        return json(chatRows);
      }
      return route.abort();
    });
    await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
    await page.locator('#projects-col .card, #projects-col .mc-chat-row').first().waitFor();
    await page.waitForFunction(expected => _globalConfig.project_open_timing_enabled === expected, enabled);
    await page.evaluate(id => openProjectModal(id), project.id);
    const chat = page.locator('.conv-list-scroll .conv-row, .agent-rail-list .conv-row').first();
    await chat.waitFor({ timeout: 6_000 }).catch(async error => {
      const state = await page.evaluate(id => ({
        chats: conversationsCache[id]?.length,
        text: document.querySelector('.modal-scroll-body')?.innerText.slice(0, 240),
      }), project.id);
      throw new Error(`${options.viewport.width}px chat list: ${JSON.stringify(state)}. ${pageErrors.join('; ')}`, { cause: error });
    });
    await page.evaluate(id => openProjectModal(id), project.id);

    if (!enabled) {
      await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
      assert.deepEqual(records, []);
      assert.equal(await page.evaluate(() => localStorage.getItem('mc_project_open_timing_device')), null);
      console.log('PASS config off skips timing collection');
      return;
    }
    // Leave the actual 30-second timer in place. A subsequent pagehide must
    // not send a second sample, and refocusing the open modal must not start one.
    await page.waitForResponse(response => response.url() === origin + endpoint, { timeout: 35_000 });
    await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
    assert.equal(records.length, 1);
    const record = records[0];
    assert.equal(record.project_id, project.id);
    assert.equal(record.viewport_width, options.viewport.width);
    assert.equal(record.apk_version, apkVersion);
    assert.equal(record.window_ms, 30_000);
    assert.match(record.device_id, /^[a-f0-9]{32}$/);
    assert.ok(Number.isInteger(record.body_ms));
    assert.ok(Number.isInteger(record.chat_list_ms) && record.chat_list_ms >= record.body_ms);
    assert.ok(record.first_chat_row_ms >= record.chat_list_ms && record.first_chat_row_ms >= 300);
    assert.equal(record.list_mode, 'chats');
    assert.ok(record.chat_view_ms === null || Number.isInteger(record.chat_view_ms));
    const timing = record.resources.find(row => row[0] === '/api/project/:project/conversations');
    assert.ok(timing, 'missing conversation Resource Timing');
    assert.ok(timing[3] - timing[1] >= 250, 'Resource Timing missed the injected latency');
    assert.ok(timing[2] === null || timing[2] >= 250);
    console.log(`PASS ${record.viewport_width}px: body ${record.body_ms}ms, list ${record.chat_list_ms}ms, first chat ${record.first_chat_row_ms}ms, ${record.resources.length} API timings`);
  } finally {
    await context.close();
  }
}
