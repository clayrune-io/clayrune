#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 9: the "Work on a timer" lesson ('timer-v1',
 * static/js/learn-lessons/timer.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-backlog.mjs. Every request that reaches the "server"
 * is recorded. The fixture holds a real schedule and a real project. No
 * provider is installed or signed in.
 *
 * Covered:
 *   - four steps, each earned only by the Scheduler open, the schedule in the
 *     practice store and on screen, its switch off then on, and the check-in
 *     setting saved
 *   - the hand points at the real next control on every step
 *   - wrong choices (waiting, Hint, a form without Create, an empty task,
 *     Run Now, the pause switch, only switching off, Delete, ticking
 *     check-ins and closing) advance nothing and never strand the user
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - reload mid-lesson resumes at each step; Replay starts clean
 *   - the real schedule is never drawn in practice and is the only one after
 *     Leave (window, banner, calendar); a Scheduler left open comes back
 *   - the user's own draft, persona, open window and Claydo session come back
 *   - zero server writes, the real schedule and project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-timer.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-timer.mjs 1 3    only those sections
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
const FIGURES = readdirSync(AVATAR_DIR).filter((f) => f.endsWith('.webp')).map((f) => f.slice(0, -5)).slice(0, 8);
const ORIGIN = 'http://mc.smoke.test';
const SHOT_DIR = process.env.MC_SMOKE_SHOT_DIR || '';
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
const STATIC = loadStaticJsCss(REPO_ROOT);
const LESSON = 'timer-v1';
const PID = 'learn_practice';

const REAL_TASK = 'My real nightly report';
const REAL_SCHEDULE = {
  id: 'real-sched', project_id: 'real_home', project_name: 'Real Home', task: REAL_TASK,
  description: '', schedule_type: 'daily', time: '23:30', days: [], interval_minutes: 60, run_at: '',
  cron_expr: '', enabled: true, continue_session: true, last_run: null,
  next_run: new Date(Date.now() + 20 * 60000).toISOString(),
};
const REAL_PROJECT = {
  id: 'real_home', name: 'Real Home', status: 'active', domain: 'general', emoji: '🧪',
  description: 'The real one.', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  backlog_open_count: 0, backlog_total_count: 0, backlog_done_count: 0, backlog_seq: 0,
  backlog_next_text: '',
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

async function newPage(browser, { width = 1440, height = 900, touch = false, reducedMotion = false, storage = null } = {}) {
  const ctx = await browser.newContext({
    viewport: { width, height }, hasTouch: touch, isMobile: touch,
    reducedMotion: reducedMotion ? 'reduce' : 'no-preference',
  });
  const server = { calls: [] };
  const pageErrors = [];
  ctx.on('page', (p) => {
    p.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
    p.on('dialog', (d) => { pageErrors.push('native dialog: ' + d.message()); d.dismiss(); });
  });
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
    if (path === '/api/config') return json({ scheduler_paused: true });
    if (path === '/api/schedules') return json([REAL_SCHEDULE]);
    if (path === '/api/recent-runs') return json({ runs: [] });
    if (path === '/api/automation/suggestions') return json([]);
    if (path === '/api/steward/loop-health') return json({ enabled: [] });
    if (path === '/api/steward-role/assignments') return json({ assignments: [], blockers: [] });
    if (path === '/api/agent/providers') return json({ providers: PROVIDERS });
    if (path === '/api/agent/claude/auth-status') return json({ ok: false, reason: 'not_logged_in', last_probe_at: '2026-09-09T00:00:00Z' });
    if (path === '/api/characters') return json(REAL_CHARACTERS);
    if (path === '/api/avatars') return json({ figures: FIGURES });
    if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: { rooms: 0, figures: 0, quiet: 0, bench: 0 }, activity_states: false, poll_seconds: 5 });
    if (path === '/api/project/real_home/agent/status') return json({ sessions: [] });
    if (path === '/api/project/real_home/conversations') return json([]);
    if (path === '/api/project/real_home/agent/log') return json([]);
    if (path === '/api/project/real_home/backlog') return json([]);
    if (path === '/api/background-jobs') return json({ jobs: [], covered: [], now: Date.now() / 1000 });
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
const bubbleText = (page) => page.evaluate(() => (document.getElementById('lrn-bubble') || {}).innerText || '');
const start = (page) => page.evaluate((id) => window.LearnEngine.start(id, 'smoke'), LESSON);
const serverWrites = (h) => h.server.calls.filter((c) => c.method !== 'GET' && c.method !== 'HEAD');
const practiceOnWire = (h) => h.server.calls.filter((c) => /learn_practice|learn-pip|learn\.practice|\blp-/.test(c.path + c.body));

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
    }, sel, { timeout: 5000 });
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
    return at && (el === at || el.contains(at)) ? '' : (at && at.closest('.lrn-bubble') ? 'under the bubble' : 'covered by ' + (at && at.className));
  }, sel);
  check(hit === '', `${label} is reachable`, `it is ${hit}`);
}

