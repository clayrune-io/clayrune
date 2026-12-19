#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 6: the "When an agent needs you" lesson
 * ('agent-needs-you-v1', static/js/learn-lessons/agent-needs-you.js), end to
 * end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-handing-over.mjs. Every request that reaches the
 * "server" is recorded. No provider is installed or signed in.
 *
 * Covered:
 *   - four steps, each earned only by the card on screen, the answer sent, the
 *     quick reply sent and the job row open on screen
 *   - the hand points at the real next control on every step
 *   - wrong choices (waiting, Hint, a typed message instead of the card or the
 *     chip, a held chip, the row left closed) advance nothing
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - reload mid-lesson resumes at each step; Replay starts clean
 *   - the user's own chat window, draft, persona, quick replies and Claydo
 *     session come back
 *   - zero server writes, real project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-agent-needs-you.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-agent-needs-you.mjs 1 3    only those sections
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
const LESSON = 'agent-needs-you-v1';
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
const REAL_CHIPS = ['My own quick reply', 'Ship it'];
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
    if (path === '/api/project/real_home/quick-replies') return json({ global: REAL_CHIPS, project: [], hidden: [] });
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
const practiceOnWire = (h) => h.server.calls.filter((c) => /learn_practice|learn-pip|learn-main|learnq|run-checks|learn\.practice/.test(c.path + c.body));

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
// Each cue: the hand is on it, the bubble is not, then a screenshot.
const checker = (page, tag) => async (name, sel, label) => {
  await cueOn(page, sel, label);
  await clearOfBubble(page, sel, label);
  if (tag === '390') await checkHandRests(page, check, sel, label);
  // With room beside it, the card leaves the whole chat readable.
  if (tag === '1440') {
    const over = await page.evaluate((w) => {
      const a = document.getElementById('lrn-bubble').getBoundingClientRect(), b = document.querySelector(w).getBoundingClientRect();
      return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    }, `${WIN} .modal-content`);
    check(!over, `the card is beside the window while asking for ${label}`);
  }
  if (!SHOT_DIR) return;
  // The hand glides in first: take the picture once it has landed.
  await page.waitForFunction(() => /^(press|hold|rest|static)$/.test((document.getElementById('lrn-hand') || {}).dataset?.phase || ''),
    null, { polling: 'raf', timeout: 4000 }).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-agent-needs-you-${tag}-${name}.png`) });
};
const noCheck = async () => {};
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-agent-needs-you-${name}.png`) }); } };

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: nothing from practice reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const SID = 'learn-main-1';
const OUT = `#agent-output-${SID}`;
const INPUT = `#agent-followup-${SID}`;
const SEND = `${WIN} button[onclick^="sendFollowup("][onclick*="'${SID}'"]`;
const ROW = `${WIN} .conv-row[data-mcsid="${SID}"]`;
const CARD = `${OUT} .agent-question:not(.answered)`;
const CHIP = `${CARD} .agent-question-chip:not(.agent-question-chip-other)`;
const OTHER = `${CARD} .agent-question-chip-other`;
const CONTINUE = `${WIN} .qr-row[data-target="agent-followup-${SID}"] .qr-strip .qr-chip:first-child`;
const JOB_ROW = `${WIN} .bg-strip-row[data-work^="job:"]`;
const JOB = `${JOB_ROW} .trf-toggle`;
const FALLBACK = '#lrn-bubble [data-lrn="fallback"]';

const visible = (page, sel) => page.waitForSelector(sel, { state: 'visible', timeout: 5000 });
const lesson = (page) => page.evaluate(() => ({
  chats: window.LearnPractice.mainAgent.sessions().length,
  needs: window.LearnPractice.needsYou.state(),
}));
const textOf = (page, sel) => page.evaluate((s) => {
  const el = document.querySelector(s);
  return el && el.getBoundingClientRect().width > 0 ? el.innerText : '';
}, sel);
const waitText = (page, sel, re) => page.waitForFunction(([s, r]) => {
  const el = document.querySelector(s);
  return !!el && el.getBoundingClientRect().width > 0 && new RegExp(r).test(el.innerText);
}, [sel, re.source], { timeout: 6000 });
// The chat list's row, whether or not a phone has it behind the open chat.
const rowSays = (page, waiting) => page.waitForFunction(([s, w]) => {
  const el = document.querySelector(s);
  return !!el && /Waiting for you/.test(el.textContent) === w;
}, [ROW, waiting], { timeout: 6000 }).then(() => true, () => false);
const bubbleSays = (page, re) => page.waitForFunction((r) => new RegExp(r).test((document.getElementById('lrn-bubble') || {}).innerText || ''),
  re.source, { timeout: 6000 });
const stays = async (page, step, label) => {
  await page.waitForTimeout(800);
  const s = await page.evaluate(() => window.LearnEngine.state);
  check(s.step === step && s.phase === 'active', label, JSON.stringify(s));
};

