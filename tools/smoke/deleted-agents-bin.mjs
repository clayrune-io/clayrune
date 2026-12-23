#!/usr/bin/env node
/**
 * Three small things a person sees, desktop and phone width:
 *   1. the Personas panel lists deleted agents and Restore puts one back
 *      (mc/character_bin.py, static/js/skills-panel.js);
 *   2. a running child that went silent says since when, in local time
 *      (mc/delegation_running.py quiet_since, static/js/children-running.js);
 *   3. the notifications page offers the switch that hides the reply text.
 *
 * RUN: node tools/smoke/deleted-agents-bin.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const INDEX = readFileSync(resolve(ROOT, 'static', 'index.html'), 'utf8');
const STATIC = loadStaticJsCss(ROOT);
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_bin';
const project = { id: PID, name: 'Bin Smoke', status: 'active', domain: 'general', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, activity_log: [], backlog: [], project_path: '/smoke',
  last_updated: '2026-12-23T00:00:00Z', last_updated_relative: 'today', live_agent: null, display_order: 0,
  provider: 'claude', use_streaming_agent: true };
const ENTRY = { id: '20261222T100000Z-scout-abc123', name: 'scout', agent_name: 'Scout <b>One</b>', description: 'Looks around',
  scope: 'global', project_id: null, deleted_at: '2026-12-22T10:00:00Z', expires_at: '2027-01-21T10:00:00Z' };

let bad = 0;
const check = (cond, msg, got) => { if (cond) console.log('  ✓ ' + msg); else { bad++; console.error(`  ✗ ${msg}: ${JSON.stringify(got)}`); } };

async function run(browser, label, viewport) {
  console.log(`\n── ${label} (${viewport.width}px) ──`);
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message || String(e)));
  let deleted = [ENTRY];
  const restores = [];
  await page.route('**/*', route => {
    const req = route.request();
    const path = decodeURIComponent(new URL(req.url()).pathname);
    const json = body => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return json([project]);
    if (path === '/api/config') return json({ push_hide_text_enabled: false });
    if (path === '/api/characters/deleted') return json({ keep_days: 30, items: deleted });
    if (path === `/api/characters/deleted/${ENTRY.id}/restore`) {
      restores.push(req.method());
      deleted = [];
      return json({ ok: true, character: { name: 'scout', scope: 'global' } });
    }
    if (path === '/api/characters') return json(deleted.length ? [] : [{ name: 'scout', agent_name: 'Scout', scope: 'global', description: 'Looks around' }]);
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });

  await page.evaluate(() => {
    // The passcode form has its own checks; here only the call it guards.
    window.humanProofFetch = async (url, opts) => { const r = await fetch(url, opts); return { ok: r.ok, status: r.status, body: await r.json() }; };
    openAllPersonas();
  });
  await page.waitForSelector('.persona-bin', { timeout: 5000 });
  check(!(await page.isVisible('.persona-bin .persona-row')), 'the bin is folded at first');
  await page.click('.persona-bin summary');
  const row = await page.evaluate(() => {
    const r = document.querySelector('.persona-bin .persona-row');
    const b = r.querySelector('button').getBoundingClientRect();
    return { text: r.textContent.replace(/\s+/g, ' ').trim(), html: !!r.querySelector('b'), inView: b.left >= 0 && b.right <= innerWidth };
  });
  check(row.text.includes('Scout <b>One</b>') && !row.html, 'the name is shown as text, not as markup', row);
  check(row.text.includes('Deleted') && row.text.includes('gone after'), 'it says when it was deleted and when it goes', row);
  check(row.inView, 'the Restore button is inside the screen', row);
  await page.click('.persona-bin button');
  await page.waitForFunction(() => !document.querySelector('.persona-bin'), null, { timeout: 5000 });
  check(restores.join() === 'POST', 'Restore calls the route once', restores);
  await page.waitForFunction(() => document.getElementById('ap-list').textContent.includes('Looks around'), null, { timeout: 5000 });
  check(true, 'the restored agent is back in the list and the bin is gone');

  const lines = await page.evaluate(() => {
    const host = document.createElement('div');
    host.innerHTML = '<div id="agent-output-q1"></div>';
    document.body.appendChild(host);
    const at = new Date(2026, 11, 23, 9, 5).getTime() / 1000;
    const child = { session_id: 'c1', name: 'Tobin', state: 'working', project_name: 'Web', project_id: 'p', started_at: '', steps: 3 };
    const read = () => document.querySelector('#children-running-q1 .children-running-row .children-running-text').textContent;
    paintChildrenRunning('q1', [{ ...child, quiet_since: at }]);
    const quiet = read();
    paintChildrenRunning('q1', [child]);
    const busy = read();
    host.remove();
    return { quiet, busy };
  });
  check(lines.quiet.endsWith('3 steps, quiet since 09:05'), 'a silent child says since when', lines);
  check(!lines.busy.includes('quiet'), 'a child that writes again loses the note', lines);

  const sw = await page.evaluate(() => {
    const d = document.createElement('div');
    d.innerHTML = pushNotificationsSettingsHTML();
    const r = d.querySelectorAll('#push-hide-text-row');
    return { n: r.length, on: !!r[0]?.querySelector('.settings-toggle.on'), key: r[0]?.querySelector('.settings-toggle')?.getAttribute('onclick') };
  });
  check(sw.n === 1 && !sw.on && sw.key.includes('push_hide_text_enabled'), 'the notification switch is there once, off', sw);

  const real = errors.filter(e => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  check(!real.length, 'no page errors', real);
  await ctx.close();
}

const browser = await chromium.launch();
try {
  await run(browser, 'desktop', { width: 1400, height: 900 });
  await run(browser, 'phone', { width: 390, height: 844 });
} finally { await browser.close(); }
console.log(bad ? `\n${bad} failed` : '\nall passed');
process.exit(bad ? 1 : 0);
