#!/usr/bin/env node
/**
 * The "Run a workflow" lesson ('workflow-run-v1',
 * static/js/learn-lessons/workflow-run.js + static/js/learn-practice-workflow-run.js),
 * end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network). The
 * fixture server owns a real project, a real workflow, a real run of it and a
 * real schedule; every request that reaches it is recorded, so "practice never
 * touches the server" is asserted against what actually arrived. No model runs,
 * nothing is mailed, and no live server is contacted.
 *
 * Covered:
 *   - each step advances only on evidence from the canvas model and the
 *     practice store
 *   - the practice run follows the server's rules: order, waiting, the branch
 *     not taken is skipped, text moves only through a slot, refused answers
 *   - zero requests for workflows, runs or schedules reach the server, and the
 *     real ones are unchanged and never drawn during practice
 *   - after Leave no practice poll or timer keeps running
 *   - an unsaved real canvas comes back as it was
 *   - desktop 1440, 960 with the keyboard only, 390 touch, reduced motion,
 *     no provider signed in, reload in the middle of a run
 *
 * RUN
 *   cd tools/smoke && node learn-workflow-run.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-workflow-run.mjs 1 3    only those sections
 * Screenshots go to MC_SMOKE_SHOT_DIR if set, else are skipped.
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { AsyncLocalStorage } from 'node:async_hooks';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';
import { watchPhoneFit, checkPhoneFit } from './_learn-phone-fit.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const CLAYDO_IDLE = readFileSync(resolve(REPO_ROOT, 'assets', 'claydo-idle.webp'));
const STATIC = loadStaticJsCss(REPO_ROOT);
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const LESSON = 'workflow-run-v1';
const PID = 'learn_practice';

const REAL_PROJECT = {
  id: 'real_home', name: 'Real Home', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '', blocked: false,
  blocked_reason: null, activity_log: [], backlog: [], project_path: '/smoke/real_home',
  last_updated: '2026-09-09T00:00:00Z', last_updated_relative: 'today', last_completed: null,
  live_agent: null, display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3, distiller_max_topics_per_session: 3,
  distiller_max_preferences_per_session: 3, distiller_max_explorations_per_session: 3,
  distiller_min_turns: 5, distiller_skip_errors: true, roster: [],
};
const REAL_WORKFLOW = {
  id: 'wf-real-1', name: 'Real nightly', enabled: true, format: 2,
  trigger: { type: 'schedule', entry: ['real-step'] },
  nodes: [{ name: 'real-step', type: 'approval', options: ['approve', 'reject'] }], edges: [],
};
const REAL_RUN = {
  id: 'run-real-1', workflow_id: 'wf-real-1', status: 'waiting', definition: REAL_WORKFLOW,
  trigger: { type: 'manual', fired_at: '2026-09-09T00:00:00Z' }, created: '2026-09-09T00:00:00Z',
  steps: { 'real-step': { status: 'waiting', output: '', result: {}, error: null, chosen_when: null } },
};
const REAL_SCHEDULE = {
  id: 'sch-real-1', workflow_id: 'wf-real-1', enabled: true, schedule_type: 'daily', time: '03:00',
  project_id: '', project_name: '', task: '', next_run: '2026-09-10T03:00:00Z',
  workflow_display: { id: 'wf-real-1', name: 'Real nightly', enabled: true, missing: false },
};

// ── Reporting: buffered per section, so parallel sections stay readable ──────
const RUN = new AsyncLocalStorage();
let bad = 0, total = 0;
const line = (l) => { const s = RUN.getStore(); if (s) s.out.push(l); else console.log(l); };
const ok = (m) => { total++; line('  ✓ ' + m); };
const fail = (m) => { total++; bad++; line('  ✗ ' + m); };
const check = (cond, pass, detail) => (cond ? ok(pass) : fail(detail ? pass + ': ' + detail : pass));

// ── Page factory ─────────────────────────────────────────────────────────────
async function newPage(browser, { width = 1440, height = 900, touch = false, reducedMotion = false } = {}) {
  const ctx = await browser.newContext({
    viewport: { width, height }, hasTouch: touch, isMobile: touch,
    reducedMotion: reducedMotion ? 'reduce' : 'no-preference',
  });
  const server = { calls: [], workflows: [REAL_WORKFLOW], schedules: [REAL_SCHEDULE], runs: [REAL_RUN], aborted: [] };
  const pageErrors = [];
  ctx.on('page', (p) => {
    p.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
    p.on('dialog', (d) => { pageErrors.push('native dialog: ' + d.message()); d.dismiss(); });
  });
  await ctx.addInitScript(() => {
    if (location.protocol !== 'http:') return;
    if (!sessionStorage.getItem('__lrn_seeded')) { sessionStorage.setItem('__lrn_seeded', '1'); localStorage.setItem('walkthrough_done', '1'); }
  });
  await ctx.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/assets/claydo-idle.webp') return route.fulfill({ status: 200, contentType: 'image/webp', body: CLAYDO_IDLE });
    server.calls.push({ method: req.method(), path, body: req.postData() || '' });
    const json = (o, s = 200) => route.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
    if (path === '/api/projects') return json([REAL_PROJECT]);
    if (path === '/api/config') return json({});
    if (path === '/api/workflows' && req.method() === 'GET') return json(server.workflows);
    if (path === '/api/workflows/wf-real-1/runs') return json(server.runs);
    if (path === '/api/workflows' && req.method() === 'POST') { server.workflows.push(JSON.parse(req.postData() || '{}')); return json({ ok: true, workflow: { id: 'x' } }); }
    if (path === '/api/schedules' && req.method() === 'GET') return json(server.schedules);
    if (path === '/api/characters') return json([]);
    if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: { rooms: 0, figures: 0, quiet: 0, bench: 0 }, activity_states: false, poll_seconds: 5 });
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/agent/providers') return json({ providers: [{ name: 'claude', display_name: 'Claude', installed: false, models: [] }] });
    if (path === '/api/agent/claude/auth-status') return json({ ok: false, reason: 'not_logged_in' });
    if (path === '/api/project/real_home/agent/status') return json({ sessions: [] });
    if (path === '/api/project/real_home/conversations') return json([]);
    if (path === '/api/project/real_home/agent/log') return json([]);
    if (path === '/api/project/real_home/backlog') return json([]);
    if (path === '/api/background-jobs') return json({ jobs: [], covered: [], now: Date.now() / 1000 });
    server.aborted.push(path);
    return route.abort();
  });
  const page = await ctx.newPage();
  await watchPhoneFit(page);
  return { ctx, page, server, pageErrors };
}

async function boot(h) {
  await h.page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await h.page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
}

const realErrors = (h) => h.pageErrors.filter((e) => !/Failed to fetch dynamically imported module|aborted|net::ERR|EventSource/i.test(e));
const noErrors = (h) => check(realErrors(h).length === 0, 'no uncaught page errors', realErrors(h).join(' | '));
const serverWrites = (h, from = 0) => h.server.calls.slice(from).filter((c) => c.method !== 'GET' && c.method !== 'HEAD');
const wfCalls = (h, from = 0) => h.server.calls.slice(from).filter((c) => /^\/api\/(workflows|workflow-runs|schedules|schedule)(\/|$)/.test(c.path));
const sentinel = (h) => JSON.stringify([h.server.workflows, h.server.schedules, h.server.runs]);
const state = (page) => page.evaluate(() => window.LearnEngine.state);
const bubbleText = (page) => page.evaluate(() => (document.getElementById('lrn-bubble') || {}).innerText || '');
const runs = (page) => page.evaluate(() => window.LearnPractice.workflowRun.runs());
const schedules = (page) => page.evaluate(() => window.LearnPractice.workflowRun.schedules());
async function waitStep(page, step, phase = 'active', timeout = 15000) {
  try {
    await page.waitForFunction(([s, p]) => { const st = window.LearnEngine.state; return st && st.step === s && st.phase === p; }, [step, phase], { timeout });
  } catch (e) {
    const now = { state: await state(page), bubble: await bubbleText(page) };
    throw new Error(`waiting for step ${step + 1}/${phase}: lesson is at ${JSON.stringify(now.state)} bubble=${JSON.stringify(now.bubble)}`);
  }
}
const completed = (page) => page.waitForFunction(() => window.LearnEngine.state && window.LearnEngine.state.phase === 'completed', null, { timeout: 15000 });
async function shoot(page, name) {
  if (!SHOT_DIR) return;
  await page.waitForTimeout(900); // let the hand and the card settle
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-workflow-run-${name}.png`) });
}
const stays = async (page, step, why, ms = 900) => {
  await page.waitForTimeout(ms);
  const s = await state(page);
  check(s.step === step && s.phase === 'active', why, `at ${JSON.stringify(s)}`);
};

// mode: click | tap | keyboard. Every action goes through a real control.
function hands(page, mode) {
  const press = async (sel) => {
    const el = page.locator(sel).first();
    await el.waitFor({ state: 'visible', timeout: 8000 });
    if (mode === 'keyboard') { await el.focus(); await page.keyboard.press('Enter'); }
    else if (mode === 'tap') await el.tap();
    else await el.click();
  };
  const fill = async (sel, text) => {
    const el = page.locator(sel).first();
    await el.waitFor({ state: 'visible', timeout: 8000 });
    if (mode === 'keyboard') { await el.focus(); await page.keyboard.type(text); }
    else await el.fill(text);
  };
  return { press, fill };
}

const PLUS = '.wfb-trigger-box .wfb-port-plus';
const CLOSE = '#wfb-inspector .wfb-inspector-close';
const APPROVAL_ROW = '#wfb-port-popover .wfb-popover-row[onclick*="approval"]';
const answerBtn = (choice) => `#wfb-live-run-slot .wfrp-option[data-choice="${choice}"]`;
const stepRow = (i) => `#wfb-live-run-slot .wfrp-last details:nth-of-type(${i}) > summary`;

// The seven actions. `keys` uses the lesson's own buttons where a port cannot be
// reached by keyboard; `at(i)` runs while step i is on screen, before acting.
async function play(page, mode, { from = 0, upTo = 7, choice = 'approve', at = async () => {}, popover = async () => {} } = {}) {
  const { press, fill } = hands(page, mode);
  const fallback = () => press('#lrn-bubble [data-lrn="fallback"]');
  const actions = [
    async () => {
      if (!(await page.$('#wfb-canvas-viewport'))) await press(`#wfb-clayrune-section-${PID} .wfb-tab-new`);
      await page.locator(PLUS).waitFor({ timeout: 8000 });
      if (mode === 'keyboard') await fallback();
      else { await press(PLUS); await press('#wfb-port-popover .wfb-popover-person'); }
      if (!(await page.$('#wfb-inspector.wfb-inspector-open'))) await press('.wfb-node .wfb-node-head');
      await fill('#wfb-inspector .wfb-prompt', 'List two things to fix today.');
      await press(CLOSE);
    },
    async () => {
      if (mode === 'keyboard') await fallback();
      else { await press('.wfb-node .wfb-port-plus'); await press(APPROVAL_ROW); }
    },
    async () => {
      if (await page.$('#wfb-inspector.wfb-inspector-open')) await press(CLOSE);
      await fill('#wfb-name', 'Morning check');
      await press('.wfb-toolbar .btn-sched-save');
    },
    async () => press('.wfb-toolbar button[onclick="_wfRunNow()"]'),
    async () => press(answerBtn(choice)),
    async () => press(stepRow(1)),
    async () => {
      if (mode === 'keyboard') await fallback();
      else await press('.wfb-trigger-box .wfb-trigger-box-head');
      // A checkbox toggles on Space, not Enter.
      const box = '#wfb-trigger-popover input[type="checkbox"]';
      if (mode === 'keyboard') { await page.focus(box); await page.keyboard.press('Space'); }
      else await press(box);
      await popover();
      await press('.wfb-toolbar .btn-sched-save');
    },
  ];
  for (let i = from; i < upTo; i++) {
    await waitStep(page, i);
    if (i === 4) await page.locator(answerBtn('approve')).waitFor({ timeout: 15000 });
    await at(i);
    await actions[i]();
  }
}

const start = async (page) => {
  await page.evaluate((id) => LearnEngine.start(id, 'test'), LESSON);
  await waitStep(page, 0);
};
const leave = (page) => page.evaluate(() => LearnEngine.leave());
const COPY = [];
const collect = async (page) => COPY.push(await bubbleText(page));

// ── Sections ─────────────────────────────────────────────────────────────────
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('1', 'Desktop 1440: full run, evidence only, isolation, cleanup', async (browser) => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  const before = sentinel(h);

  await page.evaluate(() => openLearn());
  const cards = await page.evaluate(() => Array.from(document.querySelectorAll('#lrn-hub-body .lrn-card[data-lesson]')).map((c) => ({ id: c.dataset.lesson, text: c.innerText })));
  const ids = cards.map((c) => c.id);
  check(ids.indexOf(LESSON) === ids.indexOf('workflows-v1') + 1, 'the hub lists "Run a workflow" right after "Workflows"', ids.join(','));
  const card = cards.find((c) => c.id === LESSON) || { text: '' };
  check(/Run a workflow/.test(card.text) && /7 actions · Practice only/.test(card.text), 'its card carries the title and metadata', card.text);
  COPY.push(card.text);
  await page.evaluate(() => closeHub());

  const from = h.server.calls.length;
  await start(page);
  const real = () => page.evaluate(() => /Real nightly|run-real-1|real-step|Real Home/.test(document.body.innerText));
  let sawReal = false;
  await play(page, 'click', {
    at: async (i) => {
      await collect(page);
      sawReal = sawReal || (await real());
      await shoot(page, `1440-step${i + 1}`);
      if (i === 0) {
        await stays(page, 0, 'waiting advances nothing');
        await page.click('#lrn-bubble [data-lrn="hint"]');
        await collect(page);
        await stays(page, 0, 'Hint advances nothing', 300);
      }
      if (i === 1) {
        check(/does not copy text/.test(await bubbleText(page)), 'step 2 says what a line does and does not do');
      }
      if (i === 2) {
        check((await page.evaluate(() => LearnPractice.workflows().length)) === 0, 'nothing is saved before Create');
      }
      if (i === 3) check((await runs(page)).length === 0, 'no run exists before Run now');
      if (i === 4) {
        const panel = await page.locator('#wfb-live-run-slot .wfrp-approval').innerText();
        check(/Practice text\. No model ran\./.test(panel) && /List two things to fix today\./.test(panel), 'the approval panel shows the practice text the step produced', panel);
        check(/approve/.test(panel) && /reject/.test(panel), 'both answers are offered');
        await stays(page, 4, 'reading does not answer for the user');
        check((await runs(page))[0].status === 'waiting', 'the run waits at the gate');
      }
      if (i === 5) {
        // The other row is the user's own answer: it does not count as reading.
        await page.click(stepRow(2));
        await stays(page, 5, 'opening the approval row does not finish the step');
        check(/That row is your answer/.test(await bubbleText(page)), 'and the card says which row to open', await bubbleText(page));
        await collect(page);
        await page.click(stepRow(2));
      }
      if (i === 6) {
        await page.click('.wfb-trigger-box .wfb-trigger-box-head');
        await page.click('#wfb-trigger-popover input[type="checkbox"]');
        await stays(page, 6, 'ticking the schedule without saving does not count');
        await shoot(page, '1440-step7-trigger');
        check((await schedules(page)).length === 0, 'no schedule exists before Update');
        await page.keyboard.press('Escape');
        await page.click('.wfb-trigger-box .wfb-trigger-box-head');
      }
    },
    upTo: 6,
  });
  await waitStep(page, 6);
  await shoot(page, '1440-step7');
  check(/Press Trigger/.test(await bubbleText(page)), 'step 7 is about the schedule');
  await collect(page);
  await page.click('.wfb-trigger-box .wfb-trigger-box-head');
  await page.click('#wfb-trigger-popover input[type="checkbox"]');
  await stays(page, 6, 'ticking the schedule without saving does not count');
  check((await schedules(page)).length === 0, 'no schedule exists before Update');
  await shoot(page, '1440-step7-trigger');
  await page.click('.wfb-toolbar .btn-sched-save');
  await completed(page);
  await collect(page);
  await shoot(page, '1440-done');

  const [run] = await runs(page);
  const gate = run.definition.nodes.find((n) => n.type === 'approval');
  check(run.status === 'completed' && run.steps[gate.name].chosen_when === 'approve', 'the practice run finished with the recorded answer');
  const sched = await schedules(page);
  check(sched.length === 1 && sched[0].schedule_type === 'daily' && !!sched[0].next_run, 'saving the trigger created one practice schedule', JSON.stringify(sched));

  // Where it shows: the Scheduler lists only the practice item.
  await page.evaluate(() => { if (typeof openScheduler === 'function') openScheduler(); });
  await page.waitForTimeout(800);
  await shoot(page, '1440-scheduler');
  const sc = await page.evaluate(() => document.body.innerText);
  check(!/Real nightly/.test(sc), 'the Scheduler draws no real schedule during practice');
  check(!sawReal, 'no real workflow, run or project was drawn during the lesson');

  // The 30 s timing report (project-open-timing.js), sent by hand so the check
  // does not depend on how long the lesson took.
  const timingReport = () => page.evaluate(() => fetch('/api/project-open-timing', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ device_id: 'x', project_id: 'learn_practice' }),
  }).then((r) => r.status));
  await timingReport();
  check(!(await page.evaluate(() => LearnPractice.refused)).some((r) => r.path === '/api/project-open-timing'),
    'the page-timing report shows no toast in practice');

  check(serverWrites(h, from).length === 0, 'zero server writes', JSON.stringify(serverWrites(h, from)));
  check(wfCalls(h, from).length === 0, 'zero workflow, run or schedule requests reached the server', JSON.stringify(wfCalls(h, from)));
  check(sentinel(h) === before, 'the real workflow, run and schedule are unchanged');

  await leave(page);
  await page.waitForFunction(() => !document.querySelector('#projects-col .card[data-id="learn_practice"]') && !!document.querySelector('#projects-col .card[data-id="real_home"]'), null, { timeout: 5000 });
  ok('the real dashboard is back');
  check(await page.evaluate(() => window._wfLearn.state() === null && !document.getElementById('wfb-port-popover') && !document.getElementById('wfb-trigger-popover')), 'no practice canvas or popover is left');
  const after = h.server.calls.length;
  await timingReport();
  check(!h.server.calls.slice(after).some((c) => c.path === '/api/project-open-timing'),
    'a practice timing report sent after Leave stays off the server');
  await page.waitForTimeout(4600);
  const polls = h.server.calls.slice(after).filter((c) => /workflow|learn/.test(c.path));
  check(polls.length === 0, 'no practice poll keeps running after Leave', JSON.stringify(polls));
  noErrors(h);
  await h.ctx.close();
});

section('2', '960, keyboard only', async (browser) => {
  const h = await newPage(browser, { width: 960, height: 800 });
  const { page } = h;
  await boot(h);
  const before = sentinel(h), from = h.server.calls.length;
  await start(page);
  await play(page, 'keyboard', { at: async (i) => { await shoot(page, `960-step${i + 1}`); } });
  await completed(page);
  ok('all seven steps finish with the keyboard alone');
  await shoot(page, '960-done');
  check(serverWrites(h, from).length === 0 && wfCalls(h, from).length === 0 && sentinel(h) === before, 'zero writes, zero workflow requests, real records unchanged');
  await leave(page);
  noErrors(h);
  await h.ctx.close();
});

section('3', '390 touch', async (browser) => {
  const h = await newPage(browser, { width: 390, height: 844, touch: true });
  const { page } = h;
  await boot(h);
  const before = sentinel(h), from = h.server.calls.length;
  await start(page);
  await play(page, 'tap', {
    at: async (i) => { await shoot(page, `390-step${i + 1}`); await page.waitForTimeout(700); },
    popover: async () => {
      await page.waitForTimeout(1500); await shoot(page, '390-step7-trigger');
    },
  });
  await completed(page);
  ok('all seven steps finish by tapping');
  await shoot(page, '390-done');
  await checkPhoneFit(page, check, 7);
  check((await page.evaluate(() => LearnPractice.refused.length)) === 0, 'no refused write, so no stray "Practice only" toast', JSON.stringify(await page.evaluate(() => LearnPractice.refused)));
  check(serverWrites(h, from).length === 0 && wfCalls(h, from).length === 0 && sentinel(h) === before, 'zero writes, zero workflow requests, real records unchanged');
  await leave(page);
  noErrors(h);
  await h.ctx.close();
});

section('4', 'Reload in the middle of a run resumes it', async (browser) => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  const from = h.server.calls.length;
  await start(page);
  await play(page, 'click', { upTo: 4 });
  await waitStep(page, 4);
  const [run] = await runs(page);
  // The reloaded dashboard is the real app until the lesson starts again, so
  // its own reads are not practice traffic: count only what follows Start.
  const leaked = [];
  let since = from;
  const note = () => leaked.push(...serverWrites(h, since), ...wfCalls(h, since));
  const reopen = async () => {
    note();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => openLearn());
    await page.waitForTimeout(500);
    since = h.server.calls.length;
    await page.click(`#lrn-hub-body [data-lesson="${LESSON}"] .lrn-card-go`);
  };
  await reopen();
  await waitStep(page, 4);
  await page.locator(answerBtn('approve')).waitFor({ timeout: 15000 });
  const again = await runs(page);
  check(again.length === 1 && again[0].id === run.id && again[0].status === 'waiting', 'the same run is waiting at the gate after a reload', JSON.stringify(again.map((r) => [r.id, r.status])));
  await play(page, 'click', { from: 4, upTo: 5 });
  await waitStep(page, 5);
  await reopen();
  await waitStep(page, 5);
  check((await runs(page))[0].status === 'completed', 'the finished run survives a reload');
  await play(page, 'click', { from: 5 });
  await completed(page);
  ok('the lesson finishes after two reloads');
  note();
  check(leaked.length === 0, 'zero writes and zero workflow requests across reloads', JSON.stringify(leaked));
  await leave(page);
  noErrors(h);
  await h.ctx.close();
});

section('5', 'Reject, the server rules, and refused answers', async (browser) => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  const from = h.server.calls.length;
  await start(page);
  await play(page, 'click', { upTo: 4 });
  await waitStep(page, 4);
  await page.locator(answerBtn('reject')).waitFor({ timeout: 15000 });
  const [run] = await runs(page);
  const gate = run.definition.nodes.find((n) => n.type === 'approval').name;
  const post = (url, body) => page.evaluate(async ([u, b]) => {
    const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });
    return { status: r.status, body: await r.json() };
  }, [url, body]);
  const decide = `/api/workflow-runs/${run.id}/decision`;
  check((await post(decide, { choice: 'maybe', step: gate })).status === 400, 'an answer that is not one of the options is refused');
  check((await post(decide, { choice: 'approve', step: 'other' })).status === 400, 'an answer for another step is refused');
  check((await post(`/api/workflows/${run.workflow_id}/run`, {})).status === 409, 'a second live run is refused');
  check((await runs(page))[0].status === 'waiting' && (await state(page)).step === 4, 'refused answers change nothing and advance nothing');
  await page.click(answerBtn('reject'));
  await waitStep(page, 4, 'acknowledged');
  const ack = await bubbleText(page);
  check(/You chose “reject”/.test(ack) && /skipped/.test(ack), 'the card says what "reject" did', ack);
  COPY.push(ack);
  await shoot(page, '1440-reject-ack');
  await waitStep(page, 5);
  await shoot(page, '1440-reject-finished');
  const done = (await runs(page))[0];
  check(done.status === 'completed' && done.steps[gate].chosen_when === 'reject', 'the rejected run is finished, with "reject" recorded');
  check((await post(decide, { choice: 'approve', step: gate })).status === 400, 'an answered run refuses another answer');

  // A branched graph, through the same store: the branch not taken is skipped,
  // and text reaches a later step only through a slot.
  const branch = await page.evaluate(async () => {
    const send = async (u, b) => (await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) })).json();
    const agent = (name, prompt) => ({ name, type: 'agent', project_id: 'learn_practice', prompt, outcomes: [] });
    const wf = (await send('/api/workflows', {
      name: 'Branches', enabled: true, trigger: { type: 'manual', entry: ['draft'] },
      nodes: [agent('draft', 'Write ALPHA.'), { name: 'gate', type: 'approval', options: ['approve', 'reject'] },
        agent('yes', 'Send {{steps.draft.output}}'), agent('no', 'Drop it.'), agent('after', 'Plain words.')],
      edges: [{ from: 'draft', to: 'gate' }, { from: 'gate', to: 'yes', when: 'approve' },
        { from: 'gate', to: 'no', when: 'reject' }, { from: 'yes', to: 'after' }],
    })).workflow;
    const run = (await send(`/api/workflows/${wf.id}/run`)).run;
    const read = async () => (await fetch(`/api/workflow-runs/${run.id}`)).json();
    const until = async (pred) => { for (let i = 0; i < 80; i++) { const r = await read(); if (pred(r)) return r; await new Promise((s) => setTimeout(s, 250)); } return read(); };
    const first = await read();
    const waiting = await until((r) => r.status === 'waiting');
    await send(`/api/workflow-runs/${run.id}/decision`, { choice: 'approve', step: 'gate' });
    const end = await until((r) => r.status !== 'running');
    return { first, waiting, end };
  });
  const s = (r, n) => r.steps[n];
  check(s(branch.first, 'draft').status === 'running' && s(branch.first, 'yes').status === 'pending', 'steps run in order, one at a time');
  check(branch.waiting.status === 'waiting' && s(branch.waiting, 'gate').status === 'waiting', 'the run stops at the gate');
  check(branch.end.status === 'completed' && s(branch.end, 'yes').status === 'completed' && s(branch.end, 'no').status === 'skipped', 'only the answered branch runs', JSON.stringify(Object.entries(branch.end.steps).map(([n, v]) => n + ':' + v.status)));
  check(/ALPHA/.test(s(branch.end, 'yes').prompt), 'a slot carries the earlier step text');
  check(s(branch.end, 'after').status === 'completed' && !/ALPHA/.test(s(branch.end, 'after').prompt), 'a line alone carries no text');
  check(serverWrites(h, from).length === 0 && wfCalls(h, from).length === 0, 'zero writes and zero workflow requests');
  await leave(page);
  noErrors(h);
  await h.ctx.close();
});

section('6', 'An unsaved real canvas comes back', async (browser) => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  const openReal = () => page.evaluate(() => {
    modalActiveTab.real_home = 'workflows';
    openProjectModal('real_home');
    if (!document.getElementById('wfb-clayrune-section-real_home')) switchModalTab('real_home', 'workflows');
  });
  await openReal();
  try { await page.click('#wfb-clayrune-section-real_home .wfb-tab-new', { timeout: 8000 }); }
  catch (e) { throw new Error('the real Workflows tab did not load; unanswered: ' + [...new Set(h.server.aborted)].join(' ')); }
  await page.fill('#wfb-name', 'My unsaved draft');
  await page.click('.wfb-toolbar-tool[data-wf-tool="approval"]');
  await page.waitForTimeout(300);
  if (await page.$('#wfb-inspector.wfb-inspector-open')) await page.click(CLOSE);
  const draft = () => page.evaluate(() => { const m = window._wfLearn.state(); return m && { project: m.projectId, nodes: m.wf.def.nodes.length, name: m.wf.def.name }; });
  const before = await draft();
  check(before && before.project === 'real_home' && before.nodes === 1, 'the real canvas holds an unsaved draft', JSON.stringify(before));
  await start(page);
  await play(page, 'click', { upTo: 3 });
  await waitStep(page, 3);
  check((await page.$$('#wfb-canvas-viewport')).length === 1, 'only one canvas is drawn during practice');
  await leave(page);
  await page.waitForFunction(() => !document.querySelector('#projects-col .card[data-id="learn_practice"]'), null, { timeout: 5000 });
  await openReal();
  await page.locator('#wfb-clayrune-section-real_home #wfb-name').waitFor({ timeout: 5000 });
  const back = await draft();
  check(JSON.stringify(back) === JSON.stringify(before), 'the draft is back as it was', JSON.stringify(back));
  check((await page.inputValue('#wfb-name')) === 'My unsaved draft', 'and it is on screen');
  check(serverWrites(h).length === 0, 'zero server writes');
  noErrors(h);
  await h.ctx.close();
});

section('7', 'Reduced motion and copy hygiene', async (browser) => {
  const h = await newPage(browser, { reducedMotion: true });
  const { page } = h;
  await boot(h);
  await start(page);
  await page.waitForTimeout(500);
  check(await page.evaluate(() => { const e = document.getElementById('lrn-hand'); return !!e && !e.hidden; }), 'a static hand still points at the target');
  const texts = [];
  await play(page, 'click', { at: async () => texts.push(await bubbleText(page)) });
  await completed(page);
  texts.push(await bubbleText(page));
  check((await page.$('#lrn-bubble .lrn-seal')) !== null, 'the completion seal is shown');
  const dashes = texts.filter((t) => /[—–]/.test(t));
  check(dashes.length === 0, 'no em or en dashes in any step or completion copy', JSON.stringify(dashes));
  const done = texts[texts.length - 1];
  check(/allowance/.test(done) && /passcode/.test(done), 'completion copy covers allowance and passcode', done);
  await leave(page);
  noErrors(h);
  await h.ctx.close();
});

const wanted = process.argv.slice(2);
const queue = SECTIONS.filter((s) => !wanted.length || wanted.includes(s.id));
const count = queue.length, workers = Math.min(3, count), started = Date.now();
const browser = await chromium.launch();
try {
  await Promise.all(Array.from({ length: workers }, async () => {
    for (let s = queue.shift(); s; s = queue.shift()) {
      const store = { out: [`${s.id}. ${s.title}`] };
      const t0 = Date.now();
      await RUN.run(store, async () => {
        try { await s.run(browser); }
        catch (err) { fail(`section ${s.id} harness error: ${err && err.stack ? err.stack : err}`); }
      });
      console.log(store.out.join('\n') + `\n  (${((Date.now() - t0) / 1000).toFixed(1)}s)`);
    }
  }));
} finally {
  await browser.close();
}
const dashed = COPY.filter((t) => /[—–]/.test(t));
if (dashed.length) { bad++; console.log('✗ dashes in copy: ' + JSON.stringify(dashed)); }
console.log(`\n${bad ? 'FAIL' : 'OK'}: ${total} checks in ${count} section(s), ${bad} failed, ${((Date.now() - started) / 1000).toFixed(1)}s, ${workers} at a time`);
process.exit(bad ? 1 : 0);