// Rows of the chat list are not reachable by keyboard: the bubble's button is
// the keyboard path.
async function find(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, ROW);
  check(await rowSays(page, true), 'the chat list marks the chat “Waiting for you”');
  await at('1-find', ROW, 'the waiting chat');
  await press(mode === 'keyboard' ? FALLBACK : ROW);
}
async function answer(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, CHIP);
  await at('2-answer', CHIP, 'the first answer on the card');
  await press(CHIP);
}
async function reply(page, mode, at) {
  const press = pressFor(page, mode);
  await waitText(page, OUT, /Tell me when to go on/);
  await visible(page, CONTINUE);
  await at('3-reply', CONTINUE, 'the Continue quick reply');
  await press(CONTINUE);
}
async function background(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, JOB);
  await at('4-job', JOB, 'the background job row');
  await press(JOB);
}

async function playLesson(h, mode, at) {
  const { page } = h;
  await waitStep(page, 0);
  await find(page, mode, at);
  await waitStep(page, 1);
  await answer(page, mode, at);
  await waitStep(page, 2);
  await reply(page, mode, at);
  await waitStep(page, 3);
  await background(page, mode, at);
  await waitDone(page);
}

async function finishChecks(h, label) {
  const { page } = h;
  // What the last step opened can still be read with the completion card up.
  await page.waitForTimeout(600);
  const read = await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return 'no command in the row';
    const r = el.getBoundingClientRect();
    const at = document.elementFromPoint(r.left + 8, r.top + r.height / 2);
    return at && el.contains(at) ? '' : 'covered by ' + (at && (at.closest('.lrn-bubble') ? 'the lesson card' : at.className));
  }, `${JOB_ROW} .bjr-command`);
  check(read === '', `${label}: the open row can be read once the lesson is complete`, read);
  const s = await lesson(page);
  check(!!(s.needs.answer && s.needs.reply && s.needs.reply.text === 'Continue' && s.needs.job),
    `${label}: the answer, the quick reply and the job are on record`, JSON.stringify(s));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  const row = await textOf(page, JOB_ROW);
  check(/python run-checks\.py --all/.test(row) && /Background job/i.test(row), `${label}: the open row shows the command`, row);
  const out = await textOf(page, OUT);
  check(/no command ran/.test(out), `${label}: the chat says the job is scripted`, out.slice(-400));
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
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('When an agent needs you')) || '');
  check(/4 actions/.test(card), 'hub lists the lesson with 4 actions', card);
  await start(page);
  await waitStep(page, 0);
  await visible(page, ROW);
  const at = checker(page, '1440');
  check(/This is practice, so no model is running/.test(await bubbleText(page)), 'the first card says it is practice', await bubbleText(page));

  await page.click('#lrn-bubble [data-lrn="hint"]');
  await stays(page, 0, 'waiting and Hint advance nothing while the chat is closed');
  await find(page, 'click', at);
  await waitStep(page, 1);
  await waitText(page, CARD, /This is practice: which should I do first\?/);
  ok('the card carries the question and says it is practice');

  await stays(page, 1, 'looking at the card advances nothing');
  await page.click(OTHER);
  await stays(page, 1, 'opening “Other…” without sending advances nothing');
  await page.fill(INPUT, 'Do whichever is quicker.');
  await page.click(SEND);
  await bubbleSays(page, /Answer with a button on the card/);
  await waitText(page, OUT, /here is the question again/);
  await visible(page, CHIP);
  await stays(page, 1, 'a message typed into the box does not answer the card');
  check(await rowSays(page, true), 'the chat still says “Waiting for you”');
  await answer(page, 'click', at);
  await waitStep(page, 2);
  await waitText(page, OUT, /Fix the two bugs/);
  ok('the answer is in the chat');
  check(await rowSays(page, false), '“Waiting for you” comes off the chat once answered');

  await waitText(page, OUT, /Tell me when to go on/);
  await stays(page, 2, 'waiting advances nothing before a quick reply');
  await page.fill(INPUT, 'keep going');
  await page.click(SEND);
  await bubbleSays(page, /Press the Continue button above the box/);
  await stays(page, 2, 'a typed message is not a quick reply');
  await visible(page, CONTINUE);
  await page.fill(INPUT, '');
  await page.click(CONTINUE, { button: 'right' });
  await page.waitForFunction((s) => (document.querySelector(s) || {}).value === 'Continue', INPUT, { timeout: 4000 });
  await stays(page, 2, 'right-click only puts the words in the box');
  check((await lesson(page)).needs.reply === null, 'nothing was sent by the right-click');
  await page.fill(INPUT, 'my half typed note');
  await reply(page, 'click', at);
  await waitStep(page, 3);
  check(await page.inputValue(INPUT) === 'my half typed note', 'what was typed stays in the box', await page.inputValue(INPUT));

  await visible(page, JOB);
  await stays(page, 3, 'the row left closed advances nothing');
  check(await page.getAttribute(JOB_ROW, 'data-view') !== 'full', 'the row starts closed');
  const docked = await page.$eval(JOB_ROW, (el) => {
    const strip = el.closest('.bg-strip'), box = el.closest('.agent-chat').querySelector('.agent-chat-input');
    return !!strip && strip.getBoundingClientRect().bottom <= box.getBoundingClientRect().top + 1;
  });
  check(docked, 'the row is docked above the box');
  await background(page, 'click', at);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/does not pick for you/i.test(text) && /Waiting on you/.test(text) && /keeps running if you close its chat/.test(text)
    && /restarting Clayrune loses that link/.test(text) && /real projects are\s+untouched/i.test(text),
  'completion says what waits, what survives and that nothing real changed', text);
  await shot(page, '1440-5-done');
  await finishChecks(h, '1440');

  await leave(page);
  const after = await page.evaluate((pid) => ({
    practiceWindow: openModals.has(pid), tabs: agentHistory.filter((x) => x.projectId === pid).length,
    cache: Object.keys(agentStatusCache).filter((k) => /learn-main/.test(k)).length,
    drafts: Object.keys(textareaValues).filter((k) => /learn-main/.test(k)).length,
    projects: allProjects.map((p) => p.id),
    gate: window.providerAuthKnownBad('claude'),
  }), PID);
  check(!after.practiceWindow && !after.tabs && !after.cache && !after.drafts,
    'leaving clears the practice window, chats and drafts', JSON.stringify(after));
  check(after.projects.join() === 'real_home', 'only the real project is left', after.projects.join());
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