// A list refresh redraws the rows and drops keyboard focus. A person is still
// reading then, so wait for the control to stay put.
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
// Each cue: the hand is on it, the bubble is not, then a screenshot.
const checker = (page, tag) => async (name, sel, label) => {
  await cueOn(page, sel, label);
  await clearOfBubble(page, sel, label);
  if (tag === '390') await checkHandRests(page, check, sel, label);
  if (!SHOT_DIR) return;
  // The hand glides in first: take the picture once it has landed.
  await page.waitForFunction(() => /^(press|hold|rest|static)$/.test((document.getElementById('lrn-hand') || {}).dataset?.phase || ''),
    null, { polling: 'raf', timeout: 4000 }).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-timer-${tag}-${name}.png`) });
};
const noCheck = async () => {};
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-timer-${name}.png`) }); } };

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: nothing from practice reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const SCHED = '.modal-window[data-modal-id="__scheduler"]';
const CALENDAR = '.modal-window[data-modal-id="__calendar"]';
const NAV = '.sidebar-item[data-nav="scheduler"]';
const DRAWER = '.mobile-drawer-item[data-nav="scheduler"]';
const BURGER = '#mc-hamburger-btn';
const LIST = `${SCHED} #schedule-list`;
const ADD = `${SCHED} button[onclick="showScheduleForm()"]`;
const TASK = `${SCHED} #sched-task`;
const CREATE = `${SCHED} .btn-sched-save`;
const CARD = `${SCHED} #schedule-list .schedule-card`;
const SWITCH = `${CARD} .schedule-toggle`;
const RUNNOW = `${CARD} button[onclick*="runScheduleNow"]`;
const MENU = `${WIN} .modal-menu-btn`;
const PROFILE = `#modal-menu-${PID}.open [data-pm-action="profile"]`;
const TICK = '#profile-dialog-box [name="checkin_enabled"]';
const SAVE = '#profile-dialog-box [data-pfd-action="save"]';
const FALLBACK = '#lrn-bubble [data-lrn="fallback"]';
const TEXT = 'Summarise the workshop notes';

const visible = (page, sel) => page.waitForSelector(sel, { state: 'visible', timeout: 5000 });
const schedules = (page) => page.evaluate(() => window.LearnPractice.timer.schedules());
const checkin = (page) => page.evaluate(() => window.LearnPractice.timer.checkin());
const textHas = (page, sel, re) => page.waitForFunction(([s, r]) => new RegExp(r).test((document.querySelector(s) || {}).textContent || ''),
  [sel, re.source], { timeout: 6000 });
const bubbleSays = (page, re) => textHas(page, '#lrn-bubble', re);
const stays = async (page, step, label) => {
  await page.waitForTimeout(800);
  const s = await page.evaluate(() => window.LearnEngine.state);
  check(s.step === step && s.phase === 'active', label, JSON.stringify(s));
};
const names = (page) => page.evaluate((s) => Array.from(document.querySelectorAll(s), (e) => e.textContent.trim()), `${CARD} .schedule-card-task`);
// The app's own confirm box stands in for a person saying yes.
const sayYes = (page) => page.evaluate(() => { window.__confirm = window.__confirm || window.confirm; window.confirm = () => true; });
const confirmBack = (page) => page.evaluate(() => { window.confirm = window.__confirm; });

