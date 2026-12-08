#!/usr/bin/env node
/**
 * A chat nobody typed carries a clock in front of its title
 * (static/js/auto-trigger-mark.js, static/css/auto-trigger-mark.css).
 *
 * Real index.html + static/js served verbatim, no server. Fixture: one
 * scheduled, one steward, one dispatched and one hand-started chat. At 390 and
 * 1440, warm and dark: the clock is on the first two only, says what started
 * them, does not make the row taller, and nothing is clipped. Covers the Chats
 * list, a person's Channel list and (desktop) the other-project picker.
 *
 * RUN: node tools/smoke/auto-trigger-mark.mjs    (screenshots → _scratch/)
 */
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const SHOTS = resolve(REPO_ROOT, '_scratch');
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_auto';
const STATIC = loadStaticJsCss(REPO_ROOT);
mkdirSync(SHOTS, { recursive: true });

const project = {
  id: PID, name: 'Auto Mark Smoke', status: 'active', domain: 'general', emoji: '\u{1f514}',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-12-08T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
};
const DAVE = { name: 'dave', scope: 'global', agent_name: 'Dave', display_name: 'dave', avatar: '' };
const LONG = ' with a title long enough that it has to be cut off with an ellipsis in a narrow rail';
const row = (id, over) => ({
  mc_session_id: id, claude_session_id: 'csid-' + id, provider: 'claude', live: false, status: 'completed',
  ts_relative: '5m ago', turns: 4, mtime: 1000, character: DAVE, resumable: true, resume_mode: 'live',
  source: '', trigger_type: 'manual', ...over,
  label: over.first_user, last_user: over.first_user,
});
const CHATS = [
  row('sched', { first_user: '[Backlog run] work the list' + LONG, trigger_type: 'schedule', mtime: 1004 }),
  row('stew', { first_user: '[Steward cycle] look after the project', trigger_type: 'schedule', steward: true,
    steward_objective: 'keep the project healthy' + LONG, mtime: 1003 }),
  row('hand', { first_user: 'Please look at the failing test' + LONG, mtime: 1002 }),
  row('disp', { first_user: 'Build unit 16 of the calendar' + LONG, trigger_type: 'dispatch', source: 'agent',
    spawned_by_session_id: 'hand', mtime: 1001 }),
];
const WANT = { sched: 'Started by a schedule', stew: 'Started by the steward', hand: null, disp: null };

let bad = 0;
const check = (cond, msg, detail) => {
  if (cond) console.log('  ✓ ' + msg);
  else { console.error('  ✗ ' + msg + (detail === undefined ? '' : ' — ' + JSON.stringify(detail))); bad++; }
};
const json = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

async function open(browser, viewport) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); localStorage.setItem('mc_walkthrough_done', '1'); });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message || String(e)));
  await page.route('**/*', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/api/projects') return json(route, [project]);
    if (path === '/api/config') return json(route, {});
    if (path === '/api/characters') return json(route, []);
    if (path === `/api/project/${PID}/conversations`) return json(route, CHATS);
    if (path === `/api/project/${PID}/agent/log`) return json(route, []);
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate((pid) => openProjectModal(pid), PID);
  return { ctx, page, errors };
}

// Everything measured per row, with the clock and then without it.
const measure = (page, scope) => page.evaluate((scope) => {
  const out = {};
  for (const el of document.querySelectorAll(`${scope} .conv-row[data-mcsid]`)) {
    const mark = el.querySelector('.conv-name .auto-mark');
    const name = el.querySelector('.conv-name');
    const rect = (n) => n.getBoundingClientRect();
    const r = rect(el);
    const inside = [...el.querySelectorAll('.conv-time, .conv-hide, .conv-split, .conv-face')]
      .filter((n) => rect(n).width > 0)
      .every((n) => rect(n).left >= r.left - 0.5 && rect(n).right <= r.right + 0.5);
    const info = {
      words: mark && mark.getAttribute('aria-label'), title: mark && mark.title, role: mark && mark.getAttribute('role'),
      icon: mark && mark.textContent,
      markShown: !mark || (rect(mark).width > 0 && rect(mark).left >= rect(name).left - 0.5
        && rect(mark).right <= rect(name).right + 0.5 && rect(mark).top >= r.top && rect(mark).bottom <= r.bottom),
      first: !mark || mark === name.querySelector(':scope > :not(.agent-status-dot)'),
      height: rect(el).height, nameHeight: rect(name).height, inside,
      overflow: el.scrollWidth - el.clientWidth,
      ellipsized: name.scrollWidth > name.clientWidth && getComputedStyle(name).textOverflow === 'ellipsis',
    };
    if (mark) {
      mark.style.display = 'none';
      info.heightBare = rect(el).height;
      info.nameHeightBare = rect(name).height;
      mark.style.display = '';
    }
    out[el.dataset.mcsid] = info;
  }
  return out;
}, scope);

