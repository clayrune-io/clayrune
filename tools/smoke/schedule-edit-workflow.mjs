#!/usr/bin/env node
/**
 * Scheduler -> Edit on a schedule that runs a workflow.
 *
 * Such a schedule has no task form: Edit opens the workflow in its project's
 * Workflows tab. From a fresh dashboard no such tab is mounted, and Edit used
 * to do nothing. The rows here carry `project_id: ''`, as the builder saves them.
 *
 * RUN: node tools/smoke/schedule-edit-workflow.mjs
 *      SMOKE_SHOT_DIR=<dir> also writes screenshots.
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const assets = loadStaticJsCss(root);
const SHOTS = process.env.SMOKE_SHOT_DIR || '';
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const project = id => ({ id, name: id, status: 'active', domain: 'general', description: '', summary: '',
  current_task: 'Idle', next_action: '', activity_log: [], backlog: [], project_path: '/smoke/' + id,
  provider: 'claude', use_streaming_agent: true });
const workflow = (id, name, pid) => ({ id, name, format: 2, trigger: { type: 'schedule' }, edges: [],
  nodes: [{ name: 'step1', type: 'agent', project_id: pid, prompt: 'Do it', x: 80, y: 80 }] });
const schedule = (id, wf) => ({ id, enabled: true, project_id: '', task: '', workflow_id: wf, schedule_type: 'daily',
  time: '09:00', days: [], interval_minutes: 60, run_at: '', cron_expr: '', last_run: null, next_run: null });

const projects = ['smoke_a', 'smoke_b'].map(project);
// wf-b2 is deliberately not its project's first workflow: the tab's own default is wf-b1.
const workflows = [workflow('wf-a', 'Alpha flow', 'smoke_a'), workflow('wf-b1', 'First flow', 'smoke_b'),
  workflow('wf-b2', 'Second flow', 'smoke_b'), workflow('wf-lost', 'Orphan flow', 'gone_project')];
const schedules = [schedule('s-a', 'wf-a'), schedule('s-b2', 'wf-b2'), schedule('s-gone', 'wf-deleted'), schedule('s-lost', 'wf-lost')];

let passed = 0, failed = 0;
const check = (cond, label) => { cond ? passed++ : failed++; console.log((cond ? 'PASS ' : 'FAIL ') + label); };
const browser = await chromium.launch();

async function dashboard(mobile) {
  const ctx = await browser.newContext(mobile
    ? { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true } : { viewport: { width: 1600, height: 1000 } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(6000);
  const errors = [], dialogs = [], answer = { accept: true };
  page.on('pageerror', e => errors.push(e.message));
  page.on('dialog', d => { dialogs.push(d.message()); return answer.accept ? d.accept() : d.dismiss(); });
  await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
  await page.route('**/*', route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    if (path.endsWith('/mermaid.esm.min.mjs')) return route.fulfill({ contentType: 'text/javascript', body: 'export default { initialize() {} };' });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: readFileSync(resolve(root, 'static/index.html'), 'utf8') });
    if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
    if (path === '/api/projects') return json(projects);
    if (path === '/api/config') return json({});
    if (path === '/api/floor') return json({ rooms: [], quiet: [], counts: {}, bench: [] });
    if (path === '/api/characters') return json([]);
    if (path === '/api/workflows') return json(workflows);
    if (path === '/api/schedules') return json(schedules);
    if (/^\/api\/project\/[^/]+\/workflows$/.test(path)) return json({ workflows: [] });
    if (/^\/api\/project\/[^/]+\/(agent\/log|conversations)$/.test(path)) return json([]);
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, .mc-chat-row', { state: 'attached' });
  await page.waitForFunction(() => window.openScheduler && window.openWorkflowBuilder);
  // The real button, on the real card.
  const edit = async id => {
    await page.evaluate(() => window.openScheduler());
    await page.locator(`button[onclick="editSchedule('${id}')"]`).click();
  };
  const canvas = () => page.evaluate(() => {
    const st = window._wfEntry && window._wfEntry()?._wf;
    const vp = document.querySelector('#wfb-canvas-viewport');
    const r = vp && vp.getBoundingClientRect();
    const top = r && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    const win = vp && vp.closest('.modal-window');
    return { id: st?.workflowId, name: document.querySelector('#wfb-name')?.value, dirty: !!st?.dirty, linked: st?.linkedSchedule?.id,
      project: win?.dataset.modalId, onTop: !!(top && win.contains(top)),
      tab: win?.querySelector('.wfb-tab.active')?.textContent };
  });
  const opened = id => page.waitForFunction(id => window._wfEntry?.()?._wf?.workflowId === id
    && document.querySelector('#wfb-canvas-viewport'), id).then(() => true, () => false);
  const shot = name => SHOTS && page.screenshot({ path: join(SHOTS, name) });
  return { page, ctx, errors, dialogs, answer, edit, canvas, opened, shot };
}

