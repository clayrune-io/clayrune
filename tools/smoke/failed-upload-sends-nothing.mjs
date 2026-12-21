// A file that does not reach the server stops the message (static/js/attachment-upload.js):
// nothing is sent, the words and all files are back in the box, and the page says
// which file and why. A reload while a file is on its way brings the words back.
// Open chat and new chat, both page sizes. Real SPA files, faked API.
//
// RUN: node tools/smoke/failed-upload-sends-nothing.mjs [root of another checkout]
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = process.argv[2] ? resolve(process.argv[2]) : resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const PID = 'p1', SID = 'sess-1', CSID = 'csid-1', QID = 'aabbccdd00112233';
const TEXT = 'Look at this recording and tell me where the button jumps';
const DESKTOP = { width: 1280, height: 860 }, PHONE = { width: 390, height: 844 };
const QUESTIONS = [{ header: 'Colour', question: 'Which colour?', multiSelect: false,
  options: [{ label: 'Red', description: 'd' }, { label: 'Blue', description: 'd' }] }];
const project = {
  id: PID, name: 'Upload test', status: 'active', domain: 'general', emoji: '', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, activity_log: [], backlog: [], project_path: '/x/p1',
  last_updated: '2026-12-21T00:00:00Z', display_order: 0, provider: 'claude', use_streaming_agent: true,
  live_agent: { state: 'idle', task: 'a task', session_id: SID } };
const VIDEO = 'screen-recording.mp4';
const file = (name = VIDEO, bytes = 2048) => ({ name, mimeType: 'video/mp4', buffer: Buffer.alloc(bytes, 7) });

