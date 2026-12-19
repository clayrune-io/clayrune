#!/usr/bin/env node
/**
 * The workflow run panel (static/js/workflow-run-panel.js): answer an approval
 * step from the screen, and see what the last run produced.
 *
 * Real headless boot (real index.html + real static/js and css, mocked
 * network; nothing reaches a server). Sections run at the same time, each in its
 * own browser context:
 *   waiting (1440, 960, 390): the strip says it waits for you, names the step,
 *     shows the previous step's text as text (HTML in it never becomes
 *     elements), one button per authored option, reachable;
 *   each option: one POST with that choice and step, even when pressed twice,
 *     passcode sent once and stored nowhere, panel moves on;
 *   refused passcode, server error, already answered;
 *   last run: finished, failed, cancelled; collapsed; open survives a redraw;
 *   poll: typed text, focus and panel scroll survive; a run that ends in view
 *     turns into the last run.
 *
 * RUN
 *   cd tools/smoke && node workflow-run-panel.mjs
 *   SHOT_DIR=<dir> also writes waiting/finished/failed screenshots.
 *   SMOKE_ROOT=<dir> serves that tree's static/ (to run against an older one).
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = process.env.SMOKE_ROOT || resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(REPO_ROOT);
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_runpanel';
const WFID = 'wf-panel';
const PASSCODE = 'smoke-passcode-771';
const SHOT_DIR = process.env.SHOT_DIR || '';
const WIDE = { width: 1440, height: 900 };
const MID = { width: 960, height: 800 };
const PHONE = { width: 390, height: 844 };

const HOSTILE = '<img src=x onerror="window.__pwned=1"><b>not bold</b>';
const DRAFT = `${HOSTILE}\n` + Array.from({ length: 60 }, (_, i) => `Draft line ${i + 1}`).join('\n');
const OPTIONS = ['Send it', 'Stop here'];

const DEF = {
  id: WFID, format: 2, name: 'Weekly note', enabled: true, trigger: { type: 'manual' },
  nodes: [
    { type: 'agent', name: 'draft', project_id: PID, character: '', prompt: 'write', x: 40, y: 40 },
    { type: 'approval', name: 'review', options: OPTIONS, x: 340, y: 40 },
    { type: 'agent', name: 'send', project_id: PID, character: '', prompt: 'send', x: 640, y: 40 },
  ],
  edges: [{ from: 'draft', to: 'review' }, { from: 'review', to: 'send', when: 'Send it' }],
};
const T = '2026-12-18T17:00:00Z';
const run = (status, steps, extra = {}) => ({
  id: 'run-abc12345', workflow_id: WFID, status, created: T, updated: T,
  trigger: { type: 'manual', fired_at: T }, definition: DEF, error: null, steps, ...extra,
});
const step = (status, output = '', extra = {}) => ({ status, output, error: null, ...extra });
// Keys alphabetical on purpose, as the server's JSON sends them.
const WAITING = () => run('waiting', {
  draft: step('completed', DRAFT), review: step('waiting'), send: step('pending'),
});
const RUNNING = () => run('running', {
  draft: step('completed', DRAFT), review: step('completed', 'Send it'), send: step('running'),
});
const FINISHED = () => run('completed', {
  draft: step('completed', DRAFT), review: step('completed', 'Send it'), send: step('completed', 'Sent to 3 people'),
});
const FAILED = () => run('failed', {
  draft: step('completed', DRAFT), review: step('completed', 'Send it'),
  send: step('failed', '', { error: 'mail server refused <b>it</b>' }),
}, { error: "step 'send' agent ended in error" });
const CANCELLED = () => run('cancelled', {
  draft: step('completed', DRAFT), review: step('cancelled'), send: step('pending'),
}, { error: 'cancelled by operator', cancelled_at: T });

const PROJECTS = [{
  id: PID, name: 'Run Panel Smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: T, last_updated_relative: 'today',
  last_completed: null, live_agent: null, display_order: 0, provider: 'claude',
  use_streaming_agent: true, agent_model: 'claude-sonnet-5', agent_effort: 'medium',
}];

function makeServer(first) {
  const s = { run: first, reads: 0, posts: [], delayMs: 0, decide: null };
  s.handler = async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/api/projects') return json(PROJECTS);
    if (path === '/api/config') return json({});
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/characters') return json([]);
    if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: {} });
    if (path === '/api/engine/preview') return json({ provider: 'claude', model: '', model_source: 'native', effort: '' });
    if (path === '/api/workflows' && req.method() === 'GET') return json([DEF]);
    if (path === `/api/project/${PID}/workflows`) return json({ workflows: [] });
    if (path === `/api/project/${PID}/agent/log`) return json([]);
    if (path === `/api/project/${PID}/conversations`) return json([]);
    if (path.startsWith('/api/schedules')) return json([]);
    if (path === `/api/workflows/${WFID}/runs`) { s.reads++; return json(s.run ? [s.run] : []); }
    if (path === '/api/workflow-runs/run-abc12345/decision' && req.method() === 'POST') {
      s.posts.push(req.postDataJSON());
      if (s.delayMs) await new Promise((r) => setTimeout(r, s.delayMs));
      const [status, body] = s.decide ? s.decide(s) : [200, { ok: true, run: (s.run = RUNNING()) }];
      return json(body, status);
    }
    return route.abort();
  };
  return s;
}

let browser;
let bad = 0;

async function open(t, first, viewport = WIDE) {
  const srv = makeServer(first);
  const phone = viewport.width < 600;
  const ctx = await browser.newContext({ viewport, hasTouch: phone, isMobile: phone });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => {
    const m = e.message || String(e);
    if (!/aborted|net::ERR|Failed to fetch|EventSource/i.test(m)) t.fail('uncaught exception: ' + m);
  });
  await page.route('**/*', srv.handler);
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, .mc-chat-row', { timeout: 30000 });
  await page.evaluate((pid) => { openProjectModal(pid); }, PID);
  await page.waitForTimeout(150);
  await page.evaluate((pid) => { switchModalTab(pid, 'workflows'); }, PID);
  await page.waitForSelector(`#wfb-clayrune-section-${PID}`, { timeout: 15000 });
  await page.waitForTimeout(150);
  await page.evaluate(({ id, pid }) => { window.openWorkflowBuilder(id, pid); }, { id: WFID, pid: PID });
  await page.waitForSelector('#wfb-canvas-viewport', { timeout: 15000 });
  t.ctx.push(ctx);
  return { page, srv, phone };
}