async function run(mobile) {
  const at = mobile ? 'phone' : 'desktop';
  const d = await dashboard(mobile);
  await d.edit('s-b2');
  await d.opened('wf-b2');
  let c = await d.canvas();
  check(c.id === 'wf-b2' && c.project === 'smoke_b', `${at}: fresh dashboard, Edit opens the linked workflow in its project (got ${c.id} in ${c.project})`);
  check(c.onTop && c.tab === 'Second flow', `${at}: the canvas is in front with its own tab selected (onTop=${c.onTop}, tab=${c.tab})`);
  check(c.linked === 's-b2', `${at}: the canvas has the schedule loaded for editing`);
  await d.shot(`${at}-fresh.png`);

  if (!mobile) {
    // Same workflow, unsaved edit: Edit returns to it without asking or reloading.
    // Typed text lives only in the field until the next structural action syncs it.
    await d.page.locator('#wfb-name').fill('Renamed');
    await d.edit('s-b2');
    await d.page.waitForTimeout(400);
    c = await d.canvas();
    check(c.name === 'Renamed' && c.dirty && c.onTop && !d.dialogs.length, `${at}: Edit on the open workflow keeps its unsaved changes, no prompt`);

    // Another workflow: one prompt; Cancel moves nothing.
    d.answer.accept = false;
    await d.edit('s-a');
    await d.page.waitForTimeout(400);
    c = await d.canvas();
    const aOpen = await d.page.evaluate(() => !!document.querySelector('.modal-window[data-modal-id="smoke_a"]'));
    check(d.dialogs.length === 1 && c.name === 'Renamed' && c.dirty && !aOpen, `${at}: Cancel on the unsaved-changes prompt keeps the edit and opens nothing`);
    d.answer.accept = true;
    await d.edit('s-a');
    await d.opened('wf-a');
    c = await d.canvas();
    check(d.dialogs.length === 2 && c.id === 'wf-a' && c.project === 'smoke_a', `${at}: OK opens the other project's workflow after a single prompt (${d.dialogs.length - 1})`);

    // Project already open on its first workflow.
    await d.page.evaluate(() => window._wfTabClick('smoke_b', 'wf-b1', 'First flow'));
    await d.opened('wf-b1');
    await d.edit('s-b2');
    await d.opened('wf-b2');
    c = await d.canvas();
    check(c.id === 'wf-b2' && c.tab === 'Second flow', `${at}: an already open Workflows tab switches to the linked workflow`);
  }

  for (const [id, text] of [['s-gone', 'no longer exists'], ['s-lost', 'nowhere to edit']]) {
    await d.edit(id);
    const said = await d.page.waitForFunction(t => document.body.innerText.includes(t), text).then(() => true, () => false);
    check(said, `${at}: ${id} says why it cannot open`);
  }
  check(!d.errors.length, `${at}: no page errors ${d.errors.join(' | ')}`);
  await d.ctx.close();
}

await Promise.all([run(false), run(true)]);
await browser.close();
console.log(`schedule-edit-workflow: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
