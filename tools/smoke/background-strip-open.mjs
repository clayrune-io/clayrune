#!/usr/bin/env node
// MC-1236 follow-up (Ron, 2026-12-08): tapping a row in the docked strip left it
// one line tall with an inner scrollbar, because the strip was the only item the
// chat column could squeeze. This measures what is on SCREEN (innerText passed
// while the detail was clipped): an expanded row opens the strip to its content,
// up to the CSS cap; the thread gives up exactly that much; Send stays on
// screen; collapsing returns to one line. Both chat layouts: flex three-pane
// (>960px) and the explicit-height one sizeAgentChat drives (<=960px).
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
const PID = projects[0].id, SID = 'strip_sid', ORIGIN = 'http://strip-open.smoke';
projects[0].project_path = '/smoke/strip';
const made = spawnSync(process.env.PYTHON || 'python',
  [resolve(here, '_test_run_flow_fixture.py'), PID, SID], { cwd: root, encoding: 'utf8', timeout: 30000, maxBuffer: 1e7 });
if (made.status !== 0) throw new Error(`fixture failed: ${made.error || made.stderr}`);
const fx = JSON.parse(made.stdout);
const shots = resolve(root, '_scratch/strip-open');
mkdirSync(shots, { recursive: true });

const A = 'a'.repeat(32), T = 'c'.repeat(32);
const job = (id, over = {}) => ({
  job_id: id, project_id: PID, session_id: SID, short: 'Program bash.exe run-rest.sh',
  command: 'cd /smoke/strip && bash.exe run-rest.sh --all --verbose', state: 'running', outcome: 'Running',
  exit_code: null, started_at: Date.now() / 1000 - 250, finished_at: null, elapsed_seconds: 250,
  log_path: '/smoke/strip/data/agent_job_logs/a.log', recent: true, ...over,
});

const LAYOUTS = [
  { name: '1440-3pane', width: 1440, height: 900, three: true },
  { name: '1440-split', width: 1440, height: 900, three: true, split: true },
  { name: '900-explicit', width: 900, height: 800, three: false },
  { name: '390-phone', width: 390, height: 844, three: false, touch: true },
  // A multi-line draft: a composer over 80px leaves sizeAgentChat no slack the
  // strip could creep open into (a one-line composer hid the bug at <=960px).
  { name: '900-draft', width: 900, height: 800, three: false, draft: true },
  { name: '390-phone-draft', width: 390, height: 844, three: false, touch: true, draft: true },
];
// background-strip.css: min(32vh, 280px) above 960px, 30dvh at or below it.
const cap = l => (l.width > 960 ? Math.min(0.32 * l.height, 280) : 0.30 * l.height);