const browser = await chromium.launch();
let failed = 0;
const ok = (name, pass, detail = '') => {
  if (!pass) failed++;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ' :: ' + JSON.stringify(detail)}`);
};

// st.upload(name, nth) -> 'ok' | 'too large' | 'too large json' | 'cut' | a promise of one
async function start(viewport, st) {
  const ctx = await browser.newContext({ viewport, hasTouch: viewport.width <= 960 });
  await ctx.route('**/*', async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (req.url().startsWith('https://cdn.jsdelivr.net/npm/mermaid@')) {
      return route.fulfill({ contentType: 'text/javascript', body: 'export default { initialize() {}, run() {} };' });
    }
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/agent/upload-image') {
      const name = /filename="([^"]*)"/.exec(req.postDataBuffer()?.toString('latin1') || '')?.[1] || '?';
      st.uploads.push(name);
      const how = await st.upload(name, st.uploads.length);
      if (how === 'ok') return route.fulfill({ json: { ok: true, path: `C:\\up\\${name}` } });
      if (how === 'too large') return route.fulfill({ status: 413, contentType: 'text/html', body: '<!doctype html><title>413</title>' });
      if (how === 'too large json') return route.fulfill({ status: 413, json: { error: 'file too large', limit_bytes: 1024, file_bytes: 2048 } });
      return route.abort('connectionreset');
    }
    if (/\/agent\/(send|dispatch|followup)$/.test(path)) {
      const b = JSON.parse(req.postData() || '{}');
      st.sent.push({ text: b.message ?? b.task, incognito: !!b.incognito, character: b.character || '' });
      if (st.hang) return;
      return st.refuse ? route.fulfill({ status: 500, json: { ok: false, error: 'refused' } }) : route.fulfill({ json: { ok: true, session_id: SID } });
    }
    if (path === '/api/system/heartbeat') return route.fulfill({ json: { ok: true, started_at: 'A', pid: 1 } });
    if (path === '/api/projects') return route.fulfill({ json: [project] });
    if (path === '/api/config') return route.fulfill({ json: { walkthrough_done: true, setup_completed: true, upload_limit_bytes: st.limit || 0 } });
    if (path.endsWith('/agent/status')) return route.fulfill({ json: { sessions: [{
      session_id: SID, status: 'idle', task: 'a task', started_at: '2026-12-21T09:00:00Z', claude_session_id: CSID, provider: 'claude', incognito: !!st.incognito,
      waiting_for_question: !!st.question, pending_questions: st.question ? [{ question_id: QID, questions: QUESTIONS }] : [],
      log_lines: ['> hello', 'assistant line'], log_total: 2 }] } });
    if (path === '/api/characters' || path.endsWith('/conversations') || path.endsWith('/agent/log')) return route.fulfill({ json: [] });
    return route.abort();
  });
  ctx.setDefaultTimeout(10000);
  const page = await ctx.newPage();
  page.on('dialog', d => { st.alerts.push(d.message()); d.dismiss(); });
  page.on('pageerror', e => st.errors.push(String(e)));
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  if (st.limit) await page.evaluate(async () => { _globalConfig = await (await fetch('/api/config')).json(); });
  return { ctx, page };
}
const CHAT = { key: 'fu_' + SID, box: `#agent-followup-${SID}` };
const NEW = { key: PID, box: `#agent-task-${PID}` };
const openChat = async (page, question, incognito = false) => {
  await page.evaluate(({ pid, sid, csid, pq, incognito }) => {
    const now = new Date().toISOString();
    if (!agentHistory.some(h => h.sessionId === sid)) agentHistory.unshift({ projectId: pid, sessionId: sid, projectName: pid, task: 'a task', status: 'idle', startedAt: now });
    agentStatusCache[sid] = { status: 'idle', task: 'a task', projectId: pid, startedAt: now, claudeSessionId: csid, provider: 'claude', incognito, waitingForQuestion: !!pq, pendingQuestions: pq ? [pq] : [] };
    agentOutputBuffers[sid] = ['> hello', 'assistant line'];
    conversationsCache[pid] = [{ claude_session_id: csid, mc_session_id: sid, mtime: 1000, ts_relative: 'just now', status: 'idle', turns: 1, label: 'a task', first_user: 'a task', last_user: 'a task' }];
    openProjectModal(pid);
    openConversation(pid, csid, sid, false);
    if (pq) window._rerenderPendingQuestions(pid, sid);
  }, { pid: PID, sid: SID, csid: CSID, pq: question ? { question_id: QID, questions: QUESTIONS } : null, incognito });
  await page.waitForSelector(CHAT.box);
};
const openNew = async page => {
  await page.evaluate(pid => { openProjectModal(pid); newAgentTab(pid); }, PID);
  await page.waitForSelector(NEW.box);
};
const pick = async (page, where, list) => {
  await page.locator(`input[type=file][onchange*="handleAgentAttachPick"][onchange*="'${where.key}'"]`).first().setInputFiles(list);
  await page.waitForFunction(([k, n]) => (agentPendingImages[k] || []).length === n, [where.key, list.length]);
};
const send = (page, where) => page.evaluate(([chat, pid, sid]) => { if (chat) sendFollowup(pid, sid); else dispatchAgent(pid); }, [where === CHAT, PID, SID]);
const look = (page, where) => page.evaluate(({ key, box, pid }) => ({
  files: (agentPendingImages[key] || []).map(i => i.fileName),
  chips: document.querySelectorAll('.agent-image-preview').length,
  words: document.querySelector(box)?.value ?? null,
  kept: textareaValues[box.slice(1)] || '',
  notice: [...document.querySelectorAll('.toast-msg')].map(e => e.textContent).join(' | '),
  said: [...document.querySelectorAll('.agent-upload-problem')].map(e => e.textContent).join(' | '),
  temp: agentHistory.filter(h => h.sessionId.startsWith('_pending_')).length + Object.keys(agentStatusCache).filter(k => k.startsWith('_pending_')).length,
  bubble: [...document.querySelectorAll('.agent-echo, .agent-echo-failed')].length,
  running: !!document.querySelector('.typing-indicator'),
  row: (conversationsCache[pid] || [])[0]?.last_user,
}), { ...where, pid: PID });
const settled = (page, where) => page.waitForFunction(([k, b]) => (agentPendingImages[k] || []).length && document.querySelector(b)?.value, [where.key, where.box], { timeout: 6000 }).catch(() => {});