const has = (page, sel, timeout = 3000) => page.waitForSelector(sel, { timeout }).then(() => true, () => false);
const text = (page, sel) => page.$eval(sel, (e) => e.textContent.replace(/\s+/g, ' ').trim()).catch(() => '');
const press = (v, sel) => (v.phone ? v.page.tap(sel, { timeout: 3000 }) : v.page.click(sel, { timeout: 3000 }));
const optionSel = (label) => `.wfrp-option[data-choice="${label}"]`;
const buttonStates = (page) => page.$$eval('.wfrp-option', (els) => els.map((b) => b.disabled));

async function passcode(page, value = PASSCODE) {
  const sel = '[data-modal-id^="__human-proof-"] input[id^="hp-passcode-"]';
  if (!await has(page, sel)) return false;
  await page.fill(sel, value);
  await page.press(sel, 'Enter');
  return true;
}

async function shot(page, name, width) {
  if (!SHOT_DIR) return;
  if (width < 600) await page.$eval('.wfrp-approval, .wfrp-last', (e) => e.scrollIntoView({ block: 'center' })).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `run-panel-${name}-${width}.png`) });
}

// ── Sections ────────────────────────────────────────────────────────────────

async function waiting(t, viewport) {
  const v = await open(t, WAITING(), viewport);
  const { page } = v;
  if (!t.check(await has(page, '.wfrp-approval'), 'approval panel shows while the run waits on an approval step')) return;
  const strip = await text(page, '.wfb-live-run');
  t.check(/is waiting for you at review/.test(strip), `strip says it waits for you and names the step ("${strip.slice(0, 60)}")`);
  const panel = await text(page, '.wfrp-approval');
  t.check(panel.includes('What the step "draft" produced') && panel.includes('Draft line 60'), 'shows what the step before produced');
  const safe = await page.evaluate(() => {
    const pre = document.querySelector('.wfrp-approval .wfrp-text');
    return { text: pre.textContent, elements: pre.children.length, pwned: !!window.__pwned,
      scrolls: pre.scrollHeight > pre.clientHeight + 20 };
  });
  t.check(safe.text.startsWith(HOSTILE) && safe.elements === 0 && !safe.pwned, 'HTML in the output is shown as text, not turned into elements');
  t.check(safe.scrolls, 'long output scrolls inside its box');
  const labels = await page.$$eval('.wfrp-option', (els) => els.map((e) => e.textContent.trim()));
  t.check(JSON.stringify(labels) === JSON.stringify(OPTIONS), `one button per option (${labels.join(', ')})`);
  const boxes = [];
  for (const h of await page.$$('.wfrp-option')) {
    await h.scrollIntoViewIfNeeded();
    boxes.push(await h.evaluate((b) => {
      const r = b.getBoundingClientRect();
      const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { h: r.height, inside: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight, hit: at === b };
    }));
  }
  const min = v.phone ? 44 : 34;
  t.check(boxes.every((b) => b.inside && b.hit && b.h >= min), `buttons are on screen, unobstructed, at least ${min}px tall ${JSON.stringify(boxes.map((b) => Math.round(b.h)))}`);
  const canvas = await page.$eval('#wfb-canvas-viewport', (e) => e.getBoundingClientRect().height);
  t.check(canvas >= 200, `the canvas keeps its room (${Math.round(canvas)}px)`);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
  t.check(wide, 'no sideways page scroll');
  await shot(page, 'waiting', viewport.width);
}

