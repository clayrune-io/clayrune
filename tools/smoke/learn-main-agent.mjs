#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 2: the "Your project's main agent" lesson
 * ('main-agent-v1', static/js/learn-lessons/main-agent.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-floor.mjs. The fixture server owns one real project
 * and records every request that reaches it, so "practice never touches the
 * server" is asserted against what actually arrived. No provider is installed
 * or signed in.
 *
 * Covered:
 *   - the hub lists the lesson; four steps, each earned only by stored state
 *   - the hand points at the real next control on every step
 *   - wrong choices (cancel, the fixed type, a name with no face, another agent
 *     in the composer) advance nothing
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - reload mid-lesson resumes; a closed dialog is walked back to; a default
 *     that vanished sends the lesson back a step
 *   - the user's own chat window, composer draft and Claydo session come back
 *   - zero server writes, no practice id on the wire, real project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-main-agent.mjs          every section, 3 at a time
 *   cd tools/smoke && node learn-main-agent.mjs 1 3      only those sections
 * Screenshots go to MC_SMOKE_SHOT_DIR if set, else are skipped.
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync, readdirSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { AsyncLocalStorage } from 'node:async_hooks';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';
import { watchPhoneFit, checkPhoneFit, checkHandRests } from './_learn-phone-fit.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const CLAYDO_IDLE = readFileSync(resolve(REPO_ROOT, 'assets', 'claydo-idle.webp'));
const AVATAR_DIR = resolve(REPO_ROOT, 'assets', 'avatars');
const FIGURES = readdirSync(AVATAR_DIR).filter((f) => f.endsWith('.webp')).map((f) => f.slice(0, -5));
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const STATIC = loadStaticJsCss(REPO_ROOT);
const LESSON = 'main-agent-v1';
const PID = 'learn_practice';

const REAL_PROJECT = {
  id: 'real_home', name: 'Real Home', status: 'active', domain: 'general', emoji: '🧪',
  description: 'The real one.', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/real_home', last_updated: '2026-09-09T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true, roster: [],
  default_character: '', distiller_mode: 'proposed', distiller_min_recurrence: 3,
  distiller_max_topics_per_session: 3, distiller_max_preferences_per_session: 3,
  distiller_max_explorations_per_session: 3, distiller_min_turns: 5, distiller_skip_errors: true,
};
const REAL_CHARACTERS = [
  { name: 'code-reviewer', display_name: 'code-reviewer', agent_name: 'Fenn', scope: 'global',
    description: 'reviews a diff', engine: { provider: 'claude', model: '' } },
];
const PROVIDERS = [{ name: 'claude', display_name: 'Claude', installed: false, models: [] }];

const RUN = new AsyncLocalStorage();
let bad = 0, total = 0;
const line = (l) => { const s = RUN.getStore(); if (s) s.out.push(l); else console.log(l); };
const ok = (m) => { total++; line('  ✓ ' + m); };
const fail = (m) => { total++; bad++; line('  ✗ ' + m); };
const check = (cond, pass, failMsg) => (cond ? ok(pass) : fail(failMsg || pass));

async function newPage(browser, { width = 1440, height = 900, touch = false, reducedMotion = false, storage = null } = {}) {
  const ctx = await browser.newContext({
    viewport: { width, height }, hasTouch: touch, isMobile: touch,
    reducedMotion: reducedMotion ? 'reduce' : 'no-preference',
  });
  const page = await ctx.newPage();
  await watchPhoneFit(page);
  const server = { calls: [] };
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  page.on('dialog', (d) => { pageErrors.push('native dialog: ' + d.message()); d.dismiss(); });
  await page.addInitScript(() => {
    if (!sessionStorage.getItem('__lrn_seeded')) { sessionStorage.setItem('__lrn_seeded', '1'); localStorage.setItem('walkthrough_done', '1'); }
  });
  if (storage) await page.addInitScript((s) => { if (!sessionStorage.getItem('__lrn_s2')) { sessionStorage.setItem('__lrn_s2', '1'); for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); } }, storage);
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/assets/claydo-idle.webp') return route.fulfill({ status: 200, contentType: 'image/webp', body: CLAYDO_IDLE });
    const fig = path.match(/^\/(?:assets|api)\/avatars\/([a-z0-9-]+)(?:\.webp)?$/);
    if (fig && FIGURES.includes(fig[1])) return route.fulfill({ status: 200, contentType: 'image/webp', body: readFileSync(resolve(AVATAR_DIR, fig[1] + '.webp')) });
    server.calls.push({ method: req.method(), path, body: req.postData() || '' });
    const json = (o, s = 200) => route.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
    if (path === '/api/projects') return json([REAL_PROJECT]);
    if (path === '/api/config') return json({});
    if (path === '/api/agent/providers') return json({ providers: PROVIDERS });
    if (path === '/api/agent/claude/auth-status') return json({ ok: false, reason: 'not_logged_in', last_probe_at: '2026-09-09T00:00:00Z' });
    if (path === '/api/characters') return json(REAL_CHARACTERS);
    if (path === '/api/avatars') return json({ figures: FIGURES });
    if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: { rooms: 0, figures: 0, quiet: 0, bench: 0 }, activity_states: false, poll_seconds: 5 });
    if (path === '/api/project/real_home/agent/status') return json({ sessions: [] });
    if (path === '/api/project/real_home/conversations') return json([]);
    if (path === '/api/project/real_home/agent/log') return json([]);
    return route.abort();
  });
  return { ctx, page, server, pageErrors };
}