async function open(page, mode, at) {
  const press = pressFor(page, mode);
  if (await page.evaluate(() => window.matchMedia('(max-width: 960px)').matches)) {
    await visible(page, BURGER);
    await at('1a-menu', BURGER, 'the menu button');
    await press(BURGER);
    await visible(page, DRAWER);
    await at('1b-automation', DRAWER, '“Automation” in the menu');
    await press(DRAWER);
    return;
  }
  await visible(page, NAV);
  await at('1-automation', NAV, '“Automation” in the side bar');
  // The side bar row is not focusable: the card's button is the keyboard path.
  await press(mode === 'keyboard' ? FALLBACK : NAV);
}
async function create(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, ADD);
  await at('2a-add', ADD, '“+ Add Schedule”');
  await press(ADD);
  await visible(page, TASK);
  await at('2b-task', TASK, 'the task box');
  if (mode === 'keyboard') { await settled(page, TASK); await page.focus(TASK); await page.keyboard.type(TEXT); }
  else await page.fill(TASK, TEXT);
  await at('2c-create', CREATE, '“Create”');
  await press(CREATE);
}
async function stop(page, mode, at) {
  const press = pressFor(page, mode);
  // The switch is not a button: the card's button is the keyboard path.
  const flip = () => press(mode === 'keyboard' ? FALLBACK : SWITCH);
  await visible(page, SWITCH);
  await at('3a-off', SWITCH, 'the switch that is on');
  const covered = await page.evaluate((sel) => {
    const a = document.querySelector(sel).getBoundingClientRect();
    const b = document.getElementById('lrn-bubble').getBoundingClientRect();
    return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  }, CARD);
  check(!covered, 'the whole schedule row, with its next run, is clear of the lesson card');
  await flip();
  await page.waitForSelector(`${SWITCH}:not(.on)`);
  await bubbleSays(page, /It is off and will not run/);
  await at('3b-on', SWITCH, 'the switch that is off');
  await flip();
}
async function checkins(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, MENU);
  await at('4a-menu', MENU, 'the ⋮ menu');
  await press(MENU);
  await visible(page, PROFILE);
  await at('4b-profile', PROFILE, '“Edit Profile”');
  await press(PROFILE);
  await visible(page, TICK);
  await page.waitForSelector(`${TICK}:not([disabled])`);
  await at('4c-tick', TICK, '“Lead check-ins”');
  if (mode === 'keyboard') { await page.focus(TICK); await page.keyboard.press('Space'); }
  else await press(TICK);
  await at('4d-save', SAVE, '“Save”');
  await press(SAVE);
}
const ACTIONS = [open, create, stop, checkins];

async function playLesson(h, mode, at, from = 0) {
  const { page } = h;
  for (let i = from; i < ACTIONS.length; i++) {
    await waitStep(page, i);
    await ACTIONS[i](page, mode, at);
  }
  await waitDone(page);
}

async function finishChecks(h, label) {
  const { page } = h;
  const list = await schedules(page);
  check(list.length === 1 && list[0].task === TEXT && list[0].enabled && list[0].was_off && !!list[0].next_run
    && list[0].project_id === PID, `${label}: one practice schedule, stopped and started again`, JSON.stringify(list));
  check((await checkin(page)).checkin_enabled === true, `${label}: check-ins are saved on`, JSON.stringify(await checkin(page)));
  const refused = await page.evaluate((n) => window.LearnPractice.refused.slice(n), h.refusedBefore || 0);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  wireChecks(h, label);
}

const leave = async (page) => {
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active && !document.getElementById('lrn-root'));
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
};

// What the app still holds once practice is over.
const residue = (page) => page.evaluate(() => ({
  project: openModals.has('learn_practice'),
  scheduler: openModals.has('__scheduler'),
  calendar: openModals.has('__calendar'),
  dialog: !!document.querySelector('#profile-dialog-overlay.visible'),
  projects: allProjects.map((p) => p.id),
}));

