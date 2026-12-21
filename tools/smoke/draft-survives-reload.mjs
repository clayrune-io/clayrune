// Unsent words in a chat box survive a page reload (static/js/draft-store.js).
// Real SPA files, faked API, both page sizes. Never for an Incognito chat, never
// for another text box, and a Send leaves nothing behind, also in a second window.
//
// RUN: node tools/smoke/draft-survives-reload.mjs
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const PID = 'p1', SID = 'sess-1', CSID = 'csid-1', TEXT = 'Half a message I have not sent yet';
const FU = `agent-followup-${SID}`, TASK = `agent-task-${PID}`;
const DESKTOP = { width: 1280, height: 860 }, PHONE = { width: 390, height: 844 };
const proj = (id, more = {}) => ({
  id, name: id, status: 'active', domain: 'general', emoji: '', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, activity_log: [], backlog: [],
  project_path: '/x/' + id, last_updated: '2026-12-21T00:00:00Z', display_order: 0, provider: 'claude',
  use_streaming_agent: true, ...more });

const browser = await chromium.launch();
let failed = 0;
const ok = (name, pass, detail = '') => {
  if (!pass) failed++;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ' :: ' + JSON.stringify(detail)}`);
};

async function context(viewport, { send = { ok: true, session_id: SID }, dispatch = { ok: false, error: 'no' }, init } = {}) {
  const ctx = await browser.newContext({ viewport, hasTouch: viewport.width <= 960 });
  if (init) await ctx.addInitScript(init);
  await ctx.route('**/*', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/system/heartbeat') return route.fulfill({ json: { ok: true, started_at: 'A', pid: 1 } });
    if (path === '/api/projects') return route.fulfill({ json: [proj(PID), proj('_incognito', { _is_incognito_project: true })] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true } });
    if (path.endsWith('/agent/send')) return route.fulfill({ status: send.ok ? 200 : 500, json: send });
    if (path.endsWith('/agent/dispatch')) return route.fulfill({ status: dispatch.ok ? 200 : 500, json: dispatch });
    if (path === '/api/characters' || path.endsWith('/conversations') || path.endsWith('/agent/log')) return route.fulfill({ json: [] });
    return route.abort();
  });
  return ctx;
}
async function load(ctx, page) {
  page ||= await ctx.newPage();
  page.on('dialog', d => d.dismiss());
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  return page;
}
async function openChat(page, { sid = SID, csid = CSID, incognito = false, row = {}, pid = PID } = {}) {
  await page.evaluate(({ pid, sid, csid, incognito, row }) => {
    const now = new Date().toISOString();
    if (!agentHistory.some(h => h.sessionId === sid)) agentHistory.unshift({ projectId: pid, sessionId: sid, projectName: pid, task: 'a task', status: 'idle', startedAt: now });
    agentStatusCache[sid] = { status: 'idle', task: 'a task', projectId: pid, startedAt: now, claudeSessionId: csid, provider: 'claude', ...(incognito === null ? {} : { incognito }) };
    agentOutputBuffers[sid] = ['> hello', 'assistant line'];
    conversationsCache[pid] = [{ claude_session_id: csid, mc_session_id: sid, mtime: 1000, ts_relative: 'just now', status: 'idle', turns: 1, label: 'a task', first_user: 'a task', last_user: 'a task', ...row }];
    openProjectModal(pid);
    openConversation(pid, csid, sid, false);
  }, { pid, sid, csid, incognito, row });
  await page.waitForSelector(`#agent-followup-${sid}`);
}
async function openNew(page, pid = PID) {
  await page.evaluate(pid => { openProjectModal(pid); delete activeAgentTab[pid]; agentConvNew[pid] = true; refreshModalById(pid); }, pid);
  await page.waitForSelector(`#agent-task-${pid}`);
}
async function type(page, id, text = TEXT) {
  await page.locator('#' + id).click();
  await page.keyboard.type(text);
  await page.waitForTimeout(450);
}
const stored = page => page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('mc_draft_v1:')).map(k => k.slice(12)));
const anywhere = (page, text) => page.evaluate(t => Object.values({ ...localStorage, ...sessionStorage }).some(v => String(v).includes(t)), text);
const value = (page, id) => page.locator('#' + id).inputValue();

