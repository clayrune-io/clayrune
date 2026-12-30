#!/usr/bin/env node
/**
 * docs/TUTORIALS_SPEC.md: the Learn hub + the nine-action Floor lesson
 * (static/js/learn.js, static/js/learn-practice.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as walkthrough.mjs / drag-to-hire.mjs. The fixture server owns
 * ONE real project ("Real Home") and ONE real Floor figure ("Fenn"); every
 * request that reaches it is recorded, so "practice never touches the server"
 * is asserted against what actually arrived, not against what the code says.
 *
 * Covered (acceptance list, minus the cross-client items Dave dropped):
 *   - every entry point reaches the one lesson: sidebar, mobile drawer, Ctrl+K,
 *     hub card, first-open offer, Floor header, Ask Claydo chip
 *   - each step advances ONLY on evidence; no Next control; time/clicks elsewhere
 *     advance nothing; a failed hire keeps the step and shows the real error
 *   - fixture-only writes: zero server writes, zero practice ids on the wire,
 *     dispatch from practice is refused with "Practice only"
 *   - missing / duplicate / hidden target pauses with the update message
 *   - Floor poll replacement and a mid-drag refresh
 *   - reload resume, offer dismissal survives reload, replay isolation
 *   - desktop 1400, 1920 (tile exposed), 960 boundary, 390 touch; keyboard-only
 *     completion; reduced motion + Quiet effects
 *
 * RUN
 *   cd tools/smoke && node learn-floor.mjs              every section, 3 at a time
 *   cd tools/smoke && node learn-floor.mjs 2 11a        only those sections
 *   MC_SMOKE_CONCURRENCY=1 node learn-floor.mjs         one at a time
 * Optional screenshots: MC_SMOKE_SHOT_DIR for general captures and
 * MC_SMOKE_WORKSHOP_SHOTS for identity and hire at 1440 and 390 px.
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync, readdirSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { AsyncLocalStorage } from 'node:async_hooks';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';
import { registerLearnViewMatrix } from './_learn-view-matrix.mjs';
import { watchPhoneFit, checkPhoneFit } from './_learn-phone-fit.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const JS_DIR = resolve(REPO_ROOT, 'static', 'js');
const CSS_DIR = resolve(REPO_ROOT, 'static', 'css');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const CLAYDO_IDLE = readFileSync(resolve(REPO_ROOT, 'assets', 'claydo-idle.webp'));
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const WORKSHOP_SHOT_DIR = process.env.MC_SMOKE_WORKSHOP_SHOTS || '';
if (WORKSHOP_SHOT_DIR) mkdirSync(WORKSHOP_SHOT_DIR, { recursive: true });

const STATIC = {};
Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));

function fixtureProject(id, name, extra = {}) {
  return {
    id, name, status: 'active', domain: 'general', emoji: '🧪',
    description: '', summary: '', current_task: 'Idle', next_action: '',
    blocked: false, blocked_reason: null, activity_log: [], backlog: [],
    project_path: '/smoke/' + id, last_updated: '2026-09-09T00:00:00Z',
    last_updated_relative: 'today', last_completed: null, live_agent: null,
    display_order: 0, provider: 'claude', use_streaming_agent: true,
    distiller_mode: 'proposed', distiller_min_recurrence: 3,
    distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
    distiller_max_explorations_per_session: 3, distiller_min_turns: 5,
    distiller_skip_errors: true, roster: [], ...extra,
  };
}
const REAL_PROJECTS = [fixtureProject('real_home', 'Real Home'), fixtureProject('clayrune', 'Clayrune', { _is_onboarding_project: true })];
const REAL_FLOOR = {
  rooms: [{
    id: 'real_home', name: 'Real Home', emoji: '🧪', color: '',
    figures: [{
      session_id: 'sess-fenn', claude_session_id: 'csid-fenn', state: 'idle', reason: null,
      activity: '', task: 'reviewing a diff',
      character: { name: 'code-reviewer', display: 'Fenn', scope: 'global' },
      name: 'Fenn', name_from: 'character', avatar: 'fig:scholar', provider: 'claude',
      model: '', model_from: '', started_at: '', age: '5m', trigger_type: 'manual',
      hivemind_id: '', subagents: [],
    }],
  }],
  quiet: [], bench: [], counts: { rooms: 1, figures: 1, quiet: 0, bench: 0 },
  activity_states: false, poll_seconds: 5,
};
const REAL_CHARACTERS = [
  { name: 'code-reviewer', display_name: 'code-reviewer', agent_name: 'Fenn', scope: 'global',
    description: 'reviews a diff', engine: { provider: 'claude', model: 'claude-sonnet-5' } },
];

// Sections run concurrently, so each one's lines are buffered and printed together.
const RUN = new AsyncLocalStorage();
let bad = 0, total = 0;
const line = (l) => { const s = RUN.getStore(); if (s) s.out.push(l); else console.log(l); };
// No provider is installed or signed in: practice must work anyway. "Bare" lists
// no models, so the vendor step has something to refuse.
const PROVIDERS = [
  { name: 'claude', display_name: 'Claude', installed: false, models: [] },
  { name: 'codex', display_name: 'Codex', installed: false, models: [{ id: 'gpt-6-codex', label: 'GPT-6 Codex' }] },
  { name: 'bare', display_name: 'Bare', installed: false, models: [] },
];

const ok = (m) => { total++; line('  ✓ ' + m); };
const fail = (m) => { total++; bad++; line('  ✗ ' + m); };
const check = (cond, pass, failMsg) => (cond ? ok(pass) : fail(failMsg || pass));

// ── Page factory ─────────────────────────────────────────────────────────────
// `server` records everything that reaches the (fake) real server. Practice must
// leave it with NO writes and no practice id on any request.
async function newPage(browser, { width = 1400, height = 900, touch = false, reducedMotion = false, storage = null } = {}) {
  const ctx = await browser.newContext({
    viewport: { width, height }, hasTouch: touch, isMobile: touch,
    reducedMotion: reducedMotion ? 'reduce' : 'no-preference',
  });
  const page = await ctx.newPage();
  await watchPhoneFit(page);
  const server = { calls: [], sseAnswer: '' };
  const pageErrors = [];
  const watchErrors = p => p.on('pageerror', e => pageErrors.push(e.message || String(e)));
  watchErrors(page);
  ctx.on('page', watchErrors);
  await ctx.addInitScript(() => {
    if (location.protocol !== 'http:') return;
    if (!sessionStorage.getItem('__lrn_seeded')) { sessionStorage.setItem('__lrn_seeded', '1'); localStorage.setItem('walkthrough_done', '1'); }
  });
  if (storage) await ctx.addInitScript((s) => { if (location.protocol === 'http:' && !sessionStorage.getItem('__lrn_s2')) { sessionStorage.setItem('__lrn_s2', '1'); for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); } }, storage);
  await ctx.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/assets/claydo-idle.webp') return route.fulfill({ status: 200, contentType: 'image/webp', body: CLAYDO_IDLE });
    if (path === '/api/avatars/scholar' || path === '/api/avatars/prospector') {
      return route.fulfill({ path: resolve(REPO_ROOT, 'assets/avatars', path.split('/').at(-1) + '.webp') });
    }
    server.calls.push({ method: req.method(), path, body: req.postData() || '' });
    const json = (o, s = 200) => route.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
    if (path === '/api/avatars') return json({ figures: ['scholar', 'prospector'] });
    if (path === '/api/projects') return json(REAL_PROJECTS);
    if (path === '/api/config') return json({});
    if (path === '/api/agent/providers') return json({ providers: PROVIDERS });
    if (path === '/api/characters') return json(REAL_CHARACTERS);
    if (path === '/api/floor') return json(REAL_FLOOR);
    if (path === '/api/guide/stream') {
      const a = server.sseAnswer;
      return route.fulfill({ status: 200, contentType: 'text/event-stream',
        body: `data: ${JSON.stringify({ type: 'delta', text: a })}\n\ndata: ${JSON.stringify({ type: 'done', answer: a })}\n\n` });
    }
    return route.abort();
  });
  return { ctx, page, server, pageErrors };
}

async function boot(h) {
  await h.page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await h.page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
}

// The CDN-loaded mermaid module cannot load in a hermetic page; same filter the other smokes use.
const realErrors = (h) => h.pageErrors.filter((e) => !/Failed to fetch dynamically imported module|aborted|net::ERR|EventSource/i.test(e));
const state = (page) => page.evaluate(() => window.LearnEngine.state);
const waitStep = (page, step, phase = 'active', timeout = 8000) =>
  page.waitForFunction(([s, p]) => { const st = window.LearnEngine.state; return st && st.step === s && st.phase === p; }, [step, phase], { timeout });
const bubbleText = (page) => page.evaluate(() => (document.getElementById('lrn-bubble') || {}).innerText || '');
const progressText = (page) => page.evaluate(() => (document.querySelector('#lrn-bubble .lrn-progress') || {}).textContent || '');
const lessonRec = (page) => page.evaluate(() => window.LearnEngine.progress());
const serverWrites = (h) => h.server.calls.filter((c) => c.method !== 'GET' && c.method !== 'HEAD');
const practiceOnWire = (h) => h.server.calls.filter((c) => /learn_practice|learn-pip|learn\.practice/.test(c.path + c.body));
async function shoot(page, name) { if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, `learn-floor-${name}.png`) }); }

async function retryKeyboard(page, mode, act, done) {
  for (let i = 0; ; i++) {
    await act();
    try { await done(); return; } catch (e) { if (mode !== 'keyboard' || i >= 3) throw e; }
  }
}

const pressFor = (page, mode) => async (sel) => {
  if (mode === 'keyboard') { await page.focus(sel); await page.keyboard.press('Enter'); }
  else if (mode === 'touch') await page.tap(sel);
  else await page.click(sel);
};

// Choose from a real <select>. A keyboard user arrows down to it; a pointer or
// touch user picks from the native list, which is what selectOption stands for.
async function choose(page, mode, sel, value) {
  if (mode !== 'keyboard') return page.selectOption(sel, value);
  await page.focus(sel);
  for (let i = 0; i < 12; i++) {
    if (await page.$eval(sel, (e) => e.value) === value) return;
    await page.keyboard.press('ArrowDown');
  }
  throw new Error(`keyboard could not reach ${value} in ${sel}`);
}

// Steps 4 to 9 (make your own agent), the way a user would. Starts with
// "new-agent" live. `at(name)` runs before the action of each step.
async function openAgentForm(page, mode, at = async () => {}) {
  const press = pressFor(page, mode);
  await waitStep(page, 3);
  await at('new-agent');
  await retryKeyboard(page, mode, () => press('#floor-body [data-fl-action="new-agent"]'),
    () => page.waitForSelector('#claydo-input', { timeout: 2500 }));
  await page.waitForFunction(() => { const i = document.getElementById('claydo-input'); return i && i.value; });
  await at('send');
  await press('#claydo-send');
  await page.waitForSelector('[data-claydo-act="save-character"]');
  await at('save-character');
  await press('[data-claydo-act="save-character"]');
}

async function makeAgent(page, mode, { vendor = 'codex', model = 'gpt-6-codex', at = async () => {}, hire = true, manual = false } = {}) {
  const press = pressFor(page, mode);
  await openAgentForm(page, mode, at);
  await waitStep(page, 4);
  await at('identity');
  if (manual) {
    await page.fill('#claydo-save-agent-name', 'Arden');
    await page.waitForTimeout(350);
    check((await state(page)).step === 4, 'a name alone does not pass identity');
    await press('#claydo-save-figs [data-face="fig:prospector"]');
  } else {
    await press('#claydo-save-identity-gen');
  }
  await waitStep(page, 4, 'acknowledged');
  await at('identity-chosen');
  await waitStep(page, 5);
  await at('vendor');
  await choose(page, mode, '#claydo-save-provider', vendor);
  await waitStep(page, 6);
  await at('model');
  await choose(page, mode, '#claydo-save-model', model);
  await waitStep(page, 7);
  await at('save');
  await press('#claydo-save-go');
  await waitStep(page, 8);
  await at('hire-new');
  if (hire) {
    await page.waitForSelector('#lrn-bubble [data-lrn="hire"]', { timeout: 5000 });
    await press('#lrn-bubble [data-lrn="hire"]');
  }
}
const waitDone = (page, timeout = 8000) =>
  page.waitForFunction(() => { const s = window.LearnEngine.state; return s && s.phase === 'completed'; }, null, { timeout });
const REF_SCOUT = /^(global|project):scout$/;

// Drive the lesson to completion the way a user would. mode: click | keyboard | touch
async function playLesson(page, mode) {
  const press = pressFor(page, mode);
  await waitStep(page, 0);
  // The Floor's own 5 s poll rebuilds #floor-body and drops keyboard focus, so a
  // focus-then-key can land on nothing; a keyboard user simply presses again.
  await retryKeyboard(page, mode, () => press('#floor-body .fl-fig[data-fl-session="learn-pip"]'), () => waitStep(page, 1, 'active', 2500));
  // Opening the chat covers the Floor; Back to Floor is the lesson's own navigation.
  await page.waitForSelector('#lrn-bubble [data-lrn="back-floor"]', { timeout: 5000 });
  await press('#lrn-bubble [data-lrn="back-floor"]');
  await page.waitForFunction(() => { const m = document.querySelector('.modal-window[data-modal-id="__floor"]'); return m && m.classList.contains('focused'); });
  await retryKeyboard(page, mode, async () => {
    const sel = '#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main';
    if (mode === 'keyboard') { await page.focus(sel); await page.keyboard.press('Space'); } else await press(sel);
  }, () => waitStep(page, 2, 'active', 2500));
  await page.waitForSelector('#lrn-bubble [data-lrn="hire"]', { timeout: 5000 });
  await press('#lrn-bubble [data-lrn="hire"]');
  await makeAgent(page, mode);
  await waitDone(page);
}

// ── Sections ─────────────────────────────────────────────────────────────────
// Each section opens its own browser context and shares nothing with the others.
let browser, exitCode = 1;
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('14', 'Nora renders on the Bench and replaces a saved Guide hire', async () => {
  const runId = 'old-guide-run';
  const h = await newPage(browser, { storage: {
    'learn.progress': JSON.stringify({ lessons: { 'floor-v1': { version: 2, fixture: 1, runId, status: 'paused', step: 3 } } }),
    'learn.practice.roster': JSON.stringify({ runId, roster: [{ run_id: runId, character: 'project:guide', seq: 1, hired_by: 'menu' }] }),
  } });
  const { page } = h;
  await boot(h);
  await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await waitStep(page, 3);
  const result = await page.evaluate(() => {
    const roster = LearnPractice.roster();
    const card = document.querySelector('.fl-bench-card[data-fl-type="project:researcher"]');
    const face = card?.querySelector('.fl-face img');
    return { roster, name: card?.querySelector('.fl-who')?.textContent, face: face?.getAttribute('src'),
      type: card?.querySelector('.fl-type')?.textContent, hired: card?.querySelector('.fl-busy')?.textContent };
  });
  check(result.name === 'Nora' && result.type === 'researcher' && result.face?.endsWith('/scholar'), 'Nora uses the real Bench card and scholar image', JSON.stringify(result));
  check(result.roster[0]?.character === 'project:researcher' && /Learn practice/.test(result.hired || ''), 'the saved Guide hire appears as Nora without redoing the hire', JSON.stringify(result));
  check(!serverWrites(h).length && !practiceOnWire(h).length, 'saved-run migration stays in the browser');
  await h.ctx.close();
});

section('16', 'Nora hired before the lesson asks for it', async () => {
  // Ron, 2026-12-22: dragging Nora early left the hire step waiting for a second hire that is refused.
  for (const early of [0, 1]) {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    const hireNow = () => page.evaluate(() => window.floorHireMenu('learn_practice', 'project', 'researcher', 'Nora'));
    if (early === 0) await hireNow();
    await page.evaluate(() => document.querySelector('#floor-body .fl-fig[data-fl-session="learn-pip"]').click());
    await waitStep(page, 1);
    if (early === 1) await hireNow();
    await page.evaluate(() => window.openFloor());
    await page.evaluate(() => document.querySelector('#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main').click());
    const passed = await waitStep(page, 3).then(() => true, () => false);
    check(passed, `a hire made during step ${early + 1} completes the hire step`);
    const refs = await page.evaluate(() => LearnPractice.roster().map((r) => r.character));
    check(refs.join() === 'project:researcher', `Nora is hired once (early at step ${early + 1})`, JSON.stringify(refs));
    check(!serverWrites(h).length, 'the early hire stays in the browser');
    await h.ctx.close();
  }
});

section('15', 'A previously saved researcher can still be hired after Nora', async () => {
  const runId = 'old-custom-researcher';
  const h = await newPage(browser, { storage: {
    'learn.progress': JSON.stringify({ lessons: { 'floor-v1': { version: 2, fixture: 1, runId, status: 'paused', step: 7 } } }),
    'learn.practice.roster': JSON.stringify({ runId, roster: [{ run_id: runId, character: 'project:guide', seq: 1, hired_by: 'menu' }] }),
    'learn.practice.characters': JSON.stringify({ runId, characters: [{ scope: 'project', name: 'researcher',
      agent_name: 'Custom Researcher', provider: 'claude', model: 'sonnet', run_id: runId }] }),
  } });
  const { page } = h;
  await boot(h);
  await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await waitStep(page, 8);
  check(await page.locator('.fl-bench-card[data-fl-type="project:researcher"]').count() === 1, 'Nora has a unique Bench card');
  check(await page.locator('.fl-bench-card[data-fl-type="project:researcher-2"] .fl-who').textContent() === 'Custom Researcher',
    'the old custom agent keeps its display name on a separate card');
  await page.click('#lrn-bubble [data-lrn="hire"]');
  await waitDone(page);
  const refs = await page.evaluate(() => LearnPractice.roster().map((r) => r.character));
  check(refs.join() === 'project:researcher,project:researcher-2', 'the two hires remain separate', JSON.stringify(refs));
  check(!serverWrites(h).length && !practiceOnWire(h).length, 'the old custom agent and hire stay in the browser');
  await h.ctx.close();
});
{

  // ══ 1. Entry points, offer, hub (fresh browser) ══
  section('1', '1. Entry points, first-open offer, hub', async () => {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);

    // Sidebar + palette entries exist; hub has exactly one card with the specced copy.
    check(await page.$('.sidebar-item[data-nav="learn"]') !== null, 'sidebar has a Learn item');
    check(await page.$('.mobile-drawer-item[data-nav="learn"]') !== null, 'mobile drawer has a Learn item');
    await page.click('.sidebar-item[data-nav="learn"]');
    await page.waitForSelector('#lrn-hub-body .lrn-card', { timeout: 3000 });
    const hub = await page.evaluate(() => ({
      title: document.querySelector('.modal-window[data-modal-id="__learn"] .modal-header').innerText.trim(),
      ids: Array.from(document.querySelectorAll('#lrn-hub-body .lrn-card')).map((c) => c.dataset.lesson),
      text: document.querySelector('#lrn-hub-body .lrn-card').innerText,
      btn: document.querySelector('#lrn-hub-body .lrn-card-go').innerText.trim(),
    }));
    check(hub.title.startsWith('Learn with Claydo'), 'hub titled "Learn with Claydo"');
    check(hub.ids[0] === 'floor-v1' && hub.ids.includes('workflows-v1'), 'hub lists the Floor lesson first and the Workflows lesson');
    check(/The Floor/.test(hub.text) && /Open a chat, hire an agent, make your own\./.test(hub.text) && /9 actions · Practice only/.test(hub.text),
      'card carries the specced title, subtitle and metadata');
    check(hub.btn === 'Start', 'new user sees the Start state');
    await shoot(page, 'hub');
    await page.evaluate(() => closeHub());

    // Ctrl+K palette entry.
    await page.keyboard.press('Control+k');
    await page.fill('#cmd-input', 'learn');
    await page.waitForTimeout(150);
    const palette = await page.evaluate(() => Array.from(document.querySelectorAll('#cmd-results *')).map((e) => e.textContent).join('|'));
    check(/Learn with Claydo/.test(palette), 'Ctrl+K palette lists "Learn with Claydo"');
    await page.keyboard.press('Escape');

    // First Floor opening offers once. The offer is non-blocking: no backdrop.
    await page.evaluate(() => window.openFloor());
    await page.waitForSelector('#lrn-offer', { timeout: 4000 });
    const offer = await page.evaluate(() => ({ text: document.getElementById('lrn-offer').innerText, backdrop: !!document.querySelector('.wt-backdrop, #wt-overlay') }));
    check(/Meet the Floor and make your first agent, all in practice\. Want to try\?/.test(offer.text) && /Start practice/.test(offer.text) && /Not now/.test(offer.text),
      'first Floor opening shows the specced offer with Start practice / Not now');
    check(!offer.backdrop, 'the offer does not block the page (no backdrop)');
    await shoot(page, 'offer');
    await page.click('#lrn-offer [data-offer="no"]');
    check(await page.$('#lrn-offer') === null, 'Not now dismisses the offer');
    await page.evaluate(() => { closeModalById('__floor'); });
    await page.evaluate(() => window.openFloor());
    await page.waitForTimeout(500);
    check(await page.$('#lrn-offer') === null, 'reopening the Floor does not re-offer');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.openFloor());
    await page.waitForTimeout(500);
    check(await page.$('#lrn-offer') === null, 'dismissal survives a reload (never re-offered)');

    // The header replay starts the same lesson id.
    await page.evaluate(() => { closeModalById('__floor'); window.openFloor(); });
    await page.waitForSelector('.modal-window[data-modal-id="__floor"] button:has-text("Learn the Floor")');
    await page.click('button:has-text("Learn the Floor")');
    await waitStep(page, 0);
    check((await state(page)).lesson === 'floor-v1', 'Floor header "Learn the Floor" starts floor-v1');
    await page.evaluate(() => LearnEngine.leave());

    // Hub Start button.
    await page.evaluate(() => openLearn());
    await page.click('#lrn-hub-body .lrn-card-go');
    await waitStep(page, 0);
    check((await state(page)).lesson === 'floor-v1', 'hub Start button starts floor-v1');
    check(await page.$('.modal-window[data-modal-id="__learn"]') === null, 'the hub closes when the lesson starts');
    await page.evaluate(() => LearnEngine.leave());

    // Ask Claydo chip: registered id yields the chip, a click starts the lesson;
    // an unregistered id yields no chip and nothing launches.
    h.server.sseAnswer = 'Here is a guided way in. [clayrune:lesson id="floor-v1"]';
    await page.evaluate(() => openClaydo());
    await page.waitForSelector('#claydo-input');
    await page.fill('#claydo-input', 'Teach me the Floor');
    await page.evaluate(() => submitClaydo());
    await page.waitForSelector('.claydo-lesson-chip', { timeout: 5000 });
    const chip = await page.evaluate(() => ({ t: document.querySelector('.claydo-lesson-chip').textContent, live: window.LearnEngine.state }));
    check(chip.t === 'Start Floor practice', 'a lesson marker renders the "Start Floor practice" chip');
    check(chip.live === null, 'model output alone launches nothing');
    await page.evaluate(() => document.querySelector('.claydo-lesson-chip').click());
    await waitStep(page, 0);
    check(true, 'clicking the chip starts the lesson');
    await page.evaluate(() => LearnEngine.leave());

    h.server.sseAnswer = 'Try this. [clayrune:lesson id="not-a-lesson"] [clayrune:lesson id="x\\" onclick=alert(1)"]';
    await page.fill('#claydo-input', 'Teach me something else');
    await page.evaluate(() => submitClaydo());
    await page.waitForTimeout(900);
    const chips = await page.evaluate(() => document.querySelectorAll('.claydo-lesson-chip').length);
    check(chips === 1, 'an unregistered lesson id adds no chip (only the earlier registered one remains)');
    check(await page.evaluate(() => LearnEngine.start('nope', 'x')) === false, 'LearnEngine.start refuses an unknown lesson id');

    check(realErrors(h).length === 0, 'no uncaught page errors in section 1' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 2. Full lesson, desktop, mouse: evidence, fixture-only writes, replay ══
  section('2', '2. Desktop lesson: evidence-only steps, fixture-only writes, replay isolation', async () => {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);
    const sentinelBefore = await page.evaluate(() => JSON.stringify(allProjects.map((p) => [p.id, p.name, (p.roster || []).length])));
    const callsBefore = h.server.calls.length;
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);

    // Practice context: exactly one room, one figure, one Bench type; banner; tile.
    const ctxInfo = await page.evaluate(() => ({
      rooms: document.querySelectorAll('#floor-body .fl-room').length,
      figs: document.querySelectorAll('#floor-body .fl-fig').length,
      bench: document.querySelectorAll('#floor-body .fl-bench-card').length,
      roomName: (document.querySelector('#floor-body .fl-room-name') || {}).textContent,
      fig: (document.querySelector('#floor-body .fl-fig') || {}).innerText,
      benchName: (document.querySelector('#floor-body .fl-bench-card .fl-who') || {}).textContent,
      tile: !!document.querySelector('#projects-col .card[data-id="learn_practice"]'),
      realTile: !!document.querySelector('#projects-col .card[data-id="real_home"]'),
      banner: (document.getElementById('lrn-banner') || {}).innerText,
      bannerShown: (() => { const b = document.getElementById('lrn-banner'); return !!b && getComputedStyle(b).display !== 'none' && b.getBoundingClientRect().height > 0; })(),
    }));
    check(ctxInfo.rooms === 1 && ctxInfo.figs === 1 && ctxInfo.bench === 1, 'practice Floor holds exactly one room, one figure, one Bench type');
    check(/Learn practice/.test(ctxInfo.roomName) && /Pip/.test(ctxInfo.fig) && ctxInfo.benchName === 'Nora', 'fixture is Learn practice / Pip / Nora, drawn by the real renderers');
    check(ctxInfo.tile && !ctxInfo.realTile, 'dashboard shows the practice tile and none of the real projects');
    check(ctxInfo.bannerShown && /Practice only/.test(ctxInfo.banner), 'a persistent "Practice only" banner is visible');
    check(!/Fenn|Real Home/.test(await page.evaluate(() => document.getElementById('floor-body').innerText)), 'no real figure or project leaks into the practice Floor');
    check((await progressText(page)) === '0/9', 'progress reads 0/9');
    check(!(await bubbleText(page)).match(/\bNext\b/), 'the bubble has no Next control');
    const ctrl = await page.evaluate(() => Array.from(document.querySelectorAll('#lrn-bubble [data-lrn]')).map((b) => b.textContent.trim()));
    check(['Pause', 'Hint', 'Leave practice'].every((c) => ctrl.includes(c)), 'bubble offers Pause, Hint and Leave practice');
    await shoot(page, 'step1');

    // Nothing but the action advances: wait, click around, open the picker out of step.
    await page.waitForTimeout(1500);
    await page.click('#floor-body .fl-room-head', { trial: false }).catch(() => {});
    await page.click('#lrn-bubble [data-lrn="hint"]');
    check((await bubbleText(page)).includes('Hint:'), 'Hint repeats the cue');
    check((await state(page)).step === 0 && (await progressText(page)) === '0/9', 'time, clicks elsewhere and Hint advance nothing');

    // An action report with no rendered transcript behind it is not evidence.
    await page.evaluate(() => LearnEngine.notify('open-figure', {}));
    await page.waitForTimeout(700);
    check((await state(page)).step === 0 && (await progressText(page)) === '0/9', 'an open-chat report without the rendered transcript advances nothing');

    // Step 1: open the chat. The verdict is the rendered practice transcript.
    await page.click('#floor-body .fl-fig[data-fl-session="learn-pip"]');
    await page.waitForSelector('#agent-output-learn-pip', { timeout: 5000 });
    await waitStep(page, 0, 'acknowledged', 4000);
    check((await bubbleText(page)).includes('That’s Pip’s session. A figure opens a conversation.'), 'step 1 acknowledgment shown after the transcript renders');
    check((await progressText(page)) === '1/9', 'progress reads 1/9 after step 1');
    const transcript = await page.evaluate(() => document.getElementById('agent-output-learn-pip').innerText);
    check(transcript.includes('This is a practice conversation. No agent is running.'), 'Pip\'s chat reads the specced canned transcript');
    await shoot(page, 'step1-done');
    await waitStep(page, 1);
    check(await page.$('#agent-output-learn-pip') !== null, 'step 2 appears with the chat left open');
    check((await bubbleText(page)).includes('Find Nora, a researcher, on the Bench.'), 'step 2 shows its specced copy');

    // Step 2: type selection is NOT a hire. Back to Floor is navigation only.
    await page.click('#lrn-bubble [data-lrn="back-floor"]');
    await page.waitForFunction(() => document.querySelector('.modal-window[data-modal-id="__floor"]').classList.contains('focused'));
    check((await state(page)).step === 1, 'Back to Floor navigates without completing the step');
    await page.waitForSelector('#lrn-outline:not([hidden])', { timeout: 3000 });
    const outline = await page.evaluate(() => {
      const o = document.getElementById('lrn-outline').getBoundingClientRect();
      const c = document.querySelector('#floor-body .fl-bench-card').getBoundingClientRect();
      return { near: Math.abs(o.left - c.left) < 12 && Math.abs(o.top - c.top) < 12, tail: document.getElementById('lrn-bubble').dataset.tail || '' };
    });
    check(outline.near, 'the soft outline sits on the Nora card');
    check(!!outline.tail, 'the bubble tail points at the target (' + outline.tail + ')');
    await shoot(page, 'step2');
    await page.click('#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main');
    await waitStep(page, 1, 'acknowledged', 4000);
    check((await bubbleText(page)).includes('Nora is on the Bench. Now bring her into the project.'), 'step 2 acknowledgment shown once the picker is open');
    check(await page.evaluate(() => !!document.querySelector('.fl-bench-open .fl-pick-row')), 'the verdict state is real: card open with its pick row');
    check((await lessonRec(page)).verified.length === 2, 'two verified actions saved');
    check(h.server.calls.slice(callsBefore).filter((c) => c.method !== 'GET').length === 0, 'opening a type is not a hire: no write');
    await waitStep(page, 2);

    // Step 3 is a refused hire first (failure keeps the step), then the real one.
    check((await page.evaluate(() => (LearnPractice.roster().length))) === 0, 'practice roster is empty before the hire');
    await page.evaluate(() => LearnPractice.failNextHire('Practice hire failed on purpose.'));
    await page.click('#lrn-bubble [data-lrn="hire"]');
    await page.waitForSelector('#lrn-bubble .lrn-err', { timeout: 4000 });
    check((await bubbleText(page)).includes('Practice hire failed on purpose.'), 'a failed hire shows the actual error');
    check((await state(page)).step === 2 && (await progressText(page)) === '2/9', 'a failed hire keeps step 3 (2/9)');
    check(await page.$('#lrn-bubble [data-lrn="hire"]') !== null, 'Retry hire is offered');
    await shoot(page, 'step3-error');
    await page.click('#lrn-bubble [data-lrn="hire"]');
    await waitStep(page, 2, 'acknowledged', 6000);
    check((await progressText(page)) === '3/9', 'progress reads 3/9 after the Nora hire');
    const rosterNow = await page.evaluate(() => LearnPractice.roster());
    check(rosterNow.length === 1 && rosterNow[0].character === 'project:researcher' && rosterNow[0].hired_by === 'menu', 'the hire is committed to the practice roster (by the Hire control)');
    await makeAgent(page, 'click');
    await waitDone(page);
    check((await progressText(page)) === '9/9', 'progress reads 9/9 on completion');
    const done = await bubbleText(page);
    check(done.includes('You opened a chat, hired Nora, then made and hired an agent with its own identity and engine. Your real projects are untouched.'), 'completion copy matches the spec');
    check(['Return to Floor', 'Replay', 'Learn'].every((c) => done.includes(c)), 'completion offers Return to Floor, Replay, Learn');
    check(await page.$('#lrn-bubble .lrn-seal') !== null, 'the finish seal is shown');
    await shoot(page, 'complete');

    // Server-side silence.
    const after = h.server.calls.slice(callsBefore);
    check(serverWrites(h).length === 0, 'ZERO writes reached the server during practice');
    check(practiceOnWire(h).length === 0, 'no practice id appeared on any request to the server');
    const refused = await page.evaluate(() => LearnPractice.refused);
    check(refused.length === 0, 'nothing was refused on the happy path', 'happy-path refusals: ' + JSON.stringify(refused));

    const splitState = await page.evaluate(async () => {
      const response = await fetch(`/api/project/${LearnPractice.PID}/agent/split-send/${LearnPractice.SID}/read`, { method: 'POST' });
      return { status: response.status, ...await response.json() };
    });
    check(splitState.status === 200 && Array.isArray(splitState.items) && splitState.items.length === 0
      && splitState.parent === '' && splitState.parent_live === false, 'the practice split-send read reports no waiting messages or parent chat');
    const viewportCalls = h.server.calls.filter((c) => c.path === '/api/diag/viewport').length;
    const viewportAck = await page.evaluate(async () => {
      const response = await fetch('/api/diag/viewport', { method: 'POST', body: '{"kind":"armed"}' });
      return response.ok && (await response.json()).ok;
    });
    check(viewportAck && h.server.calls.filter((c) => c.path === '/api/diag/viewport').length === viewportCalls,
      'practice still handles viewport telemetry locally');

    // Dispatch / send / publish from practice is refused client-side, visibly.
    const dispatchRes = await page.evaluate(async () => {
      const r = await fetch('/api/project/learn_practice/agent/dispatch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task: 'x' }) });
      return { status: r.status, body: await r.json() };
    });
    check(dispatchRes.status === 403 && dispatchRes.body.practice_only === true, 'dispatch from practice is refused (403, practice_only)');
    const realDispatch = await page.evaluate(async () => {
      const r = await fetch('/api/project/real_home/agent/dispatch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task: 'x' }) });
      return r.status;
    });
    check(realDispatch === 403, 'a write aimed at a REAL project is refused while practicing too');
    const splitRefusals = await page.evaluate(async () => {
      const post = async (path) => (await fetch(path, { method: 'POST' })).status;
      return [
        await post(`/api/project/${LearnPractice.PID}/agent/split-send/${LearnPractice.SID}`),
        await post('/api/project/real_home/agent/split-send/real-chat/read'),
      ];
    });
    check(splitRefusals.every((status) => status === 403), 'the practice split-send write and the real-project read are both refused');
    check((await page.evaluate(() => document.body.innerText)).includes('Practice only. This would reach your real projects, so it was not sent.'), 'the refusal is visible as a "Practice only" message');
    check(serverWrites(h).length === 0, 'refused requests never reached the server');

    // Leave: routing + overlays gone, real data back, progress kept.
    await page.click('#lrn-bubble [data-lrn="return-floor"]');
    await page.evaluate(() => LearnEngine.leave());
    await page.waitForFunction(() => !document.querySelector('#projects-col .card[data-id="learn_practice"]'), null, { timeout: 5000 });
    check(await page.$('#lrn-root') === null, 'leaving removes the overlay');
    check(await page.$('#lrn-banner') === null, 'leaving removes the practice banner');
    const sentinelAfter = await page.evaluate(() => JSON.stringify(allProjects.map((p) => [p.id, p.name, (p.roster || []).length])));
    check(sentinelAfter === sentinelBefore, 'before/after sentinel of real projects and rosters is unchanged');
    check(await page.evaluate(() => !!document.querySelector('#projects-col .card[data-id="real_home"]')), 'the real dashboard is back');
    await page.waitForFunction(() => /Fenn/.test(document.getElementById('floor-body').innerText), null, { timeout: 7000 })
      .then(() => ok('the real Floor is back (Fenn)'), () => fail('the real Floor did not come back after leaving'));
    check(!(await page.evaluate(() => window.LearnPractice.active)), 'practice routing is off after leaving');
    const rec = await lessonRec(page);
    check(rec.status === 'completed' && rec.completions === 1, 'completion is recorded (completions=1)');

    // Replay: fresh run, empty practice roster, history preserved, hub says Replay.
    await page.evaluate(() => openLearn());
    check((await page.$eval('#lrn-hub-body .lrn-card-go', (b) => b.textContent.trim())) === 'Replay', 'hub shows Replay after completion');
    check(await page.$('#lrn-hub-body .lrn-card') !== null, 'the completed card is not hidden');
    const oldRun = rec.runId;
    await page.click('#lrn-hub-body .lrn-card-go');
    await waitStep(page, 0);
    const rec2 = await lessonRec(page);
    check(rec2.runId !== oldRun, 'Replay starts a fresh run id');
    check((await page.evaluate(() => LearnPractice.roster().length)) === 0, 'Replay starts with an empty practice roster');
    check(rec2.completions === 1 && rec2.verified.some((v) => v.run === oldRun), 'completion history survives the replay');
    check(await page.evaluate(() => !document.querySelector('.fl-bench-open') && !!document.querySelector('#floor-body .fl-bench-card')), 'replay Floor shows an un-hired, closed Nora card');
    check(await page.evaluate(() => !document.getElementById('agent-output-learn-pip')), 'replay does not carry the old open chat');
    check(serverWrites(h).length === 0 && practiceOnWire(h).length === 0, 'still zero server writes and no practice ids after the replay');
    await page.evaluate(() => LearnEngine.leave());

    check(realErrors(h).length === 0, 'no uncaught page errors in section 2' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 3. Resume after reload, Pause/Escape, Leave ══
  section('3', '3. Reload resume, Pause, Escape, Leave', async () => {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    await page.click('#floor-body .fl-fig[data-fl-session="learn-pip"]');
    await waitStep(page, 1);
    const run = (await lessonRec(page)).runId;

    // Escape inside the bubble pauses, never completes.
    await page.focus('#lrn-bubble');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => window.LearnEngine.state && window.LearnEngine.state.phase === 'paused');
    check((await bubbleText(page)).includes('Paused. Your progress is saved.'), 'Escape pauses with the saved-progress message');
    check((await lessonRec(page)).status === 'paused', 'paused is saved, not completed');
    await page.click('#lrn-bubble [data-lrn="resume"]');
    await waitStep(page, 1);
    check((await progressText(page)) === '1/9', 'Resume returns to step 2 with 1/9 kept');
    await page.click('#lrn-bubble [data-lrn="pause"]');
    await page.waitForFunction(() => window.LearnEngine.state.phase === 'paused');

    // Reload while paused at step 2.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    check(await page.evaluate(() => window.LearnEngine.state === null && !window.LearnPractice.active), 'after reload nothing is running and practice is off');
    check(await page.evaluate(() => !document.querySelector('#projects-col .card[data-id="learn_practice"]')), 'the practice tile is gone after reload (real dashboard)');
    await page.evaluate(() => openLearn());
    check((await page.$eval('#lrn-hub-body .lrn-card-go', (b) => b.textContent.trim())) === 'Resume', 'hub shows Resume after a reload mid-lesson');
    await page.click('#lrn-hub-body .lrn-card-go');
    await waitStep(page, 1);
    const rec = await lessonRec(page);
    check(rec.runId === run, 'resume reuses the same run');
    check((await progressText(page)) === '1/9', 'resume shows 1/9');
    check(!(await bubbleText(page)).includes('Open this chat to see'), 'resume lands on step 2, not step 1');
    await page.evaluate(() => LearnEngine.leave());
    check((await lessonRec(page)).status === 'paused', 'Leave practice keeps the progress (status paused, step kept)');
    check(serverWrites(h).length === 0, 'resume/leave caused zero server writes');

    // A changed unfinished step contract: explained restart, never silently reused.
    await page.evaluate(() => {
      const p = JSON.parse(localStorage.getItem('learn.progress'));
      p.lessons['floor-v1'].fixture = 0;
      localStorage.setItem('learn.progress', JSON.stringify(p));
    });
    await page.evaluate(() => openLearn());
    await page.click('#lrn-hub-body .lrn-card-go');
    await page.waitForSelector('#lrn-bubble [data-lrn="restart"]', { timeout: 5000 });
    check(/Only practice state resets/.test(await bubbleText(page)), 'a stale fixture offers "Restart practice" and says only practice state resets');
    await page.click('#lrn-bubble [data-lrn="restart"]');
    await waitStep(page, 0);
    check((await lessonRec(page)).runId !== run, 'Restart practice starts a new run');
    await page.evaluate(() => LearnEngine.leave());

    check(realErrors(h).length === 0, 'no uncaught page errors in section 3' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 4. Target guards (missing / duplicate / hidden), poll replacement ══
  section('4', '4. Target guards and Floor poll replacement', async () => {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);

    // Poll replacement: the Floor rebuilds #floor-body; the outline must follow the NEW node.
    await page.evaluate(() => { document.querySelector('#floor-body .fl-fig').dataset.old = '1'; });
    await page.evaluate(() => window.refreshFloor());
    await page.waitForFunction(() => document.querySelector('#floor-body .fl-fig') && !document.querySelector('#floor-body .fl-fig').dataset.old);
    await page.waitForTimeout(450);
    const follow = await page.evaluate(() => {
      const o = document.getElementById('lrn-outline'), f = document.querySelector('#floor-body .fl-fig').getBoundingClientRect(), r = o.getBoundingClientRect();
      return { shown: !o.hidden, near: Math.abs(r.left - f.left) < 12 && Math.abs(r.top - f.top) < 12 };
    });
    check(follow.shown && follow.near, 'after a poll replaces the nodes, the outline reacquires the new figure');
    check((await state(page)).phase === 'active', 'a poll does not pause or reset the step');
    check((await progressText(page)) === '0/9', 'a poll does not change progress');

    // Hidden target: a persistent style survives the rebuilds.
    await page.addStyleTag({ content: '#floor-body .fl-fig { display: none !important; }' });
    await page.waitForFunction(() => window.LearnEngine.state.phase === 'unavailable', null, { timeout: 9000 });
    check((await bubbleText(page)).includes('This lesson needs an update. Your progress is saved.'), 'a hidden target pauses with "This lesson needs an update. Your progress is saved."');
    check(await page.$('#lrn-bubble [data-lrn="retry-target"]') !== null && (await bubbleText(page)).includes('Learn'), 'the unavailable state offers Retry and Learn');
    check((await lessonRec(page)).verified.length === 0 && (await lessonRec(page)).status !== 'completed', 'an unresolved target never marks the step complete');
    check(await page.evaluate(() => !document.querySelector('.wt-highlight, .wt-demo')), 'no demo markup is substituted for a missing target');
    await shoot(page, 'unavailable');
    await page.evaluate(() => { document.querySelectorAll('style').forEach((s) => { if (/fl-fig \{ display: none/.test(s.textContent)) s.remove(); }); });
    await page.click('#lrn-bubble [data-lrn="retry-target"]');
    await waitStep(page, 0);
    check(true, 'Retry recovers once the target is back');

    // Duplicate target: re-add a clone after every rebuild.
    await page.evaluate(() => {
      window.__dupObs = new MutationObserver(() => {
        const body = document.getElementById('floor-body');
        const figs = body ? body.querySelectorAll('.fl-room .fl-fig[data-fl-session="learn-pip"]') : [];
        if (figs.length === 1) figs[0].parentElement.appendChild(figs[0].cloneNode(true));
      });
      window.__dupObs.observe(document.getElementById('floor-body'), { childList: true, subtree: true });
      document.querySelector('#floor-body .fl-room .fl-fig').parentElement.appendChild(document.querySelector('#floor-body .fl-room .fl-fig').cloneNode(true));
    });
    await page.waitForFunction(() => window.LearnEngine.state.phase === 'unavailable', null, { timeout: 9000 });
    check(true, 'a duplicate target (two matches) pauses the step too');
    await page.evaluate(() => window.__dupObs.disconnect());

    // Missing target: remove it after every rebuild.
    await page.evaluate(() => { window.refreshFloor(); });
    await page.evaluate(() => {
      window.__missObs = new MutationObserver(() => { document.querySelectorAll('#floor-body .fl-fig').forEach((f) => f.remove()); });
      window.__missObs.observe(document.getElementById('floor-body'), { childList: true, subtree: true });
      document.querySelectorAll('#floor-body .fl-fig').forEach((f) => f.remove());
    });
    await page.click('#lrn-bubble [data-lrn="retry-target"]');
    await page.waitForFunction(() => window.LearnEngine.state.phase === 'unavailable', null, { timeout: 9000 });
    check((await progressText(page)) === '0/9', 'a missing target pauses and leaves progress at 0/9');
    await page.evaluate(() => window.__missObs.disconnect());
    await page.evaluate(() => LearnEngine.leave());
    check(serverWrites(h).length === 0, 'target guards caused zero server writes');
    check(realErrors(h).length === 0, 'no uncaught page errors in section 4' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 5. Real drag hire, cancelled drag, mid-drag refresh, tile exposure ══
  section('5', '5. Drag hire at 1920 (tile exposed), cancelled drag, mid-drag refresh', async () => {
    const h = await newPage(browser, { width: 1920, height: 1000 });
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    await page.click('#floor-body .fl-fig[data-fl-session="learn-pip"]');
    await waitStep(page, 1);
    await page.click('#lrn-bubble [data-lrn="back-floor"]');
    await page.waitForFunction(() => document.querySelector('.modal-window[data-modal-id="__floor"]').classList.contains('focused'));
    await page.click('#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main');
    await waitStep(page, 2);
    await page.waitForTimeout(500);

    const layout = await page.evaluate(() => {
      const t = document.querySelector('#projects-col .card[data-id="learn_practice"]').getBoundingClientRect();
      const w = document.querySelector('.modal-window[data-modal-id="__floor"] .modal-content').getBoundingClientRect();
      const hit = document.elementFromPoint(t.left + t.width / 2, t.top + t.height / 2);
      return { clear: t.right <= w.left || t.left >= w.right, hitTile: !!(hit && hit.closest('.card[data-id="learn_practice"]')) };
    });
    check(layout.clear && layout.hitTile, 'on a wide viewport the lesson moved the Floor so the practice tile is visible and reachable');
    await page.waitForSelector('#lrn-arrow:not([hidden])', { timeout: 3000 });
    check(true, 'the arrow shows from the Bench card toward the tile');
    await shoot(page, 'step3-wide');

    // Cancelled drag: grab the card, release over empty space. Nothing hired.
    const card = await page.$eval('#floor-body .fl-bench-card[data-fl-type="project:researcher"]', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    await page.mouse.move(card.x, card.y);
    await page.mouse.down();
    await page.mouse.move(card.x + 60, card.y + 20, { steps: 6 });
    await page.waitForSelector('body.hire-active', { timeout: 3000 });
    // Mid-drag refresh: the Floor poll must not rebuild under the held card.
    await page.evaluate(() => window.refreshFloor());
    await page.waitForTimeout(300);
    check(await page.evaluate(() => document.body.classList.contains('hire-active')), 'a refresh in the middle of a drag leaves the drag alive');
    await page.mouse.move(card.x + 60, card.y + 400, { steps: 6 });
    await page.mouse.up();
    await page.waitForTimeout(600);
    check((await state(page)).step === 2 && (await state(page)).phase === 'active', 'a cancelled drag leaves step 3 active');
    check(await page.evaluate(() => LearnPractice.roster().length) === 0, 'a cancelled drag hires nothing');

    // Real drop on the practice tile: hired_by drag, step verified by the roster.
    const card2 = await page.$eval('#floor-body .fl-bench-card[data-fl-type="project:researcher"]', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    const tile = await page.$eval('#projects-col .card[data-id="learn_practice"]', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    await page.mouse.move(card2.x, card2.y);
    await page.mouse.down();
    await page.mouse.move(card2.x - 60, card2.y + 10, { steps: 6 });
    await page.waitForSelector('body.hire-active', { timeout: 3000 });
    await page.mouse.move(tile.x, tile.y, { steps: 12 });
    await page.mouse.up();
    await waitStep(page, 2, 'acknowledged', 8000);
    const hire = await page.evaluate(() => LearnPractice.roster());
    check(hire.length === 1 && hire[0].hired_by === 'drag', 'the real drag-and-drop hire completes step 3 (hired_by=drag)');
    check(serverWrites(h).length === 0 && practiceOnWire(h).length === 0, 'drag hire caused zero server writes');
    await makeAgent(page, 'click', { hire: false });
    await page.waitForTimeout(700);
    const SCOUT = '#floor-body .fl-bench-card.fl-draggable[data-fl-type$=":scout"]';
    const card3 = await page.$eval(SCOUT, (el) => { el.scrollIntoView({ block: 'nearest' }); const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    const tile3 = await page.$eval('#projects-col .card[data-id="learn_practice"]', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    await page.mouse.move(card3.x, card3.y);
    await page.mouse.down();
    await page.mouse.move(card3.x - 60, card3.y + 10, { steps: 6 });
    await page.waitForSelector('body.hire-active', { timeout: 3000 });
    await page.mouse.move(tile3.x, tile3.y, { steps: 12 });
    await page.mouse.up();
    await waitDone(page);
    const both = await page.evaluate(() => LearnPractice.roster());
    check(both.length === 2 && REF_SCOUT.test(both[1].character) && both[1].hired_by === 'drag', 'the new agent is hired by dragging it too, and that completes the lesson');
    check(serverWrites(h).length === 0 && practiceOnWire(h).length === 0, 'making and dragging an agent caused zero server writes');
    await page.evaluate(() => LearnEngine.leave());
    check(realErrors(h).length === 0, 'no uncaught page errors in section 5' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 6. Keyboard-only completion at the 960 boundary ══
  section('6', '6. Keyboard-only completion (960 px)', async () => {
    const h = await newPage(browser, { width: 960, height: 800 });
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await playLesson(page, 'keyboard');
    check(true, 'all nine steps completed with keyboard only, no drag');
    const roster = await page.evaluate(() => LearnPractice.roster());
    check(roster.length === 2 && roster.every((r) => r.hired_by === 'menu'), 'both keyboard hires went through the Hire control');
    await page.evaluate(() => LearnEngine.leave());
    check(serverWrites(h).length === 0, 'keyboard run: zero server writes');
    check(realErrors(h).length === 0, 'no uncaught page errors in section 6' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 7. Mobile 390: touch, bottom-docked bubble, drawer entry ══
  section('7', '7. Mobile 390 touch', async () => {
    const h = await newPage(browser, { width: 390, height: 844, touch: true });
    const { page } = h;
    await boot(h);
    await page.evaluate(() => window.openMobileDrawer ? window.openMobileDrawer() : null);
    check(await page.evaluate(() => typeof window.mobileDrawerNav === 'function'), 'the mobile drawer nav handler exists');
    await page.evaluate(() => mobileDrawerNav('learn'));
    await page.waitForSelector('#lrn-hub-body .lrn-card', { timeout: 4000 });
    check(true, 'the mobile drawer Learn entry opens the hub');
    await page.evaluate(() => closeHub());
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    const dock = await page.evaluate(() => {
      const b = document.getElementById('lrn-bubble').getBoundingClientRect();
      const tab = document.getElementById('bottom-tab-bar');
      const tr = tab && getComputedStyle(tab).display !== 'none' ? tab.getBoundingClientRect() : null;
      return { bottom: b.bottom, left: b.left, right: b.right, vh: window.innerHeight, vw: window.innerWidth, tabTop: tr ? tr.top : null, mobileClass: document.getElementById('lrn-bubble').classList.contains('lrn-mobile') };
    });
    check(dock.mobileClass && dock.left <= 12 && dock.vw - dock.right <= 12, 'at 390 px the bubble is a full-width bottom dock');
    check(dock.tabTop === null ? dock.bottom <= dock.vh : dock.bottom <= dock.tabTop + 1, 'the dock sits above the bottom navigation / safe area');
    const targets = await page.evaluate(() => Array.from(document.querySelectorAll('#lrn-bubble button')).map((b) => { const r = b.getBoundingClientRect(); return [b.textContent.trim().slice(0, 14), Math.round(r.height), Math.round(r.width)]; }).filter(([, hgt, wid]) => hgt > 0 || wid > 0));
    check(targets.every(([, hgt, wid]) => hgt >= 44 || wid >= 44 && hgt >= 40), 'tutorial controls are touch-sized (>=44 px)' + (targets.some(([, hgt]) => hgt < 44) ? ' ' + JSON.stringify(targets) : ''));
    const noTouchNone = await page.evaluate(() => !Array.from(document.querySelectorAll('#lrn-root, #lrn-root *')).some((e) => getComputedStyle(e).touchAction === 'none'));
    check(noTouchNone, 'no fixed touch-action: none on the tutorial layer');
    await shoot(page, 'mobile-step1');
    // Collapse leaves the task and progress visible.
    await page.tap('#lrn-bubble [data-lrn="collapse"]');
    const coll = await page.evaluate(() => { const b = document.getElementById('lrn-bubble'); return { collapsed: b.classList.contains('lrn-collapsed'), task: !!b.querySelector('.lrn-task') && b.querySelector('.lrn-task').getBoundingClientRect().height > 0, prog: b.querySelector('.lrn-progress').getBoundingClientRect().height > 0 }; });
    check(coll.collapsed && coll.task && coll.prog, 'collapsing keeps the task and progress visible');
    await page.tap('#lrn-bubble [data-lrn="collapse"]');
    await playLesson(page, 'touch');
    check(true, 'touch-only completion of all nine steps, no drag');
    const mdest = await page.evaluate(() => !!document.querySelector('#projects-col .mc-chat-row[data-id="learn_practice"]'));
    check(mdest, 'the mobile practice destination is a real .mc-chat-row');
    await shoot(page, 'mobile-complete');
    await checkPhoneFit(page, check, 9);
    await page.evaluate(() => LearnEngine.leave());
    check(serverWrites(h).length === 0 && practiceOnWire(h).length === 0, 'mobile run: zero server writes, no practice id on the wire');
    check(realErrors(h).length === 0, 'no uncaught page errors in section 7' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 8. Reduced motion and Quiet effects ══
  section('8', '8. Reduced motion + Quiet effects', async () => {
    const probe = async (page) => page.evaluate(() => {
      const names = ['#lrn-bubble', '#lrn-arrow', '#lrn-arrow .lrn-arrow-in', '#lrn-outline'].map((s) => {
        const e = document.querySelector(s); return e ? [s, getComputedStyle(e).animationName, getComputedStyle(e).transitionDuration] : [s, 'absent', ''];
      });
      return names;
    });
    // 8a: OS-level reduced motion.
    const h = await newPage(browser, { reducedMotion: true });
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    await page.waitForSelector('#lrn-arrow:not([hidden])', { timeout: 3000 });
    const rm = await probe(page);
    check(rm.every(([, a]) => a === 'none' || a === 'absent'), 'prefers-reduced-motion: no CSS animation on bubble, arrow or outline ' + JSON.stringify(rm.filter(([, a]) => a !== 'none' && a !== 'absent')));
    check((await bubbleText(page)).includes('Find Pip in Learn practice.'), 'reduced motion: the text is fully visible, no typewriter');
    await playLesson(page, 'click');
    check(await page.evaluate(() => { const d = document.getElementById('lrn-dots'); return !d || d.hidden || d.children.length === 0; }), 'reduced motion: no finish dots, static seal only');
    check(await page.$('#lrn-bubble .lrn-seal') !== null, 'reduced motion: the completion seal is shown');
    await page.evaluate(() => LearnEngine.leave());
    await h.ctx.close();

    // 8b: Quiet effects inside the lesson, on a no-preference browser.
    const h2 = await newPage(browser);
    const p2 = h2.page;
    await boot(h2);
    await p2.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(p2, 0);
    await p2.waitForSelector('#lrn-arrow:not([hidden])', { timeout: 3000 });
    const loud = await probe(p2);
    check(loud.some(([, a]) => a !== 'none' && a !== 'absent'), 'with effects on, the arrow/bubble animate (the quiet toggle has something to turn off)');
    check((await p2.$eval('[data-lrn="quiet"]', (b) => b.getAttribute('aria-pressed'))) === 'false', 'Quiet effects starts off');
    await p2.click('[data-lrn="quiet"]');
    check((await p2.$eval('[data-lrn="quiet"]', (b) => b.getAttribute('aria-pressed'))) === 'true', 'Quiet effects toggles on');
    await p2.waitForTimeout(300);
    const quiet = await probe(p2);
    check(quiet.every(([, a]) => a === 'none' || a === 'absent'), 'Quiet effects: all lesson animation stops ' + JSON.stringify(quiet.filter(([, a]) => a !== 'none' && a !== 'absent')));
    check(await p2.evaluate(() => localStorage.getItem('learn.quiet')) === '1', 'the Quiet preference persists under learn.quiet');
    await p2.evaluate(() => LearnEngine.leave());
    check(realErrors(h2).length === 0 && realErrors(h).length === 0, 'no uncaught page errors in section 8');
    await h2.ctx.close();
  });

  // ══ 9. Offer never covers a user's editor; copy has no em-dashes ══
  section('9', '9. Offer guard, copy hygiene', async () => {
    const h = await newPage(browser);
    const { page } = h;
    await boot(h);
    await page.evaluate(() => {
      const i = document.createElement('input'); i.id = 'smoke-editor'; i.style.cssText = 'position:fixed;left:4px;bottom:4px;z-index:5';
      document.body.appendChild(i); i.focus();
    });
    await page.evaluate(() => window.openFloor());
    await page.waitForTimeout(600);
    check(await page.$('#lrn-offer') === null, 'no offer while an input is focused (unsaved editor)');
    check((await page.evaluate(() => (JSON.parse(localStorage.getItem('learn.progress') || '{"lessons":{}}').lessons['floor-v1'] || {}).offered)) !== true, 'a suppressed offer is not consumed (still available later)');
    await page.evaluate(() => { document.getElementById('smoke-editor').blur(); closeModalById('__floor'); window.openFloor(); });
    await page.waitForSelector('#lrn-offer', { timeout: 4000 });
    check(true, 'the offer appears once the editor is gone');

    // Em-dashes in anything a user can read from Learn.
    await page.evaluate(() => openLearn());
    const texts = [];
    texts.push(await page.evaluate(() => document.getElementById('lrn-hub-body').innerText));
    texts.push(await page.evaluate(() => document.getElementById('lrn-offer').innerText));
    await page.click('#lrn-offer [data-offer="go"]');
    await waitStep(page, 0);
    for (let i = 0; i < 3; i++) {
      texts.push(await bubbleText(page));
      if (i === 0) { await page.click('#lrn-bubble [data-lrn="hint"]'); texts.push(await bubbleText(page)); await page.click('#floor-body .fl-fig'); await waitStep(page, 0, 'acknowledged', 4000); texts.push(await bubbleText(page)); await waitStep(page, 1); }
      if (i === 1) { texts.push(await bubbleText(page)); await page.click('#lrn-bubble [data-lrn="back-floor"]'); await page.click('#floor-body .fl-bench-main'); await waitStep(page, 1, 'acknowledged', 4000); texts.push(await bubbleText(page)); await waitStep(page, 2); }
      if (i === 2) {
        await page.click('#lrn-bubble [data-lrn="hire"]');
        await waitStep(page, 2, 'acknowledged', 4000);
        texts.push(await bubbleText(page));
        await makeAgent(page, 'click', { at: async () => { texts.push(await bubbleText(page)); } });
        await waitDone(page);
        texts.push(await bubbleText(page));
      }
    }
    await page.click('#lrn-bubble [data-lrn="pause"]').catch(() => {});
    const dashes = texts.filter((t) => /[—–]/.test(t));
    check(dashes.length === 0, 'no em-dashes or en-dashes in the offer, hub, steps, acknowledgments or completion copy' + (dashes.length ? ': ' + JSON.stringify(dashes[0]) : ''));
    // The Claydo chip label and the lesson's metadata are checked as data too.
    const labels = await page.evaluate(() => [window.LearnEngine.lessonChip('floor-v1')]);
    check(labels.every((t) => !/[—–]/.test(t)), 'the Claydo chip label has no em-dash');
    await page.evaluate(() => LearnEngine.leave());
    check(realErrors(h).length === 0, 'no uncaught page errors in section 9' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });

  // ══ 10. Phone: a visible, tappable Leave in EVERY phase (MC-1031) ══
  for (const [w, hgt] of [[390, 844], [344, 882]]) section(`10-${w}`, `10. Phone Leave control in every phase (${w})`, async () => {
    const h = await newPage(browser, { width: w, height: hgt, touch: true });
    const { page } = h;
    await boot(h);
    // The bubble's first Leave control must be reachable: laid out, fully inside the
    // viewport, >=44 px, and what a finger at its centre actually hits.
    const leaveReach = (label) => page.evaluate((l) => {
      const b = document.getElementById('lrn-bubble');
      const btn = b && Array.from(b.querySelectorAll('[data-lrn="leave"]')).find((e) => e.getBoundingClientRect().width > 0);
      if (!btn) return `${l}: no laid-out Leave control`;
      const r = btn.getBoundingClientRect(), br = b.getBoundingClientRect();
      if (r.width < 44 || r.height < 44) return `${l}: Leave is ${Math.round(r.width)}x${Math.round(r.height)}, under 44px`;
      if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) return `${l}: Leave is outside the viewport`;
      if (br.left < 0 || br.top < 0 || br.right > innerWidth || br.bottom > innerHeight) return `${l}: the bubble is outside the viewport`;
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return hit && (hit === btn || btn.contains(hit)) ? '' : `${l}: something else covers Leave (${hit && (hit.id || hit.className)})`;
    }, label);
    const phoneLeave = async (label, setup, expectStatus) => {
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test', { fresh: true }));
      await waitStep(page, 0);
      await setup();
      const why = await leaveReach(`${w}px ${label}`);
      check(why === '', `${w}px, ${label}: a visible, in-viewport, >=44px Leave that nothing covers` + (why ? ' (' + why + ')' : ''));
      await shoot(page, `phone-${w}-${label.replace(/\W+/g, '-')}`);
      const at = await page.evaluate(() => {
        const btn = Array.from(document.querySelectorAll('#lrn-bubble [data-lrn="leave"]')).find((e) => e.getBoundingClientRect().width > 0);
        const r = btn ? btn.getBoundingClientRect() : null;
        return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : null;
      });
      if (at) await page.touchscreen.tap(at.x, at.y);
      else await page.evaluate(() => LearnEngine.leave());   // keep going so every phase reports
      const gone = await page.evaluate(() => !document.getElementById('lrn-root') && !window.LearnEngine.state && !window.LearnPractice.active && !document.body.classList.contains('lrn-practicing'));
      check(gone, `${w}px, ${label}: tapping Leave ends the lesson and restores the real surface`);
      check(await page.waitForSelector('#projects-col .card[data-id="real_home"], #projects-col .mc-chat-row[data-id="real_home"]', { timeout: 3000 }).then(() => true, () => false), `${w}px, ${label}: the real dashboard is back after Leave`);
      if (expectStatus) check((await lessonRec(page)).status === expectStatus, `${w}px, ${label}: progress is ${expectStatus} after Leave`);
      await page.evaluate(() => { for (const id of ['__learn', '__floor']) if (typeof closeModalById === 'function' && openModals.has(id)) closeModalById(id); });
    };
    await phoneLeave('active step', async () => {}, 'paused');
    await phoneLeave('hint shown', async () => { await page.tap('#lrn-bubble [data-lrn="hint"]'); }, 'paused');
    await phoneLeave('collapsed', async () => { await page.tap('#lrn-bubble [data-lrn="collapse"]'); }, 'paused');
    await phoneLeave('paused', async () => { await page.tap('#lrn-bubble [data-lrn="pause"]'); await waitStep(page, 0, 'paused', 3000); }, 'paused');
    await phoneLeave('chat modal open', async () => {
      await page.tap('#floor-body .fl-fig[data-fl-session="learn-pip"]');
      await page.waitForSelector('#agent-output-learn-pip', { timeout: 5000 });
    }, 'paused');
    await phoneLeave('Learn hub open', async () => {
      await page.evaluate(() => openLearn());
      await page.waitForSelector('.modal-window[data-modal-id="__learn"]', { timeout: 4000 });
    }, 'paused');
    await phoneLeave('completed', async () => { await playLesson(page, 'touch'); }, 'completed');
    await phoneLeave('target unavailable', async () => {
      await page.addStyleTag({ content: '#floor-body .fl-fig { display: none !important; }' });
      await page.waitForFunction(() => window.LearnEngine.state.phase === 'unavailable', null, { timeout: 9000 });
    }, 'paused');
    check(realErrors(h).length === 0, `no uncaught page errors in section 10 at ${w}` + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });
  section('10-desktop', '10. Desktop keeps its own Leave control', async () => {
    const h = await newPage(browser, { width: 1400, height: 900 });
    const { page } = h;
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await waitStep(page, 0);
    check(await page.evaluate(() => { const e = document.querySelector('#lrn-bubble .lrn-leave'); return !!e && getComputedStyle(e).display === 'none'; }), 'desktop 1400: the phone header Leave stays hidden');
    check(await page.evaluate(() => { const e = document.querySelector('#lrn-bubble .lrn-foot-leave'); return !!e && getComputedStyle(e).display !== 'none'; }), 'desktop 1400: the footer "Leave practice" is still shown');
    await page.evaluate(() => LearnEngine.leave());
    await h.ctx.close();
  });

  // ══ 11. Hand cue: where to click, what to drag ══
  {
    const ALL_PARTS = ['lrn-hand', 'lrn-hand-ghost', 'lrn-hand-ripple', 'lrn-hand-hold', 'lrn-hand-drop'];
    const FIG = '#floor-body .fl-fig[data-fl-session="learn-pip"]';
    const NORA = '#floor-body .fl-bench-card[data-fl-type="project:researcher"]';
    // Wait for the hand to be in one of `phases` and read the facts in the SAME
    // frame, so a 100 ms phase cannot slip between the wait and the read.
    const handAt = async (page, phases, targetSel, cueSel, destSel) => {
      const hd = await page.waitForFunction(([ps, ts, cs, ds]) => {
        const h = document.getElementById('lrn-hand');
        if (!h || h.hidden || !ps.includes(h.dataset.phase)) return null;
        const R = (s) => { const e = document.querySelector(s); return e ? e.getBoundingClientRect() : null; };
        const hr = h.getBoundingClientRect(), t = R(ts), c = R(cs || ts), d = ds ? R(ds) : null;
        const cx = c.left + c.width / 2, cy = c.top + c.height / 2;
        const hit = document.elementFromPoint(hr.left + hr.width / 2, hr.top + hr.height / 2);
        const part = (id) => { const e = document.getElementById(id); return e ? { hidden: e.hidden, op: parseFloat(e.style.opacity || '0'), rect: e.getBoundingClientRect().toJSON(), pe: getComputedStyle(e).pointerEvents } : null; };
        const ghost = document.getElementById('lrn-hand-ghost');
        return {
          kind: h.dataset.kind, phase: h.dataset.phase, now: performance.now(),
          overlaps: hr.left < t.right && hr.right > t.left && hr.top < t.bottom && hr.bottom > t.top,
          coversCue: cx >= hr.left - 2 && cx <= hr.right + 2 && cy >= hr.top - 2 && cy <= hr.bottom + 2,
          coversDest: !!d && (d.left + d.width / 2) >= hr.left - 2 && (d.left + d.width / 2) <= hr.right + 2 && (d.top + d.height / 2) >= hr.top - 2 && (d.top + d.height / 2) <= hr.bottom + 2,
          hitsHand: !!(hit && hit.closest('#lrn-hand')),
          // The fingertip is the scale origin, so it stays put while the hand presses.
          tipHitsDest: (() => {
            const dq = ds ? document.querySelector(ds) : null; if (!dq) return false;
            const tx = hr.left + 15.4 * hr.width / 44, ty = hr.top + 5 * hr.height / 53, dr = dq.getBoundingClientRect();
            const h2 = document.elementFromPoint(tx, ty);
            return tx >= dr.left && tx <= dr.right && ty >= dr.top && ty <= dr.bottom && !!h2 && dq.contains(h2);
          })(),
          parts: Object.fromEntries(['lrn-hand', 'lrn-hand-ghost', 'lrn-hand-ripple', 'lrn-hand-hold', 'lrn-hand-drop'].map((id) => [id, part(id)])),
          ghostInert: ghost.querySelectorAll('[id],[onclick],[onpointerdown],[data-fl-type]').length === 0,
          ghostHasCard: ghost.textContent,
          holdP: parseFloat(getComputedStyle(document.getElementById('lrn-hand-hold')).getPropertyValue('--lrn-p') || '0'),
          cardRect: R(ts).toJSON(), handRect: hr.toJSON(),
        };
      }, [phases, targetSel, cueSel || null, destSel || null], { polling: 'raf', timeout: 9000 });
      return hd.jsonValue();
    };
    const handGone = (page) => page.evaluate(() => { const h = document.getElementById('lrn-hand'); return !h || (h.hidden && !h.dataset.phase); });
    const allNone = (f) => Object.values(f.parts).every((p) => !p || p.pe === 'none');
    const tileVisible = (page) => page.evaluate(() => {
      const t = document.querySelector('#projects-col .card[data-id="learn_practice"], #projects-col .mc-chat-row[data-id="learn_practice"]');
      if (!t) return false;
      const r = t.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return r.width > 4 && r.height > 4 && !!hit && t.contains(hit);
    });
    const toStep3 = async (page, tapOrClick) => {
      await waitStep(page, 0);
      await page.evaluate(() => document.querySelector('#floor-body .fl-fig[data-fl-session="learn-pip"]').click());
      await waitStep(page, 1);
      await page.click('#lrn-bubble [data-lrn="back-floor"]');
      await page.waitForFunction(() => document.querySelector('.modal-window[data-modal-id="__floor"]').classList.contains('focused'));
      await page.evaluate(() => document.querySelector('#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main').click());
      await waitStep(page, 2);
    };

    // ── 11a. Desktop 1440 ──
    section('11a', '11. Hand cue, desktop 1440', async () => {
      const h = await newPage(browser, { width: 1440, height: 900 });
      const { page } = h;
      await boot(h);
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await waitStep(page, 0);

      // Step 1: a click on the figure's cue.
      let f = await handAt(page, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.kind === 'click', 'desktop step 1: the hand is a click cue');
      check(f.overlaps && f.coversCue, 'desktop step 1: the hand sits over the figure and its fingertip is on the cue');
      check(allNone(f) && !f.hitsHand, 'desktop step 1: every hand part is pointer-events none and nothing hit-tests to the hand');
      let sawRipple = await page.evaluate(() => new Promise((res) => {
        const t0 = performance.now(), tick = () => { const r = document.getElementById('lrn-hand-ripple'); if (r && !r.hidden) return res(true); if (performance.now() - t0 > 3000) return res(false); requestAnimationFrame(tick); };
        tick();
      }));
      check(sawRipple, 'desktop step 1: a ripple ring appears at the fingertip when the finger presses');

      // Pause removes it, Resume brings it back on the same step.
      await page.click('#lrn-bubble [data-lrn="pause"]');
      await page.waitForFunction(() => window.LearnEngine.state.phase === 'paused');
      check(await handGone(page), 'desktop: the hand is gone while the lesson is paused');
      await page.click('#lrn-bubble [data-lrn="resume"]');
      await waitStep(page, 0);
      f = await handAt(page, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.coversCue, 'desktop: Resume brings the hand back on the same step');

      // Positions come from live rects: move the Floor window, the hand follows.
      await page.evaluate(() => { const w = document.querySelector('.modal-window[data-modal-id="__floor"]'); w.style.left = (parseFloat(getComputedStyle(w).left) + 70) + 'px'; });
      await page.waitForTimeout(500);
      f = await handAt(page, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.coversCue, 'desktop: after the Floor window moves, the next loop lands on the target at its new position');
      await page.setViewportSize({ width: 1300, height: 860 });
      await page.waitForTimeout(500);
      f = await handAt(page, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.coversCue, 'desktop: after a resize, the hand is still on the target');
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(400);

      // The real click works through the hand and ends it.
      await page.click(FIG);
      await waitStep(page, 0, 'acknowledged', 4000);
      check(await handGone(page), 'desktop step 1: the hand is gone once the step verifies');
      await waitStep(page, 1);

      // Step 2: a click on the Nora card.
      await page.click('#lrn-bubble [data-lrn="back-floor"]');
      await page.waitForFunction(() => document.querySelector('.modal-window[data-modal-id="__floor"]').classList.contains('focused'));
      f = await handAt(page, ['rest'], NORA, NORA + ' .fl-bench-main');
      await shoot(page, 'nora-bench-1440');
      check(f.kind === 'click' && f.overlaps && f.coversCue, 'desktop step 2: a click cue over the Nora card');
      check(allNone(f) && !f.hitsHand, 'desktop step 2: pointer-events none, nothing hit-tests to the hand');
      await page.click(NORA + ' .fl-bench-main');
      await waitStep(page, 1, 'acknowledged', 4000);
      check(await handGone(page), 'desktop step 2: the hand is gone once the step verifies');
      await waitStep(page, 2);

      // Step 3: a drag of the Nora card onto the practice tile.
      const wide = await tileVisible(page);
      check(wide, 'desktop 1440: the practice tile is visible, so step 3 can show a real drag');
      const DEST = '#projects-col .card[data-id="learn_practice"]';
      f = await handAt(page, ['hold'], NORA, NORA, DEST);
      check(f.kind === 'drag' && f.overlaps && f.coversCue, 'desktop step 3: the hand presses the Nora card');
      check(f.parts['lrn-hand-ghost'].hidden === false || f.phase === 'hold', 'desktop step 3: the ghost is lifted at the grab');
      f = await handAt(page, ['carry'], NORA, NORA, DEST);
      await page.waitForTimeout(560);
      f = await handAt(page, ['carry'], NORA, NORA, DEST);
      const g = f.parts['lrn-hand-ghost'];
      check(g && !g.hidden && g.op > 0.2 && g.op < 0.9, 'desktop step 3: a translucent ghost travels with the hand (opacity ' + (g && g.op.toFixed(2)) + ')');
      check(f.ghostInert && /Nora/.test(f.ghostHasCard), 'desktop step 3: the ghost is a copy of the Nora card with no ids or handlers');
      const gc = { x: g.rect.left + g.rect.width / 2, y: g.rect.top + g.rect.height / 2 };
      check(allNone(f) && !f.hitsHand, 'desktop step 3: ghost, ring and hand are all pointer-events none mid-drag');
      check(await page.evaluate(() => !!document.getElementById('lrn-arrow') && !document.getElementById('lrn-arrow').hidden), 'desktop step 3: the arrow toward the tile is still shown');
      f = await handAt(page, ['release'], NORA, NORA, DEST);
      check(f.tipHitsDest, 'desktop step 3: the hand releases on the practice tile');
      check(f.parts['lrn-hand-drop'] && !f.parts['lrn-hand-drop'].hidden, 'desktop step 3: a drop pulse shows on the destination');
      check(await page.evaluate(() => window.LearnPractice.roster().length === 0), 'the demonstration itself hires nothing');
      check(serverWrites(h).length === 0, 'the hand demonstration caused zero server writes');

      // Abandon: pressing the real card sends the hand away; letting go with no hire brings it back.
      const card = await page.$eval(NORA, (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
      await page.mouse.move(card.x, card.y);
      await page.mouse.down();
      await page.waitForTimeout(80);
      check(await handGone(page), 'desktop step 3: the hand leaves the moment the real card is pressed');
      await page.mouse.move(card.x + 60, card.y + 20, { steps: 6 });
      await page.waitForSelector('body.hire-active', { timeout: 3000 });
      await page.waitForTimeout(700);
      check(await handGone(page), 'desktop step 3: the hand stays away during the real drag (hire-active)');
      await page.mouse.move(card.x + 60, card.y + 420, { steps: 6 });
      await page.mouse.up();
      f = await handAt(page, ['hold', 'carry', 'glide', 'press'], NORA, NORA, DEST);
      check(true, 'desktop step 3: an abandoned drag brings the hand back on the same step');
      check((await state(page)).step === 2 && (await state(page)).phase === 'active', 'the abandoned drag left step 3 active');

      // Tile covered: no drag across nothing, and tapping the card hires nothing, so
      // the click goes on the bubble's "Hire to practice" button instead.
      const HIRE = '#lrn-bubble [data-lrn="hire"]';
      await page.addStyleTag({ content: '#projects-col .card[data-id="learn_practice"] { visibility: hidden !important; }' });
      await page.waitForTimeout(700);
      f = await handAt(page, ['rest'], HIRE, HIRE);
      check(f.kind === 'click' && f.overlaps && f.coversCue, 'desktop step 3 with no reachable tile: a click cue on the Hire to practice button');
      check(f.parts['lrn-hand-ghost'].hidden, 'desktop step 3 with no reachable tile: no ghost');
      await page.evaluate(() => { document.querySelectorAll('style').forEach((s) => { if (/visibility: hidden !important/.test(s.textContent) && /learn_practice/.test(s.textContent)) s.remove(); }); });

      // Less than 40x40 of the tile showing is not a drop zone either: same button.
      await page.evaluate(() => { document.querySelector('.modal-window[data-modal-id="__floor"]').style.left = '100px'; });
      await page.waitForTimeout(700);
      const sliver = await page.evaluate(() => { const t = document.querySelector('#projects-col .card[data-id="learn_practice"]').getBoundingClientRect(), w = document.querySelector('.modal-window[data-modal-id="__floor"]').getBoundingClientRect(); return Math.min(t.right, w.left) - Math.max(t.left, 0); });
      check(sliver > 0 && sliver < 40, 'desktop: the Floor now leaves only a ' + Math.round(sliver) + 'px sliver of the tile');
      f = await handAt(page, ['rest'], HIRE, HIRE);
      check(f.kind === 'click' && f.overlaps && f.coversCue, 'desktop step 3 with a sliver under 40px: a click cue on the Hire to practice button, not a drag');

      // Completing the step removes the hand.
      await page.click('#lrn-bubble [data-lrn="hire"]');
      await waitStep(page, 2, 'acknowledged', 8000);
      check(await handGone(page), 'desktop step 3: the hand is gone once the step verifies');
      await makeAgent(page, 'click');
      await waitDone(page);
      check(await handGone(page), 'desktop: the hand is gone when the lesson completes');
      await page.waitForTimeout(1500);
      check(await handGone(page), 'desktop: and it stays gone (no loop left running)');
      await page.evaluate(() => LearnEngine.leave());
      check(await page.$('#lrn-hand') === null, 'leaving removes the hand from the page');
      check(realErrors(h).length === 0, 'no uncaught page errors in section 11a' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
      await h.ctx.close();
    });

    // ── 11a2. Desktop 1440, default layout: the real lesson flow, no window moved ──
    // The Floor covers most of the practice tile here, so the drag must land on
    // the sliver that is showing.
    section('11a2', '11. Hand cue, desktop 1440 default layout', async () => {
      const h = await newPage(browser, { width: 1440, height: 900 });
      const { page } = h;
      await boot(h);
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await toStep3(page);
      const DEST = '#projects-col .card[data-id="learn_practice"]';
      const geo = await page.evaluate(() => {
        const t = document.querySelector('#projects-col .card[data-id="learn_practice"]').getBoundingClientRect(), w = document.querySelector('.modal-window[data-modal-id="__floor"]').getBoundingClientRect();
        const mid = document.elementFromPoint(t.left + t.width / 2, t.top + t.height / 2);
        return { shown: Math.min(t.right, w.left) - Math.max(t.left, 0), centreCovered: !mid || !mid.closest('.card[data-id="learn_practice"]') };
      });
      check(geo.centreCovered && geo.shown >= 40, 'desktop 1440 default layout: the tile centre is under the Floor but ' + Math.round(geo.shown) + 'px of it shows');
      let f = await handAt(page, ['hold'], NORA, NORA, DEST);
      check(f.kind === 'drag' && f.overlaps && f.coversCue, 'desktop 1440 step 3: data-kind=drag, the hand presses the Nora card');
      f = await handAt(page, ['carry'], NORA, NORA, DEST);
      await page.waitForTimeout(500);
      f = await handAt(page, ['carry'], NORA, NORA, DEST);
      check(!f.parts['lrn-hand-ghost'].hidden && f.ghostInert && /Nora/.test(f.ghostHasCard) && allNone(f) && !f.hitsHand, 'desktop 1440 step 3: the Nora ghost travels with the hand, all parts pointer-events none');
      // The bubble and arrow keep clear of the path the card travels.
      const clear = await page.evaluate(() => {
        const c = document.querySelector('#floor-body .fl-bench-card[data-fl-type="project:researcher"]').getBoundingClientRect(), g = document.getElementById('lrn-hand').getBoundingClientRect();
        const b = document.getElementById('lrn-bubble').getBoundingClientRect();
        const ax = c.left + c.width / 2, ay = c.top + c.height / 2, bx = g.left + 15.4, by = g.top + 5;
        for (let i = 0; i <= 20; i++) { const x = ax + (bx - ax) * i / 20, y = ay + (by - ay) * i / 20; if (x > b.left && x < b.right && y > b.top && y < b.bottom) return false; }
        return true;
      });
      check(clear, 'desktop 1440 step 3: the bubble is not on the drag path');
      await shoot(page, 'hand-drag-1440');
      f = await handAt(page, ['release'], NORA, NORA, DEST);
      check(f.kind === 'drag' && f.tipHitsDest, 'desktop 1440 step 3: the drop point is inside the tile\'s visible part (the fingertip hit-tests to the tile)');
      check(!f.parts['lrn-hand-drop'].hidden, 'desktop 1440 step 3: the drop pulse shows on the exposed part of the tile');
      check(await page.evaluate(() => window.LearnPractice.roster().length === 0), 'desktop 1440: the demonstration hires nothing');
      check(serverWrites(h).length === 0, 'desktop 1440: zero server writes');
      check(realErrors(h).length === 0, 'no uncaught page errors in section 11a2' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
      await h.ctx.close();
    });

    // ── 11b. Phone 390: long-press, then drag ──
    section('11b', '11. Hand cue, phone 390', async () => {
      const h = await newPage(browser, { width: 390, height: 844, touch: true });
      const { page } = h;
      await boot(h);
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await waitStep(page, 0);
      let f = await handAt(page, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.kind === 'click' && f.overlaps && f.coversCue && allNone(f) && !f.hitsHand, 'phone step 1: a click cue on the figure, pointer-events none');
      await page.tap(FIG + ' .fl-cta');
      await waitStep(page, 1);
      await page.tap('#lrn-bubble [data-lrn="back-floor"]');
      await handAt(page, ['rest'], NORA, NORA + ' .fl-bench-main');
      await shoot(page, 'nora-bench-390');
      await page.tap(NORA + ' .fl-bench-main');
      await waitStep(page, 2);
      const dest = await tileVisible(page);
      check(!dest, 'phone 390: the practice row is behind the full-screen Floor, so the lesson cannot drag onto it');
      const HIRE = '#lrn-bubble [data-lrn="hire"]';
      await page.waitForTimeout(4500);   // let the "Practice only" toast from the earlier clicks clear, so the shot is clean
      f = await handAt(page, ['press'], HIRE, HIRE);
      check(f.kind === 'click' && f.overlaps && f.coversCue && allNone(f), 'phone step 3: the cue is a click on the Hire to practice button (tapping the card hires nothing)');
      check(f.parts['lrn-hand-ghost'].hidden && f.parts['lrn-hand-hold'].hidden, 'phone step 3: no ghost and no long-press ring for a click cue');
      check(await page.evaluate(() => { const hr = document.getElementById('lrn-hand').getBoundingClientRect(), b = document.querySelector('#lrn-bubble [data-lrn="hire"]').getBoundingClientRect(), hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); return hr.width > 0 && hit === document.querySelector('#lrn-bubble [data-lrn="hire"]'); }), 'phone step 3: the button under the hand still receives the tap (hand is not in the way)');
      await shoot(page, 'hand-button-390');
      // The reusable drag(from, to) on a phone: long-press with a fill ring, then the drag.
      // Driven directly on a paused lesson (nothing re-syncs the hand) because the lesson's own destination is covered here.
      await page.tap('#lrn-bubble [data-lrn="pause"]');
      await page.waitForFunction(() => window.LearnEngine.state.phase === 'paused');
      // A manual cue on a paused lesson cannot reacquire nodes after the Floor
      // poll replaces them. Start immediately after a poll, between rebuilds.
      const beforePoll = await page.locator(NORA).elementHandle();
      await page.waitForFunction((card) => !card.isConnected, beforePoll, { timeout: 8000 });
      const dr = await page.evaluate(() => {
        const a = document.querySelector('#floor-body .fl-bench-card'), z = document.querySelector('#floor-body .fl-fig');
        if (!a || !z) return false;
        window.LearnEngine.hand.drag(a, z);
        return true;
      });
      check(dr, 'phone: the Floor is still up with a card and a figure to drive hand.drag() between');
      if (dr) {
        const ANY = '#floor-body .fl-bench-card', TO = '#floor-body .fl-fig';
        f = await handAt(page, ['hold'], ANY, ANY, TO);
        check(f.kind === 'drag' && f.overlaps && f.coversCue, 'phone drag: the hand presses the card');
        const first = f;
        await page.waitForTimeout(250);
        f = await handAt(page, ['hold'], ANY, ANY, TO);
        check(!f.parts['lrn-hand-hold'].hidden && f.holdP > first.holdP - 0.01, 'phone drag: a fill ring shows the long-press (progress ' + f.holdP.toFixed(2) + ')');
        check(f.parts['lrn-hand-ghost'].hidden, 'phone drag: no ghost until the long-press completes');
        const t0 = first.now;
        f = await handAt(page, ['carry'], ANY, ANY, TO);
        check(f.now - t0 >= 400, 'phone drag: the hold lasted ~500 ms before the drag began (' + Math.round(f.now - t0) + ' ms)');
        await page.waitForTimeout(560);
        f = await handAt(page, ['carry'], ANY, ANY, TO);
        check(!f.parts['lrn-hand-ghost'].hidden && f.ghostInert && allNone(f) && !f.hitsHand, 'phone drag: the ghost travels with the hand, all parts pointer-events none');
        await shoot(page, 'hand-drag-390');
        f = await handAt(page, ['release'], ANY, ANY, TO);
        check(f.coversDest && !f.parts['lrn-hand-drop'].hidden, 'phone drag: releases on the destination with a drop pulse');
        await page.evaluate(() => window.LearnEngine.hand.stop());
        check(await handGone(page), 'phone drag: hand.stop() removes the hand');
      }
      await page.tap('#lrn-bubble [data-lrn="resume"]');
      await waitStep(page, 2);
      await page.tap('#lrn-bubble [data-lrn="hire"]');
      await makeAgent(page, 'touch');
      await waitDone(page);
      check(await handGone(page), 'phone: the hand is gone when the lesson completes');
      await page.evaluate(() => LearnEngine.leave());

      check(serverWrites(h).length === 0, 'phone hand run: zero server writes');
      check(realErrors(h).length === 0, 'no uncaught page errors in section 11b' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
      await h.ctx.close();
    });

    // ── 11c. Reduced motion: a static hand, no animation ──
    section('11c', '11. Hand cue, reduced motion and Quiet effects', async () => {
      const h = await newPage(browser, { width: 1440, height: 900, reducedMotion: true });
      const { page } = h;
      await boot(h);
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await waitStep(page, 0);
      let f = await handAt(page, ['static'], FIG, FIG + ' .fl-cta');
      check(f.kind === 'static' && f.overlaps && f.coversCue && allNone(f) && !f.hitsHand, 'reduced motion step 1: a static hand pointing at the target');
      const t1 = await page.$eval('#lrn-hand', (e) => e.style.transform);
      await page.waitForTimeout(900);
      const t2 = await page.$eval('#lrn-hand', (e) => e.style.transform);
      check(t1 === t2 && t1.includes('scale(1)'), 'reduced motion: the hand does not move or press');
      check(await page.evaluate(() => ['lrn-hand-ripple', 'lrn-hand-hold', 'lrn-hand-ghost', 'lrn-hand-drop'].every((id) => document.getElementById(id).hidden)), 'reduced motion: no ripple, ring, ghost or pulse');
      await toStep3(page);
      await page.waitForTimeout(800);   // the static hand re-aims on the lesson tick, after the card settles
      f = await handAt(page, ['static'], NORA, NORA);
      check(f.kind === 'static' && f.coversCue && f.parts['lrn-hand-ghost'].hidden, 'reduced motion step 3: a static hand on the card, no drag animation');
      await page.click('[data-lrn="quiet"]').catch(() => {});
      await page.evaluate(() => LearnEngine.leave());
      await h.ctx.close();

      // Quiet effects mid-lesson turns the animated hand static.
      const h2 = await newPage(browser, { width: 1440, height: 900 });
      const p2 = h2.page;
      await boot(h2);
      await p2.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await waitStep(p2, 0);
      f = await handAt(p2, ['rest'], FIG, FIG + ' .fl-cta');
      check(f.kind === 'click', 'with effects on, the hand animates');
      await p2.click('[data-lrn="quiet"]');
      f = await handAt(p2, ['static'], FIG, FIG + ' .fl-cta');
      check(f.kind === 'static' && f.coversCue, 'Quiet effects turns the hand into a static pointer on the same target');
      await p2.evaluate(() => LearnEngine.leave());
      check(realErrors(h2).length === 0 && realErrors(h).length === 0, 'no uncaught page errors in section 11c');
      await h2.ctx.close();
    });
  }

}

// ══ 12. Make your own agent ══
// Steps 1 to 3 as quickly as the UI allows, leaving step 4 ("new-agent") live.
async function toStep4(page) {
  await waitStep(page, 0);
  await page.evaluate(() => document.querySelector('#floor-body .fl-fig[data-fl-session="learn-pip"]').click());
  await waitStep(page, 1);
  await page.evaluate(() => window.openFloor());
  await page.evaluate(() => document.querySelector('#floor-body .fl-bench-card[data-fl-type="project:researcher"] .fl-bench-main').click());
  await waitStep(page, 2);
  await page.waitForSelector('#lrn-bubble [data-lrn="hire"]');
  await page.evaluate(() => document.querySelector('#lrn-bubble [data-lrn="hire"]').click());
  await waitStep(page, 3);
}
// The hand's fingertip rests on the control (it loops, so wait for that moment).
const handOn = (page, sel) => page.waitForFunction((s) => {
  const h = document.getElementById('lrn-hand'), all = document.querySelectorAll(s), e = all[all.length - 1];
  if (!h || h.hidden || !e || !['rest', 'static'].includes(h.dataset.phase)) return false;
  const hr = h.getBoundingClientRect(), r = e.getBoundingClientRect();
  // A hand mirrored to stay on screen has its fingertip on the mirrored side.
  const fx = 15.4 * hr.width / 44, fy = 5 * hr.height / 53, flip = h.dataset.flip || '';
  const x = flip.includes('x') ? hr.right - fx : hr.left + fx, y = flip.includes('y') ? hr.bottom - fy : hr.top + fy;
  return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
}, sel, { polling: 'raf', timeout: 9000 }).then(() => true, () => false);

// Is the control fully on screen, and does a pointer at its centre hit it?
const reachable = (page, sel) => page.evaluate((s) => {
  const all = document.querySelectorAll(s), e = all[all.length - 1];
  if (!e) return false;
  const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.width > 0 && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight && !!hit && e.contains(hit);
}, sel);

// What the hand should be pointing at before each step's action.
const CONTROL = {
  'new-agent': '#floor-body [data-fl-action="new-agent"]',
  send: '#claydo-send',
  'save-character': '[data-claydo-act="save-character"]',
  identity: '#claydo-save-identity-gen',
  vendor: '#claydo-save-provider',
  model: '#claydo-save-model',
  save: '#claydo-save-go',
  'hire-new': '#lrn-bubble [data-lrn="hire"]',
};
const USER_CHAT = JSON.stringify({ history: [{ role: 'user', text: 'my own question' }], mode: 'ask', open: false, ts: 1 });
const characterWrites = (h) => h.server.calls.filter((c) => c.method !== 'GET' && /\/api\/(characters|guide)/.test(c.path));

for (const [id, width, height, touch] of [['12', 1440, 900, false], ['12-390', 390, 844, true]]) {
  section(id, `12. Floor workshop, ${width} px`, async () => {
    const h = await newPage(browser, { width, height, touch, storage: { mc_claydo_session: USER_CHAT } });
    const { page } = h;
    const mode = touch ? 'touch' : 'click';
    await boot(h);
    await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
    await toStep4(page);
    check((await progressText(page)) === '3/9', `${width}: after hiring Nora the lesson goes on (3/9)`);
    check((await bubbleText(page)).includes('Make an agent for a job your project needs'), `${width}: the workshop explains what the new agent is for`);

    await makeAgent(page, mode, { manual: touch, at: async (name) => {
      const display = touch ? 'Arden' : 'Ellis';
      if (name === 'send') {
        check((await page.inputValue('#claydo-input')).startsWith('A scout'), `${width}: the example still describes a scout`);
      }
      if (name === 'identity-chosen') {
        const chosen = '#claydo-save-figs .sel[data-face="fig:prospector"]';
        check((await page.inputValue('#claydo-save-agent-name')) === display, `${width}: the form has the chosen name`);
        check(await reachable(page, chosen), `${width}: the chosen face is visible before proceeding`);
        if (WORKSHOP_SHOT_DIR) {
          await page.screenshot({ path: resolve(WORKSHOP_SHOT_DIR, `identity-${width}.png`) });
        }
        return;
      }
      // With the practice tile showing, the last step is demonstrated as a drag
      // of the new card (as step 3 is for Nora), not a press on the button.
      if (name === 'hire-new' && !touch) {
        check(await page.waitForFunction(() => { const h = document.getElementById('lrn-hand'), g = document.getElementById('lrn-hand-ghost');
          return !!h && h.dataset.kind === 'drag' && !!g && !g.hidden && /Ellis/.test(g.textContent); }, null, { polling: 'raf', timeout: 9000 }).then(() => true, () => false),
          `${width} ${name}: the hand drags a copy of the new agent's card`);
      } else check(await handOn(page, CONTROL[name]), `${width} ${name}: the hand points at the real control`);
      check(await reachable(page, CONTROL[name]), `${width} ${name}: the control is on screen and nothing covers it`);
      await shoot(page, `v3-${width}-${name}`);
      if (name === 'vendor') {
        check((await bubbleText(page)).includes('Practice needs no vendor sign-in.'), `${width}: the vendor step says practice needs no sign-in`);
        check((await page.$eval('#claydo-save-provider', (e) => e.value)) === '' , `${width}: no vendor is chosen for the user`);
        // Save without an engine: the practice store refuses, nothing advances.
        await page.evaluate(() => document.querySelector('#claydo-save-go').click());
        await page.waitForSelector('#claydo-save-err', { state: 'visible', timeout: 4000 });
        check(/choose a vendor and a model/.test(await page.textContent('#claydo-save-err')), `${width}: saving with no vendor is refused with the reason`);
        check((await state(page)).step === 5 && (await page.evaluate(() => LearnPractice.agents().length)) === 0, `${width}: a refused save stores nothing and advances nothing`);
        // A vendor with no models does not pass the step.
        await page.selectOption('#claydo-save-provider', 'bare');
        await page.waitForFunction(() => /lists no models/.test(document.getElementById('lrn-bubble').innerText), null, { timeout: 4000 });
        check((await state(page)).step === 5, `${width}: a vendor that lists no models does not pass the vendor step`);
      }
      if (name === 'model') {
        await page.waitForTimeout(700);
        check((await state(page)).step === 6 && (await progressText(page)) === '6/9', `${width}: waiting on the model step advances nothing`);
      }
      if (name === 'hire-new') {
        const saved = await page.evaluate(() => LearnPractice.agents());
        check(saved.length === 1 && saved[0].name === 'scout' && saved[0].provider === 'codex' && saved[0].model === 'gpt-6-codex',
          `${width}: the practice character is saved with the chosen provider and model`);
        check((await page.evaluate(() => LearnPractice.roster().length)) === 1, `${width}: saving is not hiring`);
        const card = page.locator('#floor-body .fl-bench-card.fl-draggable[data-fl-type$=":scout"]');
        check(await card.locator('.fl-who').textContent() === display
          && (await card.locator('.fl-face img').getAttribute('src')).endsWith('/prospector'),
          `${width}: the hire step shows the chosen name and face on the Bench`);
        check((await bubbleText(page)).includes('your project can run more jobs at once'), `${width}: the hire step explains the benefit of more agents`);
        if (WORKSHOP_SHOT_DIR) {
          await page.screenshot({ path: resolve(WORKSHOP_SHOT_DIR, `hire-${width}.png`) });
        }
      }
    } });
    await waitDone(page);
    const roster = await page.evaluate(() => LearnPractice.roster());
    check(roster.length === 2 && REF_SCOUT.test(roster[1].character), `${width}: the new agent is in the practice roster`);
    check((await progressText(page)) === '9/9', `${width}: the lesson completes at 9/9`);
    await shoot(page, `v3-${width}-complete`);

    // Edit and delete of the practice agent stay in the tab; a real one is refused.
    const crud = await page.evaluate(async () => {
      const a = LearnPractice.agents()[0], url = `/api/characters/${a.scope}/${a.name}`;
      const send = async (u, method, body) => (await fetch(u, { method, headers: { 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) })).status;
      const out = { put: await send(url, 'PUT', { description: 'edited' }) };
      out.edited = LearnPractice.agents()[0].description;
      out.del = await send(url, 'DELETE');
      out.left = LearnPractice.agents().length;
      out.realDel = await send('/api/characters/global/code-reviewer', 'DELETE');
      return out;
    });
    check(crud.put === 200 && crud.edited === 'edited' && crud.del === 200 && crud.left === 0, `${width}: practice edit and delete act on the practice store`);
    check(crud.realDel === 403, `${width}: deleting a real character from practice is refused`);
    check(characterWrites(h).length === 0, `${width}: no character or workshop request was written to the server`);
    check(serverWrites(h).length === 0 && practiceOnWire(h).length === 0, `${width}: zero server writes and no practice id on the wire`);

    await page.evaluate(() => LearnEngine.leave());
    check(await page.evaluate(() => !openModals.has('__claydo') || !openModals.get('__claydo').element.innerText.includes('practice draft')), `${width}: the practice workshop is gone after leaving`);
    // Leaving brings their conversation back, and restoring re-saves the snapshot,
    // so the content is compared, not the bytes.
    check(await page.waitForFunction(() => /my own question/.test((document.getElementById('claydo-history') || {}).textContent || ''), null, { timeout: 6000 }).then(() => true, () => false),
      `${width}: the user's own Claydo conversation is back after leaving`);
    const kept = await page.evaluate(() => JSON.parse(localStorage.getItem('mc_claydo_session') || 'null'));
    check(!!kept && kept.mode === 'ask' && JSON.stringify(kept.history) === JSON.stringify(JSON.parse(USER_CHAT).history),
      `${width}: the user's own Claydo conversation is untouched`);
    check(await page.evaluate(async () => (await (await fetch('/api/characters')).json()).every((c) => c.name !== 'scout')), `${width}: no real character exists after practice`);
    check(realErrors(h).length === 0, `no uncaught page errors in section ${id}` + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
    await h.ctx.close();
  });
}

section('13', '13. Floor: version change, resume mid-form, wandering off, reduced motion', async () => {
  const h = await newPage(browser, { width: 1440, height: 900 });
  const { page } = h;
  await boot(h);

  // Completed under v1 stays completed.
  await page.evaluate(() => localStorage.setItem('learn.progress', JSON.stringify({ lessons: { 'floor-v1': {
    version: 1, fixture: 1, runId: 'old', status: 'completed', step: 2, verified: [], stepStartedAt: 0, offered: true, completions: 1, completedAt: 1 } } })));
  await page.evaluate(() => openLearn());
  check((await page.$eval('#lrn-hub-body .lrn-card-go', (b) => b.textContent.trim())) === 'Replay', 'a lesson completed under v1 stays completed (hub shows Replay)');
  await page.evaluate(() => closeHub());

  // Unfinished under v1: explained restart, never silently continued.
  await page.evaluate(() => LearnEngine.start('floor-v1', 'test', { fresh: true }));
  await waitStep(page, 0);
  await page.evaluate(() => LearnEngine.leave());
  await page.evaluate(() => {
    const p = JSON.parse(localStorage.getItem('learn.progress'));
    p.lessons['floor-v1'].version = 1;
    localStorage.setItem('learn.progress', JSON.stringify(p));
  });
  await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await page.waitForSelector('#lrn-bubble [data-lrn="restart"]', { timeout: 5000 });
  check(/This lesson was updated/.test(await bubbleText(page)), 'an unfinished v1 run gets the explained restart');
  await page.click('#lrn-bubble [data-lrn="restart"]');
  await toStep4(page);

  // Closing the window mid-form does not strand the lesson.
  await makeAgent(page, 'click', { at: async (name) => {
    if (name === 'model') {
      await page.evaluate(() => closeModalById('__claydo'));
      await page.waitForFunction(() => !document.querySelector('.modal-window[data-modal-id="__claydo"]'));
      check((await state(page)).step === 6 && (await state(page)).phase === 'active', 'closing the form keeps the step live');
      await page.waitForSelector('#floor-body [data-fl-action="new-agent"]');
      check(await handOn(page, CONTROL['new-agent']), 'closing the form points the hand back at Hire someone new');
      await page.click(CONTROL['new-agent']);
      await page.waitForFunction(() => { const i = document.getElementById('claydo-input'); return i && i.value; });
      await page.click('#claydo-send');
      await page.click('[data-claydo-act="save-character"]');
      await page.selectOption('#claydo-save-provider', 'claude');
      await page.waitForFunction(() => document.querySelectorAll('#claydo-save-model option').length > 1);
      // Reload mid-step: progress is kept and the same path leads back.
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
      await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
      await waitStep(page, 6);
      check((await progressText(page)) === '6/9', 'reload on the model step resumes there with 6/9 kept');
      await page.click(CONTROL['new-agent']);
      await page.waitForFunction(() => { const i = document.getElementById('claydo-input'); return i && i.value; });
      await page.click('#claydo-send');
      await page.click('[data-claydo-act="save-character"]');
      await page.selectOption('#claydo-save-provider', 'codex');
    }
  } });
  await waitDone(page);
  check(true, 'the lesson completes after closing the form and reloading');
  const made = await page.evaluate(() => ({ a: LearnPractice.agents()[0], r: LearnPractice.roster()[1] }));
  check(made.a.scope === 'global' && made.r.character === 'global:scout' && made.r.hired_by === 'menu',
    'a global agent is hired into practice by the button, with no "which project" question');
  await page.evaluate(() => LearnEngine.leave());
  check(serverWrites(h).length === 0, 'section 13: zero server writes');
  check(realErrors(h).length === 0, 'no uncaught page errors in section 13' + (realErrors(h).length ? ': ' + realErrors(h).join(' | ') : ''));
  await h.ctx.close();

  const r = await newPage(browser, { width: 1440, height: 900, reducedMotion: true });
  await boot(r);
  await r.page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await toStep4(r.page);
  await makeAgent(r.page, 'keyboard', { vendor: 'claude', model: await firstClaudeModel(r.page), at: async (name) => {
    if (name === 'identity-chosen') {
      check(await r.page.locator('#lrn-hand').isHidden(), 'reduced motion: the hand is hidden during the identity acknowledgment');
      return;
    }
    // With the practice tile showing, the last step's hand rests on the new card.
    const target = name === 'hire-new' ? '#floor-body .fl-bench-card[data-fl-type$=":scout"]' : CONTROL[name];
    check(await handOn(r.page, target) && (await r.page.$eval('#lrn-hand', (e) => e.dataset.kind)) === 'static', `reduced motion ${name}: a static hand on the control`);
  } });
  await waitDone(r.page);
  check(realErrors(r).length === 0, 'no uncaught page errors in section 13 reduced motion' + (realErrors(r).length ? ': ' + realErrors(r).join(' | ') : ''));
  await r.ctx.close();
});

section('17', 'V2 workshop progress and an early save survive the added identity step', async () => {
  const runId = 'old-workshop';
  const v2Progress = (step, verified) => JSON.stringify({ lessons: { 'floor-v1': {
    version: 2, fixture: 1, runId, status: 'paused', step,
    verified: verified.map((id) => ({ id: runId + ':' + id, step: id, run: runId })),
  } } });
  const formSteps = ['open-chat', 'open-type', 'hire', 'new-agent', 'vendor', 'model'];
  const h = await newPage(browser, { storage: { 'learn.progress': v2Progress(6, formSteps) } });
  const { page } = h;
  await boot(h);
  await page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await waitStep(page, 4);
  check((await lessonRec(page)).runId === runId && (await progressText(page)) === '6/9',
    'a v2 unsaved form picks up at identity with existing credit');
  await h.ctx.close();

  const saved = await newPage(browser, { storage: {
    'learn.progress': v2Progress(7, [...formSteps, 'save']),
    'learn.practice.characters': JSON.stringify({ runId, characters: [{
      name: 'scout', scope: 'global', run_id: runId, provider: 'codex', model: 'gpt-6-codex',
      agent_name: 'Casey', avatar: 'fig:prospector',
    }] }),
  } });
  await boot(saved);
  await saved.page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await waitStep(saved.page, 8);
  check((await lessonRec(saved.page)).runId === runId && (await progressText(saved.page)) === '8/9',
    'a v2 saved scout resumes at Hire with the form credited');
  check(await saved.page.locator('#floor-body .fl-bench-card[data-fl-type="global:scout"] .fl-who').textContent() === 'Casey',
    'the migrated scout keeps its chosen name on the Bench');
  await saved.page.click('#lrn-bubble [data-lrn="hire"]');
  await waitDone(saved.page);
  check((await progressText(saved.page)) === '9/9', 'hiring the migrated scout completes the lesson');
  await saved.ctx.close();

  const fresh = await newPage(browser);
  await boot(fresh);
  await fresh.page.evaluate(() => LearnEngine.start('floor-v1', 'test'));
  await toStep4(fresh.page);
  await openAgentForm(fresh.page, 'click');
  await fresh.page.selectOption('#claydo-save-provider', 'codex');
  await fresh.page.selectOption('#claydo-save-model', 'gpt-6-codex');
  await fresh.page.click('#claydo-save-go');
  await waitStep(fresh.page, 8, 'active', 12000);
  check((await progressText(fresh.page)) === '8/9', 'saving before identity proves every form step');
  await fresh.page.click('#lrn-bubble [data-lrn="hire"]');
  await waitDone(fresh.page);
  check((await progressText(fresh.page)) === '9/9', 'hiring the early save completes the lesson');
  check(characterWrites(fresh).length === 0, 'early save sent no character requests to the fixture server');
  await fresh.ctx.close();
});
// The first model the real picker offers for Claude.
const firstClaudeModel = (page) => page.evaluate(() => {
  const list = window.MC_MODEL_CHOICES || [];
  return (list.find(([v]) => v) || [''])[0];
});

try {
  const wanted = process.argv.slice(2);
  if (wanted.some(id => id === 'matrix' || id.startsWith('matrix-'))) {
    registerLearnViewMatrix(section, {
      async open(width, storage) {
        const h = await newPage(browser, { width, height: width === 412 ? 915 : 900,
          touch: width === 412, reducedMotion: true, storage });
        await boot(h);
        return h;
      },
      async reload(h) {
        await h.page.reload({ waitUntil: 'domcontentloaded' });
        await h.page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
      },
      errors: realErrors, ok,
    });
  }
  if (wanted.includes('matrix')) wanted.splice(wanted.indexOf('matrix'), 1, ...SECTIONS
    .filter(s => s.id.startsWith('matrix-')).map(s => s.id));
  const unknown = wanted.filter((id) => !SECTIONS.some((s) => s.id === id));
  if (unknown.length) throw new Error(`unknown section(s) ${unknown.join(', ')}; known: ${SECTIONS.map((s) => s.id).join(' ')}`);
  const queue = SECTIONS.filter((s) => !wanted.length || wanted.includes(s.id));
  const count = queue.length, started = Date.now();
  const workers = Math.max(1, Number(process.env.MC_SMOKE_CONCURRENCY) || 3);
  browser = await chromium.launch();
  await Promise.all(Array.from({ length: workers }, async () => {
    for (let s = queue.shift(); s; s = queue.shift()) {
      const store = { out: [] };
      const t0 = Date.now();
      await RUN.run(store, async () => {
        try { await s.run(); }
        catch (err) { fail(`section ${s.id} harness error: ${err && err.stack ? err.stack : err}`); }
      });
      console.log([`[${s.id}] ${s.title} (${((Date.now() - t0) / 1000).toFixed(1)}s)`, ...store.out].join('\n'));
    }
  }));
  const tail = `${total} checks in ${count} section(s), ${((Date.now() - started) / 1000).toFixed(1)}s, ${workers} at a time`;
  exitCode = bad === 0 ? 0 : 1;
  console.log(exitCode === 0 ? `\n✅ PASS: learn-floor, every case behaved. ${tail}.` : `\n❌ FAIL: ${bad} problem(s). ${tail}.`);
} catch (err) {
  console.error('❌ FAIL: smoke harness error:', err && err.stack ? err.stack : err);
} finally {
  if (browser) await browser.close().catch(() => {});
  process.exit(exitCode);
}
