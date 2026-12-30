#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 7: the "The backlog" lesson ('backlog-v1',
 * static/js/learn-lessons/backlog.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-agent-needs-you.mjs. Every request that reaches the
 * "server" is recorded. No provider is installed or signed in.
 *
 * Covered:
 *   - five steps, each earned only by the list open, the item in the practice
 *     store, its priority changed, the proposal accepted and an item closed
 *   - the hand points at the real next control on every step
 *   - wrong choices (waiting, Hint, typing without adding, ▶, Dismiss, Delete,
 *     ticking the item too early) advance nothing and never strand the user
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - reload mid-lesson resumes at each step; Replay starts clean
 *   - the app's undo stack keeps no practice entry after Leave; the All Backlog
 *     list and the project tile keep no practice item
 *   - the user's own draft, persona, open window and Claydo session come back
 *   - zero server writes, the real project's backlog unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-backlog.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-backlog.mjs 1 3    only those sections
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
import { serverWrites } from './_learn-server-writes.mjs';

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
const LESSON = 'backlog-v1';
const PID = 'learn_practice';

const REAL_ITEM = {
  id: 'real-1', num: 1, key: 'RH-1', text: 'My real task', priority: 'normal', status: 'open',
  source: 'dashboard', created_at: '2026-09-09T00:00:00Z', updated_at: '2026-09-09T00:00:00Z',
  done_at: null, links: [], attachments: [], notes: [],
};
const REAL_PROJECT = {
  id: 'real_home', name: 'Real Home', status: 'active', domain: 'general', emoji: '🧪',
  description: 'The real one.', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  backlog_open_count: 1, backlog_total_count: 1, backlog_done_count: 0, backlog_seq: 1,
  backlog_next_text: 'My real task',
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
    if (path === '/api/config') return json({});
    if (path === '/api/agent/providers') return json({ providers: PROVIDERS });
    if (path === '/api/agent/claude/auth-status') return json({ ok: false, reason: 'not_logged_in', last_probe_at: '2026-09-09T00:00:00Z' });
    if (path === '/api/characters') return json(REAL_CHARACTERS);
    if (path === '/api/avatars') return json({ figures: FIGURES });
    if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: { rooms: 0, figures: 0, quiet: 0, bench: 0 }, activity_states: false, poll_seconds: 5 });
    if (path === '/api/project/real_home/agent/status') return json({ sessions: [] });
    if (path === '/api/project/real_home/conversations') return json([]);
    if (path === '/api/project/real_home/agent/log') return json([]);
    if (path === '/api/project/real_home/backlog') return json([REAL_ITEM]);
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
const practiceOnWire = (h) => h.server.calls.filter((c) => /learn_practice|learn-pip|learn-proposal|learn\.practice|\blp-/.test(c.path + c.body));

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
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-backlog-${tag}-${name}.png`) });
};
const noCheck = async () => {};
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-backlog-${name}.png`) }); } };

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero application writes reached the server`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: nothing from practice reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const MENU = `${WIN} .modal-menu-btn`;
const ENTRY = `#modal-menu-${PID}.open button[onclick*="'backlog')"]`;
const BOX = `#backlog-input-${PID}`;
const ADD = `${WIN} .backlog-add .btn-add`;
const MINE = `${WIN} .backlog-item[data-item-id^="lp-"]`;
const PROPOSAL = `${WIN} .backlog-item[data-item-id="learn-proposal"]`;
const BADGE = `${MINE} .priority-badge`;
const ACCEPT = `${PROPOSAL} .proposal-accept`;
const DISMISS = `${PROPOSAL} .proposal-dismiss`;
const CHECK = `${MINE} .backlog-check`;
const DONE_TOGGLE = `${WIN} .toggle-done`;
const FALLBACK = '#lrn-bubble [data-lrn="fallback"]';
const TEXT = 'Tidy the workshop notes';

const visible = (page, sel) => page.waitForSelector(sel, { state: 'visible', timeout: 5000 });
const items = (page) => page.evaluate(() => window.LearnPractice.backlog.items());
const bubbleSays = (page, re) => page.waitForFunction((r) => new RegExp(r).test((document.getElementById('lrn-bubble') || {}).innerText || ''),
  re.source, { timeout: 6000 });
const stays = async (page, step, label) => {
  await page.waitForTimeout(800);
  const s = await page.evaluate(() => window.LearnEngine.state);
  check(s.step === step && s.phase === 'active', label, JSON.stringify(s));
};