async function eachOption(t, choice, viewport) {
  const v = await open(t, WAITING(), viewport);
  const { page, srv } = v;
  srv.delayMs = 500;
  if (!t.check(await has(page, optionSel(choice)), `button "${choice}" is there`)) return;
  await page.focus(optionSel(choice));
  if (v.phone) await page.tap(optionSel(choice)); else await page.keyboard.press('Enter');
  if (!t.check(await has(page, '[data-modal-id^="__human-proof-"]'), 'pressing it asks for the dashboard passcode')) return;
  t.check((await buttonStates(page)).every(Boolean), 'every option is disabled while the answer is pending');
  // A second press while pending: call the handler the button calls, too.
  await page.evaluate((s) => { const b = document.querySelector(s); b.click(); window._wfDecide(b); }, optionSel(choice));
  await passcode(page);
  await page.waitForTimeout(900);
  t.check(srv.posts.length === 1, `exactly one decision POST (got ${srv.posts.length})`);
  const body = srv.posts[0] || {};
  t.check(body.choice === choice && body.step === 'review' && body.passcode === PASSCODE, `it carries choice "${body.choice}", step "${body.step}" and the passcode`);
  t.check(!await page.$('.wfrp-approval') && /is running on send/.test(await text(page, '.wfb-live-run')), 'the panel moves on to the next step');
  const stored = await page.evaluate((p) => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]).includes(p), PASSCODE);
  t.check(!stored, 'the passcode is not stored');
}

async function refusedPasscode(t) {
  const v = await open(t, WAITING());
  const { page, srv } = v;
  srv.decide = () => [403, { error: 'bad_passcode' }];
  if (!t.check(await has(page, optionSel('Send it')), 'button is there')) return;
  await press(v, optionSel('Send it'));
  await passcode(page, 'wrong-one');
  await page.waitForTimeout(400);
  const modal = await text(page, '[data-modal-id^="__human-proof-"]');
  t.check(/Wrong dashboard passcode/.test(modal), 'the prompt says the passcode was wrong');
  await page.click('[data-modal-id^="__human-proof-"] .btn-secondary');
  await page.waitForTimeout(300);
  t.check(srv.posts.length === 1, `nothing is re-sent after closing (${srv.posts.length} POST)`);
  t.check(!!await page.$('.wfrp-approval') && (await buttonStates(page)).every((d) => !d), 'the step still waits and the buttons work again');
}

