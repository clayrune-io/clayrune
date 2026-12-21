// A half-filled answer card keeps its picks and typed words (static/js/answer-draft.js)
// when the chat is closed and opened again and over a reload, on both page sizes.
// Real SPA files, faked API. Never on disk for an Incognito chat; gone once answered.
//
// RUN: node tools/smoke/answer-card-keeps-picks.mjs
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const PID = 'p1', SID = 'sess-1', CSID = 'csid-1', QID = 'aabbccdd00112233', WORDS = 'Between the two, about 40 cm';
const DESKTOP = { width: 1280, height: 860 }, PHONE = { width: 390, height: 844 };
const opt = (label, description = 'd') => ({ label, description });
const FORM = [
  { header: 'Colour', question: 'Which colour?', options: [opt('Red'), opt('Blue')], multiSelect: false },
  { header: 'Size', question: 'Which size?', options: [opt('Small'), opt('Large')], multiSelect: true },
];
const CHIPS = [{ header: 'Colour', question: 'Which colour?', options: [opt('Red', ''), opt('Blue', '')], multiSelect: false }];
const project = {
  id: PID, name: 'Card test', status: 'active', domain: 'general', emoji: '', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, activity_log: [], backlog: [], project_path: '/x/p1',
  last_updated: '2026-12-21T00:00:00Z', display_order: 0, provider: 'claude', use_streaming_agent: true,
  live_agent: { state: 'idle', reason: 'question', task: 'a task', session_id: SID } };

const browser = await chromium.launch();
let failed = 0;
const ok = (name, pass, detail = '') => {
  if (!pass) failed++;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ' :: ' + JSON.stringify(detail)}`);
};

async function context(viewport, st) {
  const ctx = await browser.newContext({ viewport, hasTouch: viewport.width <= 960 });
  if (st.init) await ctx.addInitScript(st.init);
  await ctx.route('**/*', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/system/heartbeat') return route.fulfill({ json: { ok: true, started_at: 'A', pid: 1 } });
    if (path === '/api/projects') return route.fulfill({ json: [project] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true } });
    if (path === '/api/floor/pending') return route.fulfill({ json: st.waiting && !st.incognito
      ? [{ project_id: PID, session_id: SID, kind: 'question', question_id: QID, pending_count: 1, trimmed: false, questions: st.questions }] : [] });
    if (path.endsWith('/agent/status')) return route.fulfill({ json: { sessions: [{
      session_id: SID, status: 'idle', task: 'a task', started_at: '2026-12-21T09:00:00Z', claude_session_id: CSID, provider: 'claude',
      incognito: !!st.incognito, waiting_for_question: st.waiting, log_lines: ['> hello', 'assistant line'], log_total: 2,
      pending_questions: st.waiting ? [{ question_id: QID, questions: st.questions }] : [] }] } });
    if (path.endsWith('/agent/send') || path.endsWith('/agent/followup')) {
      st.sent.push(JSON.parse(route.request().postData()).message);
      return st.refuse ? route.fulfill({ status: 500, json: { ok: false, error: 'refused' } }) : route.fulfill({ json: { ok: true, session_id: SID } });
    }
    if (path === '/api/characters' || path.endsWith('/conversations') || path.endsWith('/agent/log')) return route.fulfill({ json: [] });
    return route.abort();
  });
  return ctx;
}
async function load(ctx, page) {
  if (!page) { page = await ctx.newPage(); page.on('dialog', d => d.dismiss()); }
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  return page;
}
async function open(page, st, wait = true) {
  await page.evaluate(({ pid, sid, csid, qid, questions, incognito }) => {
    const now = new Date().toISOString();
    if (!agentHistory.some(h => h.sessionId === sid)) agentHistory.unshift({ projectId: pid, sessionId: sid, projectName: pid, task: 'a task', status: 'idle', startedAt: now, incognito });
    agentStatusCache[sid] = { status: 'idle', task: 'a task', projectId: pid, startedAt: now, claudeSessionId: csid, provider: 'claude', incognito, waitingForQuestion: true, pendingQuestions: [{ question_id: qid, questions }] };
    agentOutputBuffers[sid] = ['> hello', 'assistant line'];
    conversationsCache[pid] = [{ claude_session_id: csid, mc_session_id: sid, mtime: 1000, ts_relative: 'just now', status: 'idle', turns: 1, label: 'a task', first_user: 'a task', last_user: 'a task', incognito }];
    openProjectModal(pid);
    openConversation(pid, csid, sid, false);
  }, { pid: PID, sid: SID, csid: CSID, qid: QID, questions: st.questions, incognito: !!st.incognito });
  await page.waitForSelector(`#agent-output-${SID}`);
  await page.evaluate(([p, s]) => window._rerenderPendingQuestions(p, s), [PID, SID]);
  if (wait) await page.waitForSelector(CARD, { state: 'attached' });
}
const close = page => page.evaluate(pid => closeModalById([...openModals.keys()].find(k => String(k).includes(pid))), PID);
const CARD = `#agent-output-${SID} .agent-question`;
async function fillForm(page, sel = CARD) {
  const card = page.locator(sel).first();
  await card.locator('input[value="Blue"]').check({ force: true });
  await card.locator('input[value="Large"]').check({ force: true });
  await card.locator('input[value="__other__"]').nth(1).check({ force: true });
  await card.locator('input[type=text]').nth(1).fill(WORDS);
}
const read = (page, sel = CARD) => page.evaluate(s => {
  const c = document.querySelector(s);
  return c && [[...c.querySelectorAll('input:checked')].map(i => i.value), [...c.querySelectorAll('input[type=text]')].map(i => i.value),
    [...c.querySelectorAll('.agent-question-other')].map(i => i.offsetWidth > 0)];
}, sel);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const FILLED = [['Blue', 'Large', '__other__'], ['', WORDS], [false, true]];
const onDisk = page => page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('mc_answer_v1:')).length);

