#!/usr/bin/env node
// A 163-script suite (two launcher parts) is ONE row with ONE bar in the chat,
// the project panel and the Floor. Real SPA + real server rollup/projection
// (_test_run_flow_fixture.py); every API is a hermetic fixture.
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '../..');
const assets = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const projects = JSON.parse(readFileSync(resolve(root, 'tools/smoke/fixtures/projects.json'), 'utf8'));
const PID = projects[0].id, SID = 'flow_sid';
projects[0].project_path = '/smoke/flow';   // without it there is no chat panel
const made = spawnSync(process.env.PYTHON || 'python',
  [resolve(here, '_test_run_flow_fixture.py'), PID, SID], { cwd: root, encoding: 'utf8', timeout: 30000, maxBuffer: 1e7 });
if (made.status !== 0) throw new Error(`fixture failed: ${made.error || made.stderr}`);
const fx = JSON.parse(made.stdout);
const flows = fx.flows;
assert.equal(flows.length, 1);
assert.equal(fx.ids.length, 2 + 82 + 21);
const all = fx.finished;
assert.equal(all.ids.length, 2 + 163);
const shots = resolve(root, '_scratch/test-run-flow');
mkdirSync(shots, { recursive: true });

const board = {
  rooms: [{ id: PID, name: projects[0].name, test_runs: fx.floor, figures: [{ session_id: SID,
    claude_session_id: 'c', name: 'Dave', name_from: 'self', state: 'idle', task: 'Smoke suite',
    provider: 'claude', model: '', avatar: '', age: '', test_runs: fx.floor }] }],
  quiet: [], bench: [], counts: { figures: 1, rooms: 1 }, poll_seconds: 60,
};