function judge(where, rows, ids) {
  check(ids.every((id) => rows[id]), `${where}: rows listed (${ids.join(', ')})`, Object.keys(rows));
  for (const id of ids) {
    const m = rows[id];
    if (!m) continue;
    const want = WANT[id];
    check((m.words || null) === want && (m.title || null) === want,
      `${where}: ${id} ${want ? `has the clock, "${want}"` : 'has no clock'}`, m);
    if (want) {
      check(m.role === 'img' && m.icon === '⏰' && m.markShown && m.first, `${where}: ${id} clock is ⏰, visible, in front of the title`, m);
      check(m.height === m.heightBare && m.nameHeight === m.nameHeightBare,
        `${where}: ${id} row is no taller for it (${m.height}px)`, m);
    }
    check(m.inside && m.overflow <= 0, `${where}: ${id} nothing pushed off the row`, m);
    check(m.ellipsized, `${where}: ${id} long title still ellipsizes`, m);
  }
}

let browser;
try {
  browser = await chromium.launch();
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    const w = viewport.width;
    const mobile = w <= 960;
    for (const theme of ['warm', 'dark']) {
      const { ctx, page, errors } = await open(browser, viewport);
      if (theme === 'dark') await page.evaluate(() => document.body.classList.remove('tone-warm', 'tone-editorial'));
      const list = `.modal-window[data-modal-id="${PID}"] ${mobile ? '.conv-list-scroll' : '.agent-rail-list'}`;
      const tag = `${w} ${theme}`;

      // Chats list. A plain scheduled run is not listed there by default.
      await page.waitForSelector(`${list} .conv-row[data-mcsid="hand"]`, { timeout: 8000 });
      judge(`${tag} Chats`, await measure(page, list), ['stew', 'hand', 'disp']);

      // One person's Channel list shows all four.
      await page.evaluate((pid) => setRailMode(pid, 'channel'), PID);
      await page.waitForSelector(`${list} .channel-row`, { timeout: 8000 });
      await page.click(`${list} .channel-row`);
      if (mobile) {
        // Opening a person also opens their newest chat; return to the list.
        await page.waitForTimeout(500);
        await page.evaluate((pid) => { delete activeAgentTab[pid]; delete agentConvNew[pid]; delete pendingResumeId[pid]; refreshModalById(pid); }, PID);
      }
      await page.waitForSelector(`${list} .channel-expanded .conv-row[data-mcsid="sched"]`, { timeout: 8000 });
      judge(`${tag} Channel`, await measure(page, `${list} .channel-expanded`), ['sched', 'stew', 'hand', 'disp']);
      await page.screenshot({ path: resolve(SHOTS, `auto-trigger-mark-${w}-${theme}.png`) });

      if (!mobile && theme === 'warm') {
        // The rail's "another project's chat" picker reads agentHistory.
        const picked = await page.evaluate((pid) => {
          agentHistory.unshift(
            { projectId: 'other', projectName: 'Other', sessionId: 'x-sched', task: 'nightly pass', status: 'completed', triggerType: 'schedule' },
            { projectId: 'other', projectName: 'Other', sessionId: 'x-flow', task: 'workflow step', status: 'completed', triggerType: 'workflow' },
            { projectId: 'other', projectName: 'Other', sessionId: 'x-disp', task: 'a worker', status: 'completed', triggerType: 'dispatch' },
            { projectId: 'other', projectName: 'Other', sessionId: 'x-hand', task: 'typed', status: 'completed', triggerType: 'manual' });
          const box = document.createElement('div');
          box.innerHTML = window._crossProjectPickerHTML({ id: pid });
          return [...box.querySelectorAll('.agent-rail-crossproj-row')]
            .map((r) => (r.querySelector('.auto-mark') || { title: null }).title);
        }, PID);
        check(JSON.stringify(picked) === JSON.stringify(['Started by a schedule', 'Started by a workflow', null, null]),
          `${tag} picker: clock on the schedule and workflow rows only`, picked);

        const shared = await page.evaluate(() => ({
          inChat: window.triggeredInfo('> [scheduled run]: [Backlog run] go').icon === window.AUTO_TRIGGER_ICON,
          resume: ['schedule', 'steward', 'night-review', 'workflow', 'manual', 'dispatch', ''].map(window.skipsDefaultResume),
        }));
        check(shared.inChat, 'the in-chat "Scheduled:" line draws the same icon');
        check(JSON.stringify(shared.resume) === JSON.stringify([true, true, true, false, false, false, false]),
          'default resume skips the same triggers as before', shared.resume);
      }
      check(!errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)).length, `${tag}: no page errors`, errors);
      await ctx.close();
    }
  }
} catch (e) {
  console.error(e);
  bad++;
} finally {
  if (browser) await browser.close();
}
console.log(bad ? `\nFAILED (${bad})` : '\nall auto-trigger-mark checks passed');
process.exit(bad ? 1 : 0);