const cases = [];
const it = (name, viewport, st, fn) => cases.push(async () => {
  const label = `${viewport === PHONE ? 'phone' : 'desktop'}: ${name}`;
  st = { sent: [], uploads: [], alerts: [], errors: [], upload: () => 'ok', ...st };
  const { ctx, page } = await start(viewport, st);
  try { await fn(page, label, st); if (st.errors.length) ok(label + ', no page errors', false, st.errors); }
  catch (e) { ok(label, false, String(e).slice(0, 400)); }
  await ctx.close();
});

for (const size of [DESKTOP, PHONE]) {
  for (const [kind, where] of [['chat', CHAT], ['new chat', NEW]]) {
    const open = page => where === CHAT ? openChat(page) : openNew(page);
    for (const [how, says] of [['too large', /larger than the server takes/], ['too large json', /larger than the limit of/], ['cut', /no connection/]]) {
      it(`${kind}, ${how}`, size, { upload: () => how }, async (page, n, st) => {
        await open(page); await pick(page, where, [file()]); await page.locator(where.box).fill(TEXT);
        await send(page, where); await settled(page, where);
        const s = await look(page, where);
        ok(n + ': nothing is sent', !st.sent.length, st.sent);
        ok(n + ': words and file are back', s.words === TEXT && s.kept === TEXT && s.files.join() === VIDEO && s.chips === 1, s);
        ok(n + ': says which file and why', s.notice.includes(VIDEO) && says.test(s.notice) && says.test(s.said), s);
        ok(n + ': no trace of a sent message', !s.temp && !s.bubble && !s.running && s.row !== TEXT, s);
      });
    }
    it(`${kind}, one of two fails, then a second try`, size, { upload: (name, nth) => name === VIDEO && nth < 3 ? 'cut' : 'ok' }, async (page, n, st) => {
      await open(page); await pick(page, where, [file('one.mp4'), file()]); await page.locator(where.box).fill(TEXT);
      await send(page, where); await settled(page, where);
      const s = await look(page, where);
      ok(n + ': both are back', !st.sent.length && s.files.join() === `one.mp4,${VIDEO}`, [st.sent, s]);
      await send(page, where); await page.waitForTimeout(700);
      ok(n + ': goes out once with both', st.sent.length === 1 && st.sent[0].text.includes(TEXT) && st.sent[0].text.includes('one.mp4') && st.sent[0].text.includes(VIDEO), st.sent);
      ok(n + ': the one that got through is not uploaded again', st.uploads.join() === `one.mp4,${VIDEO},${VIDEO}`, st.uploads);
      const after = await look(page, where);
      ok(n + ': the box is empty afterwards', !after.files.length && !after.kept && !after.chips, after);
    });
    it(`${kind}, over the known limit`, size, { limit: 1024 }, async (page, n, st) => {
      await open(page); await pick(page, where, [file()]);
      const s0 = await look(page, where);
      ok(n + ': said when the file is picked', s0.said.includes(VIDEO) && /limit of/.test(s0.said), s0);
      await page.locator(where.box).fill(TEXT); await send(page, where); await settled(page, where);
      const s = await look(page, where);
      ok(n + ': nothing uploaded, nothing sent', !st.uploads.length && !st.sent.length && s.words === TEXT && s.files.length === 1, [st, s]);
      await page.locator('.create-preview-remove').first().evaluate(b => b.click());
      await send(page, where); await page.waitForTimeout(500);
      ok(n + ': goes out once the file is taken off', st.sent.length === 1 && st.sent[0].text === TEXT, st.sent);
    });
    it(`${kind}, the server refuses the message itself`, size, { refuse: true }, async (page, n, st) => {
      await open(page); await pick(page, where, [file()]); await page.locator(where.box).fill(TEXT);
      await send(page, where); await settled(page, where);
      const s = await look(page, where);
      ok(n + ': the file comes back with the words', st.sent.length === 1 && s.words === TEXT && s.files.join() === VIDEO, [st.sent, s]);
    });
    it(`${kind}, a good upload`, size, {}, async (page, n, st) => {
      await open(page); await pick(page, where, [file()]); await page.locator(where.box).fill(TEXT);
      await send(page, where); await page.waitForTimeout(700);
      const s = await look(page, where);
      ok(n + ' goes out with its file', st.sent.length === 1 && st.sent[0].text.includes(TEXT) && st.sent[0].text.includes(VIDEO) && !s.files.length, [st.sent, s]);
    });
  }
  it('an answer card opens again', size, { question: true, upload: () => 'cut' }, async (page, n, st) => {
    const card = `#agent-output-${SID} .agent-question`;
    await openChat(page, true); await page.waitForSelector(card, { state: 'attached' });
    await pick(page, CHAT, [file()]);
    await page.evaluate(c => { const el = document.querySelector(c); el.querySelector('input[value="Blue"]').click(); el.querySelector('.agent-question-actions button').click(); }, card);
    await page.waitForFunction(k => (agentPendingImages[k] || []).length, CHAT.key, { timeout: 6000 }).catch(() => {});
    await page.waitForTimeout(200);
    const got = await page.evaluate(c => [...document.querySelectorAll(c)].map(e => [e.classList.contains('answered'), [...e.querySelectorAll('input:checked')].map(i => i.value)]), card);
    const s = await look(page, CHAT);
    ok(n + ' with its pick', !st.sent.length && JSON.stringify(got) === '[[false,["Blue"]]]', [st.sent, got]);
    ok(n + ', the file is back and the box holds no machine text', s.files.length === 1 && !s.words && /open again/.test(s.notice), s);
  });
}
const later = () => { let go; const p = new Promise(r => { go = r; }); return { go, upload: () => p }; };
{
  const slow = later();
  it('words typed during the upload', DESKTOP, { upload: slow.upload }, async (page, n) => {
    await openChat(page); await pick(page, CHAT, [file()]); await page.locator(CHAT.box).fill(TEXT);
    await send(page, CHAT); await page.waitForTimeout(200);
    await page.locator(CHAT.box).fill('and one more thing'); slow.go('cut'); await settled(page, CHAT);
    const s = await look(page, CHAT);
    ok(n + ' stay, after the first ones', s.words === `${TEXT}\n\nand one more thing`, s);
  });
}
{
  const slow = later();
  it('another chat opened during the upload of a new one', DESKTOP, { upload: slow.upload }, async (page, n, st) => {
    await openNew(page);
    await page.evaluate(pid => window.restorePendingCharacter?.(pid, 'global:tess'), PID);
    await pick(page, NEW, [file()]); await page.locator(NEW.box).fill(TEXT);
    await send(page, NEW); await page.waitForTimeout(200);
    await openChat(page); slow.go('cut'); await page.waitForTimeout(500);
    const on = await page.evaluate(p => activeAgentTab[p], PID);
    await openNew(page); const s = await look(page, NEW);
    ok(n + ' keeps that chat open', on === SID, on);
    ok(n + ' leaves words, file and persona in the new-chat box', s.words === TEXT && s.files.length === 1 && !s.temp
      && await page.evaluate(p => getPendingCharacter(p), PID) === 'global:tess', s);
    ok(n + ' sends nothing', !st.sent.length, st.sent);
  });
}