const browser = await chromium.launch();
try {
  for (const [width, height] of [[1440, 1000], [390, 844]]) {
    const page = await browser.newPage({ viewport: { width, height } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    let tick = 0;
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
      if (url.origin !== 'http://test-run-flow.smoke') return route.abort();
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (assets[url.pathname]) {
        const [contentType, body] = assets[url.pathname];
        return route.fulfill({ contentType, body });
      }
      if (url.pathname === '/api/projects') return json(projects);
      if (url.pathname === '/api/config') return json({});
      if (url.pathname === '/api/characters') return json([]);
      if (url.pathname === '/api/floor') return json(board);
      if (url.pathname === `/api/project/${PID}/test-runs`) {
        // Elapsed time moves on every read, so each poll repaints.
        return json({ runs: fx.runs, flows: flows.map(f => ({ ...f, elapsed_seconds: f.elapsed_seconds + tick++ })) });
      }
      return route.abort();
    });
    await page.goto('http://test-run-flow.smoke/', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');

    const check = async (name, fn) => { await fn(); console.log(`PASS ${width}px ${name}`); };
    const closedRow = async (row, where) => {
      const text = await row.innerText();
      assert.match(text, /62% · 102 of 163 scripts · part 2 of 2/, where);
      assert.match(text, /101 passed/, where);
      assert.match(text, /1 failed/, where);
      assert.match(text, /Running: desk-smoke-103\.mjs/, where);
      assert.match(text, /elapsed · about .+ left/, where);
      assert.equal(await row.locator('.trf-name:visible').count(), 0, `${where}: units are closed by default`);
      assert.equal(await row.locator('[role="progressbar"]').count(), 1, where);
      assert.equal(await row.locator('[role="progressbar"]').getAttribute('aria-valuenow'), '62', where);
      assert.equal(await row.locator('.trf-seg').count(), 2, where);
      assert.equal(await row.getAttribute('data-tone'), 'bad', where);
      assert.equal(await row.evaluate(el => el.scrollWidth <= el.clientWidth + 1), true, `${where} overflows`);
    };
    const openRow = async (row, shot) => {
      await row.locator('.trf-units-head').focus();
      await page.keyboard.press('Enter');
      assert.deepEqual(await row.locator('.trf-failed .trf-name').allInnerTexts(), ['desk-v1-failing-case.mjs']);
      const heads = await row.locator('.trf-units .trf-group-head:visible').allInnerTexts();
      assert.deepEqual(heads, ['Failed (1)', 'Running (1)', 'Waiting (60)', 'Passed (101)']);
      assert.equal(await row.locator('.trf-passed .trf-name:visible').count(), 0);
      const seen = tick;
      while (tick < seen + 2) await page.waitForTimeout(200);
      await page.waitForTimeout(200);
      assert.equal(await row.locator('.trf-units').evaluate(el => el.open), true, 'open state survives polls');
      assert.equal(await page.evaluate(() => document.activeElement?.className), 'trf-units-head', 'focus survives polls');
      assert.equal(await row.evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
      await row.screenshot({ path: resolve(shots, shot) });
      await row.locator('.trf-passed > summary').click();
      assert.equal(await row.locator('.trf-passed .trf-name:visible').count(), 101);
    };

    // ── chat: a transcript that already holds one marker per run ────────────
    await page.evaluate(({ pid, sid, ids }) => {
      agentHistory.push({ projectId: pid, sessionId: sid, projectName: 'x', task: 'suite', status: 'idle', startedAt: new Date().toISOString() });
      agentStatusCache[sid] = { projectId: pid, status: 'idle', task: 'suite', startedAt: new Date().toISOString(), claudeSessionId: 'native-suite' };
      agentOutputBuffers[sid] = ['Run the suite.', ...ids.map(i => `[test-run:${i}]`)];
      activeAgentTab[pid] = sid;
      conversationsCache[pid] = [{ claude_session_id: 'native-suite', mc_session_id: sid, character: null, status: 'idle', turns: 1, label: 'suite', mtime: 1000 }];
      window.openProjectModal(pid);
      openConversation(pid, 'native-suite', sid, true);   // 390px starts on the list
    }, { pid: PID, sid: SID, ids: fx.ids });
    const modal = page.locator(`.modal-window[data-modal-id="${PID}"]`);
    const card = modal.locator('test-run-flow.test-run-card');
    await card.first().waitFor();
    await check(`chat: ${fx.ids.length} markers are one card with one bar`, async () => {
      await page.waitForTimeout(300);
      assert.equal(await modal.locator('.test-run-card').count(), 1);
      assert.equal(await modal.locator('.test-run-card-gone').count(), 0);
      await closedRow(card, 'chat');
      await page.evaluate(pid => { refreshModalById(pid); refreshModalById(pid); }, PID);
      await page.waitForTimeout(300);
      assert.equal(await modal.locator('.test-run-card').count(), 1, 'one card after rebuilds');
    });
    await card.scrollIntoViewIfNeeded();
    await card.screenshot({ path: resolve(shots, `chat-closed-${width}.png`) });
    await check('chat: opening lists the failed script by name', () => openRow(card, `chat-open-${width}.png`));

    // ── project panel ───────────────────────────────────────────────────────
    await modal.locator('.modal-menu-btn').click();
    await modal.locator('.mc-tabs-in-menu [data-test-runs-nav]').click();
    const panel = modal.locator('[data-project-test-runs]');
    const row = panel.locator('test-run-flow');
    await row.waitFor();
    await check('panel: one row, no per-script rows', async () => {
      assert.equal(await panel.locator('.ptr-run').count(), 1);
      assert.equal(await row.count(), 1);
      await row.locator('.trf-line').filter({ hasText: '62%' }).waitFor();
      await closedRow(row, 'panel');
    });
    await panel.screenshot({ path: resolve(shots, `panel-closed-${width}.png`) });
    await check('panel: opening lists the failed script by name', () => openRow(row, `panel-open-${width}.png`));

    // ── Floor ───────────────────────────────────────────────────────────────
    await page.evaluate(pid => { closeModalById(pid); window.openFloor(); }, PID);
    const figure = page.locator('.fl-fig');
    await figure.locator('.fl-test').waitFor();
    await check('Floor: same numbers, one bar per figure', async () => {
      assert.equal(await figure.locator('.fl-act').innerText(), 'testing 62%');
      const text = await figure.locator('.fl-test').innerText();
      assert.match(text, /62% · 102 of 163 scripts · part 2 of 2/);
      assert.match(text, /101 passed/);
      assert.match(text, /1 failed/);
      assert.match(text, /Running: desk-smoke-103\.mjs/);
      assert.equal(await figure.locator('progress').count(), 1);
      assert.equal(await figure.locator('.fl-test').evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
    });
    await page.locator(`[data-fl-room="${PID}"]`).screenshot({ path: resolve(shots, `floor-${width}.png`) });
    assert.deepEqual(errors.filter(m => !/cdn\.jsdelivr\.net/.test(m)), []);
    await page.close();
  }
  // ── all 163 scripts finished: 163 child runs under two parents ───────────
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 900 } });
    await page.setContent('<main></main>');
    await page.addStyleTag({ content: assets['/static/css/test-run-flow-row.css'][1].toString() });
    await page.addScriptTag({ type: 'module', content: assets['/static/js/test-run-flow-row.js'][1].toString() });
    await page.waitForFunction(() => customElements.get('test-run-flow'));
    await page.evaluate(flow => {
      const el = document.createElement('test-run-flow');
      document.querySelector('main').append(el);
      el.show(flow, 'ok');
    }, all.flows[0]);
    const row = page.locator('test-run-flow');
    assert.equal(await row.count(), 1);
    assert.equal(await row.locator('[role="progressbar"]').count(), 1);
    assert.match(await row.innerText(), /100% · 163 of 163 scripts · 2 parts/);
    assert.match(await row.innerText(), /162 passed/);
    assert.match(await row.locator('.trf-count-failed').innerText(), /1 failed/);
    assert.equal(await row.locator('.trf-verdict').innerText(), 'Failed');
    assert.doesNotMatch(await row.innerText(), /left/);
    await row.locator('.trf-units-head').click();
    assert.deepEqual(await row.locator('.trf-failed .trf-name').allInnerTexts(), ['desk-v1-failing-case.mjs']);
    assert.deepEqual(await row.locator('.trf-units .trf-group-head:visible').allInnerTexts(), ['Failed (1)', 'Passed (162)']);
    console.log(`PASS ${width}px finished: 163 child runs under two parents are one row, one bar`);
    await page.close();
  }
  console.log('ALL PASS (test-run flow row, 1440 and 390)');
} finally {
  await browser.close();
}