async function open(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, MENU);
  await at('1a-menu', MENU, 'the ⋮ menu');
  await press(MENU);
  await visible(page, ENTRY);
  await at('1b-backlog', ENTRY, 'the Backlog menu entry');
  await press(ENTRY);
}
async function add(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, BOX);
  await at('2a-box', BOX, 'the add box');
  if (mode === 'keyboard') { await settled(page, BOX); await page.focus(BOX); await page.keyboard.type(TEXT); }
  else await page.fill(BOX, TEXT);
  await at('2b-add', ADD, 'the “+ Add” button');
  await press(ADD);
}
async function priority(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, BADGE);
  await at('3-priority', BADGE, 'the priority badge');
  // The badge is not a button: the card's button is the keyboard path.
  await press(mode === 'keyboard' ? FALLBACK : BADGE);
}
async function accept(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, ACCEPT);
  await at('4-accept', ACCEPT, 'Accept on the suggestion');
  await press(ACCEPT);
}
async function close(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, CHECK);
  await at('5-close', CHECK, 'the box on your item');
  await press(CHECK);
}
const ACTIONS = [open, add, priority, accept, close];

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
  const list = await items(page);
  const mine = list.find((i) => i.source === 'dashboard');
  const prop = list.find((i) => i.id === 'learn-proposal');
  check(!!mine && mine.text === TEXT && mine.status === 'done' && !!mine.repriced && !!prop && prop.status === 'open' && !!prop.accepted_at,
    `${label}: the item was added, repriced and closed, and the suggestion accepted`, JSON.stringify(list));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  wireChecks(h, label);
}

const leave = async (page) => {
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active && !document.getElementById('lrn-root'));
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
};

// What the app still holds once practice is over.
const residue = (page) => page.evaluate((pid) => ({
  window: openModals.has(pid),
  projects: allProjects.map((p) => p.id),
  undo: undoStack.map((u) => u.projectId),
  maps: [modalActiveTab[pid], showDoneMap[pid], backlogSearchQuery[pid]].filter((v) => v !== undefined).length,
  drafts: Object.keys(textareaValues).filter((k) => k.endsWith(pid)),
}), PID);

async function allBacklog(page) {
  await page.evaluate(() => window.openAllBacklog());
  await page.waitForFunction(() => /My real task/.test((document.getElementById('abl-list') || {}).textContent || ''), null, { timeout: 6000 });
  return page.evaluate(() => document.getElementById('abl-list').textContent);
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
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('The backlog')) || '');
  check(/5 actions/.test(card), 'hub lists the lesson with 5 actions', card);
  // A real undo entry from before the lesson must still be there afterwards.
  await page.evaluate(() => window.pushUndo({ type: 'priority', projectId: 'real_home', itemId: 'real-1', data: { priority: 'low' }, label: 'priority change' }));
  await start(page);
  await waitStep(page, 0);
  const at = checker(page, '1440');
  check(/project’s work list/.test(await bubbleText(page)), 'the first card says what the backlog is', await bubbleText(page));
  await page.click('#lrn-bubble [data-lrn="hint"]');
  await stays(page, 0, 'waiting and Hint advance nothing while the chat is showing');
  await open(page, 'click', at);

  await waitStep(page, 1);
  check(/no agent will see it/.test(await bubbleText(page)), 'the add step says it is practice', await bubbleText(page));
  await at('2a-box', BOX, 'the add box');
  await page.fill(BOX, TEXT);
  await stays(page, 1, 'typing without pressing Add advances nothing');
  check((await items(page)).length === 0, 'nothing is on the list before Add');
  await page.fill(BOX, '');
  await add(page, 'click', at);

  await waitStep(page, 2);
  await visible(page, BADGE);
  await stays(page, 2, 'an added item with its first priority advances nothing');
  await page.click(`${MINE} .backlog-dispatch`);
  await page.waitForFunction(() => /nothing starts until you press Send/.test(document.body.innerText), null, { timeout: 4000 });
  ok('▶ only explains itself in practice');
  check(await page.isVisible(BADGE), '▶ leaves the list on screen');
  // Ticked too early: the card says so and the way back is shown.
  await page.click(CHECK);
  await bubbleSays(page, /You ticked that one done/);
  await cueOn(page, DONE_TOGGLE, 'the “Show done” button');
  await page.click(DONE_TOGGLE);
  await visible(page, CHECK);
  await page.click(CHECK);
  await page.waitForFunction(() => window.LearnPractice.backlog.items().every((i) => i.status === 'open'), null, { timeout: 4000 });
  ok('the same box reopens it');
  // Deleted: the card says so, and adding another carries on.
  await page.evaluate(() => { window.__confirm = window.confirm; window.confirm = () => true; });
  await page.click(`${MINE} .backlog-del`);
  await bubbleSays(page, /That item was deleted/);
  await page.evaluate(() => { window.confirm = window.__confirm; });
  await cueOn(page, BOX, 'the add box again');
  await page.fill(BOX, TEXT);
  await page.click(ADD);
  await stays(page, 2, 'a re-added item still needs its priority changed');
  await priority(page, 'click', at);

  await waitStep(page, 3);
  check(/scripted for practice: no agent wrote it/.test(await bubbleText(page)), 'the suggestion is labelled as scripted', await bubbleText(page));
  await visible(page, ACCEPT);
  check(/Agent proposed/i.test(await page.innerText(PROPOSAL)) && !(await page.$(`${PROPOSAL} .backlog-dispatch`)),
    'the suggestion is marked proposed and has no ▶', await page.innerText(PROPOSAL));
  await stays(page, 3, 'looking at the suggestion advances nothing');
  await page.click(DISMISS);
  await bubbleSays(page, /Dismiss closed it, and nothing was deleted/);
  await visible(page, ACCEPT);
  await stays(page, 3, 'Dismiss advances nothing and the suggestion comes back');
  await page.evaluate(() => { window.confirm = () => true; });
  await page.click(`${PROPOSAL} .backlog-del`);
  await bubbleSays(page, /That suggestion was deleted/);
  await page.evaluate(() => { window.confirm = window.__confirm; });
  await visible(page, ACCEPT);
  await accept(page, 'click', at);

  await waitStep(page, 4);
  await visible(page, PROPOSAL);
  check(/Added by Practice agent/.test(await page.innerText(PROPOSAL)), 'the accepted item still says who suggested it', await page.innerText(PROPOSAL));
  await stays(page, 4, 'waiting advances nothing before an item is closed');
  await close(page, 'click', at);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/adds items directly/.test(text) && /proposes them/.test(text) && /Priority starts nothing/.test(text)
    && /real projects are\s+untouched/i.test(text), 'completion says who adds directly, what waits and that nothing real changed', text);
  await shot(page, '1440-6-done');
  await finishChecks(h, '1440');

  await leave(page);
  const after = await residue(page);
  check(!after.window && after.projects.join() === 'real_home' && !after.maps && !after.drafts.length,
    'leaving clears the practice window, project, tab state and drafts', JSON.stringify(after));
  check(after.undo.join() === 'real_home', 'no practice undo entry is left, the real one is', JSON.stringify(after.undo));
  const all = await allBacklog(page);
  check(!all.includes(TEXT) && !/Practice suggestion/.test(all), 'All Backlog keeps no practice item', all);
  check(await page.evaluate(() => allProjects.find((p) => p.id === 'real_home').backlog.length === 1), 'the real project’s backlog has its one item');
  wireChecks(h, 'after leave');
  await h.ctx.close();
});