// A reload, as a phone does it to a page that was in the background.
const reload = async page => { await page.reload({ waitUntil: 'domcontentloaded' }); await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row'); };
const onDisk = (page, text = TEXT) => page.evaluate(t => Object.values({ ...localStorage }).some(v => String(v).includes(t)), text);
for (const size of [DESKTOP, PHONE]) {
  for (const [kind, where] of [['chat', CHAT], ['new chat', NEW]]) {
    const open = page => where === CHAT ? openChat(page) : openNew(page);
    const start = async (page) => { await open(page); await pick(page, where, [file()]); await page.locator(where.box).fill(TEXT); await send(page, where); };
    it(`${kind}, a reload during the upload`, size, { upload: later().upload }, async (page, n, st) => {
      await start(page); await page.waitForTimeout(500);
      const before = await page.evaluate(b => document.querySelector(b)?.value || '', where.box);
      await reload(page); await open(page); const s = await look(page, where);
      ok(n + ' brings the words back', !before && s.words === TEXT && !st.sent.length, [before, s, st.sent]);
    });
    const slow = later();
    it(`${kind}, a reload once the message is posted`, size, { hang: true, upload: slow.upload }, async (page, n, st) => {
      await start(page); await page.waitForTimeout(400); const held = await onDisk(page);
      slow.go('ok'); await page.waitForTimeout(500);
      ok(n + ': nothing is kept', held && st.sent.length === 1 && !(await onDisk(page)), [held, st.sent.length]);
      await reload(page); await open(page); const s = await look(page, where);
      ok(n + ' does not bring them back', !s.words && !s.kept, s);
    });
    it(`${kind}, Incognito`, size, { incognito: true, upload: later().upload }, async (page, n) => {
      if (where === CHAT) await openChat(page, false, true); else { await openNew(page); await page.evaluate(p => window.toggleIncognito(p), PID); }
      await pick(page, where, [file()]); await page.locator(where.box).fill(TEXT); await send(page, where); await page.waitForTimeout(500);
      ok(n + ' stores nothing during the upload', !(await onDisk(page)));
    });
  }
  it('new chat that resumes an Incognito one', size, { upload: later().upload }, async (page, n) => {
    await openNew(page); await pick(page, NEW, [file()]);
    await page.evaluate(p => { conversationsCache[p] = [{ claude_session_id: 'c9', incognito: true, label: 'x' }]; pendingResumeId[p] = 'c9'; }, PID);
    await page.evaluate(([b, t]) => { const el = document.querySelector(b); el.value = t; el.dispatchEvent(new Event('input', { bubbles: true })); }, [NEW.box, TEXT]);
    await send(page, NEW); await page.waitForTimeout(500);
    ok(n + ' stores nothing during the upload', !(await onDisk(page)));
  });
  it('an answer card, a reload during the upload', size, { question: true, upload: later().upload }, async (page, n, st) => {
    const card = `#agent-output-${SID} .agent-question`;
    await openChat(page, true); await page.waitForSelector(card, { state: 'attached' }); await pick(page, CHAT, [file()]);
    await page.evaluate(c => { const el = document.querySelector(c); el.querySelector('input[value="Blue"]').click(); el.querySelector('.agent-question-actions button').click(); }, card);
    await page.waitForTimeout(400); await reload(page); await openChat(page, true); await page.waitForSelector(card, { state: 'attached' });
    const picks = await page.evaluate(c => [...document.querySelectorAll(c + ' input:checked')].map(i => i.value).join(), card);
    const s = await look(page, CHAT);
    ok(n + ' keeps its pick, and the box holds no machine text', picks === 'Blue' && !s.words && !st.sent.length, [picks, s]);
  });
}
{
  const slow = later();
  it('a second message typed during the upload', DESKTOP, { upload: slow.upload }, async (page, n, st) => {
    await openChat(page); await pick(page, CHAT, [file()]); await page.locator(CHAT.box).fill(TEXT); await send(page, CHAT);
    await page.locator(CHAT.box).fill('a second one'); await page.waitForTimeout(450);
    ok(n + ': both are kept', await onDisk(page) && await onDisk(page, 'a second one'));
    slow.go('ok'); await page.waitForTimeout(500);
    ok(n + ': only the first is posted and forgotten', st.sent.length === 1 && !(await onDisk(page)) && await onDisk(page, 'a second one'), st.sent);
  });
}
{
  const slow = later();
  it('a second window during the upload', DESKTOP, { upload: slow.upload }, async (page, n) => {
    await openChat(page); await page.locator(CHAT.box).fill(TEXT); await page.waitForTimeout(450);
    const other = await page.context().newPage(); await other.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await other.waitForSelector('#projects-col .card, #projects-col .mc-chat-row'); await openChat(other);
    const first = (await look(other, CHAT)).words;
    await pick(page, CHAT, [file()]); await send(page, CHAT); await page.waitForTimeout(500);
    ok(n + ' does not offer the words again', first === TEXT && !(await look(other, CHAT)).words, first);
    slow.go('ok'); await page.waitForTimeout(400);
    ok(n + ', and nothing is left there afterwards', !(await look(other, CHAT)).kept && !(await onDisk(other)));
  });
}

let next = 0;
await Promise.all(Array.from({ length: 6 }, async () => { while (next < cases.length) await cases[next++](); }));
await browser.close();
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('failed-upload-sends-nothing: all passed');