async function serverError(t) {
  const v = await open(t, WAITING(), PHONE);
  const { page, srv } = v;
  srv.decide = () => [500, { error: 'disk is full' }];
  if (!t.check(await has(page, optionSel('Stop here')), 'button is there')) return;
  await press(v, optionSel('Stop here'));
  await passcode(page);
  t.check(await has(page, '.wfrp-notice'), 'a notice appears');
  t.check(/Your answer was not saved: disk is full/.test(await text(page, '.wfrp-notice')), 'it says why');
  t.check((await buttonStates(page)).join() === 'false,false', 'the buttons stay and work');
}

async function alreadyAnswered(t) {
  const v = await open(t, WAITING());
  const { page, srv } = v;
  srv.decide = (s) => { s.run = FINISHED(); return [400, { error: 'run is not waiting (status=completed)' }]; };
  if (!t.check(await has(page, optionSel('Send it')), 'button is there')) return;
  await press(v, optionSel('Send it'));
  await passcode(page);
  t.check(await has(page, '.wfrp-last'), 'the run is re-read and shown as it is now');
  t.check(/already answered/.test(await text(page, '.wfrp-notice')), 'it says the step was already answered');
  t.check(!await page.$('.wfrp-option'), 'no stale buttons remain');
}

async function lastRun(t, name, make, headline, states, viewport) {
  const v = await open(t, make(), viewport);
  const { page } = v;
  if (!t.check(await has(page, '.wfrp-last'), `last run shows when the workflow is opened (${name})`)) return;
  t.check(!await page.$('.wfb-live-run'), 'no live strip');
  const title = await text(page, '.wfrp-last .wfrp-title');
  t.check(title.startsWith(`Last run: ${headline} · `), `headline "${title}"`);
  const rows = await page.$$eval('.wfrp-step', (els) => els.map((d) => ({
    open: d.open, line: d.querySelector('summary').textContent.replace(/\s+/g, ' ').trim() })));
  t.check(rows.map((r) => r.line).join(' | ') === states, `steps in run order with their state (${rows.map((r) => r.line).join(' | ')})`);
  t.check(rows.length === 3 && rows.every((r) => !r.open), 'every step starts collapsed');
  await shot(page, name, viewport.width);
  await press(v, '.wfrp-step summary');
  const first = await page.evaluate(() => {
    const d = document.querySelector('.wfrp-step');
    return { open: d.open, text: d.querySelector('.wfrp-text').textContent, elements: d.querySelector('.wfrp-text').children.length, pwned: !!window.__pwned };
  });
  t.check(first.open && first.text.startsWith(HOSTILE) && first.elements === 0 && !first.pwned, 'opening a step shows its output, as text');
  await page.evaluate(() => window._wfRender());
  await page.waitForTimeout(100);
  t.check(await page.$eval('.wfrp-step', (d) => d.open), 'an open step stays open when the canvas is redrawn');
  if (name === 'failed') {
    await page.locator('.wfrp-step summary').nth(2).click();
    t.check(/mail server refused <b>it<\/b>/.test(await text(page, '.wfrp-step-failed .wfrp-text')), 'the failed step shows its error, as text');
    t.check(/agent ended in error/.test(await text(page, '.wfrp-run-error')), 'the run error is shown');
  }
}

