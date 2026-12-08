#!/usr/bin/env node
// MC-1236: a running background job shows in its chat (docked above the
// composer), on the project tile and on the Floor figure, thin until tapped.
// Real SPA; every API is a hermetic fixture. The test-flow case uses the real
// server rollup (_test_run_flow_fixture.py).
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
const PID = projects[0].id, SID = 'job_sid', ORIGIN = 'http://background-jobs.smoke';
projects[0].project_path = '/smoke/jobs';   // without it there is no chat panel
const made = spawnSync(process.env.PYTHON || 'python',
  [resolve(here, '_test_run_flow_fixture.py'), PID, SID], { cwd: root, encoding: 'utf8', timeout: 30000, maxBuffer: 1e7 });
if (made.status !== 0) throw new Error(`fixture failed: ${made.error || made.stderr}`);
const fx = JSON.parse(made.stdout);
const shots = resolve(root, '_scratch/mc1236');
mkdirSync(shots, { recursive: true });

const A = 'a'.repeat(32), B = 'b'.repeat(32), T = 'c'.repeat(32);
const LONG = 'cd /smoke/jobs && python -u tools/very/deep/path/rebuild_the_whole_search_index.py --all --verbose';
const job = (id, over = {}) => ({
  job_id: id, project_id: PID, session_id: SID, short: 'python rebuild_the_whole_search_index.py --all',
  command: LONG, state: 'running', outcome: 'Running', exit_code: null,
  started_at: Date.now() / 1000 - 90, finished_at: null, elapsed_seconds: 90,
  log_path: '/smoke/jobs/data/agent_job_logs/a.log', recent: true, ...over,
});
const done = (id, over) => job(id, { finished_at: Date.now() / 1000, ...over });