const cases = [];
const it = (name, viewport, opts, fn) => cases.push(async () => {
  const label = `${viewport === PHONE ? 'phone' : 'desktop'}: ${name}`;
  const ctx = await context(viewport, opts);
  try { await fn(ctx, label); } catch (e) { ok(label, false, String(e).slice(0, 400)); }
  await ctx.close();
});

for (const size of [DESKTOP, PHONE]) {
  it('an open chat keeps the words', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page); await type(page, FU);
    await load(ctx, page); await openChat(page);
    ok(n, await value(page, FU) === TEXT, await value(page, FU));
    await page.locator('#' + FU).press('End'); await page.keyboard.type('!');
    ok(n + ', and typing goes on after them', await value(page, FU) === TEXT + '!', await value(page, FU));
  });
  it('reload right after the last key', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page);
    await page.locator('#' + FU).click(); await page.keyboard.type(TEXT);
    await load(ctx, page); await openChat(page);
    ok(n, await value(page, FU) === TEXT, await value(page, FU));
  });
  it('a new chat keeps the words', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openNew(page); await type(page, TASK);
    await load(ctx, page); await openNew(page);
    ok(n, await value(page, TASK) === TEXT, await value(page, TASK));
  });
  it('sent words are gone', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page); await type(page, FU);
    const before = await stored(page);
    await page.evaluate(([p, s]) => { window.sendFollowup(p, s); }, [PID, SID]);
    await page.waitForTimeout(500);
    ok(n, before.length === 1 && !(await stored(page)).length, { before, after: await stored(page) });
    await load(ctx, page); await openChat(page);
    ok(n + ' after a reload', await value(page, FU) === '', await value(page, FU));
  });
  it('a refused message is kept again', size, { send: { ok: false, error: 'refused' } }, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page); await type(page, FU);
    await page.evaluate(([p, s]) => { window.sendFollowup(p, s); }, [PID, SID]);
    await page.waitForFunction(id => document.getElementById(id)?.value, FU, { timeout: 15000 });
    await page.waitForTimeout(450);
    await load(ctx, page); await openChat(page);
    ok(n, await value(page, FU) === TEXT, await value(page, FU));
  });
  it('an Incognito chat is never kept', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page, { incognito: true }); await type(page, FU);
    ok(n, !(await stored(page)).length && !(await anywhere(page, 'Half a')), await stored(page));
  });
  it('an Incognito chat opened from its list row only', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openChat(page, { incognito: null, row: { incognito: true } }); await type(page, FU);
    ok(n, !(await anywhere(page, 'Half a')), await stored(page));
  });
  it('the Incognito switch on a new chat', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openNew(page); await type(page, TASK);
    const before = await stored(page);
    await page.evaluate(p => window.toggleIncognito(p), PID);
    await page.waitForTimeout(100);
    ok(n + ' forgets what was kept', before.length === 1 && !(await stored(page)).length, { before, after: await stored(page) });
    await type(page, TASK, ' more');
    ok(n + ' keeps nothing new', !(await anywhere(page, 'Half a')), await stored(page));
  });
  it('a refused Incognito dispatch stays Incognito', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openNew(page);
    await page.evaluate(p => window.toggleIncognito(p), PID);
    await type(page, TASK);
    await page.evaluate(p => { window.dispatchAgent(p); }, PID);
    await page.waitForFunction(id => document.getElementById(id)?.value, TASK, { timeout: 15000 });
    await page.waitForTimeout(450);
    const on = await page.evaluate(p => !!incognitoToggle[p], PID);
    ok(n, on && await value(page, TASK) === TEXT && !(await anywhere(page, 'Half a')), { on, stored: await stored(page) });
  });
  it('the Incognito project', size, {}, async (ctx, n) => {
    const page = await load(ctx);
    await openNew(page, '_incognito'); await type(page, 'agent-task-_incognito');
    ok(n, !(await anywhere(page, 'Half a')), await stored(page));
  });
  it('blocked storage does not stop the typing', size, {
    init: () => { Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; },
  }, async (ctx, n) => {
    const page = await load(ctx);
    const errors = []; page.on('pageerror', e => { if (!/mermaid/.test(e)) errors.push(String(e)); });
    await openChat(page); await type(page, FU);
    ok(n, await value(page, FU) === TEXT && !errors.length, errors);
  });
}