async function boot(h) {
  await h.page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await h.page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
}

const realErrors = (h) => h.pageErrors.filter((e) => !/Failed to fetch dynamically imported module|aborted|net::ERR|EventSource|Failed to fetch/i.test(e));
const waitStep = async (page, step, phase = 'active', timeout = 8000) => {
  try {
    await page.waitForFunction(([s, p]) => { const st = window.LearnEngine.state; return st && st.step === s && st.phase === p; }, [step, phase], { timeout });
  } catch (e) {
    const now = await page.evaluate(() => ({ state: window.LearnEngine.state, bubble: (document.getElementById('lrn-bubble') || {}).innerText }));
    throw new Error(`waiting for step ${step}/${phase}: lesson is at ${JSON.stringify(now.state)} bubble=${JSON.stringify(now.bubble)}`);
  }
};
const waitDone = (page) => page.waitForFunction(() => { const s = window.LearnEngine.state; return s && s.phase === 'completed'; }, null, { timeout: 8000 });
const stepNow = (page) => page.evaluate(() => { const s = window.LearnEngine.state; return s && s.step; });
const bubbleText = (page) => page.evaluate(() => (document.getElementById('lrn-bubble') || {}).innerText || '');
const start = (page) => page.evaluate((id) => window.LearnEngine.start(id, 'smoke'), LESSON);
const stored = (page) => page.evaluate(() => {
  const P = window.LearnPractice;
  return { def: P.mainAgent.defaultCharacter(), agent: P.mainAgent.agent(P.mainAgent.defaultCharacter()), sessions: P.mainAgent.sessions() };
});
const serverWrites = (h) => h.server.calls.filter((c) => c.method !== 'GET' && c.method !== 'HEAD');
const practiceOnWire = (h) => h.server.calls.filter((c) => /learn_practice|learn-pip|learn-main|learn\.practice/.test(c.path + c.body));

// The hand and outline are on `sel`: the outline's centre lies inside it.
async function cueOn(page, sel, label) {
  try {
    await page.waitForFunction((s) => {
      const o = document.getElementById('lrn-outline'), hand = document.getElementById('lrn-hand');
      if (!o || o.hidden || !hand || hand.hidden) return false;
      const a = o.getBoundingClientRect(), x = a.left + a.width / 2, y = a.top + a.height / 2;
      return Array.from(document.querySelectorAll(s)).some((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
      });
    }, sel, { timeout: 4000 });
    ok(`hand points at ${label}`);
  } catch (e) { fail(`hand does not point at ${label} (${sel})`); }
}

// The bubble must never sit on the control the lesson asks for.
async function clearOfBubble(page, sel, label) {
  const hit = await page.evaluate((s) => {
    const el = Array.from(document.querySelectorAll(s)).find((n) => n.getBoundingClientRect().width > 0);
    if (!el) return 'missing';
    const r = el.getBoundingClientRect();
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return at && (el === at || el.contains(at)) ? '' : (at && at.closest('.lrn-bubble') ? 'under the bubble' : 'covered');
  }, sel);
  check(hit === '', `${label} is reachable`, `${label} is ${hit}`);
}

const pressFor = (page, mode) => async (sel) => {
  if (mode === 'keyboard') { await page.focus(sel); await page.keyboard.press('Enter'); }
  else if (mode === 'touch') await page.tap(sel);
  else await page.click(sel);
};
async function choose(page, mode, sel, value) {
  if (mode !== 'keyboard') return page.selectOption(sel, value);
  await page.focus(sel);
  for (const key of ['ArrowDown', 'ArrowUp']) {
    for (let i = 0; i < 8; i++) {
      if (await page.$eval(sel, (e) => e.value) === value) return;
      await page.keyboard.press(key);
    }
  }
  throw new Error(`keyboard could not reach ${value} in ${sel}`);
}
async function type(page, mode, sel, text) {
  if (mode === 'keyboard') { await page.focus(sel); await page.keyboard.type(text); } else await page.fill(sel, text);
}

