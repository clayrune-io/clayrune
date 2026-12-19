#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 5: the "Handing work over" lesson
 * ('handing-over-v1', static/js/learn-lessons/handing-over.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-side-by-side.mjs. Every request that reaches the
 * "server" is recorded. No provider is installed or signed in.
 *
 * Covered:
 *   - three steps, each earned only by the message sent, the second chat on
 *     screen and the report opened on screen
 *   - the hand points at the real next control on every step
 *   - wrong choices (a message that does not ask, Hint, other chat, waiting,
 *     report left closed) advance nothing
 *   - desktop 1440, 960 with reduced motion, 390 touch, keyboard only
 *   - reload mid-lesson resumes at each step; Replay starts clean
 *   - the user's own chat window, draft, persona and Claydo session come back
 *   - zero server writes, real project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-handing-over.mjs        every section, 3 at a time
 *   cd tools/smoke && node learn-handing-over.mjs 1 3    only those sections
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
const LESSON = 'handing-over-v1';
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
  if (tag === '390') await checkHandRests(page, check, sel, label);
  if (!SHOT_DIR) return;
  // The hand glides in first: take the picture once it has landed.
  await page.waitForFunction(() => /^(press|hold|rest|static)$/.test((document.getElementById('lrn-hand') || {}).dataset?.phase || ''),
    null, { polling: 'raf', timeout: 4000 }).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-handing-over-${tag}-${name}.png`) });
};
const noCheck = async () => {};
// The report's own words, where the reader looks: is that point the report, or
// something lying over it?
async function reportReadable(page, label) {
  await page.waitForTimeout(900);
  const seen = await page.evaluate((sel) => {
    const body = document.querySelector(sel);
    if (!body) return 'no report body';
    const walk = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      const i = node.textContent.indexOf('Release plan:');
      if (i < 0) continue;
      const range = document.createRange();
      range.setStart(node, i);
      range.setEnd(node, i + 'Release plan:'.length);
      const r = range.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + 4, r.top + r.height / 2);
      if (hit && body.contains(hit)) return 'readable';
      return 'covered or off screen at y=' + Math.round(r.top) + ' by ' + (hit && (hit.id || hit.className));
    }
    return 'the report text is not there';
  }, OUT(PARENT) + ' .trig-row + .trig-body');
  check(seen === 'readable', label + ': the finished report can be read, not only found in the page', seen);
}
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-handing-over-${name}.png`) }); } };

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: no practice id reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const PARENT = 'learn-main-1';
const CHILD = 'learn-main-2';
const INPUT = `#agent-followup-${PARENT}`;
const SEND = `${WIN} button[onclick^="sendFollowup("][onclick*="'${PARENT}'"]`;
const OPEN = `${WIN} .children-running-open[data-child="${CHILD}"]`;
const RUNNING = `${WIN} #children-running-${PARENT}`;
const BANNER = `${WIN} #dispatched-by-${CHILD}`;
const BACK = `${BANNER} .dispatched-by-link`;
const OUT = (sid) => `#agent-output-${sid}`;
const REPORT = `${OUT(PARENT)} .trig-row:has-text("Sage finished")`;
const ROW_SEL = `${OUT(PARENT)} .trig-row`;
const ROW_OF = (sid) => `${WIN} .conv-row[data-mcsid="${sid}"]`;

const visible = (page, sel) => page.waitForSelector(sel, { state: 'visible', timeout: 5000 });
const lesson = (page) => page.evaluate(() => ({
  chats: window.LearnPractice.mainAgent.sessions(),
  active: activeAgentTab[window.LearnPractice.PID] || '',
  handed: window.LearnPractice.handingOver.state(),
}));
const textOf = (page, sel) => page.evaluate((s) => {
  const el = document.querySelector(s);
  return el && el.getBoundingClientRect().width > 0 ? el.innerText : '';
}, sel);
const waitText = (page, sel, re) => page.waitForFunction(([s, r]) => {
  const el = document.querySelector(s);
  return !!el && el.getBoundingClientRect().width > 0 && new RegExp(r).test(el.innerText);
}, [sel, re.source], { timeout: 6000 });

async function ask(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, INPUT);
  await page.waitForFunction((s) => (document.querySelector(s) || {}).value, INPUT, { timeout: 5000 });
  await at('1-ask', SEND, 'Send');
  await press(SEND);
}

// Wide screens show the running line. At 960 px and below it is folded into a
// count in the top bar, which unfolds on a tap.
async function watch(page, mode, at) {
  const press = pressFor(page, mode);
  await page.waitForSelector(OPEN, { state: 'attached', timeout: 5000 });
  if (page.viewportSize().width <= 960) {
    const badge = await textOf(page, `${WIN} .mch-bg`);
    check(/1/.test(badge) && !(await page.isVisible(OPEN)), 'the running line is folded into a count in the top bar', badge);
    const bar = `${WIN} .mch-expand`;
    await at('2a-bar', bar, 'the top bar');
    await press(bar);
  }
  await visible(page, OPEN);
  await at('2-watch', OPEN, 'Open on the running line');
  await press(OPEN);
}

async function report(page, mode, at) {
  const press = pressFor(page, mode);
  await visible(page, BACK);
  await at('3a-back', BACK, 'Open its chat');
  await press(BACK);
  await visible(page, ROW_SEL);
  await at('3b-report', ROW_SEL, 'the report line');
  await press(ROW_SEL);
}

async function playLesson(h, mode, at) {
  const { page } = h;
  await waitStep(page, 0);
  await ask(page, mode, at);
  await waitStep(page, 1);
  await watch(page, mode, at);
  await waitStep(page, 2);
  await report(page, mode, at);
  await waitDone(page);
}