async function pollKeeps(t) {
  const v = await open(t, WAITING());
  const { page, srv } = v;
  if (!t.check(await has(page, '.wfrp-approval .wfrp-text'), 'approval panel is up')) return;
  await page.click('.wfb-node[data-name="draft"] .wfb-node-body');
  const field = '#wfb-inspector textarea.wfb-prompt';
  await page.click('#wfb-inspector .wfb-prompt-toggle', { timeout: 3000 });
  if (!t.check(await has(page, field), 'the step editor is open')) return;
  await page.fill(field, 'half typed sent');
  await page.focus(field);
  await page.$eval('.wfrp-approval .wfrp-text', (e) => { e.scrollTop = 120; window.__pre = e; });
  await page.waitForTimeout(150);
  let reads = srv.reads;
  await page.waitForTimeout(4500);
  t.check(srv.reads > reads, 'a poll tick ran');
  const same = await page.evaluate((f) => ({
    typed: document.querySelector(f).value, focused: document.activeElement === document.querySelector(f),
    node: document.querySelector('.wfrp-approval .wfrp-text') === window.__pre,
    top: document.querySelector('.wfrp-approval .wfrp-text').scrollTop,
  }), field);
  t.check(same.typed === 'half typed sent' && same.focused, 'typed text and focus on the card survive the poll');
  t.check(same.node && same.top === 120, `an unchanged panel is left alone, scroll kept (${same.top})`);
  // Now a tick that does change the panel, with focus on an option button.
  await page.focus(optionSel('Stop here'));
  srv.run = WAITING();
  srv.run.steps.draft.output += '\nOne more line';
  reads = srv.reads;
  await page.waitForTimeout(4500);
  const moved = await page.evaluate(() => ({
    updated: document.querySelector('.wfrp-approval .wfrp-text').textContent.endsWith('One more line'),
    top: document.querySelector('.wfrp-approval .wfrp-text').scrollTop,
    focus: document.activeElement && document.activeElement.dataset.choice,
    typed: document.querySelector('#wfb-inspector textarea.wfb-prompt').value,
  }));
  t.check(srv.reads > reads && moved.updated, 'a changed run is redrawn');
  t.check(moved.top === 120 && moved.focus === 'Stop here', `panel scroll and focus are carried over (${moved.top}, ${moved.focus})`);
  t.check(moved.typed === 'half typed sent', 'the card keeps the typed text');
}

async function endsInView(t) {
  const v = await open(t, RUNNING());
  const { page, srv } = v;
  if (!t.check(await has(page, '.wfb-live-run'), 'live strip is up')) return;
  srv.run = FINISHED();
  t.check(await has(page, '.wfrp-last', 7000), 'when the run ends in view, the last run takes the strip\'s place');
  t.check(!await page.$('.wfb-live-run'), 'the live strip is gone');
}

const DONE = 'Done draft | Done review | Done send';
const SECTIONS = [
  ['waiting 1440', (t) => waiting(t, WIDE)],
  ['waiting 960', (t) => waiting(t, MID)],
  ['waiting 390', (t) => waiting(t, PHONE)],
  ['option "Send it" (keyboard)', (t) => eachOption(t, 'Send it', WIDE)],
  ['option "Stop here" (touch)', (t) => eachOption(t, 'Stop here', PHONE)],
  ['refused passcode', refusedPasscode],
  ['server error', serverError],
  ['already answered', alreadyAnswered],
  ['finished 1440', (t) => lastRun(t, 'finished', FINISHED, 'Finished', DONE, WIDE)],
  ['finished 390', (t) => lastRun(t, 'finished', FINISHED, 'Finished', DONE, PHONE)],
  ['failed 1440', (t) => lastRun(t, 'failed', FAILED, 'Failed', 'Done draft | Done review | Failed send', WIDE)],
  ['failed 390', (t) => lastRun(t, 'failed', FAILED, 'Failed', 'Done draft | Done review | Failed send', PHONE)],
  ['cancelled', (t) => lastRun(t, 'cancelled', CANCELLED, 'Cancelled', 'Done draft | Cancelled review | Did not run send', WIDE)],
  ['poll keeps what you are doing', pollKeeps],
  ['run ends in view', endsInView],
];

const started = Date.now();
let exitCode = 1;
try {
  browser = await chromium.launch();
  const reports = await Promise.all(SECTIONS.map(async ([name, fn]) => {
    const lines = [`── ${name} ──`];
    const t = {
      ctx: [],
      fail: (m) => { lines.push('  ✗ ' + m); bad++; },
      check: (cond, m) => { if (cond) lines.push('  ✓ ' + m); else t.fail(m); return !!cond; },
    };
    try { await fn(t); } catch (e) { t.fail('section error: ' + String(e.message || e).split('\n')[0]); }
    await Promise.all(t.ctx.map((c) => c.close().catch(() => {})));
    return lines.join('\n');
  }));
  console.log(reports.join('\n'));
  exitCode = bad === 0 ? 0 : 1;
  console.log(`\n${bad === 0 ? '✅ PASS' : `❌ FAIL — ${bad} check(s) failed`} (${((Date.now() - started) / 1000).toFixed(1)}s)`);
} catch (err) {
  console.error('❌ harness error:', err && err.stack ? err.stack : err);
} finally {
  if (browser) await browser.close().catch(() => {});
  process.exit(exitCode);
}