// Every place a schedule is drawn shows the real one only.
async function onlyReal(page, label) {
  await page.evaluate(() => window.openScheduler());
  await textHas(page, LIST, /My real nightly report/);
  const list = await names(page);
  check(list.join() === REAL_TASK, `${label}: the Scheduler lists only the real schedule`, list.join());
  await textHas(page, '#scheduler-pause-bar', /PAUSED/);
  ok(`${label}: the real pause is shown again`);
  await page.evaluate(() => window.openSchedulerCalendar());
  await textHas(page, CALENDAR, /Real Home|My real nightly report/);
  const cal = await page.evaluate((s) => document.querySelector(s).innerHTML, CALENDAR);
  check(!cal.includes(TEXT) && !cal.includes('Learn practice'), `${label}: the calendar draws the real schedule and no practice one`);
  await page.evaluate(() => { closeModalById('__calendar'); closeModalById('__scheduler'); });
  await page.evaluate(() => window.refreshScheduleBanner());
  await page.waitForTimeout(400);
  const found = await page.evaluate((t) => document.body.innerHTML.includes(t), TEXT);
  check(!found, `${label}: the practice schedule is nowhere on the page`);
}

let browser;
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('1', 'Desktop 1440: full run, wrong choices advance nothing, leaving cleans up', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await page.click('.sidebar-item[data-nav="learn"]');
  await page.waitForSelector('#lrn-hub-body .lrn-card');
  const card = await page.evaluate(() => Array.from(document.querySelectorAll('#lrn-hub-body .lrn-card'), (c) => c.innerText)
    .find((t) => t.includes('Work on a timer')) || '');
  check(/4 actions/.test(card) && /Practice only/.test(card), 'hub lists the lesson with 4 actions', card);
  await start(page);
  await waitStep(page, 0);
  const at = checker(page, '1440');
  check(/nothing here will ever start/.test(await bubbleText(page)), 'the first card says nothing will start', await bubbleText(page));
  await page.click('#lrn-bubble [data-lrn="hint"]');
  await stays(page, 0, 'waiting and Hint advance nothing before Automation is open');
  await open(page, 'click', at);

  await waitStep(page, 1);
  await visible(page, ADD);
  await textHas(page, LIST, /No scheduled tasks yet/);
  ok('the practice list is empty: the real schedule is not shown');
  await textHas(page, '#scheduler-pause-bar', /Scheduled runs are active/);
  ok('the practice window does not report the real pause');
  // The global switch is inert: no passcode prompt, no write, still shown on.
  await page.click('#scheduler-pause-bar .schedule-toggle');
  await page.waitForTimeout(500);
  check(await page.evaluate(() => /Scheduled runs are active/.test(document.getElementById('scheduler-pause-bar').textContent)
    && ![...openModals.keys()].some((k) => k.startsWith('__human-proof'))), 'the pause switch does nothing in practice and asks for no passcode');
  check(serverWrites(h).length === 0, 'the pause switch sent nothing', JSON.stringify(serverWrites(h)));
  const refusedByPause = await page.evaluate(() => window.LearnPractice.refused);
  check(refusedByPause.length === 1 && refusedByPause[0].path === '/api/config', 'practice refused the pause write and nothing else', JSON.stringify(refusedByPause));
  h.refusedBefore = refusedByPause.length;
  await at('2a-add', ADD, '“+ Add Schedule”');
  await page.click(ADD);
  await visible(page, TASK);
  await at('2b-task', TASK, 'the task box');
  await page.fill(TASK, TEXT);
  await stays(page, 1, 'a filled form without Create advances nothing');
  check((await schedules(page)).length === 0, 'nothing is saved before Create');
  await page.fill(TASK, '');
  await page.click(CREATE);
  await stays(page, 1, 'Create with no task advances nothing');
  const asked = h.pageErrors.indexOf('native dialog: Project and task are required');
  check(asked >= 0, 'the real form asks for a task');
  if (asked >= 0) h.pageErrors.splice(asked, 1);
  check((await schedules(page)).length === 0, 'an empty task saves nothing');
  await page.fill(TASK, TEXT);
  await at('2c-create', CREATE, '“Create”');
  await page.click(CREATE);

  await waitStep(page, 2);
  await visible(page, SWITCH);
  check((await names(page)).join() === TEXT, 'the list shows the practice schedule only', (await names(page)).join());
  const meta = await page.innerText(`${CARD} .schedule-card-meta`);
  check(/Next: (in |\d)/.test(meta) && /Daily at/.test(meta), 'the row shows when it repeats and its next run', meta);
  await stays(page, 2, 'a schedule that is merely on advances nothing');
  await page.click(RUNNOW);
  await textHas(page, 'body', /Nothing runs in practice, so there is no run/);
  ok('Run Now only explains itself in practice');
  check((await schedules(page))[0].last_run === null, 'Run Now ran nothing');
  await page.click(SWITCH);
  await bubbleSays(page, /It is off and will not run/);
  await stays(page, 2, 'switching it off alone advances nothing');
  // Deleted: the card says so and points back at adding one.
  await sayYes(page);
  await page.click(`${CARD} button[onclick^="deleteSchedule"]`);
  await bubbleSays(page, /That schedule was deleted/);
  await confirmBack(page);
  await create(page, 'click', noCheck);
  await stays(page, 2, 'a re-added schedule still needs switching off and on');
  await stop(page, 'click', at);

  await waitStep(page, 3);
  const last = await bubbleText(page);
  check(/work left hanging/.test(last) && /by email if set up/.test(last), 'the last card says what a check-in is and where it speaks', last);
  await visible(page, MENU);
  await page.click(MENU);
  await page.click(PROFILE);
  await page.waitForSelector(`${TICK}:not([disabled])`);
  await page.click(TICK);
  await stays(page, 3, 'a tick without Save advances nothing');
  await page.click('#profile-dialog-box .mc-dialog-close');
  await stays(page, 3, 'closing the dialog unsaved advances nothing');
  check(!(await checkin(page)).checkin_enabled, 'nothing was saved');
  await checkins(page, 'click', at);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/has to be running/.test(text) && /switch at the top of Automation/.test(text) && /a scheduled agent suggests wait for your yes/.test(text)
    && /never start/.test(text) && /real projects are untouched/.test(text), 'completion copy', text);
  await shot(page, '1440-5-done');
  await finishChecks(h, '1440');

  await leave(page);
  const after = await residue(page);
  check(!after.project && !after.scheduler && !after.calendar && !after.dialog && after.projects.join() === 'real_home',
    'leaving closes the practice windows and dialog', JSON.stringify(after));
  await onlyReal(page, 'after leave');
  wireChecks(h, 'after leave');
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
    await shot(h.page, `${tag}-5-done`);
    if (opts.width === 390) await checkPhoneFit(h.page, check, 4);
    await finishChecks(h, tag);
    await leave(h.page);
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

