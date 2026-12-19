#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 4: the "Agents working side by side" lesson
 * ('side-by-side-v1', static/js/learn-lessons/side-by-side.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-more-chats.mjs. Every request that reaches the
 * "server" is recorded. No provider is installed or signed in.
 *
 * Covered:
 *   - three steps, each earned only by the chat on screen, the practice
 *     project's saved setting and the merged-back line on screen
 *   - the hand points at the real next control on every step
 *   - wrong choices (other chat, Cancel, tick without Save, another field
 *     saved, another tab, waiting, Hint) advance nothing
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - the install-wide worktree switch: named when off, not mentioned when on
 *   - reload mid-lesson resumes; copies switched off again rewinds; Replay
 *   - the user's own chat window, draft, persona and Claydo session come back
 *   - zero server writes, real project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-side-by-side.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-side-by-side.mjs 1 3    only those sections
 * Screenshots go to MC_SMOKE_SHOT_DIR if set, else are skipped.
 * Exit 0 = all cases behave; 1 = a case regressed / harness error.
 */
import { readFileSync, readdirSync, mkdirSync } from 'node:fs';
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
const AVATAR_DIR = resolve(REPO_ROOT, 'assets', 'avatars');
const FIGURES = readdirSync(AVATAR_DIR).filter((f) => f.endsWith('.webp')).map((f) => f.slice(0, -5)).slice(0, 8);
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const STATIC = loadStaticJsCss(REPO_ROOT);
const LESSON = 'side-by-side-v1';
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
const check = (cond, pass, failMsg) => (cond ? ok(pass) : fail(failMsg ? pass + ': ' + failMsg : pass));

async function newPage(browser, { width = 1440, height = 900, touch = false, reducedMotion = false, storage = null, config = {} } = {}) {
  const ctx = await browser.newContext({
    viewport: { width, height }, hasTouch: touch, isMobile: touch,
    reducedMotion: reducedMotion ? 'reduce' : 'no-preference',
  });
  const server = { calls: [] };
  const pageErrors = [];
  const watch = (p) => {
    p.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
    p.on('dialog', (d) => { pageErrors.push('native dialog: ' + d.message()); d.dismiss(); });
  };
  ctx.on('page', watch);
  // The pop-out starts life as about:blank, which has no storage.
  await ctx.addInitScript(() => {
    if (location.protocol !== 'http:') return;
    if (!sessionStorage.getItem('__lrn_seeded')) { sessionStorage.setItem('__lrn_seeded', '1'); localStorage.setItem('walkthrough_done', '1'); }
  });
  if (storage) await ctx.addInitScript((s) => { if (location.protocol === 'http:' && !localStorage.getItem('__lrn_s2')) { localStorage.setItem('__lrn_s2', '1'); for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); } }, storage);
  await ctx.route('**/*', (route) => {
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
    if (path === '/api/config') return json(config);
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
  const page = await ctx.newPage();
  await watchPhoneFit(page);
  return { ctx, page, server, pageErrors };
}

const booted = (page) => page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
async function boot(h) {
  await h.page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await booted(h.page);
}
async function reload(page) {
  await page.reload({ waitUntil: 'domcontentloaded' });
  await booted(page);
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
  check(hit === '', `${label} is reachable`, `it is ${hit}`);
}

// A status read that lands late redraws the chat and drops keyboard focus. A
// person is still reading then, so wait for the control to stay put.
const settled = (page, sel) => page.waitForFunction((s) => {
  const el = document.querySelector(s);
  if (!el) return false;
  if (window.__held !== el) { window.__held = el; window.__heldAt = performance.now(); }
  return performance.now() - window.__heldAt > 500;
}, sel, { polling: 100, timeout: 8000 });

const pressFor = (page, mode) => async (sel) => {
  if (mode === 'keyboard') { await settled(page, sel); await page.focus(sel); await page.keyboard.press('Enter'); }
  else if (mode === 'touch') await page.tap(sel);
  else await page.click(sel);
};
// Each cue: screenshot, the hand is on it, and the bubble is not.
const checker = (page, tag) => async (name, sel, label) => {
  await cueOn(page, sel, label);
  await clearOfBubble(page, sel, label);
  if (!SHOT_DIR) return;
  // The hand glides in first: take the picture once it has landed.
  await page.waitForFunction(() => /^(press|hold|rest|static)$/.test((document.getElementById('lrn-hand') || {}).dataset?.phase || ''),
    null, { polling: 'raf', timeout: 4000 }).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-side-by-side-${tag}-${name}.png`) });
};
const noCheck = async () => {};
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-side-by-side-${name}.png`) }); } };

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: no practice id reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const ROW = (n) => `${WIN} .conv-row[data-mcsid="learn-main-${n}"]`;
const FALLBACK = '#lrn-bubble [data-lrn="fallback"]';
const MENU = `${WIN} .modal-menu-btn`;
const SAFETY = `${WIN} [data-pm-action="safety"]`;
const ACTIVITY = `${WIN} [data-tab-name="activity"]`;
const TICK = '#pss-worktree_isolation';
const SAVE = '#pss-save';
const MERGED = `${WIN} .log-entry:first-child .log-msg`;