for (const [id, tag, opts, mode] of [
  ['2', '960', { width: 960, height: 800, reducedMotion: true }, 'click'],
  ['3', '390', { width: 390, height: 844, touch: true }, 'touch'],
]) {
  section(id, `${tag}: full run`, async () => {
    const h = await newPage(browser, opts);
    if (opts.touch) {
      const [report] = await Promise.all([
        h.page.waitForRequest((req) => req.method() === 'POST'
          && new URL(req.url()).pathname === '/api/diag/viewport', { timeout: 15000 }),
        boot(h),
      ]);
      check(report.postDataJSON().kind === 'armed', 'phone startup sends its viewport heartbeat before practice starts');
    } else await boot(h);
    await start(h.page);
    await playLesson(h, mode, checker(h.page, tag));
    if (opts.reducedMotion) check(await h.page.evaluate(() => document.getElementById('lrn-root').classList.contains('lrn-quiet')), 'quiet effects follow reduced motion');
    await shot(h.page, `${tag}-6-done`);
    if (opts.width === 390) await checkPhoneFit(h.page, check, 5);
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
  check((await items(page)).length === 0, 'Replay starts with an empty list', JSON.stringify(await items(page)));
  check(await page.evaluate((pid) => !undoStack.some((u) => u.projectId === pid), PID), 'Replay starts with no practice undo entry');
  await playLesson(h, 'click', noCheck);
  await finishChecks(h, 'replay');
  await h.ctx.close();
});

section('6', 'Undo inside practice stays there; after Leave it has nothing to act on', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  for (const i of [0, 1, 2]) { await waitStep(page, i); await ACTIONS[i](page, 'click', noCheck); }
  await waitStep(page, 3);
  const UNDO = `${WIN} .btn-undo`;
  await visible(page, UNDO);
  await page.click(UNDO);
  await page.waitForFunction(() => window.LearnPractice.backlog.items().find((i) => i.source === 'dashboard').priority === 'normal', null, { timeout: 4000 });
  ok('Undo in the practice window puts the priority back, in practice');
  await page.click(BADGE);
  await page.waitForFunction(() => window.LearnPractice.backlog.items().find((i) => i.source === 'dashboard').priority === 'high', null, { timeout: 4000 });
  // The store changes before the practice reply lands. Leave once the list is
  // redrawn, as a person would, or the late reply is rejected as "Practice ended".
  await page.waitForFunction((sel) => /high/i.test(document.querySelector(sel)?.textContent || ''), BADGE, { timeout: 4000 });
  check(await page.evaluate((pid) => undoStack.some((u) => u.projectId === pid), PID), 'a practice action is on the undo stack before leaving');
  await leave(page);
  const after = await residue(page);
  check(!after.undo.length, 'no undo entry is left after Leave', JSON.stringify(after.undo));
  await page.evaluate(() => window.performUndo({ stopPropagation() {} }));
  await page.waitForTimeout(600);
  wireChecks(h, 'undo after leave');
  await h.ctx.close();
});

section('7', 'The user’s own window, draft, persona and Claydo session come back', async () => {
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