const cases = [];
const it = (name, viewport, st, fn) => cases.push(async () => {
  const label = `${viewport === PHONE ? 'phone' : 'desktop'}: ${name}`;
  st = { questions: FORM, waiting: true, sent: [], ...st };
  const ctx = await context(viewport, st);
  try { await fn(ctx, label, st); } catch (e) { ok(label, false, String(e).slice(0, 400)); }
  await ctx.close();
});

for (const size of [DESKTOP, PHONE]) {
  it('close and open again', size, {}, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st); await fillForm(page);
    ok(n + ' (filled)', same(await read(page), FILLED), await read(page));
    await close(page); await page.waitForSelector(CARD, { state: 'detached' });
    await open(page, st);
    ok(n, same(await read(page), FILLED), await read(page));
  });
  it('reload', size, {}, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st); await fillForm(page);
    await load(ctx, page); await open(page, st);
    ok(n, same(await read(page), FILLED), await read(page));
    await page.evaluate(s => document.querySelector(s + ' .agent-question-actions button').click(), CARD);
    await page.waitForTimeout(600);
    ok(n + ', then Submit sends what stands there', st.sent.length === 1 && st.sent[0].includes('Blue') && st.sent[0].includes('Large') && st.sent[0].includes(WORDS), st.sent);
    ok(n + ', and nothing is left', await onDisk(page) === 0, await onDisk(page));
  });
  it('the one-tap card keeps its Other words', size, { questions: CHIPS }, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st);
    await page.locator(CARD + ' .agent-question-chip-other').click();
    await page.locator(CARD + ' .agent-question-other').fill(WORDS);
    await load(ctx, page); await open(page, st);
    ok(n, same(await read(page), [[], [WORDS], [true]]), await read(page));
  });
  it('a refused answer comes back filled', size, { refuse: true }, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st); await fillForm(page);
    await page.evaluate(s => document.querySelector(s + ' .agent-question-actions button').click(), CARD);
    await page.waitForFunction(s => document.querySelector(s) && !document.querySelector(s).classList.contains('answered'), CARD, { timeout: 20000 });
    ok(n, st.sent.length === 1 && same(await read(page), FILLED), [st.sent.length, await read(page)]);
    ok(n + ', and is kept again', await onDisk(page) === 1);
  });
  it('an Incognito chat', size, { incognito: true }, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st); await fillForm(page);
    const disk = await page.evaluate(w => Object.values({ ...localStorage, ...sessionStorage }).some(v => String(v).includes(w)), WORDS);
    ok(n + ' is never on disk', !disk && !(await onDisk(page)));
    await close(page); await page.waitForSelector(CARD, { state: 'detached' });
    await open(page, st);
    ok(n + ' keeps it while the page is open', same(await read(page), FILLED), await read(page));
  });
  it('a question that was answered elsewhere', size, {}, async (ctx, n, st) => {
    const page = await load(ctx); await open(page, st); await fillForm(page);
    const before = await onDisk(page);
    st.waiting = false;
    await page.evaluate(p => window.fetchAgentStatus(p), PID);
    await page.waitForTimeout(100);
    ok(n + ' is forgotten', before === 1 && await onDisk(page) === 0, [before, await onDisk(page)]);
  });
  it('the overview card', size, {}, async (ctx, n, st) => {
    const A = '.aip-question';
    const page = await load(ctx); await page.waitForSelector(A, { state: 'attached', timeout: 15000 });
    const fill = () => page.evaluate(([s, w]) => {
      const c = document.querySelector(s); c.classList.add('aip-open');
      c.querySelector('input[value="Blue"]').click(); c.querySelector('input[value="Large"]').click();
      c.querySelectorAll('input[value="__other__"]')[1].click();
      const t = c.querySelectorAll('input[type=text]')[1]; t.value = w; t.dispatchEvent(new Event('input', { bubbles: true }));
    }, [A, WORDS]);
    await fill();
    await load(ctx, page); await page.waitForSelector(A, { state: 'attached', timeout: 15000 });
    const got = await read(page, A);
    ok(n + ' keeps them over a reload', same(got.slice(0, 2), FILLED.slice(0, 2)), got);
    await open(page, st);
    ok(n + ' and the one in the chat share them', same(await read(page), FILLED), await read(page));
  });
}
it('blocked storage does not stop the answer', DESKTOP, {
  init: () => { Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; },
}, async (ctx, n, st) => {
  const page = await load(ctx); await open(page, st); await fillForm(page);
  await close(page); await page.waitForSelector(CARD, { state: 'detached' });
  await open(page, st);
  ok(n, same(await read(page), FILLED), await read(page));
});
it('stale and broken entries go', DESKTOP, {}, async (ctx, n) => {
  const page = await load(ctx);
  await page.evaluate(() => {
    localStorage.setItem('mc_answer_v1:old', JSON.stringify({ s: 'x', at: Date.now() - 15 * 86400000, a: [] }));
    localStorage.setItem('mc_answer_v1:broken', '{');
  });
  await load(ctx, page);
  ok(n, await onDisk(page) === 0);
});

for (let i = 0; i < cases.length; i += 4) await Promise.all(cases.slice(i, i + 4).map(c => c()));
await browser.close();
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('answer-card-keeps-picks: all passed');