const browser = await chromium.launch();
try {
  for (const [width, height] of [[1440, 1000], [390, 844]]) {
    const phone = width === 390;
    const page = await browser.newPage({ viewport: { width, height } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    let rows = [job(A)], covered = [], flows = [], reads = 0;
    let liveJob = 'Running a background job';
    const figure = () => ({ session_id: SID, claude_session_id: 'native-job', name: 'Tobin', name_from: 'self',
      state: liveJob ? 'working' : 'idle', job_wait: liveJob, task: 'Rebuild the index',
      provider: 'claude', model: '', avatar: '', age: '' });
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
      if (url.origin !== ORIGIN) return route.abort();
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (assets[url.pathname]) {
        const [contentType, body] = assets[url.pathname];
        return route.fulfill({ contentType, body });
      }
      if (url.pathname === '/api/projects') {
        return json(projects.map((p, i) => (i ? p : { ...p, live_agent: liveJob
          ? { state: 'working', reason: null, task: 'Rebuild the index', job: liveJob }
          : { state: 'idle', reason: null, task: 'Rebuild the index' } })));
      }
      if (url.pathname === '/api/config') return json({});
      if (url.pathname === '/api/characters') return json([]);
      if (url.pathname === '/api/background-jobs') { reads++; return json({ jobs: rows, covered, now: Date.now() / 1000 }); }
      if (url.pathname === '/api/floor') {
        return json({ rooms: [{ id: PID, name: projects[0].name, figures: [figure()] }], quiet: [], bench: [],
          counts: { figures: 1, rooms: 1 }, poll_seconds: 60 });
      }
      if (url.pathname === `/api/project/${PID}/test-runs`) return json({ runs: flows.length ? fx.runs : [], flows });
      return route.abort();
    });
    await page.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');

    const check = async (name, fn) => { await fn(); console.log(`PASS ${width}px ${name}`); };
    // Two reads of the fixture, so a repaint from the new answer has happened.
    const poll = async () => {
      for (let i = 0; i < 2; i++) await page.evaluate(() => window.BackgroundJobs.refresh());
      await page.waitForTimeout(250);
    };
    const noOverflow = el => el.scrollWidth <= el.clientWidth + 1;
    const clickable = locator => locator.evaluate(b => {
      const r = b.getBoundingClientRect();
      return r.bottom <= window.innerHeight && b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    });

    // ── project tile ────────────────────────────────────────────────────────
    // The tile is a card on a desktop and a list row on a phone.
    const tile = page.locator(`#projects-col :is(.card, .mc-chat-row)[data-id="${PID}"]`);
    {
      await check('tile: says it is a background job and shows one thin line', async () => {
        await tile.locator('.bg-line').waitFor();
        assert.equal((await tile.innerText()).match(/Running a background job/g)?.length, 1, 'said once');
        const toggle = tile.locator('.fl-flow-toggle');
        assert.equal(await toggle.getAttribute('aria-expanded'), 'false');
        assert.match((await tile.locator('.bg-line').innerText()).replace(/\s+/g, ' '),
          /rebuild_the_whole_search_index\.py.*1m \d\ds.*Running/);
        assert.equal(await tile.locator('.fl-flow-body').isVisible(), false);
        assert.equal(await tile.evaluate(noOverflow), true, 'tile overflows');
      });
      await check('tile: expand, collapse, survives a poll and a rebuild, opens nothing', async () => {
        const toggle = tile.locator('.fl-flow-toggle');
        for (const open of ['true', 'false', 'true']) {
          await toggle.click();
          await poll();
          await page.evaluate(() => render());
          assert.equal(await toggle.getAttribute('aria-expanded'), open);
        }
        const body = await tile.locator('.fl-flow-body').innerText();
        assert.match(body, /python -u tools\/very\/deep\/path/);
        assert.match(body, /Started .*elapsed.*Log: \/smoke\/jobs/s);
        assert.equal(await page.locator('.modal-window').count(), 0);
        assert.equal(await tile.evaluate(noOverflow), true, 'expanded tile overflows');
        await tile.screenshot({ path: resolve(shots, `tile-${width}.png`) });
      });
    }

    // ── chat ────────────────────────────────────────────────────────────────
    await page.evaluate(({ pid, sid, id }) => {
      agentHistory.push({ projectId: pid, sessionId: sid, projectName: 'x', task: 'index', status: 'idle', startedAt: new Date().toISOString() });
      agentStatusCache[sid] = { projectId: pid, status: 'idle', task: 'index', startedAt: new Date().toISOString(), claudeSessionId: 'native-job' };
      agentOutputBuffers[sid] = ['Rebuild the index.', `[background-job:${id}]`];
      activeAgentTab[pid] = sid;
      conversationsCache[pid] = [{ claude_session_id: 'native-job', mc_session_id: sid, character: null, status: 'idle', turns: 1, label: 'index', mtime: 1000 }];
      window.openProjectModal(pid);
      openConversation(pid, 'native-job', sid, true);   // 390px starts on the list
    }, { pid: PID, sid: SID, id: A });
    const modal = page.locator(`.modal-window[data-modal-id="${PID}"]`);
    const strip = modal.locator('.bg-strip');
    const row = strip.locator('background-job-row');
    const mount = modal.locator(`.background-job-mount[data-job-id="${A}"]`);
    const send = modal.locator('button[onclick^="sendFollowup"]:visible');
    await row.waitFor();

    await check('chat: one thin row, docked; the thread copy is hidden', async () => {
      assert.equal(await strip.count(), 1);
      assert.equal(await row.count(), 1);
      assert.equal(await row.getAttribute('data-view'), 'thin');
      assert.equal(await mount.isVisible(), false);
      const text = (await row.innerText()).replace(/\s+/g, ' ');
      assert.match(text, /rebuild_the_whole_search_index\.py.*1m \d\ds.*Running/);
      assert.doesNotMatch(text, /Log|Started/);
      const tall = (await row.boundingBox()).height;
      if (phone) assert.ok(tall >= 44 && tall <= 48, `thin row ${tall}px`);
      else assert.ok(tall <= 30, `thin row ${tall}px`);
      assert.equal(await strip.evaluate(noOverflow), true, 'strip overflows');
    });
    await check('chat: expand, collapse, survives a poll and a rebuild', async () => {
      for (const view of ['full', 'thin', 'full']) {
        await row.locator('.trf-toggle').click();
        await poll();
        await page.evaluate(pid => refreshModalById(pid), PID);
        await page.waitForTimeout(300);
        assert.equal(await strip.count(), 1, 'one strip after a rebuild');
        assert.equal(await row.getAttribute('data-view'), view);
      }
      const text = await row.innerText();
      assert.match(text, /python -u tools\/very\/deep\/path/);
      assert.match(text, /State\s+Running/);
      assert.match(text, /Started/);
      assert.match(text, /Elapsed/);
      assert.match(text, /Log\s+\/smoke\/jobs/);
      await row.locator('.trf-toggle').click();
    });
    await check('chat: the strip stays after 30 new lines and Send stays clickable', async () => {
      await page.evaluate(sid => {
        for (let i = 1; i <= 30; i++) appendAgentLine(sid, `Progress note ${i}: still working through the index.`);
      }, SID);
      await page.waitForTimeout(400);
      assert.equal(await strip.isVisible(), true);
      const [s, composer] = [await strip.boundingBox(), await modal.locator('.agent-chat-input').boundingBox()];
      assert.ok(s.y >= 0 && s.y + s.height <= composer.y + 12, `strip ${s.y}+${s.height} above composer ${composer.y}`);
      await modal.locator(`#agent-followup-${SID}`).fill('hello');   // a phone shows Send once there is text
      assert.equal(await send.count(), 1);
      assert.equal(await clickable(send), true, 'Send is on screen and not covered');
      await page.screenshot({ path: resolve(shots, `strip-${width}.png`) });
    });
    await check('chat: several things run: all visible on desktop, one counted line on a phone', async () => {
      rows = [job(A), job(B, { short: 'npm run build', command: 'npm run build', elapsed_seconds: 12 })];
      await poll();
      const count = strip.locator('.bg-strip-summary');
      if (phone) {
        assert.equal(await count.innerText().then(t => t.replace(/\s+/g, ' ').includes('2 things running in the background')), true);
        assert.equal(await row.first().isVisible(), false);
        assert.ok((await strip.boundingBox()).height <= 50, 'one line');
        await count.click();
        await poll();
        assert.equal(await row.nth(0).isVisible(), true, 'open state survives a poll');
      } else {
        assert.equal(await count.isVisible(), false);
      }
      assert.equal(await row.count(), 2);
      await row.nth(0).locator('.trf-toggle').click();
      await row.nth(1).locator('.trf-toggle').click();
      await page.waitForTimeout(400);
      // A phone with the keyboard open: half the height.
      if (phone) await page.setViewportSize({ width, height: 460 });
      await page.waitForTimeout(500);
      assert.equal(await clickable(send), true, 'Send stays clickable with both rows open');
      await page.screenshot({ path: resolve(shots, `strip-two-open-${width}.png`) });
      if (phone) await page.setViewportSize({ width, height });
      await row.nth(0).locator('.trf-toggle').click();
      await row.nth(1).locator('.trf-toggle').click();
      if (phone) await count.click();
    });
    await check('chat: ended jobs leave the strip and stay in the thread with their outcome', async () => {
      rows = [done(A, { state: 'failed', outcome: 'Failed (exit code 2)', exit_code: 2, elapsed_seconds: 100 })];
      await poll();
      assert.equal(await strip.count(), 0, 'strip clears');
      await mount.locator('background-job-row').waitFor();
      assert.match((await mount.innerText()).replace(/\s+/g, ' '), /1m 40s Failed \(exit 2\)/);
      rows = [done(A, { state: 'timeout', outcome: 'Timed out after 10 min and was stopped', elapsed_seconds: 600 })];
      await poll();
      assert.match(await mount.innerText(), /Timed out/);
      rows = [done(A, { state: 'finished', outcome: 'Finished (exit code 0)', exit_code: 0 })];
      await poll();
      assert.match(await mount.innerText(), /Finished/);
      assert.equal(await clickable(send), true);
    });
    await check('chat: after a server restart nothing shows as running', async () => {
      rows = [];
      await poll();
      assert.equal(await strip.count(), 0);
      assert.match(await mount.innerText(), /no record of it since the server restarted/);
    });
    await check('chat: a job running tests is one row, the test flow', async () => {
      rows = [];
      covered = [job(T, { short: 'node test-run-flow.mjs' })];
      flows = fx.flows.map(f => ({ ...f, job_id: T }));
      await page.evaluate(({ sid, id, ids }) => {
        appendAgentLine(sid, `[background-job:${id}]`);
        for (const run of ids) appendAgentLine(sid, `[test-run:${run}]`);
      }, { sid: SID, id: T, ids: fx.ids.slice(0, 3) });
      await poll();
      await strip.locator('test-run-flow').waitFor();
      await page.waitForTimeout(1500);
      assert.equal(await strip.locator('test-run-flow').count(), 1);
      assert.equal(await strip.locator('background-job-row').count(), 0, 'no job row beside the flow');
      assert.equal(await modal.locator('test-run-flow:visible').count(), 1, 'one flow row on screen');
      // The covered job's own chat line stays empty.
      assert.equal(await modal.locator(`.background-job-mount[data-job-id="${T}"] background-job-row`).count(), 0);
    });
    await check('chat: the finished flow stays in the thread', async () => {
      covered = [done(T, { state: 'finished', outcome: 'Finished (exit code 0)', exit_code: 0 })];
      flows = fx.finished.flows.map(f => ({ ...f, job_id: T }));
      await page.waitForFunction(() => !document.querySelector('.bg-strip'), null, { timeout: 20000 });
      assert.equal(await modal.locator('test-run-flow:visible').count(), 1);
    });

    // ── Floor ───────────────────────────────────────────────────────────────
    rows = [job(A)]; covered = []; flows = [];
    await poll();
    await page.evaluate(pid => { closeModalById(pid); window.openFloor(); }, PID);
    const fig = page.locator('.fl-fig');
    await fig.locator('.bg-line').waitFor();
    await check('Floor: the figure is working on a background job, one thin line', async () => {
      assert.equal(await fig.locator('.fl-act').innerText(), 'Running a background job');
      const toggle = fig.locator('.fl-flow-toggle');
      assert.equal(await toggle.getAttribute('aria-expanded'), 'false');
      const tall = (await fig.locator('.bg-lines').boundingBox()).height;
      if (phone) assert.ok(tall >= 44 && tall <= 48, `thin Floor line ${tall}px`);
      else assert.ok(tall <= 30, `thin Floor line ${tall}px`);
      assert.equal(await fig.evaluate(noOverflow), true);
      await page.locator(`[data-fl-room="${PID}"]`).screenshot({ path: resolve(shots, `floor-thin-${width}.png`) });
    });
    await check('Floor: expand, collapse, survives a repaint, opens no chat', async () => {
      const toggle = fig.locator('.fl-flow-toggle');
      for (const open of ['true', 'false', 'true']) {
        await toggle.click();
        await page.evaluate(() => window.refreshFloor());
        assert.equal(await toggle.getAttribute('aria-expanded'), open);
      }
      assert.match(await fig.locator('.fl-flow-body').innerText(), /Log: \/smoke\/jobs/);
      assert.equal(await page.locator(`.modal-window[data-modal-id="${PID}"]`).count(), 0, 'no chat opened');
      assert.equal(await fig.evaluate(noOverflow), true);
      await page.locator(`[data-fl-room="${PID}"]`).screenshot({ path: resolve(shots, `floor-${width}.png`) });
    });
    assert.ok(reads > 0);
    assert.deepEqual(errors.filter(m => !/cdn\.jsdelivr\.net/.test(m)), []);
    console.log(`PASS ${width}px no page errors`);
    await page.close();
  }
  console.log('ALL PASS (background job rows, 1440 and 390)');
} finally {
  await browser.close();
}