const visible = (page, sel) => page.waitForSelector(sel, { state: 'visible', timeout: 5000 });
const lesson = (page) => page.evaluate(() => ({
  chats: window.LearnPractice.mainAgent.sessions(),
  active: activeAgentTab[window.LearnPractice.PID] || '',
  isolated: window.LearnPractice.sideBySide.isolated(),
}));

async function openShared(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, ROW(2));
  await at('1-row', ROW(2), 'Sage’s chat');
  // Rows take no keyboard focus; the bubble's button makes the same call.
  await press(mode === 'keyboard' ? FALLBACK : ROW(2));
}

async function openSafety(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, MENU);
  await at('2-menu', MENU, 'the ⋮ menu');
  await press(MENU);
  await visible(page, SAFETY);
  await page.waitForTimeout(350);   // the menu slides in
  await at('2-safety', SAFETY, 'Safety');
  await press(SAFETY);
  await visible(page, TICK);
}

async function tickBox(page, mode) {
  if (mode !== 'keyboard') return pressFor(page, mode)(TICK);
  await settled(page, TICK);
  await page.focus(TICK);
  await page.keyboard.press('Space');
}

async function turnOn(page, mode, at) {
  const press = pressFor(page, mode);
  await openSafety(page, mode, at);
  await at('2-tick', TICK, 'the isolation box');
  await tickBox(page, mode);
  await page.waitForTimeout(300);
  await at('2-save', SAVE, 'Save');
  await press(SAVE);
}

async function openActivity(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, MENU);
  await at('3-menu', MENU, 'the ⋮ menu');
  await press(MENU);
  await visible(page, ACTIVITY);
  await page.waitForTimeout(350);
  await at('3-activity', ACTIVITY, 'Activity');
  await press(ACTIVITY);
}

async function playLesson(h, mode, at) {
  const { page } = h;
  await waitStep(page, 0);
  await openShared(page, mode, at);
  await waitStep(page, 1);
  await shot(page, `${page.viewportSize().width}-2-copies`);
  await turnOn(page, mode, at);
  await waitStep(page, 2);
  await openActivity(page, mode, at);
  await waitDone(page);
}

async function finishChecks(h, label) {
  const { page } = h;
  const s = await lesson(page);
  check(s.isolated && s.chats.length === 2, `${label}: copies saved on, two practice chats`, JSON.stringify(s));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  const lines = await page.$$eval(`${WIN} .log-entry .log-msg`, (n) => n.map((e) => e.textContent));
  check(lines.some((l) => /merged back: \S+ → master/.test(l)) && lines.some((l) => /needs manual merge/.test(l)),
    `${label}: Activity shows a merged copy and a kept one`, JSON.stringify(lines));
  wireChecks(h, label);
}

const leave = async (page) => {
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active && !document.getElementById('lrn-root'));
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
};

