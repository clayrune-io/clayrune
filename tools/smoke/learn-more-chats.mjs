#!/usr/bin/env node
/**
 * docs/LEARN_CURRICULUM.md row 3: the "More than one chat" lesson
 * ('more-chats-v1', static/js/learn-lessons/more-chats.js), end to end.
 *
 * Real headless boot (real index.html + real static/js/*.js, no network), same
 * hermetic shape as learn-main-agent.mjs. The fixture is served to the whole
 * browser context, so the popped-out window is the real app too, and every
 * request from either window that reaches the "server" is recorded. No provider
 * is installed or signed in.
 *
 * Covered:
 *   - three steps, each earned only by stored state, the chat on screen and the
 *     popped window reporting the chat it shows
 *   - the hand points at the real next control on every step
 *   - wrong choices (no persona picked, waiting, Hint) advance nothing
 *   - desktop 1440 (real pop-out), 960 with reduced motion and 390 touch (no
 *     Pop Out button: says so, finishes on a chat switch), keyboard only
 *   - a blocked pop-up says so and offers the switch instead
 *   - reload mid-lesson resumes; Leave and Replay close the popped window
 *   - the user's own chat window, draft, persona and Claydo session come back
 *   - zero server writes from either window, real project unchanged
 *
 * RUN
 *   cd tools/smoke && node learn-more-chats.mjs          every section, 3 at a time
 *   cd tools/smoke && node learn-more-chats.mjs 1 3      only those sections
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
const LESSON = 'more-chats-v1';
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

// The popped window is a second page of the same context, so the fixture and
// the init scripts live on the context.
async function newPage(browser, { width = 1440, height = 900, touch = false, reducedMotion = false, storage = null } = {}) {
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
async function choose(page, mode, sel, value) {
  if (mode !== 'keyboard') return page.selectOption(sel, value);
  // A change redraws the composer, so focus is taken again before each key.
  for (const key of ['ArrowDown', 'ArrowUp']) {
    for (let i = 0; i < 8; i++) {
      if (await page.$eval(sel, (e) => e.value) === value) return;
      await page.focus(sel);
      await page.keyboard.press(key);
    }
  }
  throw new Error(`keyboard could not reach ${value} in ${sel}`);
}

const WIN = `.modal-window[data-modal-id="${PID}"]`;
const NEW_CHAT = `${WIN} .agent-rail-new, ${WIN} .conv-newbtn`;
const PERSONA = `${WIN} .composer-controls-row .composer-character-row select`;
const CHANGE = `${WIN} .composer-plus-status .cps-change`;
const SHEET_PERSONA = `${WIN} .composer-sheet-overlay.visible .composer-character-row select`;
const SHEET_DONE = `${WIN} .composer-sheet-overlay.visible .composer-sheet-done`;
const COMPOSER = `#agent-task-${PID}`;
const SEND = `${WIN} .btn-dispatch, ${WIN} .composer-action .btn-send-arrow`;
const ROW = (n) => `${WIN} .conv-row[data-mcsid="learn-main-${n}"]`;
const POP = `${WIN} .btn-popout-window`;
const FALLBACK = '#lrn-bubble [data-lrn="fallback"]';

// The one of a comma-separated selector list that is on screen.
const visibleOf = (page, list) => page.evaluate((s) => s.split(', ').find((p) =>
  Array.from(document.querySelectorAll(p)).some((n) => n.getBoundingClientRect().width > 0)), list);
const lesson = (page) => page.evaluate(() => ({
  chats: window.LearnPractice.mainAgent.sessions(),
  active: activeAgentTab[window.LearnPractice.PID] || '',
  shown: window.LearnPractice.popoutShown(),
}));
const narrow = (page) => page.viewportSize().width <= 960;

async function startSecond(page, mode, at, { persona = 'project:planner' } = {}) {
  const press = pressFor(page, mode);
  await page.waitForSelector(NEW_CHAT, { state: 'visible' });
  await at('1-new', NEW_CHAT, 'New conversation');
  await press(await visibleOf(page, NEW_CHAT));
  await page.waitForSelector(COMPOSER, { state: 'visible' });
  if (persona) {
    if (narrow(page)) {
      await at('1-change', CHANGE, 'Change');
      await press(CHANGE);
      await page.waitForSelector(SHEET_PERSONA, { state: 'visible' });
      await page.waitForTimeout(350);   // the sheet slides up
      await at('1-persona', SHEET_PERSONA, 'Persona');
      await choose(page, mode, SHEET_PERSONA, persona);
      await page.waitForTimeout(350);
      await at('1-sheetdone', SHEET_DONE, 'Done');
      await press(SHEET_DONE);
      await page.waitForSelector(SHEET_DONE, { state: 'hidden' });
    } else {
      await page.waitForSelector(`${PERSONA} option[value="${persona}"]`, { state: 'attached' });
      await at('1-persona', PERSONA, 'Persona');
      await choose(page, mode, PERSONA, persona);
    }
  }
  // The example message comes with the right persona; without it the user types.
  if (!persona) await page.fill(COMPOSER, 'Plan something');
  await page.waitForFunction((s) => { const i = document.querySelector(s); return i && i.value; }, COMPOSER);
  if (persona) await at('1-send', SEND, 'Send');
  if (mode === 'keyboard') { await page.focus(COMPOSER); await page.keyboard.press('Enter'); }
  else await press(await visibleOf(page, SEND));
}

async function switchBack(page, mode, at) {
  const press = pressFor(page, mode);
  await page.waitForSelector(ROW(1), { state: 'visible' });
  await at('2-row', ROW(1), 'Robin’s chat');
  // Rows take no keyboard focus; the bubble's button makes the same call.
  await press(mode === 'keyboard' ? FALLBACK : ROW(1));
}

// The last step. Returns the popped window, or null where there is none.
async function popOut(h, mode, at) {
  const { page, ctx } = h;
  const press = pressFor(page, mode);
  if (narrow(page)) {
    await page.waitForSelector(ROW(2), { state: 'visible' });
    check(!(await visibleOf(page, POP)), 'no Pop Out button on a screen this narrow');
    const text = await bubbleText(page);
    check(/no Pop Out button/.test(text), 'the bubble says there is no second window here', text);
    await at('3-row', ROW(2), 'Sage’s chat');
    await press(ROW(2));
    return null;
  }
  await page.waitForSelector(POP, { state: 'visible' });
  await at('3-pop', POP, 'Pop Out');
  const [pop] = await Promise.all([ctx.waitForEvent('page'), press(POP)]);
  return pop;
}

async function playLesson(h, mode, at) {
  const { page } = h;
  await waitStep(page, 0);
  await startSecond(page, mode, at);
  await waitStep(page, 1);
  await switchBack(page, mode, at);
  await waitStep(page, 2);
  const pop = await popOut(h, mode, at);
  await waitDone(page);
  return pop;
}

// Each cue: screenshot, the hand is on it, and the bubble is not.
const checker = (page, tag) => async (name, sel, label) => {
  await cueOn(page, sel, label);
  await clearOfBubble(page, sel, label);
  if (!SHOT_DIR) return;
  // The hand glides in first: take the picture once it has landed.
  await page.waitForFunction(() => /^(press|hold|rest|static)$/.test((document.getElementById('lrn-hand') || {}).dataset?.phase || ''),
    null, { polling: 'raf', timeout: 4000 }).catch(() => {});
  await page.screenshot({ path: resolve(SHOT_DIR, `learn-more-chats-${tag}-${name}.png`) });
};
const noCheck = async () => {};
const shot = async (page, name) => { if (SHOT_DIR) { await page.waitForTimeout(900); await page.screenshot({ path: resolve(SHOT_DIR, `learn-more-chats-${name}.png`) }); } };

async function popChecks(pop, label) {
  await pop.waitForSelector('#agent-output-learn-main-1', { state: 'visible', timeout: 8000 });
  await pop.waitForFunction(() => /no model ran/.test(document.getElementById('agent-output-learn-main-1').innerText), null, { timeout: 5000 }).catch(() => {});
  const seen = await pop.evaluate(() => ({
    pop: document.documentElement.classList.contains('mc-popout'),
    practice: window.LearnPractice.active,
    banner: (document.querySelector('.lrn-banner') || {}).innerText || '',
    text: document.getElementById('agent-output-learn-main-1').innerText,
    who: (agentStatusCache['learn-main-1'] || {}).character,
    refused: window.LearnPractice.refused,
  }));
  check(seen.pop && seen.practice && /Practice only/.test(seen.banner), `${label}: the popped window is in practice and says so`, JSON.stringify(seen));
  check(/Robin here\. This is practice/.test(seen.text) && seen.who && seen.who.agent_name === 'Robin',
    `${label}: it shows Robin's chat`, seen.text.slice(0, 300));
  check(seen.refused.length === 0, `${label}: the popped window had nothing refused`, JSON.stringify(seen.refused));
  const gap = await pop.evaluate(() => document.querySelector('.modal-window[data-modal-id="learn_practice"]').getBoundingClientRect().top
    - document.querySelector('.lrn-banner').getBoundingClientRect().bottom);
  check(gap >= 0, `${label}: the banner does not cover the chat`, String(gap));

  // A popped window can be dragged as narrow as a phone.
  const wide = pop.viewportSize();
  await pop.setViewportSize({ width: 390, height: 700 });
  await pop.waitForTimeout(400);
  const slim = await pop.evaluate(() => {
    const b = document.querySelector('.lrn-banner').getBoundingClientRect();
    const win = document.querySelector('.modal-window[data-modal-id="learn_practice"]').getBoundingClientRect();
    return { banner: [b.left, b.top, b.right, b.bottom].map(Math.round), windowTop: Math.round(win.top), width: innerWidth };
  });
  check(slim.banner[0] >= 0 && slim.banner[1] >= 0 && slim.banner[2] <= slim.width && slim.windowTop >= slim.banner[3],
    `${label}: at 390 the banner is whole and does not cover the chat`, JSON.stringify(slim));
  if (SHOT_DIR) await pop.screenshot({ path: resolve(SHOT_DIR, `learn-more-chats-popped-390-${label}.png`) });
  if (wide) await pop.setViewportSize(wide);
}

function wireChecks(h, label) {
  check(serverWrites(h).length === 0, `${label}: zero server writes`, JSON.stringify(serverWrites(h)));
  check(practiceOnWire(h).length === 0, `${label}: no practice id reached the server`, JSON.stringify(practiceOnWire(h)));
  check(realErrors(h).length === 0, `${label}: no page errors or native dialogs`, JSON.stringify(realErrors(h)));
}

async function finishChecks(h, label) {
  const { page } = h;
  const s = await lesson(page);
  check(s.chats.length === 2 && s.chats[0].ref === 'project:helper' && s.chats[1].ref === 'project:planner' && s.chats[1].picked,
    `${label}: two chats, Robin's seeded and Sage's picked`, JSON.stringify(s.chats));
  check(s.chats.length === 2 && s.chats[0].messages.length === 1 && s.chats[1].messages.length === 1 && s.chats[0].messages[0] !== s.chats[1].messages[0],
    `${label}: each chat kept only its own message`, JSON.stringify(s.chats));
  const refused = await page.evaluate(() => window.LearnPractice.refused);
  check(refused.length === 0, `${label}: practice refused nothing the lesson asked for`, JSON.stringify(refused));
  wireChecks(h, label);
}

const leave = async (page) => {
  await page.click('#lrn-bubble [data-lrn="leave"]:visible');
  await page.waitForFunction(() => !window.LearnPractice.active && !document.getElementById('lrn-root'));
  await page.waitForFunction(() => typeof allProjects !== 'undefined' && allProjects.some((p) => p.id === 'real_home'));
};
const closed = (pop) => (pop.isClosed() ? Promise.resolve(true)
  : pop.waitForEvent('close', { timeout: 5000 }).then(() => true, () => false));

let browser;
const SECTIONS = [];
const section = (id, title, run) => SECTIONS.push({ id, title, run });

section('1', 'Desktop 1440: full run with a real pop-out, wrong choices advance nothing', async () => {
  const h = await newPage(browser);
  const { page } = h;
  await boot(h);
  await page.click('.sidebar-item[data-nav="learn"]');
  await page.waitForSelector('#lrn-hub-body .lrn-card');
  const card = await page.$$eval('#lrn-hub-body .lrn-card', (n) => n.map((c) => c.innerText).find((t) => t.includes('More than one chat')) || '');
  check(/3 actions/.test(card), 'hub lists the lesson with 3 actions', card);
  await start(page);
  await waitStep(page, 0);
  await page.waitForSelector(ROW(1), { state: 'visible' });
  const at = checker(page, '1440');

  await page.click('#lrn-bubble [data-lrn="hint"]');
  await page.click(`${WIN} .agent-rail-new`);
  await page.waitForTimeout(600);
  check(await stepNow(page) === 0, 'Hint, New conversation and waiting do not advance step 1');

  // Sent without choosing Sage: a second chat, but not with a different agent.
  await startSecond(page, 'click', noCheck, { persona: '' });
  await page.waitForFunction(() => /did not open as Sage/.test(document.getElementById('lrn-bubble').innerText));
  await page.waitForTimeout(600);
  check(await stepNow(page) === 0, 'a chat with no persona picked does not advance step 1');
  await shot(page, '1440-1-no-persona');
  await startSecond(page, 'click', at);
  await waitStep(page, 1);
  const rows = await page.$$eval(`${WIN} .conv-row`, (n) => n.map((r) => r.dataset.mcsid));
  check(!rows.includes('learn-pip'), 'the list holds only this lesson’s chats', JSON.stringify(rows));

  // Staying on the new chat earns nothing.
  await page.waitForTimeout(700);
  check(await stepNow(page) === 1, 'staying on the second chat does not advance step 2');
  await switchBack(page, 'click', at);
  await waitStep(page, 2);
  await page.waitForTimeout(700);
  check(await stepNow(page) === 2 && !(await lesson(page)).shown, 'step 3 waits for a window that is really open');

  const pop = await popOut(h, 'click', at);
  await waitDone(page);
  await popChecks(pop, '1440');
  if (SHOT_DIR) await pop.screenshot({ path: resolve(SHOT_DIR, 'learn-more-chats-1440-4-popped.png') });
  const text = await bubbleText(page);
  check(/One now has its own window/.test(text), 'completion says a window was opened', text);
  await shot(page, '1440-4-done');
  const s = await lesson(page);
  check(s.shown === 'learn-main-1', 'the popped window reports Robin’s chat', JSON.stringify(s));
  wireChecks(h, 'both windows');

  await leave(page);
  check(await closed(pop), 'Leave closes the popped window');
  const after = await page.evaluate((pid) => ({
    practiceWindow: openModals.has(pid), tabs: agentHistory.filter((x) => x.projectId === pid).length,
    cache: Object.keys(agentStatusCache).filter((k) => /learn-main/.test(k)).length,
    projects: allProjects.map((p) => p.id + ':' + (p.default_character || '')),
    persona: window.getPendingCharacter(pid), gate: window.providerAuthKnownBad('claude'),
    keys: Object.keys(localStorage).filter((k) => /learn\.practice\.popout/.test(k)),
  }), PID);
  check(!after.practiceWindow && !after.tabs && !after.cache && !after.persona && !after.keys.length,
    'leaving clears the practice window, chats, persona pick and pop-out keys', JSON.stringify(after));
  check(after.projects.join() === 'real_home:', 'the real project is unchanged', after.projects.join());
  check(after.gate === true, 'the real sign-in check is back after leaving');
  await h.ctx.close();
});

for (const [id, tag, opts, mode] of [
  ['2', '960', { width: 960, height: 800, reducedMotion: true }, 'click'],
  ['3', '390', { width: 390, height: 844, touch: true }, 'touch'],
]) {
  section(id, `${tag}: no Pop Out button, finishes honestly on a chat switch`, async () => {
    const h = await newPage(browser, opts);
    await boot(h);
    await start(h.page);
    await playLesson(h, mode, checker(h.page, tag));
    check(h.ctx.pages().length === 1, `${tag}: no second window was opened`);
    const text = await bubbleText(h.page);
    check(/No second window was opened/.test(text), `${tag}: completion says no window was opened`, text);
    if (opts.reducedMotion) check(await h.page.evaluate(() => document.getElementById('lrn-root').classList.contains('lrn-quiet')), 'quiet effects follow reduced motion');
    await shot(h.page, `${tag}-4-done`);
    if (opts.width === 390) await checkPhoneFit(h.page, check, 2);
    await finishChecks(h, tag);
    await h.ctx.close();
  });
}

section('4', 'Keyboard only', async () => {
  const h = await newPage(browser);
  await boot(h);
  await start(h.page);
  const pop = await playLesson(h, 'keyboard', noCheck);
  await popChecks(pop, 'keyboard');
  await finishChecks(h, 'keyboard');
  await h.ctx.close();
});

section('5', 'Reload mid-lesson, a blocked pop-up, Replay', async () => {
  const h = await newPage(browser);
  const { page, ctx } = h;
  await boot(h);
  await start(page);
  await waitStep(page, 0);
  await startSecond(page, 'click', noCheck);
  await waitStep(page, 1);

  await reload(page);
  await start(page);
  await waitStep(page, 1);
  check((await lesson(page)).chats.length === 2, 'reload keeps both chats and resumes at step 2');
  await cueOn(page, ROW(1), 'Robin’s chat after reload');
  await switchBack(page, 'click', noCheck);
  await waitStep(page, 2);

  // The browser refuses the window.
  await page.evaluate(() => { window.__open = window.open; window.open = () => null; });
  await page.click(POP);
  await page.waitForFunction(() => /blocked the window/.test(document.getElementById('lrn-bubble').innerText));
  await page.waitForTimeout(700);
  check(await stepNow(page) === 2 && ctx.pages().length === 1, 'a blocked pop-up does not advance step 3');
  await cueOn(page, ROW(2), 'the other chat after a block');
  await shot(page, '1440-3-blocked');
  await page.click(FALLBACK);
  await waitDone(page);
  const text = await bubbleText(page);
  check(/No second window was opened/.test(text), 'completion after a block says no window was opened', text);

  // Replay, then finish with a window, then Replay again: the window closes.
  await page.evaluate(() => { window.open = window.__open; });
  await page.click('#lrn-bubble [data-lrn="replay"]');
  await waitStep(page, 0);
  check((await lesson(page)).chats.length === 1, 'Replay starts with only the seeded chat');
  const pop = await playLesson(h, 'click', noCheck);
  await popChecks(pop, 'after replay');
  await page.click('#lrn-bubble [data-lrn="replay"]');
  check(await closed(pop), 'Replay closes the popped window');
  await waitStep(page, 0);

  // A popped window survives a reload of the lesson window and still counts.
  await startSecond(page, 'click', noCheck);
  await waitStep(page, 1);
  await switchBack(page, 'click', noCheck);
  await waitStep(page, 2);
  await page.click('#lrn-bubble [data-lrn="pause"]');
  const [kept] = await Promise.all([ctx.waitForEvent('page'), page.click(POP)]);
  await popChecks(kept, 'kept');
  await reload(page);
  check(!kept.isClosed(), 'the popped window stays open while the lesson window reloads');
  await start(page);
  await waitDone(page);
  ok('resuming with the window still open completes step 3');
  wireChecks(h, 'reload and replay');
  await leave(page);
  check(await closed(kept), 'Leave closes it after the reload');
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