const MENU = `.modal-window[data-modal-id="${PID}"] .modal-menu-btn`;
const PROFILE = `.modal-window[data-modal-id="${PID}"] [data-pm-action="profile"]`;
const SAVE_DEFAULT = '#profile-dialog-overlay [data-pfd-action="save"]';
const PENCIL = '#floor-body .fl-bench-card[data-fl-type="project:helper"] .fl-edit';
const NEW_CHAT = `.modal-window[data-modal-id="${PID}"] .agent-rail-new, .modal-window[data-modal-id="${PID}"] .conv-newbtn`;
const COMPOSER = `#agent-task-${PID}`;
const SEND = `.modal-window[data-modal-id="${PID}"] .btn-dispatch, .modal-window[data-modal-id="${PID}"] .composer-action .btn-send-arrow`;

async function chooseDefault(page, mode, at, value = 'project:helper') {
  const press = pressFor(page, mode);
  await page.waitForSelector(MENU);
  await at('1-menu', MENU, 'the project menu');
  await press(MENU);
  await page.waitForSelector(PROFILE, { state: 'visible' });
  await at('1-profile', PROFILE, 'Edit Profile');
  await press(PROFILE);
  await page.waitForSelector('#profile-dialog-overlay.visible #pfd-character');
  await at('1-type', '#pfd-character', 'Default agent type');
  await choose(page, mode, '#pfd-character', value);
  if (value === 'project:researcher') return;
  await at('1-save', SAVE_DEFAULT, 'Save');
  await press(SAVE_DEFAULT);
}

async function openFloorStep(page, mode, at) {
  await waitStep(page, 1);
  // The desktop sidebar and the mobile drawer items are pointer controls.
  const press = pressFor(page, mode === 'keyboard' ? 'click' : mode);
  const phone = page.viewportSize().width <= 960;
  if (phone) {
    await at('2-menu', '#mc-hamburger-btn', 'the phone menu button');
    await press('#mc-hamburger-btn');
    await page.waitForSelector('#mobile-drawer.open');
  }
  const nav = phone ? '#mobile-drawer.open [data-nav="floor"]' : '.sidebar-item[data-nav="floor"]';
  await at('2-floor', nav, 'the Floor navigation item');
  await press(nav);
  await waitStep(page, 2);
}

async function nameAgent(page, mode, at, { name = 'Robin', face = true, readyMade = false } = {}) {
  const press = pressFor(page, mode);
  await page.waitForSelector(PENCIL);
  await at('3-pencil', PENCIL, 'the agent’s pencil');
  // The Floor's 5 s poll rebuilds its body and can drop keyboard focus.
  for (let i = 0; i < 4; i++) {
    await press(PENCIL);
    try { await page.waitForSelector('#pe-agent-name', { timeout: 2500 }); break; }
    catch (e) { if (i === 3) throw e; }
  }
  if (!(await page.$eval('#pe-agent-name', (e) => e.value))) {
    await at('3-name', '#pe-name-pick', 'Let it choose for Goes by');
    if (readyMade) {
      await press('#pe-name-pick');
      await page.waitForFunction(() => document.getElementById('pe-agent-name')?.value === 'Robin');
    } else await type(page, mode, '#pe-agent-name', name);
  }
  if (face) {
    await page.waitForSelector('.persona-editor .pe-fig');
    await at('3-face', '#pe-face-pick-ai', 'Let it choose for Face');
    if (readyMade) {
      await press('#pe-face-pick-ai');
      await page.waitForFunction(() => document.getElementById('pe-avatar')?.value === 'fig:librarian');
    } else await press('.persona-editor .pe-fig:nth-child(1)');
    await at('3-save', '#pe-save', 'Save changes');
  }
  await press('#pe-save');
  await page.waitForSelector('.persona-editor', { state: 'detached' });
}

async function startChat(page, mode, at) {
  const press = pressFor(page, mode);
  await page.waitForSelector(NEW_CHAT, { state: 'visible' });
  await at('4-new', NEW_CHAT, 'New conversation');
  await press(NEW_CHAT.split(', ').length && await page.evaluate((s) => {
    const el = Array.from(document.querySelectorAll(s)).find((n) => n.getBoundingClientRect().width > 0);
    return el.classList.contains('agent-rail-new') ? s.split(', ')[0] : s.split(', ')[1];
  }, NEW_CHAT));
  await page.waitForSelector(COMPOSER, { state: 'visible' });
  await page.waitForFunction((s) => { const i = document.querySelector(s); return i && i.value; }, COMPOSER);
  await at('4-send', SEND, 'Send');
  if (mode === 'keyboard') { await page.focus(COMPOSER); await page.keyboard.press('Enter'); }
  else {
    const sel = await page.evaluate((s) => {
      const parts = s.split(', ');
      return parts.find((p) => Array.from(document.querySelectorAll(p)).some((n) => n.getBoundingClientRect().width > 0));
    }, SEND);
    await press(sel);
  }
}