section('5', 'Reload at every step, “Other…” as an answer, then Replay', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  await waitStep(page, 0);
  const again = async (step) => {
    await reload(page);
    await start(page);
    await waitStep(page, step);
  };
  await again(0);
  await find(page, 'click', noCheck);
  await waitStep(page, 1);
  await again(1);
  await visible(page, CARD);
  ok('reload keeps the question and resumes at step 2');
  await page.click(OTHER);
  await page.fill(`${CARD} .agent-question-other`, 'Do the tests first');
  await page.click(`${CARD} .agent-question-other-send`);
  await waitStep(page, 2);
  ok('an answer typed under “Other…” answers the card');
  await again(2);
  await reply(page, 'click', noCheck);
  await waitStep(page, 3);
  await again(3);
  let s = await lesson(page);
  check(s.chats === 1 && !!s.needs.job, 'reload keeps the job and resumes at step 4', JSON.stringify(s));
  await background(page, 'click', noCheck);
  await waitDone(page);

  await page.click('#lrn-bubble [data-lrn="replay"]');
  await waitStep(page, 0);
  await visible(page, ROW);
  s = await lesson(page);
  check(s.chats === 1 && !s.needs.sends.length && !s.needs.job && !(await page.$(JOB_ROW)),
    'Replay starts with a fresh question and no job', JSON.stringify(s));
  await playLesson(h, 'click', noCheck);
  await finishChecks(h, 'reload and replay');
  await h.ctx.close();
});

section('6', 'The user’s own chat window, draft, quick replies and Claydo session come back', async () => {
  const claydo = JSON.stringify({ history: [{ role: 'user', content: 'my own question' }], mode: 'help' });
  const h = await newPage(browser, { storage: { mc_claydo_session: claydo } });
  const { page } = h;
  await boot(h);
  await page.evaluate(() => window.openProjectModal('real_home'));
  await page.waitForSelector('#agent-task-real_home');
  await page.fill('#agent-task-real_home', 'my unsent words');
  await page.waitForSelector('.composer-character-row select option[value="global:code-reviewer"]', { state: 'attached' });
  await page.selectOption('.composer-character-row select', 'global:code-reviewer');
  const CHIPS_SEL = '.modal-window[data-modal-id="real_home"] .qr-row[data-target="agent-task-real_home"] .qr-chip';
  const mineChips = () => page.$$eval(CHIPS_SEL, (n) => n.map((c) => c.textContent).join('|'));
  await page.waitForSelector(CHIPS_SEL, { state: 'attached', timeout: 5000 });
  check(await mineChips() === REAL_CHIPS.join('|'), 'the real quick replies are showing', await mineChips());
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
  check(await mineChips() === REAL_CHIPS.join('|'), 'the real quick replies are unchanged', await mineChips());
  wireChecks(h, 'own work');
  await h.ctx.close();
});

section('7', 'Leaving right after a send: the app\u2019s late timers stay in practice', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await start(page);
  await find(page, 'click', noCheck);
  await waitStep(page, 1);
  await answer(page, 'click', noCheck);
  await waitStep(page, 2);
  await reply(page, 'click', noCheck);
  await leave(page);
  // sendFollowup (conversation.js) reconciles 1.5 s after a send and reconnects
  // at 4 s when no turn started; practice has no stream, so both still fire.
  await page.waitForTimeout(4600);
  wireChecks(h, 'leave after a send');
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