section('5', 'Reload at every step, then Replay', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  for (let i = 0; i < ACTIONS.length; i++) {
    await waitStep(page, i);
    await reload(page);
    await start(page);
    await waitStep(page, i);
    await ACTIONS[i](page, 'click', noCheck);
  }
  await waitDone(page);
  ok('every step resumed after a reload and could be finished');
  await finishChecks(h, 'reload');

  await page.click('#lrn-bubble [data-lrn="replay"]');
  await waitStep(page, 0);
  check((await schedules(page)).length === 0 && !(await checkin(page)).checkin_enabled, 'Replay starts clean',
    JSON.stringify([await schedules(page), await checkin(page)]));
  await playLesson(h, 'click', noCheck);
  await finishChecks(h, 'replay');
  await h.ctx.close();
});

section('6', 'The user’s own Scheduler, window, draft, persona and Claydo session come back', async () => {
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
  await page.evaluate(() => window.openScheduler());
  await textHas(page, LIST, /My real nightly report/);
  await start(page);
  await waitStep(page, 0);
  check(!(await page.$(SCHED)), 'the Scheduler that held the real list is closed for practice');
  await playLesson(h, 'click', noCheck);
  await leave(page);
  await textHas(page, LIST, /My real nightly report/);
  ok('the Scheduler the user had open comes back, with the real schedule');
  await page.evaluate(() => closeModalById('__scheduler'));
  if (!(await page.evaluate(() => openModals.has('real_home')))) await page.evaluate(() => window.openProjectModal('real_home'));
  await page.waitForSelector('#agent-task-real_home');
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