async function playLesson(page, mode, at) {
  await waitStep(page, 0);
  await chooseDefault(page, mode, at);
  await openFloorStep(page, mode, at);
  await nameAgent(page, mode, at, { readyMade: mode === 'touch' });
  await waitStep(page, 3);
  await startChat(page, mode, at);
  await waitDone(page);
}

// Each cue: screenshot, the hand is on it, and the bubble is not.
const checker = (page, tag) => async (name, sel, label) => {
  await cueOn(page, sel, label);
  await clearOfBubble(page, sel, label);
  if (tag === '390') await checkHandRests(page, check, sel, label);
  if (SHOT_DIR && tag.startsWith('1440') && ['2-floor', '3-save'].includes(name)) {
    await checkHandRests(page, (hit) => check(hit, 'desktop hand rests on ' + label), sel, label);
  }
  if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, `learn-main-agent-${tag}-${name}.png`) });
};
const noCheck = async () => {};

async function finishChecks(h, label) {
  const { page } = h;
  const s = await stored(page);
  check(s.def === 'project:helper', `${label}: default agent type stored as project:helper`, `default is ${s.def}`);
  check(!!s.agent && s.agent.agent_name === 'Robin' && s.agent.avatar.startsWith('fig:'), `${label}: agent saved with a name and a face`, JSON.stringify(s.agent));
  check(s.sessions.length === 1 && s.sessions[0].ref === 'project:helper' && !s.sessions[0].picked,
    `${label}: the chat opened as the project default, nothing picked`, JSON.stringify(s.sessions));
  const meta = await page.evaluate(() => (agentStatusCache['learn-main-1'] || {}).character);
  check(!!meta && meta.agent_name === 'Robin' && meta.source === 'project', `${label}: the chat resolved to Robin from the project`, JSON.stringify(meta));
  await page.waitForFunction(() => /no model ran/.test((document.getElementById('agent-output-learn-main-1') || {}).innerText || ''), null, { timeout: 5000 }).catch(() => {});
  const shown = await page.evaluate(() => (document.getElementById('agent-output-learn-main-1') || {}).innerText || '');
  check(/Robin here\. This is practice, so no model ran/.test(shown), `${label}: the transcript shows Robin and says no model ran`, shown.slice(0, 600));
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: no practice id reached the server`, JSON.stringify(practiceOnWire(h)));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

let browser;
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('7', 'The Floor opens from desktop navigation', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  await chooseDefault(page, 'click', noCheck);
  await waitStep(page, 1);
  check(!await page.evaluate(() => openModals.has('__floor')), 'choosing a main agent does not open the Floor');
  const floor = '.sidebar-item[data-nav="floor"]';
  await cueOn(page, floor, 'the sidebar Floor item');
  await page.click(floor);
  await waitStep(page, 2);
  await h.ctx.close();
});

section('8', 'Both planner identity picks save before the editor closes', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  await chooseDefault(page, 'click', noCheck, 'project:planner');
  await waitStep(page, 1);
  await page.click('.sidebar-item[data-nav="floor"]');
  await waitStep(page, 2);
  await page.click('#floor-body [data-fl-type="project:planner"] .fl-edit');
  const at = checker(page, '1440-auto');
  await at('3-name', '#pe-name-pick', 'Let it choose for Goes by');
  await page.click('#pe-name-pick');
  await page.waitForFunction(() => document.getElementById('pe-agent-name')?.value, null, { timeout: 4000 });
  await at('3-face', '#pe-face-pick-ai', 'Let it choose for Face');
  await page.click('#pe-face-pick-ai');
  await page.waitForFunction(() => document.getElementById('pe-avatar')?.value, null, { timeout: 4000 });
  check(/ready-made/i.test(await page.locator('#pe-picked-note').innerText()), 'the editor discloses the ready-made pick');
  const agent = (await stored(page)).agent;
  check(agent?.agent_name === 'Mira' && agent.avatar === 'fig:navigator', 'both planner picks persist in practice');
  await page.waitForTimeout(900);
  check(await stepNow(page) === 2, 'both picks leave the identity step active while the editor is open');
  await at('3-save', '#pe-save', 'Save changes');
  await page.click('#pe-cancel');
  await waitStep(page, 3);
  check(!serverWrites(h).length && !practiceOnWire(h).length, 'both picks stay in the browser');
  await h.ctx.close();
});

for (const [previous, expected] of [[1, 1], [2, 3]]) {
  section('9-' + previous, 'Resume a saved three-action run at step ' + previous, async () => {
    const runId = 'old-main-agent-run';
    const h = await newPage(browser, { storage: {
      'learn.progress': JSON.stringify({ lessons: { [LESSON]: { version: 1, fixture: 1, runId,
        status: 'paused', step: previous, verified: [{ step: 'choose', run: runId }] } } }),
      'learn.practice.mainAgent': JSON.stringify({ runId, armed: true, defaultCharacter: 'project:helper', sessions: [] }),
      'learn.practice.characters': JSON.stringify({ runId, characters: [{ scope: 'project', name: 'helper',
        agent_name: previous === 2 ? 'Saved name' : '', avatar: previous === 2 ? 'fig:scribe' : '' }] }),
    } });
    const { page } = h;
    await boot(h);
    await start(page);
    await waitStep(page, expected);
    const saved = await page.evaluate(() => LearnEngine.progress('main-agent-v1'));
    check(saved.runId === runId && saved.version === 2 && saved.verified.some((v) => v.step === 'choose'),
      'resume preserves the run and upgrades its progress', JSON.stringify(saved));
    const agent = await stored(page);
    check(agent.def === 'project:helper' && (previous === 1 || agent.agent?.agent_name === 'Saved name'), 'saved identity and default survive');
    if (previous === 1) await openFloorStep(page, 'click', noCheck);
    check(!serverWrites(h).length && !practiceOnWire(h).length, 'resume stays in the browser');
    await h.ctx.close();
  });
}

section('1', 'Desktop 1440: full run, wrong choices advance nothing', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await page.click('.sidebar-item[data-nav="learn"]');
  await page.waitForSelector('#lrn-hub-body .lrn-card');
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('Your main agent')) || '');
  check(/4 actions/.test(card), 'hub lists the lesson with 4 actions', card);
  await start(page);
  await waitStep(page, 0);
  const at = checker(page, '1440');

  // Opening and cancelling, Hint and waiting earn nothing.
  await page.click(MENU); await page.click(PROFILE);
  await page.waitForSelector('#profile-dialog-overlay.visible');
  await page.click('#profile-dialog-overlay .mc-dialog-footer button:not(.btn-add)');
  await page.click('#lrn-bubble [data-lrn="hint"]');
  await page.waitForTimeout(600);
  check(await stepNow(page) === 0, 'cancel and Hint do not advance step 1');
  await cueOn(page, MENU, 'the menu again after Cancel');

  // The fixed type is explained, and saving it earns nothing.
  await chooseDefault(page, 'click', noCheck, 'project:researcher');
  await page.waitForFunction(() => /fixed practice type/.test(document.getElementById('lrn-bubble').innerText));
  ok('choosing Nora is explained in the bubble');
  await page.click(SAVE_DEFAULT);
  await page.waitForTimeout(700);
  check(await stepNow(page) === 0 && (await stored(page)).def === 'project:researcher', 'saving Nora stores it and does not advance');

  await chooseDefault(page, 'click', at);
  await openFloorStep(page, 'click', at);

  // A name with no face is not enough.
  await nameAgent(page, 'click', at, { face: false });
  await page.waitForTimeout(700);
  check(await stepNow(page) === 2, 'a name without a face does not advance identity');
  await nameAgent(page, 'click', at);
  await waitStep(page, 3);

  // Another agent picked in the composer is not the main agent.
  await page.click('.agent-rail-new');
  await page.waitForSelector(COMPOSER);
  await page.selectOption(`.modal-window[data-modal-id="${PID}"] .composer-character-row select`, 'project:planner');
  await page.fill(COMPOSER, 'Plan something');
  await page.press(COMPOSER, 'Enter');
  await page.waitForFunction(() => /different agent/.test(document.getElementById('lrn-bubble').innerText));
  await page.waitForTimeout(700);
  check(await stepNow(page) === 3, 'a chat opened as another agent does not finish the lesson');
  if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, 'learn-main-agent-1440-3-other-agent.png') });

  await startChat(page, 'click', at);
  await waitDone(page);
  if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, 'learn-main-agent-1440-4-done.png') }); }
  const s = await stored(page);
  check(s.sessions.length === 2, 'the other chat and the lead chat are separate', JSON.stringify(s.sessions));
  const lead = s.sessions.find((x) => x.ref === 'project:helper');
  check(!!lead, 'the lead chat opened as the default', JSON.stringify(s.sessions));
  check(serverWrites(h).length === 0, 'zero server writes', JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, 'no practice id reached the server', JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, 'no page errors or native dialogs', JSON.stringify(realErrors(h)));

  // Leaving puts the practice project away.
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active && !document.getElementById('lrn-root'));
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
  const after = await page.evaluate((pid) => ({
    practiceWindow: openModals.has(pid), tabs: agentHistory.filter((x) => x.projectId === pid).length,
    cache: Object.keys(agentStatusCache).filter((k) => /learn-main/.test(k)).length,
    projects: allProjects.map((p) => p.id + ':' + (p.default_character || '')),
    persona: !!document.querySelector('.persona-editor'),
    dialog: !!document.querySelector('#profile-dialog-overlay.visible'),
    gate: window.providerAuthKnownBad('claude'),
  }), PID);
  check(!after.practiceWindow && !after.tabs && !after.cache && !after.persona && !after.dialog, 'leaving clears the practice window, chats and overlays', JSON.stringify(after));
  check(after.projects.join() === 'real_home:', 'the real project is unchanged', after.projects.join());
  check(after.gate === true, 'the real sign-in check is back after leaving');
  await h.ctx.close();
});

section('2', '960 with reduced motion', async () => {
  const h = await newPage(browser, { width: 960, height: 800, reducedMotion: true });
  await boot(h);
  await start(h.page);
  await playLesson(h.page, 'click', checker(h.page, '960'));
  check(await h.page.evaluate(() => document.getElementById('lrn-root').classList.contains('lrn-quiet')), 'quiet effects follow reduced motion');
  await finishChecks(h, '960');
  await h.ctx.close();
});

section('3', '390 touch', async () => {
  const h = await newPage(browser, { width: 390, height: 844, touch: true });
  await boot(h);
  await start(h.page);
  await playLesson(h.page, 'touch', checker(h.page, '390'));
  if (SHOT_DIR) { await h.page.waitForTimeout(900); await h.page.screenshot({ path: resolve(SHOT_DIR, 'learn-main-agent-390-4-done.png') }); }
  await checkPhoneFit(h.page, check, 4);
  await finishChecks(h, '390');
  await h.ctx.close();
});

async function saveLayout(page) {
  return page.evaluate(() => {
    const save = document.getElementById('pe-save');
    const r = save.getBoundingClientRect();
    const card = document.getElementById('lrn-bubble');
    const b = card.getBoundingClientRect();
    const body = card.querySelector('.lrn-body');
    const points = [[r.left + 2, r.top + 2], [r.right - 2, r.bottom - 2],
      [r.left + r.width / 2, r.top + r.height / 2]];
    return { r: r.toJSON(), b: b.toJSON(), x: points[2][0], y: points[2][1],
      hits: points.map(([x, y]) => save.contains(document.elementFromPoint(x, y))),
      expanded: body.getBoundingClientRect().height > 0 && body.innerText.trim().length > 0
        && b.top >= 24 && b.bottom <= innerHeight && b.left >= 0 && b.right <= innerWidth };
  });
}

for (const mode of ['classic', 'timeline']) {
  for (const scroll of ['top', 'bottom']) {
    const tag = `390-${mode}-${scroll}`;
    section(tag, `390 touch: Save with the editor scrolled to the ${scroll}, ${mode}`, async () => {
      const h = await newPage(browser, { width: 390, height: 844, touch: true,
        storage: { mc_conversation_view: mode } });
      const { page } = h;
      try {
        await boot(h);
        check(await page.evaluate(async () => (await import('/static/js/agent-timeline.js')).timelineEnabled()) === (mode === 'timeline'),
          `${tag}: the selected conversation view is active`);
        await start(page);
        await waitStep(page, 0);
        await chooseDefault(page, 'touch', noCheck);
        await openFloorStep(page, 'touch', noCheck);
        await page.tap(PENCIL);
        await cueOn(page, '#pe-name-pick', 'Let it choose for Goes by');
        await page.fill('#pe-agent-name', 'Robin');
        const pane = page.locator('.persona-editor .pe-scroll');
        const scrollToEdge = async () => {
          await pane.evaluate((el, edge) => { el.scrollTop = edge === 'top' ? 0 : el.scrollHeight; }, scroll);
          const edge = await pane.evaluate(el => ({ top: el.scrollTop, max: el.scrollHeight - el.clientHeight }));
          check(edge.max > 0 && (scroll === 'top' ? edge.top < 1 : edge.top >= edge.max - 1),
            `${tag}: the fields are at the ${scroll}`, JSON.stringify(edge));
        };
        await scrollToEdge();
        await page.waitForTimeout(500);   // two placement ticks after scrolling
        if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, `learn-main-agent-${tag}-face.png`) });
        const choosing = await saveLayout(page);
        check(choosing.expanded, `${tag}: the lesson card stays readable while choosing a face`, JSON.stringify(choosing));
        check(choosing.hits.every(Boolean), `${tag}: Save is clear while the cue is on the fields`,
          `${tag}: the lesson card covers Save while choosing a face: ${JSON.stringify(choosing)}`);
        await page.fill('#pe-avatar', 'fig:librarian');
        await scrollToEdge();
        await cueOn(page, '#pe-save', 'Save changes');
        if (SHOT_DIR) await page.screenshot({ path: resolve(SHOT_DIR, `learn-main-agent-${tag}-save.png`) });
        const layout = await saveLayout(page);
        check(layout.expanded, `${tag}: the expanded lesson card is readable`, JSON.stringify(layout));
        check(layout.hits.every(Boolean), `${tag}: Save is visible across the entire button`, JSON.stringify(layout));
        await page.touchscreen.tap(layout.x, layout.y);
        await waitStep(page, 3, 'active', 4000);
        check((await stored(page)).agent?.agent_name === 'Robin', `${tag}: tapping Save advances the lesson`);
        check(!serverWrites(h).length && !practiceOnWire(h).length, `${tag}: the editor stays in the browser`);
      } finally { await h.ctx.close(); }
    });
  }
}

section('practice-reads', 'Practice side reads have the same empty shape as the live routes', async () => {
  const h = await newPage(browser);
  const { page } = h;
  try {
    await boot(h);
    await start(page);
    const data = await page.evaluate(async (pid) => {
      const call = async (path, method = 'GET') => {
        const r = await fetch(`/api/project/${pid}${path}`, { method });
        return { status: r.status, body: await r.json() };
      };
      const poll = await call('/test-runs?limit=100&view=poll');
      return { runs: await call('/test-runs'), poll,
        delta: await call(`/test-runs?limit=100&view=poll&since=${poll.body.revision}`),
        browser: await call('/browser/status'), replies: await call('/quick-replies'),
        nested: await call('/test-runs/missing'), write: await call('/quick-replies', 'PUT') };
    }, PID);
    const empty = (reply, shape) => reply.status === 200 && Object.keys(reply.body).length === shape.length
      && shape.every(key => Array.isArray(reply.body[key]) && reply.body[key].length === 0);
    check(empty(data.runs, ['runs']), '/test-runs has an empty run list', JSON.stringify(data.runs));
    const { revision, page_size, ...initial } = data.poll.body;
    check(typeof revision === 'string' && revision.length > 0 && page_size === 0
      && empty({ ...data.poll, body: initial }, ['runs', 'flows']), 'test-run poll sees an empty first page', JSON.stringify(data.poll));
    const { revision: next, page_size: size, delta, ...changes } = data.delta.body;
    check(next === revision && size === 0 && delta === true
      && empty({ ...data.delta, body: changes }, ['runs', 'flows', 'removed_flows']), 'test-run poll sees an empty delta', JSON.stringify(data.delta));
    check(empty(data.browser, ['sessions']), '/browser/status has an empty session list', JSON.stringify(data.browser));
    check(empty(data.replies, ['global', 'project', 'hidden']), '/quick-replies has three empty lists', JSON.stringify(data.replies));
    check(data.nested.status === 404 && data.write.status === 403 && data.write.body.practice_only,
      'nested test-run GET and quick-reply PUT still refused', JSON.stringify([data.nested, data.write]));
    check(!serverWrites(h).length && !practiceOnWire(h).length, 'none of the practice requests reached the server', JSON.stringify(h.server.calls));
  } finally { await h.ctx.close(); }
});

section('4', 'Keyboard through profile, editor and chat, with a sidebar click', async () => {
  const h = await newPage(browser);
  await boot(h);
  await start(h.page);
  await playLesson(h.page, 'keyboard', noCheck);
  await finishChecks(h, 'keyboard');
  await h.ctx.close();
});

section('5', 'Reload, closed windows, a default that vanished', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  await waitStep(page, 0);
  await chooseDefault(page, 'click', noCheck);
  await waitStep(page, 1);

  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await start(page);
  await waitStep(page, 1);
  check((await stored(page)).def === 'project:helper', 'reload keeps the chosen default and resumes at Open the Floor');
  await page.evaluate((pid) => window.openProjectModal(pid), PID);
  // A maximized window covers desktop navigation. Back reveals it without opening the Floor.
  await page.locator(`.modal-window[data-modal-id="${PID}"] .modal-maximize`).click();
  await page.click('#lrn-bubble [data-lrn="back-main-agent"]');
  check(!await page.evaluate(() => openModals.has('__floor')), 'Back to navigation does not open the Floor');
  await openFloorStep(page, 'click', checker(page, 'reload'));
  await cueOn(page, PENCIL, 'the pencil after reload');

  // Closing the editor half way is walked back to.
  await page.click(PENCIL);
  await page.waitForSelector('#pe-agent-name');
  await page.click('#pe-cancel');
  await cueOn(page, PENCIL, 'the pencil after closing the editor');
  await nameAgent(page, 'click', noCheck);
  await waitStep(page, 3);

  // The default is cleared underneath the lesson: pause, resume, go back to step 1.
  await page.click('#lrn-bubble [data-lrn="pause"]');
  await page.evaluate(async (pid) => {
    await fetch('/api/project/' + pid, { method: 'POST', body: JSON.stringify({ default_character: '' }) });
  }, PID);
  await page.click('#lrn-bubble [data-lrn="resume"]');
  await waitStep(page, 0);
  check(/no longer saved/.test(await bubbleText(page)), 'a vanished default sends the lesson back and says so');
  await chooseDefault(page, 'click', noCheck);
  // The previously opened Floor is available through navigation again.
  await waitStep(page, 1);
  check(await page.evaluate(() => openModals.get('__floor')?.minimized), 'an already open Floor is minimized for the navigation step');
  await page.click('.sidebar-item[data-nav="floor"]');
  // Saved identity is still complete.
  await waitStep(page, 3);
  await startChat(page, 'click', noCheck);
  await waitDone(page);
  await finishChecks(h, 'after reload');
  await h.ctx.close();
});

section('6', 'The user’s own chat window, draft and Claydo session come back', async () => {
  const claydo = JSON.stringify({ history: [{ role: 'user', content: 'my own question' }], mode: 'help' });
  const h = await newPage(browser, { storage: { mc_claydo_session: claydo } });
  const { page } = h;
  await boot(h);
  await page.evaluate(() => window.openProjectModal('real_home'));
  await page.waitForSelector('#agent-task-real_home');
  await page.fill('#agent-task-real_home', 'my unsent words');
  await page.waitForSelector('.composer-character-row select option[value="global:code-reviewer"]', { state: 'attached' });
  await page.selectOption('.composer-character-row select', 'global:code-reviewer');
  const claydoBefore = await page.evaluate(() => localStorage.getItem('mc_claydo_session'));
  check(/my own question/.test(claydoBefore), 'the seeded Claydo conversation is loaded', String(claydoBefore));
  await start(page);
  await playLesson(page, 'click', noCheck);
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active);
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
  if (!(await page.evaluate(() => openModals.has('real_home')))) await page.evaluate(() => window.openProjectModal('real_home'));
  await page.waitForSelector('#agent-task-real_home');
  // The persona list is re-read on leave; wait for the real one to land.
  await page.waitForSelector('.modal-window[data-modal-id="real_home"] .composer-character-row select option[value="global:code-reviewer"]', { state: 'attached', timeout: 5000 })
    .catch(() => {});
  const mine = await page.evaluate(() => ({
    draft: document.getElementById('agent-task-real_home').value,
    persona: (document.querySelector('.modal-window[data-modal-id="real_home"] .composer-character-row select') || {}).value,
    claydo: localStorage.getItem('mc_claydo_session'),
  }));
  check(mine.draft === 'my unsent words', 'the unsent draft is still there', mine.draft);
  check(mine.persona === 'global:code-reviewer', 'the composer pick is still there', String(mine.persona));
  check(mine.claydo === claydoBefore, 'the Claydo conversation is untouched', String(mine.claydo));
  check(practiceOnWire(h).length === 0, 'no practice id reached the server', JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, 'no page errors or native dialogs', JSON.stringify(realErrors(h)));
  check(serverWrites(h).length === 0, 'zero server writes', JSON.stringify(serverWrites(h)));
  await h.ctx.close();
});

const wanted = process.argv.slice(2);
const queue = SECTIONS.filter((s) => !wanted.length || wanted.includes(s.id));
const count = queue.length, started = Date.now();
const workers = Math.max(1, Number(process.env.MC_SMOKE_CONCURRENCY) || 3);
browser = await chromium.launch();
try {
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
} finally { await browser.close(); }
console.log(`\n${bad ? 'FAIL' : 'OK'}: ${total} checks in ${count} section(s), ${bad} failed, ${((Date.now() - started) / 1000).toFixed(1)}s, ${workers} at a time`);
process.exit(bad ? 1 : 0);
