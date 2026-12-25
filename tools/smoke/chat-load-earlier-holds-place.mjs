#!/usr/bin/env node
/**
 * "Load earlier conversation" only reveals lines above: the text being read does
 * not move (Ron, 2026-12-25: the chat jumped to its last message instead).
 *
 * Cause: _repaintAgentOutput cleared the thread's scrollInitialized flag, and a
 * sizeAgentChat run in the same task (on a phone the quick-reply row triggers
 * one) took that for a chat just opened and queued its own scroll to the bottom
 * AFTER the loader's correction. RESIZE below replays exactly that interleaving.
 *
 * Hermetic: real index.html and static/js, no backend.
 * RUN: node chat-load-earlier-holds-place.mjs   (SMOKE_ROOT=<dir> for other sources)
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(process.env.SMOKE_ROOT || resolve(here, '..', '..'));
const ORIGIN = 'http://mc.smoke.test';
const assets = loadStaticJsCss(ROOT);
const index = readFileSync(join(ROOT, 'static', 'index.html'), 'utf8');
const base = JSON.parse(readFileSync(join(here, 'fixtures', 'projects.json'), 'utf8'))[0];
const PID = 'hold_place', SID = 'headsess0001', PART = 60;
const lines = (tag, n) => Array.from({ length: n }, (_, i) => (i % 8
  ? `${tag} line ${i} of a long chat.\n\nSecond paragraph ${i}.` : `> User: ${tag} question ${i}`));
const HEAD = lines('HEAD', 80);
// The nearest part opens with the head's own first lines: a repeated line higher
// up must not be mistaken for the one being read.
const PARTS = { 'csid-b': [...HEAD.slice(0, 4), ...lines('csid-b', PART)], 'csid-a': lines('csid-a', PART) };

let bad = 0;
const check = (good, msg, detail) => {
  console.log(`  ${good ? '✓' : '✗'} ${msg}${good ? '' : ' :: ' + JSON.stringify(detail)}`);
  if (!good) bad++;
};

const browser = await chromium.launch();
async function layout(name, viewport, status) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage(); page.setDefaultTimeout(10000);
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); localStorage.setItem('mc_walkthrough_done', '1'); });
  await page.route('**/*', route => {
    const url = new URL(route.request().url()), path = url.pathname;
    const json = b => route.fulfill({ contentType: 'application/json', body: JSON.stringify(b) });
    if (url.origin !== ORIGIN) return route.abort();
    if (path === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: index });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/projects') return json([{ ...base, id: PID, name: PID, backlog: [], project_path: '/smoke/x' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/config') return json({});
    if (path === `/api/project/${PID}/conversations`) return json([{ claude_session_id: 'csid-head', mc_session_id: SID, turns: 3, rolled_from: ['csid-a', 'csid-b'] }]);
    const m = path.match(/transcript\/(csid-[ab])\/full-buffer/);
    if (m) return json({ log_lines: PARTS[m[1]], log_line_ts: PARTS[m[1]].map(() => null) });
    return route.abort();
  });
  await page.goto(ORIGIN + '/');
  await page.waitForFunction(() => typeof window.openProjectModal === 'function' && allProjects.length);
  await page.evaluate(async ({ PID, SID, HEAD, status }) => {
    const startedAt = new Date().toISOString();
    conversationsCache[PID] = [{ claude_session_id: 'csid-head', mc_session_id: SID, turns: 3, rolled_from: ['csid-a', 'csid-b'] }];
    agentHistory.unshift({ projectId: PID, sessionId: SID, projectName: PID, task: 'x', status, startedAt });
    agentStatusCache[SID] = { status, task: 'x', projectId: PID, startedAt, claudeSessionId: 'csid-head' };
    agentOutputBuffers[SID] = HEAD.slice(); agentOutputTimestamps[SID] = HEAD.map(() => null); agentServerLines[SID] = HEAD.length;
    openProjectModal(PID); await new Promise(r => setTimeout(r, 100)); switchAgentTab(PID, SID);
  }, { PID, SID, HEAD, status });
  await page.waitForSelector(`#rollover-load-${SID}`, { state: 'attached' });
  await page.waitForTimeout(600);
  await page.evaluate(SID => {
    const out = () => document.getElementById(`agent-output-${SID}`);
    const wait = ms => new Promise(r => setTimeout(r, ms));
    const gap = () => Math.round(out().scrollHeight - out().scrollTop - out().clientHeight);
    // The last copy of a line is the head's own; loaded parts sit above it.
    const yOf = text => { const k = [...out().children].filter(e => e.textContent === text).pop();
      return k ? Math.round(k.getBoundingClientRect().top - out().getBoundingClientRect().top) : null; };
    const firstRead = () => { const top = out().getBoundingClientRect().top;
      return [...out().children].find(e => /line \d+ of/.test(e.textContent) && e.getBoundingClientRect().top > top + 40).textContent; };
    // Runs in the microtask after the redraw, before any queued frame.
    const resizeDuringRedraw = () => { const mo = new MutationObserver(() => { mo.disconnect(); sizeAgentChat(out().closest('.modal-window'), SID); }); mo.observe(out(), { childList: true }); };
    window.T = { out, wait, gap, yOf, firstRead, resizeDuringRedraw,
      async load(resize) {
        const text = firstRead(), y = yOf(text), kids = out().children.length;
        if (resize) resizeDuringRedraw();
        document.getElementById(`rollover-load-${SID}`).click();
        // Every painted frame counts: a flash at the wrong place is a jump too.
        const seen = new Set(); const t0 = performance.now();
        while (performance.now() - t0 < 900) { await new Promise(requestAnimationFrame); await wait(0); seen.add(yOf(text)); }
        return { text: text.slice(0, 24), y, seen: [...seen], added: out().children.length - kids, gap: gap() };
      } };
  }, SID);

  console.log(name);
  const still = r => r.added >= PART && r.seen.every(v => v !== null && Math.abs(v - r.y) <= 2);
  await page.evaluate(() => { T.out().scrollTop = 0; });
  let r = await page.evaluate(() => T.load(true));
  check(still(r), 'part 2 loads above; the line being read never moves, with a resize mid-redraw', r);
  await page.evaluate(() => { T.out().scrollTop = 0; });
  r = await page.evaluate(() => T.load(false));
  check(still(r), 'part 1 (the last one, the button goes away) loads above without moving it', r);
  check(await page.evaluate(SID => !document.getElementById(`rollover-load-${SID}`), SID), 'the button is gone');
  if (status === 'running') check(await page.evaluate(SID => !!document.getElementById(`typing-${SID}`), SID), 'the "Working" line is still there');

  r = await page.evaluate(async SID => {
    T.out().scrollTop = 1500; await T.wait(100); const text = T.firstRead(), y = T.yOf(text);
    T.resizeDuringRedraw(); agentOutputBuffers[SID].push('a line that arrived later'); agentOutputTimestamps[SID].push(null);
    window._repaintAgentOutput(SID); await T.wait(300); return { y, now: T.yOf(text), gap: T.gap() };
  }, SID);
  check(r.now !== null && Math.abs(r.now - r.y) <= 2, 'a background redraw leaves a reader who scrolled up in place', r);

  r = await page.evaluate(async SID => {
    T.out().scrollTop = T.out().scrollHeight; await T.wait(100);
    agentOutputBuffers[SID].push('newest line'); agentOutputTimestamps[SID].push(null);
    window._repaintAgentOutput(SID); await T.wait(300); return T.gap();
  }, SID);
  check(r <= 2, 'a redraw while at the bottom still follows to the newest line', r);
  const real = errors.filter(e => !/aborted|ERR_|Failed to fetch|EventSource/i.test(e));
  check(!real.length, 'no page errors', real);
  await ctx.close();
}
const runs = await Promise.allSettled([
  layout('desktop, idle', { width: 1440, height: 850 }, 'idle'),
  layout('phone, running', { width: 390, height: 850 }, 'running'),
]);
for (const r of runs) if (r.status === 'rejected') { bad++; console.log('  ✗ harness: ' + String(r.reason).slice(0, 300)); }
await browser.close();
console.log(bad ? `\nFAIL: ${bad} check(s)` : '\nPASS');
process.exit(bad ? 1 : 0);