async function finishChecks(h, label) {
  const { page } = h;
  const s = await lesson(page);
  check(s.chats.length === 2 && s.handed.child === CHILD && s.handed.done, `${label}: two practice chats and one report`, JSON.stringify(s));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  const out = await textOf(page, OUT(PARENT));
  check(/Release plan: 1\./.test(out) && /no model ran/.test(out), `${label}: the report is open in the first chat and says it is practice`, out.slice(-500));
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
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('Handing work over')) || '');
  check(/3 actions/.test(card), 'hub lists the lesson with 3 actions', card);
  await start(page);
  await waitStep(page, 0);
  await visible(page, INPUT);
  const at = checker(page, '1440');
  check((await lesson(page)).chats.length === 1, 'the lesson starts with one chat');

  await page.click('#lrn-bubble [data-lrn="hint"]');
  await page.fill(INPUT, 'Plan the next release.');
  await page.waitForTimeout(600);
  check(await stepNow(page) === 0 && !(await lesson(page)).handed.asks.length, 'typing and Hint advance nothing');
  await page.click(SEND);
  await page.waitForFunction(() => /nothing was handed over/.test((document.getElementById('lrn-bubble') || {}).innerText || ''), null, { timeout: 6000 });
  await waitText(page, OUT(PARENT), /Ask me to bring Sage in/);
  await page.waitForTimeout(600);
  let s = await lesson(page);
  check(await stepNow(page) === 0 && s.chats.length === 1 && !(await page.$(OPEN)),
    'a message that does not name Sage hands nothing over and does not advance', JSON.stringify(s));
  await ask(page, 'click', at);
  await waitStep(page, 1);
  await waitText(page, OUT(PARENT), /I handed this to Sage/);
  await waitText(page, RUNNING, /Sage is working in Learn practice/);
  ok('the first chat answers, and the line above it says Sage is working');
  await visible(page, ROW_OF(CHILD));
  await waitText(page, ROW_OF(CHILD), /Plan the next release/);
  ok('the second chat is listed by the job it was given');
  await shot(page, '1440-1-sent');

  // Reading around is not opening the second chat.
  await page.click(ROW_OF(PARENT));
  await page.waitForTimeout(700);
  check(await stepNow(page) === 1, 'staying in the first chat does not advance step 2');
  await watch(page, 'click', at);
  await waitStep(page, 2);
  await waitText(page, OUT(CHILD), /Plan the next release of this project/);
  ok('the second chat shows the job it was given');
  await waitText(page, OUT(CHILD), /Release plan/);
  check(/Dispatched by/.test(await textOf(page, BANNER)) && /Robin/.test(await textOf(page, BANNER)), 'the note names who sent it', await textOf(page, BANNER));

  await page.waitForTimeout(700);
  check(await stepNow(page) === 2, 'waiting in the second chat does not advance step 3');
  await visible(page, BACK);
  await at('3a-back', BACK, 'Open its chat');
  await page.click(BACK);
  await visible(page, ROW_SEL);
  await page.waitForTimeout(900);
  check(await stepNow(page) === 2, 'the report line alone, still closed, does not advance step 3');
  check(await textOf(page, `${OUT(PARENT)} .trig-row .trig-label`) !== '' && !(await page.$(RUNNING)),
    'the running line is gone once the report is in');
  await at('3b-report', ROW_SEL, 'the report line');
  await page.click(ROW_SEL);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/real projects are\s+untouched/i.test(text) && /uses your\s+allowance too/.test(text), 'completion says it costs allowance and nothing real changed', text);
  check(/Sage finished/.test(await textOf(page, ROW_SEL)), 'the report line names Sage', await textOf(page, ROW_SEL));
  await reportReadable(page, '1440');
  await shot(page, '1440-4-done');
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
    const unfolded = () => h.page.evaluate(() => window.mobileChatHeader.expanded);
    check(!(await unfolded()), 'the header starts folded');
    await playLesson(h, mode, checker(h.page, tag));
    if (opts.reducedMotion) check(await h.page.evaluate(() => document.getElementById('lrn-root').classList.contains('lrn-quiet')), 'quiet effects follow reduced motion');
    await reportReadable(h.page, tag);
    await shot(h.page, `${tag}-4-done`);
    if (opts.width === 390) await checkPhoneFit(h.page, check, 3);
    await finishChecks(h, tag);
    await leave(h.page);
    check(!(await unfolded()) && (await h.page.evaluate(() => localStorage.getItem('mc_chat_header'))) !== 'expanded',
      'leaving puts the header back the way it was');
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
  await waitStep(page, 0);
  await visible(page, INPUT);
  await reload(page);
  await start(page);
  await waitStep(page, 0);
  await ask(page, 'click', noCheck);
  await waitStep(page, 1);
  await reload(page);
  await start(page);
  await waitStep(page, 1);
  let s = await lesson(page);
  check(s.chats.length === 2 && !s.handed.done, 'reload keeps both chats and resumes at step 2', JSON.stringify(s));
  await watch(page, 'click', noCheck);
  await waitStep(page, 2);
  await reload(page);
  await start(page);
  await waitStep(page, 2);
  s = await lesson(page);
  check(s.chats.length === 2 && s.handed.done, 'reload keeps the report and resumes at step 3', JSON.stringify(s));
  await report(page, 'click', noCheck);
  await waitDone(page);

  await page.click('#lrn-bubble [data-lrn="replay"]');
  await waitStep(page, 0);
  await visible(page, INPUT);
  s = await lesson(page);
  check(s.chats.length === 1 && !s.handed.child && !s.handed.asks.length && !(await page.$(OPEN)),
    'Replay starts with one chat and nothing handed over', JSON.stringify(s));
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