let browser;
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('1', 'Desktop 1440: full run, wrong choices advance nothing, leaving cleans up', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await page.click('.sidebar-item[data-nav="learn"]');
  await page.waitForSelector('#lrn-hub-body .lrn-card');
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('Agents working side by side')) || '');
  check(/3 actions/.test(card), 'hub lists the lesson with 3 actions', card);
  await start(page);
  await waitStep(page, 0);
  await visible(page, ROW(2));
  const at = checker(page, '1440');

  await page.click('#lrn-bubble [data-lrn="hint"]');
  await page.click(ROW(1));
  await page.waitForFunction(() => /no model ran/.test((document.getElementById('agent-output-learn-main-1') || {}).innerText || ''));
  await page.waitForTimeout(600);
  check(await stepNow(page) === 0, 'Hint and Robin’s chat do not advance step 1');
  await openShared(page, 'click', at);
  await waitStep(page, 1);
  await shot(page, '1440-1-shared-reply');
  const seen = await page.evaluate(() => {
    const out = document.getElementById('agent-output-learn-main-2');
    return out && out.getBoundingClientRect().width > 0 ? out.innerText : '';
  });
  check(/discount line is not in it any more/.test(seen), 'Sage’s chat stays up and says what was lost', seen.slice(0, 400));

  // Off to begin with, and the dialog says so.
  await openSafety(page, 'click', noCheck);
  check(!(await page.isChecked(TICK)), 'the practice project starts with the box unticked');
  await page.click('#pss-cancel');
  await openSafety(page, 'click', noCheck);
  await page.click(TICK);
  await page.click('#pss-cancel');
  await page.waitForTimeout(600);
  check(await stepNow(page) === 1 && !(await lesson(page)).isolated, 'Cancel, and a tick without Save, do not advance step 2');
  await openSafety(page, 'click', noCheck);
  await page.check('#pss-merge_requires_review');
  await page.click(SAVE);
  await page.waitForTimeout(700);
  check(await stepNow(page) === 1 && !(await lesson(page)).isolated, 'saving another box does not advance step 2');
  const note = await bubbleText(page);
  check(/main switch is off/.test(note) && /Separate copy for each extra agent/.test(note),
    'the bubble says the install switch is off and names the Settings row', note);
  await turnOn(page, 'click', at);
  await waitStep(page, 2);

  await visible(page, MENU);
  await page.click(MENU);
  await page.click(`${WIN} [data-tab-name="agent-log"]:visible`);
  await page.waitForTimeout(700);
  check(await stepNow(page) === 2, 'another tab does not advance step 3');
  await openActivity(page, 'click', at);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/real projects are untouched/.test(text) && /only while your folder/i.test(text), 'completion says when work comes back', text);
  await shot(page, '1440-4-done');
  await finishChecks(h, '1440');

  await leave(page);
  const after = await page.evaluate((pid) => ({
    practiceWindow: openModals.has(pid), tabs: agentHistory.filter((x) => x.projectId === pid).length,
    cache: Object.keys(agentStatusCache).filter((k) => /learn-main/.test(k)).length,
    projects: allProjects.map((p) => p.id + ':' + p.worktree_isolation + ':' + (p.activity_log || []).length),
    dialog: !!document.querySelector('#project-safety-overlay.visible'),
    gate: window.providerAuthKnownBad('claude'),
  }), PID);
  check(!after.practiceWindow && !after.tabs && !after.cache && !after.dialog,
    'leaving clears the practice window, chats and dialog', JSON.stringify(after));
  check(after.projects.join() === 'real_home:undefined:0', 'the real project is unchanged', after.projects.join());
  check(after.gate === true, 'the real sign-in check is back after leaving');
  await h.ctx.close();
});

for (const [id, tag, opts, mode] of [
  ['2', '960', { width: 960, height: 800, reducedMotion: true }, 'click'],
  ['3', '390', { width: 390, height: 844, touch: true }, 'touch'],
]) {
  section(id, `${tag}: full run`, async () => {
    const h = await newPage(browser, opts);
    await boot(h);
    await start(h.page);
    await playLesson(h, mode, checker(h.page, tag));
    if (opts.reducedMotion) check(await h.page.evaluate(() => document.getElementById('lrn-root').classList.contains('lrn-quiet')), 'quiet effects follow reduced motion');
    await shot(h.page, `${tag}-4-done`);
    if (opts.width === 390) await checkPhoneFit(h.page, check, 3);
    await finishChecks(h, tag);
    await h.ctx.close();
  });
}

section('4', 'Keyboard only', async () => {
  const h = await newPage(browser);
  await boot(h);
  await start(h.page);
  await playLesson(h, 'keyboard', noCheck);
  await finishChecks(h, 'keyboard');
  await h.ctx.close();
});

section('5', 'Install switch on, reload mid-lesson, copies switched off again, Replay', async () => {
  const h = await newPage(browser, { config: { worktree_isolation_enabled: true } });
  const { page } = h;
  await boot(h);
  await start(page);
  await waitStep(page, 0);
  await openShared(page, 'click', noCheck);
  await waitStep(page, 1);
  const note = await bubbleText(page);
  check(!/main switch is off/.test(note), 'no switch note when the install switch is on', note);

  await reload(page);
  await start(page);
  await waitStep(page, 1);
  check((await lesson(page)).chats.length === 2, 'reload keeps both chats and resumes at step 2');
  await turnOn(page, 'click', noCheck);
  await waitStep(page, 2);

  await reload(page);
  await start(page);
  await waitStep(page, 2);
  check((await lesson(page)).isolated, 'reload keeps the saved setting and resumes at step 3');

  // Switched off again: resuming step 3 sends the user back.
  await openSafety(page, 'click', noCheck);
  await page.click(TICK);
  await page.click(SAVE);
  await page.waitForFunction(() => !window.LearnPractice.sideBySide.isolated());
  await reload(page);
  await start(page);
  await waitStep(page, 1);
  check(/off again/.test(await bubbleText(page)), 'the bubble says why it went back');
  await turnOn(page, 'click', noCheck);
  await waitStep(page, 2);
  await openActivity(page, 'click', noCheck);
  await waitDone(page);

  await page.click('#lrn-bubble [data-lrn="replay"]');
  await waitStep(page, 0);
  const s = await lesson(page);
  check(!s.isolated && s.chats.length === 2, 'Replay starts with copies off and only the seeded chats', JSON.stringify(s));
  await playLesson(h, 'click', noCheck);
  await finishChecks(h, 'reload and replay');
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
  await playLesson(h, 'click', noCheck);
  await leave(page);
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
  wireChecks(h, 'own work');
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