const failures = [];
const browser = await chromium.launch();
try {
  for (const layout of LAYOUTS) {
    const { name, width, height, three, touch, draft, split } = layout;
    const page = await browser.newPage({ viewport: { width, height }, hasTouch: !!touch });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
    let rows = [], covered = [], flows = [];
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
      if (url.origin !== ORIGIN) return route.abort();
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (assets[url.pathname]) {
        const [contentType, body] = assets[url.pathname];
        return route.fulfill({ contentType, body });
      }
      if (url.pathname === '/api/projects') return json(projects);
      if (url.pathname === '/api/config') return json({});
      if (url.pathname === '/api/characters') return json([]);
      if (url.pathname === '/api/background-jobs') return json({ jobs: rows, covered, now: Date.now() / 1000 });
      if (url.pathname === `/api/project/${PID}/test-runs`) return json({ runs: flows.length ? fx.runs : [], flows });
      return route.abort();
    });
    await page.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(({ pid, sid, split }) => {
      if (split) {   // a second conversation pinned beside the first
        const two = `${sid}_two`;
        agentHistory.push({ projectId: pid, sessionId: two, projectName: 'x', task: 'beside', status: 'idle', startedAt: new Date().toISOString() });
        agentStatusCache[two] = { projectId: pid, status: 'idle', task: 'beside', startedAt: new Date().toISOString(), claudeSessionId: 'native-two' };
        agentOutputBuffers[two] = ['The other chat.'];
        splitAgentTab[pid] = two;
      }
      agentHistory.push({ projectId: pid, sessionId: sid, projectName: 'x', task: 'strip', status: 'idle', startedAt: new Date().toISOString() });
      agentStatusCache[sid] = { projectId: pid, status: 'idle', task: 'strip', startedAt: new Date().toISOString(), claudeSessionId: 'native-strip' };
      // A long thread: that is what squeezes the strip in a flex column.
      agentOutputBuffers[sid] = ['Run the rest.', ...Array.from({ length: 80 },
        (_, i) => `Progress note ${i + 1}: still working through the remaining scripts.`)];
      activeAgentTab[pid] = sid;
      conversationsCache[pid] = [{ claude_session_id: 'native-strip', mc_session_id: sid, character: null, status: 'idle', turns: 1, label: 'strip', mtime: 1000 }];
      window.openProjectModal(pid);
      openConversation(pid, 'native-strip', sid, true);
    }, { pid: PID, sid: SID, split: !!split });

    const modal = page.locator(`.modal-window[data-modal-id="${PID}"]`);
    const strip = modal.locator('.bg-strip');
    await modal.locator(`#agent-output-${SID}`).waitFor();
    assert.equal(await modal.locator('.agent-main.split').count(), split ? 1 : 0, `${name}: split`);
    assert.equal(await modal.locator('.agent-panel.agent-3pane').count(), three ? 1 : 0, `${name}: layout`);
    // A phone shows Send once there is text.
    await modal.locator(`#agent-followup-${SID}`).fill(draft ? ['one', 'two', 'three', 'four', 'five'].join(String.fromCharCode(10)) : 'hello');

    const settle = async () => {
      for (let i = 0; i < 2; i++) await page.evaluate(() => window.BackgroundJobs.refresh());
      await page.waitForTimeout(700);
    };
    const measure = () => page.evaluate(({ pid, sid }) => {
      const win = document.querySelector(`.modal-window[data-modal-id="${pid}"]`);
      const s = win.querySelector('.bg-strip');
      const chat = s.closest('.agent-chat').getBoundingClientRect();
      const composer = win.querySelector('.agent-chat-input').getBoundingClientRect();
      const send = [...win.querySelectorAll('button[onclick^="sendFollowup"]')].find(b => b.offsetParent);
      const r = send.getBoundingClientRect();
      return {
        strip: s.offsetHeight, inner: s.clientHeight, scroll: s.scrollHeight,
        thread: document.getElementById(`agent-output-${sid}`).offsetHeight,
        fromBottom: (o => o.scrollHeight - o.scrollTop - o.clientHeight)(document.getElementById(`agent-output-${sid}`)),
        composerOver: Math.max(0, composer.bottom - Math.min(chat.bottom, window.innerHeight)),
        sendOk: r.bottom <= window.innerHeight && send.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)),
      };
    }, { pid: PID, sid: SID });
    // Is this part of the row actually on screen inside the strip's visible box?
    const onScreen = async locator => {
      await locator.scrollIntoViewIfNeeded();
      return locator.evaluate(node => {
        const box = node.closest('.bg-strip').getBoundingClientRect();
        const r = node.getBoundingClientRect();
        const hit = document.elementFromPoint(r.x + Math.min(r.width / 2, 20), r.y + r.height / 2);
        return r.height > 0 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1 && node.contains(hit);
      });
    };

    const expandAndCollapse = async (kind, row, details) => {
      await modal.locator(`#agent-output-${SID}`).evaluate(o => { o.scrollTop = o.scrollHeight; });
      const thin = await measure();
      const oneLine = touch || width <= 960 ? 50 : 38;
      assert.ok(thin.strip <= oneLine, `${kind}: thin strip is ${thin.strip}px`);
      await row.locator('.trf-toggle').click();
      await settle();
      const full = await measure();
      await page.screenshot({ path: resolve(shots, `${kind}-open-${name}.png`) });
      console.log(`     ${name} ${kind}: strip ${thin.strip} -> ${full.strip}px (content ${full.scroll}, cap ${Math.round(cap(layout))}), thread ${thin.thread} -> ${full.thread}px`);
      const want = Math.min(full.scroll + (full.strip - full.inner), cap(layout));
      assert.ok(Math.abs(full.strip - want) <= 2, `${kind}: expanded strip is ${full.strip}px, wanted ${Math.round(want)}`);
      assert.ok(Math.abs((thin.thread - full.thread) - (full.strip - thin.strip)) <= 4,
        `${kind}: thread gave ${thin.thread - full.thread}px for ${full.strip - thin.strip}px of strip`);
      assert.ok(full.fromBottom <= 8, `${kind}: a thread read at the bottom is now ${full.fromBottom}px above it`);
      assert.equal(full.composerOver, 0, `${kind}: composer clipped by ${full.composerOver}px`);
      assert.equal(full.sendOk, true, `${kind}: Send is on screen and not covered`);
      for (const [label, node] of details) assert.equal(await onScreen(node), true, `${kind}: ${label} is not reachable`);
      // A narrow pane once squeezed the open title to one letter a line (Ron, 2026-12-08).
      const titleW = await row.locator('.trf-title').evaluate(t => t.getBoundingClientRect().width);
      assert.ok(titleW >= 120, `${kind}: open title is only ${Math.round(titleW)}px wide`);
      await strip.evaluate(s => { s.scrollTop = 0; });
      await row.locator('.trf-toggle').click();
      await settle();
      const back = await measure();
      assert.ok(Math.abs(back.strip - thin.strip) <= 2, `${kind}: collapsed strip is ${back.strip}px, was ${thin.strip}`);
      assert.ok(Math.abs(back.thread - thin.thread) <= 4, `${kind}: thread is ${back.thread}px, was ${thin.thread}`);
      assert.equal(back.sendOk, true, `${kind}: Send after collapse`);
      await page.screenshot({ path: resolve(shots, `${kind}-collapsed-${name}.png`) });
    };
    const check = async (kind, fn) => {
      try { await fn(); console.log(`PASS ${name} ${kind}`); }
      catch (e) { failures.push(`${name} ${kind}: ${e.message.split('\n')[0]}`); console.log(`FAIL ${name} ${kind}: ${e.message.split('\n')[0]}`); }
    };

    await check('job row', async () => {
      rows = [job(A)];
      await settle();
      const row = strip.locator('background-job-row');
      await row.waitFor();
      await settle();
      await expandAndCollapse('job', row, [
        ['command', row.locator('.bjr-command')],
        ['start time', row.locator('.bjr-value').nth(1)],
        ['log path', row.locator('.bjr-value').nth(3)],
      ]);
    });
    await check('test-flow row', async () => {
      rows = []; covered = [job(T)]; flows = fx.flows.map(f => ({ ...f, job_id: T }));
      await settle();
      const row = strip.locator('test-run-flow');
      await row.waitFor();
      await settle();
      await expandAndCollapse('flow', row, [
        ['progress line', row.locator('.trf-line')],
        ['elapsed', row.locator('.trf-meta')],
        ['script list toggle', row.locator('.trf-units-head')],
      ]);
    });
    await check('rows past the cap', async () => {
      rows = [job(A)];
      await settle();
      const flow = strip.locator('test-run-flow'), other = strip.locator('background-job-row');
      await other.waitFor({ state: 'attached' });
      const summary = strip.locator('.bg-strip-summary');   // a phone folds two rows into one line
      if (await summary.isVisible()) { await summary.click(); await settle(); }
      await other.locator('.trf-toggle').click();
      await flow.locator('.trf-toggle').click();
      await settle();
      await flow.locator('.trf-units-head').click();
      await settle();
      const full = await measure();
      await page.screenshot({ path: resolve(shots, `capped-${name}.png`) });
      assert.ok(Math.abs(full.strip - cap(layout)) <= 2, `capped strip is ${full.strip}px, cap ${Math.round(cap(layout))}`);
      assert.ok(full.scroll > full.inner, 'it scrolls inside the cap');
      assert.equal(full.composerOver, 0, `composer clipped by ${full.composerOver}px`);
      assert.equal(full.sendOk, true, 'Send');
      assert.equal(await onScreen(other.locator('.bjr-value').nth(3)), true, 'log path reachable by scrolling');
      if (!touch) return;
      await page.setViewportSize({ width, height: 440 });   // keyboard open
      await settle();
      const small = await measure();
      await page.screenshot({ path: resolve(shots, `keyboard-${name}.png`) });
      assert.equal(small.composerOver, 0, `keyboard open: composer clipped by ${small.composerOver}px`);
      assert.equal(small.sendOk, true, 'keyboard open: Send');
    });
    assert.deepEqual(errors.filter(m => !/cdn\.jsdelivr\.net/.test(m)), []);
    await page.close();
  }
} finally {
  await browser.close();
}
if (failures.length) { console.error(`${failures.length} FAILED`); process.exit(1); }
console.log('ALL PASS (background strip opens, every layout)');