it('another text box is not kept', DESKTOP, {}, async (ctx, n) => {
  const page = await load(ctx);
  await openChat(page);
  await page.evaluate(() => {
    const ta = document.createElement('textarea'); ta.id = 'rules-editor-p1';
    document.getElementById('modal-layer').appendChild(ta); ta.value = 'Half a rule';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await page.waitForTimeout(450);
  ok(n, !(await anywhere(page, 'Half a rule')) && await page.evaluate(() => textareaValues['rules-editor-p1']) === 'Half a rule');
});
it('text the app put in the new-chat box is not kept', DESKTOP, {}, async (ctx, n) => {
  const page = await load(ctx);
  await openNew(page);
  await page.evaluate(id => window.mcDrafts.prefill(id, 'Half a backlog item'), TASK);
  await page.waitForTimeout(450);
  ok(n, !(await anywhere(page, 'Half a backlog')), await stored(page));
});
it('a chat that comes back under another id', DESKTOP, {}, async (ctx, n) => {
  const page = await load(ctx);
  await openChat(page); await type(page, FU);
  await load(ctx, page); await openChat(page, { sid: CSID, incognito: null });
  ok(n, await value(page, 'agent-followup-' + CSID) === TEXT, await stored(page));
  ok(n + ': one entry, under the new one', (await stored(page)).join() === 'agent-followup-' + CSID, await stored(page));
});
it('limits: size, number, age, broken entries', DESKTOP, {}, async (ctx, n) => {
  const page = await load(ctx);
  await page.evaluate(() => {
    const day = 86400000, put = (id, at, t = 'x') => localStorage.setItem('mc_draft_v1:' + id, JSON.stringify({ t, at, c: '' }));
    for (let i = 0; i < 30; i++) put('agent-followup-old' + i, Date.now() - (i + 1) * 60000);
    put('agent-followup-stale', Date.now() - 15 * day);
    put('rules-editor-p1', Date.now());
    localStorage.setItem('mc_draft_v1:agent-followup-broken', '{');
  });
  await load(ctx, page);
  let s = await stored(page);
  ok(n + ': stale, foreign and broken go', s.length === 30 && s.every(k => k.startsWith('agent-followup-old')), s);
  await openChat(page); await type(page, FU);
  s = await stored(page);
  ok(n + ': the oldest goes', s.length === 30 && s.includes(FU) && !s.includes('agent-followup-old29'), s);
  await page.evaluate(id => { textareaValues[id] = 'y'.repeat(50001); }, FU);
  await page.waitForTimeout(450);
  ok(n + ': too long is not kept, not even a part', !(await stored(page)).includes(FU));
});
it('a second window', DESKTOP, {}, async (ctx, n) => {
  const a = await load(ctx); await openChat(a); await type(a, FU);
  const b = await load(ctx); await openChat(b);
  ok(n + ' shows the words', await value(b, FU) === TEXT, await value(b, FU));
  await b.evaluate(([p, s]) => { window.sendFollowup(p, s); }, [PID, SID]);
  await a.waitForTimeout(500);
  ok(n + ': a Send there empties this one', await value(a, FU) === '' && !(await stored(a)).length, [await value(a, FU), await stored(a)]);
  await type(a, FU, 'mine'); await b.waitForTimeout(100);
  await b.evaluate(id => { const el = document.getElementById(id); el.value = 'other words'; el.dispatchEvent(new Event('input', { bubbles: true })); }, FU);
  await b.evaluate(([p, s]) => { window.sendFollowup(p, s); }, [PID, SID]);
  await a.evaluate(id => { const el = document.getElementById(id); el.value = 'mine, newer'; el.dispatchEvent(new Event('input', { bubbles: true })); }, FU);
  await a.waitForTimeout(500);
  ok(n + ": a Send there leaves this one's own words", await value(a, FU) === 'mine, newer' && (await stored(a)).length === 1, [await value(a, FU), await stored(a)]);
});

for (let i = 0; i < cases.length; i += 6) await Promise.all(cases.slice(i, i + 6).map(c => c()));
await browser.close();
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('draft-survives-reload: all passed');
